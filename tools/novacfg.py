#!/usr/bin/env python3
"""
novacfg.py - validate a NOVA/FreeRTOS partition TOML file and generate build inputs.

Usage: novacfg.py <config.toml> <output-dir>

Generates in <output-dir>:
  config.mk        make variables (addresses, NOVA board/cmdline, QEMU hints)
  vmm_config.h     #defines for the NOVA root task (VMM), incl. one entry per VM
  <vm>/guest_config.h  #defines for each FreeRTOS guest
  boot_config.h    #defines for the boot shim
  boot_guests.inc  guest image table for the boot shim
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


def load_vm(vm, where, idx, image_default):
    """Parse one [[vm]] entry."""
    known(vm, where, ("name", "cpu", "priority", "budget_ms", "app", "image_addr", "memory", "console", "freertos"))
    v = {}
    v["name"] = string(need(vm, "name", where), f"{where}.name")
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,23}", v["name"]):
        raise ConfigError(f"{where}.name must be 1-23 chars of [A-Za-z0-9_.-]")
    v["cpu"] = integer(need(vm, "cpu", where), f"{where}.cpu")
    v["prio"] = integer(vm.get("priority", 64), f"{where}.priority")
    v["budget"] = integer(vm.get("budget_ms", 10), f"{where}.budget_ms")
    v["app"] = string(vm.get("app", "guest/app"), f"{where}.app").rstrip("/")
    v["image_addr"] = addr(vm.get("image_addr", image_default), f"{where}.image_addr")

    mem = table(vm, "memory", where, required=True)
    known(mem, f"{where}.memory", ("phys_base", "size", "guest_base"))
    v["phys"] = addr(need(mem, "phys_base", f"{where}.memory"), f"{where}.memory.phys_base")
    v["size"] = size(need(mem, "size", f"{where}.memory"), f"{where}.memory.size")
    v["gpa"] = addr(mem.get("guest_base", v["phys"]), f"{where}.memory.guest_base")

    con = table(vm, "console", where, required=True)
    known(con, f"{where}.console", ("guest_addr", "backend", "prefix"))
    v["con_gpa"] = addr(con.get("guest_addr", 0xFF000000), f"{where}.console.guest_addr")
    v["con_backend"] = string(con.get("backend", "uart0"), f"{where}.console.backend")
    v["con_prefix"] = boolean(con.get("prefix", True), f"{where}.console.prefix")

    frt = table(vm, "freertos", where)
    known(frt, f"{where}.freertos", ("tick_hz", "heap_size"))
    v["tick_hz"] = integer(frt.get("tick_hz", 100), f"{where}.freertos.tick_hz")
    v["heap"] = size(frt.get("heap_size", "256K"), f"{where}.freertos.heap_size")
    v["where"] = f"vm '{v['name']}'"
    return v


def load(path):
    with open(path, "rb") as f:
        cfg = tomllib.load(f)

    known(cfg, "", ("platform", "nova", "boot", "vmm", "vm"))
    plat = table(cfg, "platform", "", required=True)
    nova = table(cfg, "nova", "")
    boot = table(cfg, "boot", "")
    vmm = table(cfg, "vmm", "")
    known(plat, "platform", ("board", "cpus", "ram"))
    known(nova, "nova", ("load_addr", "cmdline"))
    known(boot, "boot", ("image_addr", "guest_addr"))
    known(vmm, "vmm", ("console",))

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

    c["vmm_console"] = string(vmm.get("console", "uart0"), "vmm.console")
    if c["vmm_console"] not in list(UARTS) + ["none"]:
        raise ConfigError("vmm.console must be uart0, uart1 or none")

    # VMs: [[vm]] (one table per VM), or a single [vm] table (older configs)
    if "vm" not in cfg:
        raise ConfigError("missing required table [[vm]]")
    vms = cfg["vm"]
    single = isinstance(vms, dict)
    if single:
        vms = [vms]
    if not isinstance(vms, list) or not vms or not all(isinstance(v, dict) for v in vms):
        raise ConfigError("'vm' must be one or more [[vm]] tables")
    if "guest_addr" in boot and not single:
        raise ConfigError("boot.guest_addr only applies to a single [vm]; give each [[vm]] its own image_addr")
    guest_addr = addr(boot.get("guest_addr", 0x11000000), "boot.guest_addr")

    c["vms"] = []
    next_image = guest_addr
    for i, vm in enumerate(vms):
        v = load_vm(vm, "vm" if single else f"vm[{i}]", i, next_image)
        c["vms"].append(v)
        next_image = (v["image_addr"] + v["size"] + 2 * MiB - 1) & ~(2 * MiB - 1)   # default: pack after this one

    validate(c)
    return c


def validate(c):
    page = 4096
    if c["nova_addr"] % NOVA_ALIGN:
        raise ConfigError("nova.load_addr must be 16 MiB aligned")
    if c["image_addr"] % (2 * MiB):
        raise ConfigError("boot.image_addr must be 2 MiB aligned (U-Boot 'booti' moves the image otherwise)")
    if len(c["vms"]) > c["cpus"]:
        raise ConfigError(f"{len(c['vms'])} VMs but only {c['cpus']} cores (each VM needs its own core)")

    names, cores = {}, {}
    for v in c["vms"]:
        w = v["where"]
        if v["name"] in names:
            raise ConfigError(f"two VMs are named '{v['name']}'")
        names[v["name"]] = v
        if not 0 <= v["cpu"] < c["cpus"]:
            raise ConfigError(f"{w}: cpu {v['cpu']} out of range (0..{c['cpus'] - 1})")
        if v["cpu"] in cores:
            raise ConfigError(f"{w} and vm '{cores[v['cpu']]}' are both on core {v['cpu']}: "
                              "each VM needs its own core (core sharing is not supported yet)")
        cores[v["cpu"]] = v["name"]
        if not 1 <= v["prio"] <= 126:
            raise ConfigError(f"{w}: priority must be 1..126 (127 is reserved for the root task)")
        if not 1 <= v["budget"] <= 0xFFFF:
            raise ConfigError(f"{w}: budget_ms must be 1..65535")
        if not os.path.isdir(v["app"]) or not any(f.endswith(".c") for f in os.listdir(v["app"])):
            raise ConfigError(f"{w}: app directory '{v['app']}' does not exist or has no .c files")
        if v["image_addr"] % page:
            raise ConfigError(f"{w}: image_addr must be 4 KiB aligned")
        for k, key in (("phys", "phys_base"), ("gpa", "guest_base"), ("size", "size")):
            if v[k] % (2 * MiB):
                raise ConfigError(f"{w}: memory.{key} must be 2 MiB aligned")
        if v["size"] < 2 * MiB:
            raise ConfigError(f"{w}: memory.size must be at least 2 MiB")
        if v["phys"] + v["size"] > 1 << 32 or v["gpa"] + v["size"] > 1 << 32:
            raise ConfigError(f"{w}: guest RAM must lie below 4 GiB (guest page tables cover a 32-bit space)")
        if v["con_gpa"] % page:
            raise ConfigError(f"{w}: console.guest_addr must be 4 KiB aligned")
        if v["con_backend"] not in UARTS:
            raise ConfigError(f"{w}: console.backend must be uart0 or uart1")
        if not 1 <= v["tick_hz"] <= 1000:
            raise ConfigError(f"{w}: freertos.tick_hz must be 1..1000")
        if v["heap"] + 1 * MiB > v["size"]:
            raise ConfigError(f"{w}: freertos.heap_size leaves less than 1 MiB of guest RAM for code/stacks")

        # Guest-physical layout: RAM must not collide with emulated devices
        gdev = [("virtual UART", v["con_gpa"], page), ("vGICD", GUEST_GICD, 0x10000), ("vGICC", GUEST_GICC, 0x2000)]
        for name, base, sz in gdev:
            if overlap(base, sz, v["gpa"], v["size"]):
                raise ConfigError(f"{w}: guest RAM overlaps the guest {name} at {base:#x}")
        if overlap(v["con_gpa"], page, GUEST_GICD, 0x20000):
            raise ConfigError(f"{w}: console.guest_addr collides with the guest GIC")

    # Host-physical layout: nothing may overlap, everything inside RAM
    def in_ram(base, sz):
        return any(b <= base and base + sz <= b + s for b, s in c["ram"])

    regions = [
        ("NOVA (nova.load_addr + 64 MiB)", c["nova_addr"], NOVA_SPAN),
        ("boot image (boot.image_addr + 16 MiB reserve)", c["image_addr"], IMAGE_RESERVE),
    ]
    for v in c["vms"]:
        regions.append((f"{v['where']} RAM (memory.phys_base + size)", v["phys"], v["size"]))
        regions.append((f"{v['where']} image (image_addr + memory.size)", v["image_addr"], v["size"]))
    for name, base, sz in regions:
        if not in_ram(base, sz):
            raise ConfigError(f"{name} [{base:#x}-{base + sz:#x}) is not inside platform.ram")
    for i in range(len(regions)):
        for j in range(i + 1, len(regions)):
            a, b = regions[i], regions[j]
            if overlap(a[1], a[2], b[1], b[2]):
                raise ConfigError(f"{a[0]} overlaps {b[0]}")


def emit(c, out):
    os.makedirs(out, exist_ok=True)
    hdr = "/* Generated by tools/novacfg.py - do not edit */\n#pragma once\n\n"

    def w(name, text):
        p = os.path.join(out, name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        old = open(p).read() if os.path.exists(p) else None
        if old != text:                      # keep timestamps stable for make
            with open(p, "w") as f:
                f.write(text)

    # VMM: global platform values plus one initializer per VM (struct vm_cfg in vmm/main.c)
    vms_init = ""
    for v in c["vms"]:
        vms_init += (f"    {{ .name = \"{v['name']}\", .cpu = {v['cpu']}, .prio = {v['prio']}, "
                     f".budget_ms = {v['budget']}, \\\n"
                     f"      .ram_phys = {v['phys']:#x}UL, .ram_gpa = {v['gpa']:#x}UL, .ram_size = {v['size']:#x}UL, \\\n"
                     f"      .con_gpa = {v['con_gpa']:#x}UL, .con_phys = {UARTS[v['con_backend']]:#x}UL, "
                     f".con_name = \"{v['con_backend']}\", .con_prefix = {int(v['con_prefix'])}, \\\n"
                     f"      .image_phys = {v['image_addr']:#x}UL, .image_max = {v['size']:#x}UL }}, \\\n")
    vmm = hdr + f"""#define CFG_VM_GICD_GPA         {GUEST_GICD:#x}UL
#define CFG_VM_GICC_GPA         {GUEST_GICC:#x}UL
#define CFG_PHYS_GICV           {PHYS_GICV:#x}UL
#define CFG_VMM_CON_PHYS        {UARTS.get(c['vmm_console'], 0):#x}UL
#define CFG_VMM_CON_NAME        "{c['vmm_console']}"
#define CFG_NOVA_PHYS           {c['nova_addr']:#x}UL
#define CFG_BOOT_IMAGE_PHYS     {c['image_addr']:#x}UL

#define CFG_VM_COUNT            {len(c['vms'])}
#ifndef __ASSEMBLER__
#define CFG_VMS {{ \\
{vms_init}}}
#endif
"""
    w("vmm_config.h", vmm)

    for v in c["vms"]:
        w(os.path.join(v["name"], "guest_config.h"), hdr + f"""#define CFG_VM_NAME             "{v['name']}"
#define CFG_VM_CPU              {v['cpu']}
#define CFG_RAM_BASE            {v['gpa']:#x}
#define CFG_RAM_SIZE            {v['size']:#x}
#define CFG_RAM_PHYS            {v['phys']:#x}
#define CFG_UART_BASE           {v['con_gpa']:#x}
#define CFG_CONSOLE_BACKEND     "{v['con_backend']}"
#define CFG_GICD_BASE           {GUEST_GICD:#x}
#define CFG_GICC_BASE           {GUEST_GICC:#x}
#define CFG_TICK_HZ             {v['tick_hz']}
#define CFG_HEAP_SIZE           {v['heap']:#x}
""")

    cmd = c["nova_cmdline"].replace('"', "")
    mk = f"""# Generated by tools/novacfg.py - do not edit
BOARD           := {c['board']}
NOVA_PHYS       := {c['nova_addr']:#x}
BOOT_IMAGE_PHYS := {c['image_addr']:#x}
NOVA_CMDLINE    := {cmd}
QEMU_SMP        := {c['cpus']}
VMS             := {' '.join(v['name'] for v in c['vms'])}
"""
    for v in c["vms"]:
        mk += f"VM_{v['name']}_APP := {v['app']}\nVM_{v['name']}_IMAGE_ADDR := {v['image_addr']:#x}\n"
    w("config.mk", mk)

    boot = hdr + f"""#define CFG_NOVA_PHYS           {c['nova_addr']:#x}
#define CFG_BOOT_IMAGE_PHYS     {c['image_addr']:#x}
#define CFG_NOVA_CMDLINE        "{cmd}"
#define CFG_NOVA_HAS_CMDLINE    {int(bool(cmd.strip()))}
"""
    w("boot_config.h", boot)

    # Boot shim: table of guest images to check (address, max size, message if missing)
    inc = "/* Generated by tools/novacfg.py - do not edit */\n                .balign 8\nguest_table:\n"
    for i, v in enumerate(c["vms"]):
        inc += f"                .quad   {v['image_addr']:#x}, {v['size']:#x}, msg_guest{i}\n"
    inc += "guest_table_end:\n"
    for i, v in enumerate(c["vms"]):
        inc += (f"msg_guest{i}:     .ascii  \"\\r\\nmobius: no guest image for VM '{v['name']}' at {v['image_addr']:#x}. Load it first:\\r\\n\"\n"
                f"                .asciz  \"mobius:   fatload mmc 0 {v['image_addr']:#x} {v['name']}.img\\r\\n\"\n")
    w("boot_guests.inc", inc)


def summary(c):
    print(f"novacfg: board={c['board']}  NOVA@{c['nova_addr']:#x}  image@{c['image_addr']:#x}  VMs: {len(c['vms'])}")
    for v in c["vms"]:
        print(f"novacfg: VM '{v['name']}': core {v['cpu']}, prio {v['prio']}, app {v['app']}, "
              f"RAM {v['size'] // MiB} MiB phys {v['phys']:#x} -> guest {v['gpa']:#x}, image@{v['image_addr']:#x}, "
              f"console {v['con_backend']} (vUART @ {v['con_gpa']:#x}), tick {v['tick_hz']} Hz")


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
