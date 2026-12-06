#!/usr/bin/env python3
"""
novacfg.py - validate a NOVA/FreeRTOS partition TOML file and generate build inputs.

Usage: novacfg.py <config.toml> <output-dir>

Generates in <output-dir>:
  config.mk        make variables (addresses, NOVA board/cmdline, QEMU hints)
  vmm_config.h     #defines for the NOVA root task (VMM)
  guest_config.h   #defines for the FreeRTOS guest
  boot_config.h    #defines for the boot shim
"""

import os
import re
import sys

try:
    import tomllib                      # Python >= 3.11
except ImportError:
    try:
        import tomli as tomllib         # pip install tomli
    except ImportError:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import minitoml as tomllib      # bundled fallback (strict TOML subset)

MiB = 1 << 20
GiB = 1 << 30

# Physical Cadence UARTs on the Zynq UltraScale+ MPSoC
UARTS = {"uart0": 0xFF000000, "uart1": 0xFF010000}

# Guest-physical platform layout (mirrors the ZCU102 GIC-400 addresses)
GUEST_GICD = 0xF9010000          # emulated distributor
GUEST_GICC = 0xF9020000          # backed by the physical GICV (virtual CPU interface)
PHYS_GICV = 0xF9060000           # GIC-400 GICV page 0 (page 1 aliased at +0x10000)

NOVA_SPAN = 64 * MiB             # NOVA image + kernel memory, from its linker script
NOVA_ALIGN = 16 * MiB            # ALIGNMENT_NOVA
IMAGE_RESERVE = 16 * MiB         # upper bound reserved for the boot image
GUEST_HDR = 128                  # Mobius guest image header (tools/mkguestimg.py)

SUPPORTED_BOARDS = ("xilinx_zynq_zcu102",)


class ConfigError(Exception):
    pass


def _isint(v):
    return isinstance(v, int) and not isinstance(v, bool)


def size(v, what):
    if _isint(v):
        return v
    if not isinstance(v, str):
        raise ConfigError(f"{what}: expected an integer or a string like \"16M\", got {v!r}")
    m = re.fullmatch(r"\s*(0x[0-9a-fA-F]+|\d+)\s*([KMG]?)i?B?\s*", v)
    if not m:
        raise ConfigError(f"{what}: cannot parse size '{v}'")
    n = int(m.group(1), 0)
    return n << {"": 0, "K": 10, "M": 20, "G": 30}[m.group(2)]


def addr(v, what):
    if _isint(v):
        return v
    raise ConfigError(f"{what}: expected an integer address (e.g. 0x4000_0000), got {v!r}")


def integer(v, what):
    if _isint(v):
        return v
    raise ConfigError(f"{what}: expected an integer, got {v!r}")


def string(v, what):
    if isinstance(v, str):
        return v
    raise ConfigError(f"{what}: expected a string, got {v!r}")


def boolean(v, what):
    if isinstance(v, bool):
        return v
    raise ConfigError(f"{what}: expected true or false, got {v!r}")


def table(d, key, where, required=False):
    """Sub-table d[key] (empty if absent and optional)."""
    name = f"{where}.{key}" if where else key
    if key not in d:
        if required:
            raise ConfigError(f"missing required table [{name}]")
        return {}
    if not isinstance(d[key], dict):
        raise ConfigError(f"'{name}' must be a table")
    return d[key]


def need(d, key, where):
    if key not in d:
        raise ConfigError(f"missing required key '{where}.{key}'")
    return d[key]


def known(d, where, keys):
    """Reject misspelled / unknown keys instead of silently using defaults."""
    for k in d:
        if k not in keys:
            name = f"{where}.{k}" if where else k
            raise ConfigError(f"unknown key '{name}' (expected one of: {', '.join(keys)})")


def overlap(a, asz, b, bsz):
    return a < b + bsz and b < a + asz


def load(path):
    with open(path, "rb") as f:
        cfg = tomllib.load(f)

    known(cfg, "", ("platform", "nova", "boot", "vmm", "vm"))
    plat = table(cfg, "platform", "", required=True)
    nova = table(cfg, "nova", "")
    boot = table(cfg, "boot", "")
    vmm = table(cfg, "vmm", "")
    vm = table(cfg, "vm", "", required=True)
    known(plat, "platform", ("board", "cpus", "ram"))
    known(nova, "nova", ("load_addr", "cmdline"))
    known(boot, "boot", ("image_addr", "guest_addr"))
    known(vmm, "vmm", ("console",))
    known(vm, "vm", ("name", "cpu", "priority", "budget_ms", "memory", "console", "freertos"))

    c = {}
    c["board"] = string(need(plat, "board", "platform"), "platform.board")
    if c["board"] not in SUPPORTED_BOARDS:
        raise ConfigError(f"platform.board '{c['board']}' not supported (use one of {SUPPORTED_BOARDS})")
    c["cpus"] = integer(plat.get("cpus", 4), "platform.cpus")
    banks = plat.get("ram", [{"base": 0, "size": "2G"}])
    if not isinstance(banks, list) or not banks or not all(isinstance(b, dict) for b in banks):
        raise ConfigError("platform.ram must be one or more [[platform.ram]] tables with base and size")
    c["ram"] = []
    for b in banks:
        known(b, "platform.ram", ("base", "size"))
        c["ram"].append((addr(need(b, "base", "platform.ram"), "platform.ram.base"),
                         size(need(b, "size", "platform.ram"), "platform.ram.size")))

    c["nova_addr"] = addr(nova.get("load_addr", 0x7C000000), "nova.load_addr")
    c["nova_cmdline"] = string(nova.get("cmdline", ""), "nova.cmdline")
    c["image_addr"] = addr(boot.get("image_addr", 0x10000000), "boot.image_addr")
    c["guest_addr"] = addr(boot.get("guest_addr", 0x11000000), "boot.guest_addr")

    c["vmm_console"] = string(vmm.get("console", "uart0"), "vmm.console")
    if c["vmm_console"] not in list(UARTS) + ["none"]:
        raise ConfigError("vmm.console must be uart0, uart1 or none")

    c["name"] = string(need(vm, "name", "vm"), "vm.name")
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,23}", c["name"]):
        raise ConfigError("vm.name must be 1-23 chars of [A-Za-z0-9_.-]")
    c["cpu"] = integer(need(vm, "cpu", "vm"), "vm.cpu")
    c["prio"] = integer(vm.get("priority", 64), "vm.priority")
    c["budget"] = integer(vm.get("budget_ms", 10), "vm.budget_ms")

    mem = table(vm, "memory", "vm", required=True)
    known(mem, "vm.memory", ("phys_base", "size", "guest_base"))
    c["phys"] = addr(need(mem, "phys_base", "vm.memory"), "vm.memory.phys_base")
    c["size"] = size(need(mem, "size", "vm.memory"), "vm.memory.size")
    c["gpa"] = addr(mem.get("guest_base", c["phys"]), "vm.memory.guest_base")

    con = table(vm, "console", "vm", required=True)
    known(con, "vm.console", ("guest_addr", "backend", "prefix"))
    c["con_gpa"] = addr(con.get("guest_addr", 0xFF000000), "vm.console.guest_addr")
    c["con_backend"] = string(con.get("backend", "uart0"), "vm.console.backend")
    c["con_prefix"] = boolean(con.get("prefix", True), "vm.console.prefix")

    frt = table(vm, "freertos", "vm")
    known(frt, "vm.freertos", ("tick_hz", "heap_size"))
    c["tick_hz"] = integer(frt.get("tick_hz", 100), "vm.freertos.tick_hz")
    c["heap"] = size(frt.get("heap_size", "256K"), "vm.freertos.heap_size")

    validate(c)
    return c


def validate(c):
    page = 4096
    if not 0 <= c["cpu"] < c["cpus"]:
        raise ConfigError(f"vm.cpu {c['cpu']} out of range (0..{c['cpus'] - 1})")
    if not 1 <= c["prio"] <= 126:
        raise ConfigError("vm.priority must be 1..126 (127 is reserved for the root task)")
    if not 1 <= c["budget"] <= 0xFFFF:
        raise ConfigError("vm.budget_ms must be 1..65535")
    if c["nova_addr"] % NOVA_ALIGN:
        raise ConfigError("nova.load_addr must be 16 MiB aligned")
    if c["image_addr"] % (2 * MiB):
        raise ConfigError("boot.image_addr must be 2 MiB aligned (U-Boot 'booti' moves the image otherwise)")
    if c["guest_addr"] % page:
        raise ConfigError("boot.guest_addr must be 4 KiB aligned")
    for k in ("phys", "gpa", "size"):
        if c[k] % (2 * MiB):
            raise ConfigError(f"vm.memory.{ {'phys': 'phys_base', 'gpa': 'guest_base', 'size': 'size'}[k] } must be 2 MiB aligned")
    if c["size"] < 2 * MiB:
        raise ConfigError("vm.memory.size must be at least 2 MiB")
    if c["phys"] + c["size"] > 1 << 32 or c["gpa"] + c["size"] > 1 << 32:
        raise ConfigError("guest RAM must lie below 4 GiB (guest page tables cover a 32-bit space)")
    if c["con_gpa"] % page:
        raise ConfigError("vm.console.guest_addr must be 4 KiB aligned")
    if c["con_backend"] not in UARTS:
        raise ConfigError("vm.console.backend must be uart0 or uart1")
    if not 1 <= c["tick_hz"] <= 1000:
        raise ConfigError("vm.freertos.tick_hz must be 1..1000")
    if c["heap"] + 1 * MiB > c["size"]:
        raise ConfigError("vm.freertos.heap_size leaves less than 1 MiB of guest RAM for code/stacks")

    def in_ram(base, sz):
        return any(b <= base and base + sz <= b + s for b, s in c["ram"])

    regions = [
        ("NOVA (nova.load_addr + 64 MiB)", c["nova_addr"], NOVA_SPAN),
        ("boot image (boot.image_addr + 16 MiB reserve)", c["image_addr"], IMAGE_RESERVE),
        ("guest RAM (vm.memory)", c["phys"], c["size"]),
        ("guest image (boot.guest_addr + header + vm.memory.size)", c["guest_addr"], GUEST_HDR + c["size"]),
    ]
    for name, base, sz in regions:
        if not in_ram(base, sz):
            raise ConfigError(f"{name} [{base:#x}-{base + sz:#x}) is not inside platform.ram")
    for i in range(len(regions)):
        for j in range(i + 1, len(regions)):
            a, b = regions[i], regions[j]
            if overlap(a[1], a[2], b[1], b[2]):
                raise ConfigError(f"{a[0]} overlaps {b[0]}")

    # Guest-physical layout: RAM must not collide with emulated devices
    gdev = [("virtual UART", c["con_gpa"], page), ("vGICD", GUEST_GICD, 0x10000), ("vGICC", GUEST_GICC, 0x2000)]
    for name, base, sz in gdev:
        if overlap(base, sz, c["gpa"], c["size"]):
            raise ConfigError(f"guest RAM overlaps the guest {name} at {base:#x}")
    if overlap(c["con_gpa"], page, GUEST_GICD, 0x20000):
        raise ConfigError("vm.console.guest_addr collides with the guest GIC")


def emit(c, out):
    os.makedirs(out, exist_ok=True)
    hdr = "/* Generated by tools/novacfg.py - do not edit */\n#pragma once\n\n"

    def w(name, text):
        p = os.path.join(out, name)
        old = open(p).read() if os.path.exists(p) else None
        if old != text:                      # keep timestamps stable for make
            with open(p, "w") as f:
                f.write(text)

    vmm = hdr + f"""#define CFG_VM_NAME             "{c['name']}"
#define CFG_VM_CPU              {c['cpu']}
#define CFG_VM_PRIO             {c['prio']}
#define CFG_VM_BUDGET_MS        {c['budget']}
#define CFG_VM_RAM_PHYS         {c['phys']:#x}UL
#define CFG_VM_RAM_GPA          {c['gpa']:#x}UL
#define CFG_VM_RAM_SIZE         {c['size']:#x}UL
#define CFG_VM_CON_GPA          {c['con_gpa']:#x}UL
#define CFG_VM_CON_PHYS         {UARTS[c['con_backend']]:#x}UL
#define CFG_VM_CON_NAME         "{c['con_backend']}"
#define CFG_VM_CON_PREFIX       {int(c['con_prefix'])}
#define CFG_VM_GICD_GPA         {GUEST_GICD:#x}UL
#define CFG_VM_GICC_GPA         {GUEST_GICC:#x}UL
#define CFG_PHYS_GICV           {PHYS_GICV:#x}UL
#define CFG_VMM_CON_PHYS        {UARTS.get(c['vmm_console'], 0):#x}UL
#define CFG_VMM_CON_NAME        "{c['vmm_console']}"
#define CFG_NOVA_PHYS           {c['nova_addr']:#x}UL
#define CFG_BOOT_IMAGE_PHYS     {c['image_addr']:#x}UL
#define CFG_BOOT_GUEST_PHYS     {c['guest_addr']:#x}UL
#define CFG_GUEST_IMG_MAX       {GUEST_HDR + c['size']:#x}UL
"""
    guest = hdr + f"""#define CFG_VM_NAME             "{c['name']}"
#define CFG_VM_CPU              {c['cpu']}
#define CFG_RAM_BASE            {c['gpa']:#x}
#define CFG_RAM_SIZE            {c['size']:#x}
#define CFG_RAM_PHYS            {c['phys']:#x}
#define CFG_UART_BASE           {c['con_gpa']:#x}
#define CFG_CONSOLE_BACKEND     "{c['con_backend']}"
#define CFG_GICD_BASE           {GUEST_GICD:#x}
#define CFG_GICC_BASE           {GUEST_GICC:#x}
#define CFG_TICK_HZ             {c['tick_hz']}
#define CFG_HEAP_SIZE           {c['heap']:#x}
"""
    cmd = c["nova_cmdline"].replace('"', "")
    mk = f"""# Generated by tools/novacfg.py - do not edit
BOARD           := {c['board']}
NOVA_PHYS       := {c['nova_addr']:#x}
BOOT_IMAGE_PHYS := {c['image_addr']:#x}
BOOT_GUEST_PHYS := {c['guest_addr']:#x}
NOVA_CMDLINE    := {cmd}
VM_CPU          := {c['cpu']}
QEMU_SMP        := {c['cpus']}
"""
    boot = hdr + f"""#define CFG_NOVA_PHYS           {c['nova_addr']:#x}
#define CFG_BOOT_IMAGE_PHYS     {c['image_addr']:#x}
#define CFG_BOOT_GUEST_PHYS     {c['guest_addr']:#x}
#define CFG_GUEST_IMG_MAX       {GUEST_HDR + c['size']:#x}
#define CFG_NOVA_CMDLINE        "{cmd}"
#define CFG_NOVA_HAS_CMDLINE    {int(bool(cmd.strip()))}
"""
    w("boot_config.h", boot)
    w("vmm_config.h", vmm)
    w("guest_config.h", guest)
    w("config.mk", mk)


def summary(c):
    print(f"novacfg: board={c['board']}  NOVA@{c['nova_addr']:#x}  image@{c['image_addr']:#x}  guest image@{c['guest_addr']:#x}")
    print(f"novacfg: VM '{c['name']}': core {c['cpu']}, prio {c['prio']}, "
          f"RAM {c['size'] // MiB} MiB phys {c['phys']:#x} -> guest {c['gpa']:#x}, "
          f"console {c['con_backend']} (vUART @ {c['con_gpa']:#x}), tick {c['tick_hz']} Hz")


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    try:
        c = load(sys.argv[1])
    except (ConfigError, tomllib.TOMLDecodeError, OSError) as e:
        sys.exit(f"novacfg: {sys.argv[1]}: {e}")
    emit(c, sys.argv[2])
    summary(c)


if __name__ == "__main__":
    main()
