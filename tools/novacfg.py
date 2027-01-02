#!/usr/bin/env python3
# Copyright (c) 2026 John LeClair
"""
novacfg.py - validate a NOVA/FreeRTOS partition TOML file and generate build inputs.

Usage: novacfg.py <config.toml> <output-dir>

The board (platform.board) selects board/<board>/board.toml, and the board
names its SoC (soc/<soc>/soc.toml). Together they supply everything
hardware-specific: the SoC its cores, CPU model, GIC generation and
addresses, UART addresses and interrupts and ID registers; the board NOVA's
BOARD name, RAM, which UARTs it brings out and the QEMU machine (see
board/README.md). What guests see is the Mobius virtual platform for the
SoC's GIC generation (VPLAT below), the same on every board.

Generates in <output-dir>:
  config.mk        make variables (addresses, NOVA board/cmdline, QEMU hints)
  config.dts       the configuration DTB's source (docs/config-dtb.md): what the root task reads
  vmm_config.h     #defines for the NOVA root task (VMM): only what is the same for the board
  <vm>/guest_config.h  each VM's layout, which its image is checked against (mkguestimg.py,
                   checkguestimg.py, mklinuximg.py); guests themselves don't include it
  boot_config.h    #defines for the boot shim: only the board's first UART
  boot_params.bin  the boot parameter block for this configuration (docs/boot-params.md)
"""

import hashlib
import ipaddress
import os
import re
import struct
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

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BOARD_ROOT = os.path.join(REPO_ROOT, "board")
SOC_ROOT = os.path.join(REPO_ROOT, "soc")

# Board + SoC data (board/<board>/board.toml, soc/<soc>/soc.toml), filled in by load_board()
UARTS = {}                       # name -> {"phys", "intid", "qemu_serial"}
GUEST_GICD = GUEST_GICC = 0      # guest-physical GIC distributor (emulated) / CPU interface (GICV) or GICR
GUEST_GICC_SIZE = 0x2000         # VPLAT_GICC_SIZE of the board's GIC generation

# The Mobius virtual platform: the guest-physical addresses of what the VMM
# emulates or maps for every VM, per GIC generation. It is the same on every
# board of that generation, so a VM image runs on any of them. (The addresses
# are the ZynqMP's, where Mobius started; vm.console.virtio_addr / virtio_irq
# and vm.memory stay per VM.) "gicv3": the VMM's virtual GICv3 (e.g. QEMU's
# virt machine with gic-version=3; the TI AM62x: include/mobius/vplat_gicv3.h):
# the guest's redistributor (128 KiB) is where a GICv2 guest has its GICC, and
# everything else is the same.
VPLAT = {
    "gicv2": {"gicd": 0xF901_0000, "gicc": 0xF902_0000, "uart": 0xFF00_0000,
              "virtio": 0xA000_0000, "virtio_irq": 80, "vsock": 0xA000_1000, "vsock_irq": 81,
              "vnic": 0xA000_2000, "vnic_irq": 82, "vnic_max": 2},
    "gicv3": {"gicd": 0xF901_0000, "gicc": 0xF902_0000, "uart": 0xFF00_0000,
              "virtio": 0xA000_0000, "virtio_irq": 80, "vsock": 0xA000_1000, "vsock_irq": 81,
              "vnic": 0xA000_2000, "vnic_irq": 82, "vnic_max": 2},
}
# The guest's GICC (GICv2: 8 KiB of the core's GICV) or GICR (GICv3: RD_base + SGI_base)
VPLAT_GICC_SIZE = {"gicv2": 0x2000, "gicv3": 0x20000}
# The same values as the guests see them: include/mobius/vplat_<gen>.h (checked by check_vplat_header)
VPLAT_HEADER_KEYS = {"gicd": "MOBIUS_VPLAT_GICD", "gicc": "MOBIUS_VPLAT_GICC", "uart": "MOBIUS_VPLAT_UART",
                     "virtio": "MOBIUS_VPLAT_VIRTIO", "virtio_irq": "MOBIUS_VPLAT_VIRTIO_IRQ",
                     "vsock": "MOBIUS_VPLAT_VSOCK", "vsock_irq": "MOBIUS_VPLAT_VSOCK_IRQ",
                     "vnic": "MOBIUS_VPLAT_VNIC", "vnic_irq": "MOBIUS_VPLAT_VNIC_IRQ", "vnic_max": "MOBIUS_VPLAT_VNIC_MAX"}

NOVA_SPAN = 64 * MiB             # NOVA image + kernel memory, from its linker script
NOVA_ALIGN = 16 * MiB            # ALIGNMENT_NOVA
IMAGE_RESERVE = 16 * MiB         # upper bound reserved for the boot image
FIT_RESERVE = 16 * MiB           # default boot.fit_size: where U-Boot loads mobius.itb before unpacking it
# Inside that reserve, after the boot image (which must stay below 8 MiB, see boot/shim.ld):
VMM_AREA_OFF = 9 * MiB           # one private area per VM's VMM (copy of the VMM program) ...
VMM_AREA = 1 * MiB
RING_AREA = 64 * 1024            # ... whose last 64 KiB are its console rings, shared with the root task,
NET_RING_AREA = 192 * 1024       # and before them, one 192 KiB net ring area per network adapter ([[vm.vnic]],
VMM_PROG_MAX = VMM_AREA - RING_AREA - 2 * NET_RING_AREA   # (vmm/vmm.ld checks the VMM fits: 0x90000) docs/virtio-net-plan.md): the VMM program gets the rest
CONFIG_DTB_OFF = 8 * MiB         # and between the boot image and the VMM areas: the configuration DTB
CONFIG_DTB_MAX = 64 * 1024       # (docs/config-dtb.md), loaded there like a guest image
NOVA_IMG_OFF = CONFIG_DTB_OFF + 512 * 1024   # then the NOVA part, nova.img (docs/boot-params.md),
NOVA_IMG_MAX = 512 * 1024                    # which the shim copies to nova.load_addr

GDB_PORT_DEFAULT = 1234          # QEMU: TCP port of the gdb UART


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


# Where guest images built outside Mobius live (the guest project, docs/guest-split-plan.md): the
# environment's MOBIUS_GUESTS, else a mobius-guests checkout next to this repository.
GUESTS_DEFAULT = os.path.join(os.path.dirname(REPO_ROOT), "mobius-guests")


CONFIG_DIR = "."                 # the folder of the configuration being loaded (load)


def expand_path(text, where):
    """A file path from the TOML: $VAR / ${VAR} from the environment, then ~. MOBIUS_GUESTS has a
    default (GUESTS_DEFAULT), and CONFIG_DIR is the configuration file's own folder; any other
    unset variable is an error rather than an empty string. A relative path is taken from the
    configuration file's folder (not the current one), so a project folder can hold its
    configuration and its images together."""
    def var(m):
        name = m.group(1) or m.group(2)
        val = os.environ.get(name)
        if name == "CONFIG_DIR":
            val = CONFIG_DIR
        if val is None and name == "MOBIUS_GUESTS":
            val = GUESTS_DEFAULT
        if val is None:
            raise ConfigError(f"{where} = \"{text}\": environment variable ${name} is not set")
        return val
    path = os.path.expanduser(re.sub(r"\$(?:\{(\w+)\}|(\w+))", var, text))
    if not path:
        return path                     # no path given: stays empty (e.g. no prebuilt vm.image)
    return path if os.path.isabs(path) else os.path.join(CONFIG_DIR, path)


def load_vm(vm, where, idx, image_default, guest_uart_default):
    """Parse one [[vm]] entry."""
    # Keys of guests built here, before the guests moved to mobius-guests (docs/guest-split-plan.md)
    for k, what in (("app", "an in-tree application"), ("freertos", "FreeRTOS tick / heap settings")):
        if k in vm:
            raise ConfigError(f"{where}.{k} ({what}) is gone: guests are built in mobius-guests "
                              f"(github.com/JohnLeClair/mobius-guests, make guests), with their own settings; "
                              f"give the VM image = \"$MOBIUS_GUESTS/.../<app>.img\" instead")
    known(vm, where, ("name", "cpu", "priority", "budget_ms", "os", "image", "image_addr", "image_size", "memory",
                      "console", "linux", "vsock", "vnic", "devices"))
    v = {}
    v["name"] = string(need(vm, "name", where), f"{where}.name")
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,23}", v["name"]):
        raise ConfigError(f"{where}.name must be 1-23 chars of [A-Za-z0-9_.-]")
    v["cpu"] = integer(need(vm, "cpu", where), f"{where}.cpu")
    v["prio"] = integer(vm.get("priority", 64), f"{where}.priority")
    v["budget"] = integer(vm.get("budget_ms", 10), f"{where}.budget_ms")
    v["os"] = string(vm.get("os", "freertos"), f"{where}.os")
    # The guest image, built outside Mobius (mobius-guests). A Linux VM may instead name a kernel and an
    # initramfs ([vm.linux]), which Mobius packs with the VM's device tree. os says whether the vUART is
    # the VM's console ("standalone") and which device rules apply.
    v["image"] = expand_path(string(vm.get("image", ""), f"{where}.image"), f"{where}.image")
    if v["os"] not in ("freertos", "standalone", "linux"):
        raise ConfigError(f"{where}.os must be \"freertos\", \"standalone\" (Vitis standalone BSP, bare metal) "
                          "or \"linux\"")
    if v["image"] and "linux" in vm:
        raise ConfigError(f"{where}: [vm.linux] builds a Linux image here, but {where}.image gives a prebuilt one; "
                          "use one or the other")
    if not v["image"] and v["os"] != "linux":
        raise ConfigError(f"{where}.image is required: the guest image of this {v['os']} VM, built in mobius-guests "
                          f"(make guests), e.g. image = \"$MOBIUS_GUESTS/freertos/build/vplat-gicv2-16M/app.img\"")
    v["image_addr"] = addr(vm.get("image_addr", image_default), f"{where}.image_addr")

    mem = table(vm, "memory", where, required=True)
    known(mem, f"{where}.memory", ("phys_base", "size", "guest_base"))
    v["phys"] = addr(need(mem, "phys_base", f"{where}.memory"), f"{where}.memory.phys_base")
    v["size"] = size(need(mem, "size", f"{where}.memory"), f"{where}.memory.size")
    # The host-physical area <vm>.img is loaded into: by default as large as the VM's RAM; a smaller
    # image_size (a Linux image is ~30 MB, its VM may have 1 GiB) leaves the rest for VM RAM.
    v["image_size"] = size(vm.get("image_size", v["size"]), f"{where}.image_size")
    v["gpa"] = addr(mem.get("guest_base", v["phys"]), f"{where}.memory.guest_base")

    con = table(vm, "console", where, required=True)
    known(con, f"{where}.console", ("guest_addr", "backend", "prefix", "virtio_addr", "virtio_irq"))
    v["con_gpa"] = addr(con.get("guest_addr", guest_uart_default), f"{where}.console.guest_addr")
    v["con_backend"] = string(con.get("backend", "uart0"), f"{where}.console.backend")
    v["con_prefix"] = boolean(con.get("prefix", True), f"{where}.console.prefix")
    v["virtio_gpa"] = addr(con.get("virtio_addr", 0xA0000000), f"{where}.console.virtio_addr")
    v["virtio_irq"] = integer(con.get("virtio_irq", 80), f"{where}.console.virtio_irq")

    # Virtual sockets (docs/vsock-plan.md): a virtio-vsock device with this CID. peers: the VMs it may
    # talk to (None: every VM with [vm.vsock]); checked and turned into a mask in validate().
    vs = table(vm, "vsock", where)
    known(vs, f"{where}.vsock", ("cid", "peers"))
    v["vsock_cid"] = integer(need(vs, "cid", f"{where}.vsock"), f"{where}.vsock.cid") if vs else 0
    peers = vs.get("peers") if vs else None
    if peers is not None and (not isinstance(peers, list) or not all(isinstance(x, str) for x in peers)):
        raise ConfigError(f"{where}.vsock.peers must be a list of VM names, e.g. [\"linux0\"]")
    v["vsock_peer_names"] = peers
    v["vsock_peers"] = 0

    # Devices it owns (pass-through, docs/passthrough.md): names from the board's catalog; checked in validate()
    # An entry is a name, or { name = "...", dts = "..." }: dts is device tree source added inside the
    # device's node in a Linux VM's device tree, for the chips on its bus (an SPI or I2C device). For a
    # device with dts_files (e.g. rp1), it goes after the root node instead: &label { ... }; blocks
    devs = vm.get("devices", [])
    if not isinstance(devs, list):
        raise ConfigError(f"{where}.devices must be a list of device names, like [\"spi0\"]")
    v["device_names"], v["device_dts"] = [], {}
    for k, dv in enumerate(devs):
        if isinstance(dv, dict):
            known(dv, f"{where}.devices[{k}]", ("name", "dts"))
            name = string(need(dv, "name", f"{where}.devices[{k}]"), f"{where}.devices[{k}].name")
            v["device_dts"][name] = string(dv.get("dts", ""), f"{where}.devices[{k}].dts")
        elif isinstance(dv, str):
            name = dv
        else:
            raise ConfigError(f"{where}.devices[{k}]: a device name, or {{ name = \"...\", dts = \"...\" }}")
        v["device_names"].append(name)

    # Network adapters (docs/virtio-net-plan.md): [[vm.vnic]], each on a [[vnet]]; checked in validate()
    nics = vm.get("vnic", [])
    if isinstance(nics, dict):
        nics = [nics]
    if not isinstance(nics, list) or not all(isinstance(n, dict) for n in nics):
        raise ConfigError(f"{where}.vnic must be [[vm.vnic]] tables")
    v["vnics"] = []
    for k, n in enumerate(nics):
        w = f"{where}.vnic[{k}]"
        known(n, w, ("vnet", "mac", "ipv4"))
        v["vnics"].append({"vnet": string(need(n, "vnet", w), f"{w}.vnet"),
                           "mac": string(n.get("mac", "auto"), f"{w}.mac"),
                           "ipv4": string(n["ipv4"], f"{w}.ipv4") if "ipv4" in n else None,
                           "where": w})

    lnx = table(vm, "linux", where, required=v["os"] == "linux" and not v["image"])
    if lnx and v["os"] != "linux":
        raise ConfigError(f"{where}.linux only applies to os = \"linux\"")
    if "busybox" in lnx:
        raise ConfigError(f"{where}.linux.busybox is gone: the initramfs is built in mobius-guests (make guests "
                          f"BUSYBOX=...); give initramfs = \"$MOBIUS_GUESTS/linux/build/initramfs.cpio.gz\" instead")
    known(lnx, f"{where}.linux", ("kernel", "initramfs", "bootargs"))
    v["kernel"] = expand_path(string(lnx.get("kernel", ""), f"{where}.linux.kernel"), f"{where}.linux.kernel")
    v["initramfs"] = expand_path(string(lnx.get("initramfs", ""), f"{where}.linux.initramfs"), f"{where}.linux.initramfs")
    v["bootargs"] = string(lnx.get("bootargs", ""), f"{where}.linux.bootargs")
    if v["os"] == "linux" and not v["kernel"] and not v["image"]:
        raise ConfigError(f"{where}.linux.kernel: the path of the kernel Image is required")
    v["where"] = f"vm '{v['name']}'"
    return v


# ID registers a board may give guests ([cpu.id_regs]): name -> (op0, op1, CRn, CRm, op2)
ID_REGS = {
    "ID_AA64PFR0_EL1": (3, 0, 0, 4, 0), "ID_AA64PFR1_EL1": (3, 0, 0, 4, 1),
    "ID_AA64DFR0_EL1": (3, 0, 0, 5, 0), "ID_AA64DFR1_EL1": (3, 0, 0, 5, 1),
    "ID_AA64AFR0_EL1": (3, 0, 0, 5, 4), "ID_AA64AFR1_EL1": (3, 0, 0, 5, 5),
    "ID_AA64ISAR0_EL1": (3, 0, 0, 6, 0), "ID_AA64ISAR1_EL1": (3, 0, 0, 6, 1),
    "ID_AA64MMFR0_EL1": (3, 0, 0, 7, 0), "ID_AA64MMFR1_EL1": (3, 0, 0, 7, 1),
    "ID_AA64MMFR2_EL1": (3, 0, 0, 7, 2),
}


LINUX_MIN_RAM = 64 * MiB


def linux_dts(c, v):
    """Device tree source of a Linux VM: what the VMM emulates for it. The
    initramfs range in /chosen is filled in by tools/mklinuximg.py (@INITRD@)."""
    def cells(x):
        return f"{x >> 32:#x} {x & 0xffffffff:#x}"
    spi = v["virtio_irq"] - 32
    if c["bd"]["gic"] == "gicv3":
        # The VMM's virtual GICv3: its distributor and the vCPU's redistributor; the CPU interface
        # is the ICC system registers. GICv3 PPIs take no CPU mask (bits 15:8).
        timer_irqs = "<1 13 0x8>, <1 14 0x8>, <1 11 0x8>, <1 10 0x8>"
        gic_node = (f"\tgic: interrupt-controller@{GUEST_GICD:x} {{   /* emulated distributor and redistributor */\n"
                    f'\t\tcompatible = "arm,gic-v3";\n\t\t#interrupt-cells = <3>;\n\t\t#address-cells = <0>;\n'
                    f"\t\tinterrupt-controller;\n"
                    f"\t\treg = <{cells(GUEST_GICD)} 0x0 0x10000>, <{cells(GUEST_GICC)} 0x0 0x20000>;\n\t}};")
    else:
        timer_irqs = "<1 13 0xf08>, <1 14 0xf08>, <1 11 0xf08>, <1 10 0xf08>"
        gic_node = (f"\tgic: interrupt-controller@{GUEST_GICD:x} {{   /* emulated distributor, the core's GICV as CPU interface */\n"
                    f'\t\tcompatible = "arm,gic-400";\n\t\t#interrupt-cells = <3>;\n\t\t#address-cells = <0>;\n'
                    f"\t\tinterrupt-controller;\n"
                    f"\t\treg = <{cells(GUEST_GICD)} 0x0 0x1000>, <{cells(GUEST_GICC)} 0x0 0x2000>;\n\t}};")
    vsock_node = ""
    if v["vsock_cid"]:
        vp = VPLAT[c["bd"]["gic"]]
        vsock_node = f"""
	virtio_vsock: virtio_mmio@{vp['vsock']:x} {{   /* virtio-vsock: AF_VSOCK sockets, this VM is CID {v['vsock_cid']} */
		compatible = "virtio,mmio";
		reg = <{cells(vp['vsock'])} 0x0 0x1000>;
		interrupts = <0 {vp['vsock_irq'] - 32} 4>;
		dma-coherent;
	}};
"""
    for k, n in enumerate(v["vnics"]):
        vsock_node += f"""
	virtio_net{k}: virtio_mmio@{n['gpa']:x} {{   /* virtio-net: network adapter eth{k}, MAC {n['mac_text']}, on vnet {n['vnet']} */
		compatible = "virtio,mmio";
		reg = <{cells(n['gpa'])} 0x0 0x1000>;
		interrupts = <0 {n['irq'] - 32} 4>;
		dma-coherent;
	}};
"""
    after = ""                                  # device tree source after the root node: devices with dts_files
    for d in v.get("devices", []):
        if d.get("dts_text"):
            after += d["dts_text"]
            if d.get("children"):
                after += f"\n/* the VM's dts for device {d['name']} */\n{d['children'].strip()}\n"
        else:
            vsock_node += "\n" + device_dts(d)
    bootargs = f"console=hvc0 earlycon=cdns,{v['con_gpa']:#x} rdinit=/init"
    if v["vnics"] and v["vnics"][0].get("ipv4_iface"):
        ifc = v["vnics"][0]["ipv4_iface"]
        bootargs += f" ip={ifc.ip}:::{ifc.netmask}:{v['name']}:eth0:off"
    if v["bootargs"]:
        bootargs += " " + v["bootargs"]
    return f"""// Generated by tools/novacfg.py - do not edit
// The machine a Mobius Linux VM sees: what its VMM emulates or maps.
/dts-v1/;

/ {{
	compatible = "mobius,vm";
	model = "Mobius VM {v['name']} ({c['board']})";
	#address-cells = <2>;
	#size-cells = <2>;
	interrupt-parent = <&gic>;

	chosen {{
		bootargs = "{bootargs}";
		/* @INITRD@ */
	}};

	memory@{v['gpa']:x} {{
		device_type = "memory";
		reg = <{cells(v['gpa'])} {cells(v['size'])}>;
	}};

	cpus {{
		#address-cells = <1>;
		#size-cells = <0>;

		cpu@{v['cpu']} {{                       /* vMPIDR = the host core's MPIDR */
			device_type = "cpu";
			compatible = "arm,{c['bd']['cpu']}";
			reg = <{v['cpu']:#x}>;
			enable-method = "psci";
		}};
	}};

	psci {{                                 /* vmm/psci.c */
		compatible = "arm,psci-1.0", "arm,psci-0.2";
		method = "hvc";
	}};

	timer {{                                /* the guest uses the virtual timer (PPI 11 = INTID 27) */
		compatible = "arm,armv8-timer";
		interrupts = {timer_irqs};
	}};

{gic_node}

	virtio_console: virtio_mmio@{v['virtio_gpa']:x} {{   /* port 0 log -> hvc0, port 1 shell -> hvc1 */
		compatible = "virtio,mmio";
		reg = <{cells(v['virtio_gpa'])} 0x0 0x1000>;
		interrupts = <0 {spi} 4>;
		dma-coherent;                   /* the VMM maps the guest's RAM cacheable */
	}};
{vsock_node}}};
{after}"""


def sysreg_enc(op0, op1, crn, crm, op2):
    """The VMM's key for a system register (vmm/sysreg.h SYSREG())"""
    return op0 << 14 | op1 << 11 | crn << 7 | crm << 3 | op2


def boards():
    """Board folders: board/<name>/board.toml"""
    if not os.path.isdir(BOARD_ROOT):
        return []
    return sorted(d for d in os.listdir(BOARD_ROOT) if os.path.isfile(os.path.join(BOARD_ROOT, d, "board.toml")))


def merge(base, over):
    """base with over on top: tables merge key by key, any other value of over replaces base's"""
    out = dict(base)
    for k, v in over.items():
        out[k] = merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def load_soc(name, w):
    """Read soc/<name>/soc.toml"""
    p = os.path.join(SOC_ROOT, name, "soc.toml")
    if not os.path.isfile(p):
        avail = sorted(d for d in os.listdir(SOC_ROOT) if os.path.isfile(os.path.join(SOC_ROOT, d, "soc.toml"))) \
            if os.path.isdir(SOC_ROOT) else []
        raise ConfigError(f"{w}: board.soc '{name}': no soc/{name}/soc.toml (available: {', '.join(avail) or 'none'})")
    with open(p, "rb") as f:
        st = tomllib.load(f)
    known(st, f"soc/{name}/soc.toml", ("soc", "gic", "uart", "cpu", "device", "iommu", "pl"))
    return st


def load_iommu(t, w):
    """The SoC's IOMMU ([iommu]), which confines a DMA device to its VM's RAM; None if it has none"""
    if t is None:
        return None
    iw = f"{w} [iommu]"
    if not isinstance(t, dict):
        raise ConfigError(f"{iw} must be a table")
    known(t, iw, ("type", "phys", "stream_groups", "contexts"))
    kind = string(need(t, "type", iw), f"{iw} type")
    if kind not in IOMMU_TYPES:
        raise ConfigError(f"{iw}: type '{kind}': Mobius drives {', '.join(IOMMU_TYPES)} (through NOVA)")
    return {"type": kind, "phys": addr(need(t, "phys", iw), f"{iw} phys"),
            "stream_groups": integer(need(t, "stream_groups", iw), f"{iw} stream_groups"),
            "contexts": integer(need(t, "contexts", iw), f"{iw} contexts")}


def load_pl(t, w):
    """The SoC's programmable logic ([pl]): the windows the PS reaches PL registers through, and the PL-to-PS
    interrupts. A configuration's own devices (its PL IP) must lie there. None if the SoC has no PL."""
    if t is None:
        return None
    pw = f"{w} [pl]"
    if not isinstance(t, dict):
        raise ConfigError(f"{pw} must be a table")
    known(t, pw, ("windows", "interrupts"))
    wins, ints = t.get("windows", []), t.get("interrupts", [])
    if not all(isinstance(x, list) and len(x) == 2 for x in wins + ints):
        raise ConfigError(f"{pw}: windows are [[base, size], ...], interrupts [[first INTID, count], ...]")
    return {"windows": [(addr(b, f"{pw} windows"), size(z, f"{pw} windows")) for b, z in wins],
            "interrupts": [i for f, n in ints for i in range(integer(f, f"{pw} interrupts"),
                                                              integer(f, f"{pw} interrupts") + integer(n, f"{pw} interrupts"))]}


IOMMU_TYPES = ("smmu-v2",)       # NOVA's smmu_v2 (Arm SMMU-500 and the like)
VGIC_INTIDS = 512                # the VMM's virtual GIC (vmm/vdev.h VGIC_IRQS)
GUEST_IPA_BITS = 40              # NOVA's guest (stage-2) address space: Pte_gst::ibits
DEV_MAX_REGS = 4                 # per device: register ranges (vmm/config_dtb.h CONFIG_DEV_MAX_REGS)
DEV_MAX_INTIDS = 80              # and interrupts (CONFIG_DEV_MAX_INTIDS): RP1 has 70
VM_MAX_DEVS = 8                  # devices per VM (CONFIG_MAX_DEVS)


def load_devices(devs, w, files_root=None):
    """The board's device catalog, [device.<name>] tables (docs/passthrough.md). A configuration's own
    [device.<name>] tables (its PL IP) use the same keys; their dts_files are relative to the configuration."""
    files_root = files_root or REPO_ROOT
    out = {}
    for name, d in devs.items():
        dw = f"{w} [device.{name}]"
        if not isinstance(d, dict):
            raise ConfigError(f"{dw} must be a table")
        if not re.fullmatch(r"[a-z][a-z0-9_-]*", name) or len(name) > 31:
            raise ConfigError(f"{dw}: a device name is lower-case letters, digits, '-' and '_', at most 31 long")
        known(d, dw, ("reg", "interrupts", "compatible", "clocks", "dt", "dma", "stream", "node", "dma_ranges", "dt_reg",
                      "edge_interrupts", "dts_files", "stream_mask"))
        regs = need(d, "reg", dw)
        if not isinstance(regs, list) or not regs or not all(isinstance(r, list) and len(r) == 2 for r in regs):
            raise ConfigError(f"{dw}: reg must be [[base, size], ...]")
        if len(regs) > DEV_MAX_REGS:
            raise ConfigError(f"{dw}: at most {DEV_MAX_REGS} register ranges")
        reg = []
        for base, sz in regs:
            base, sz = addr(base, f"{dw} reg base"), size(sz, f"{dw} reg size")
            if base % 4096 or sz % 4096 or not sz:
                raise ConfigError(f"{dw}: reg [{base:#x}, {sz:#x}] must be whole 4 KiB pages "
                                  "(a VM gets whole pages: give the page that holds the registers)")
            if base + sz > 1 << GUEST_IPA_BITS:
                raise ConfigError(f"{dw}: reg [{base:#x}, {sz:#x}] must lie below {1 << GUEST_IPA_BITS - 40} TiB "
                                  f"(NOVA's guest address space has {GUEST_IPA_BITS} bits)")
            reg.append((base, sz))
        dregs = d.get("dt_reg", [])
        if not isinstance(dregs, list) or not all(isinstance(r, list) and len(r) == 2 for r in dregs):
            raise ConfigError(f"{dw}: dt_reg must be [[base, size], ...]")
        dt_reg = [(addr(b, f"{dw} dt_reg base"), size(s, f"{dw} dt_reg size")) for b, s in dregs]
        for b, s in dt_reg:
            if not any(rb <= b and b + s <= rb + rs for rb, rs in reg):
                raise ConfigError(f"{dw}: dt_reg [{b:#x}, {s:#x}] must lie in its reg pages")
        ints = d.get("interrupts", [])
        if not isinstance(ints, list):
            raise ConfigError(f"{dw}: interrupts must be a list of INTIDs")
        intids = [integer(i, f"{dw} interrupts") for i in ints]
        # Edge-triggered interrupts (an MSI controller's outputs, e.g. the BCM2712's MIP): [first INTID, count]
        # ranges. The others are level-triggered.
        eranges = d.get("edge_interrupts", [])
        if not isinstance(eranges, list) or not all(isinstance(r, list) and len(r) == 2 for r in eranges):
            raise ConfigError(f"{dw}: edge_interrupts must be [[first INTID, count], ...]")
        edge = []
        for first, count in eranges:
            first, count = integer(first, f"{dw} edge_interrupts"), integer(count, f"{dw} edge_interrupts")
            if count < 1:
                raise ConfigError(f"{dw}: edge_interrupts [{first}, {count}]: the count must be at least 1")
            edge += range(first, first + count)
        if set(edge) & set(intids) or len(set(edge)) != len(edge):
            raise ConfigError(f"{dw}: an interrupt is in interrupts and edge_interrupts, or twice in edge_interrupts")
        intids += edge
        if len(intids) > DEV_MAX_INTIDS:
            raise ConfigError(f"{dw}: {len(intids)} interrupts, at most {DEV_MAX_INTIDS} per device")
        for i in intids:
            if not 32 <= i < VGIC_INTIDS:
                raise ConfigError(f"{dw}: interrupt {i} is not an SPI INTID the virtual GIC has (32..{VGIC_INTIDS - 1})")
        # A device that isn't one simple node (e.g. RP1 behind PCIe) brings its own device tree source:
        # files in the Mobius tree, written as they are into a Linux VM's device tree, after its root node
        files = d.get("dts_files", [])
        if not isinstance(files, list) or not all(isinstance(f, str) for f in files):
            raise ConfigError(f"{dw}: dts_files must be a list of paths, like [\"soc/<soc>/<file>.dtsi\"]")
        dts_text = ""
        for f in files:
            fp = os.path.normpath(os.path.join(files_root, os.path.expanduser(f)))
            if files_root == REPO_ROOT and (os.path.isabs(f) or not fp.startswith(REPO_ROOT + os.sep)):
                raise ConfigError(f"{dw}: dts_files: {f} is not in the Mobius tree")
            if not os.path.isfile(fp):
                raise ConfigError(f"{dw}: dts_files: no file {fp}")
            with open(fp, encoding="utf-8") as fh:
                dts_text += f"\n/* {f} (device {name}) */\n" + fh.read()
        comp = d.get("compatible", [])
        if not isinstance(comp, list) or not all(isinstance(s, str) for s in comp):
            raise ConfigError(f"{dw}: compatible must be a list of strings")
        clocks = d.get("clocks", [])
        if not isinstance(clocks, list) or not all(isinstance(k, list) and len(k) == 2 and isinstance(k[0], str)
                                                   for k in clocks):
            raise ConfigError(f"{dw}: clocks must be [[\"name\", rate in Hz], ...]")
        clocks = [(k[0], integer(k[1], f"{dw} clocks")) for k in clocks]
        stream = d.get("stream")
        if stream is not None:
            stream = integer(stream, f"{dw} stream")
            if not 0 <= stream < 1 << 16:
                raise ConfigError(f"{dw}: stream {stream:#x} is not a 16-bit IOMMU stream ID")
            if not d.get("dma"):
                raise ConfigError(f"{dw}: stream is the IOMMU stream ID of a device that does DMA: set dma = true too")
        # The stream ID bits the SMMU ignores (e.g. a PL master's AXI ID bits): NOVA's create_dc takes
        # them in the stream value's bits 31:16
        stream_mask = integer(d.get("stream_mask", 0), f"{dw} stream_mask")
        if stream_mask and stream is None:
            raise ConfigError(f"{dw}: stream_mask goes with stream")
        if not 0 <= stream_mask < 1 << 15:
            raise ConfigError(f"{dw}: stream_mask {stream_mask:#x} is not a 15-bit stream match mask")
        ranges = d.get("dma_ranges", [])
        if not isinstance(ranges, list) or not all(isinstance(r, list) and len(r) == 3 for r in ranges):
            raise ConfigError(f"{dw}: dma_ranges must be [[bus address, physical address, size], ...]")
        dma_ranges = [(addr(b, f"{dw} dma_ranges bus"), addr(p, f"{dw} dma_ranges phys"), size(s, f"{dw} dma_ranges size"))
                      for b, p, s in ranges]
        if dma_ranges and not d.get("dma"):
            raise ConfigError(f"{dw}: dma_ranges is how a DMA device sees memory: set dma = true too")
        dt = d.get("dt", {})
        if not isinstance(dt, dict):
            raise ConfigError(f"{dw}: dt must be a table of device tree properties")
        for pk, pv in dt.items():
            if not (isinstance(pv, (bool, int, str)) or (isinstance(pv, list) and all(isinstance(x, int) for x in pv))):
                raise ConfigError(f"{dw}: dt.{pk}: a number, a string, a list of numbers or true")
        out[name] = {"name": name, "reg": reg, "intids": intids, "compatible": comp, "clocks": clocks, "dt": dt,
                     "dma": boolean(d.get("dma", False), f"{dw} dma"),
                     "stream": stream, "dma_ranges": dma_ranges, "dt_reg": dt_reg,
                     "edge": sorted(edge), "dts_text": dts_text, "stream_mask": stream_mask, "custom": False,
                     "node": string(d.get("node", name.split("-")[0].rstrip("0123456789") or "device"), f"{dw} node")}
    return out


def dt_value(v):
    """A device tree property value from a TOML value: true -> empty, int -> <n>, str -> "s", [ints] -> <a b>"""
    if v is True:
        return None
    if isinstance(v, bool):
        return False
    if isinstance(v, int):
        return f"<{v:#x}>"
    if isinstance(v, str):
        return f'"{v}"'
    return "<" + " ".join(f"{x:#x}" for x in v) + ">"


def device_dts(d):
    """A passed-through device's node (and its fixed clocks) for a Linux VM's device tree"""
    label = re.sub(r"[^a-z0-9_]", "_", d["name"])
    base = d["reg"][0][0]
    clk = ""
    for k, (cname, rate) in enumerate(d["clocks"]):
        clk += (f"\tclk_{label}_{k}: clock-{d['name']}-{k} {{   /* {d['name']}'s {cname or 'clock'}: fixed, set by the boot firmware */\n"
                f'\t\tcompatible = "fixed-clock";\n\t\t#clock-cells = <0>;\n'
                f"\t\tclock-frequency = <{rate}>;\n\t}};\n\n")
    node = f"\t{label}: {d['node']}@{base:x} {{   /* passed through */\n"
    if d["compatible"]:
        node += "\t\tcompatible = " + ", ".join(f'"{s}"' for s in d["compatible"]) + ";\n"
    node += "\t\treg = <" + " ".join(f"{b >> 32:#x} {b & 0xffffffff:#x} {s >> 32:#x} {s & 0xffffffff:#x}"
                                   for b, s in (d.get("dt_reg") or d["reg"])) + ">;\n"
    if d["intids"]:
        node += "\t\tinterrupts = " + ", ".join(f"<0 {i - 32} {1 if i in d['edge'] else 4}>"
                                                for i in d["intids"]) + ";\n"   # edge rising, level high
    if d["clocks"]:
        node += "\t\tclocks = " + ", ".join(f"<&clk_{label}_{k}>" for k in range(len(d["clocks"]))) + ";\n"
        if any(n for n, _ in d["clocks"]):
            node += "\t\tclock-names = " + ", ".join(f'"{n}"' for n, _ in d["clocks"]) + ";\n"
    for pk, pv in d["dt"].items():
        val = dt_value(pv)
        if val is None:
            node += f"\t\t{pk};\n"
        elif val is not False:
            node += f"\t\t{pk} = {val};\n"
    if d.get("children"):
        node += "\n" + "".join(f"\t\t{line}\n" if line.strip() else "\n"
                                for line in d["children"].strip("\n").splitlines())
    node += "\t};\n"
    if d.get("dma_ranges"):
        # The device sees memory at other addresses than the CPUs (e.g. the BCM2711's EMMC2):
        # its node goes in a bus whose dma-ranges say how, as in the SoC's own device tree.
        cells = " ".join(f"{b >> 32:#x} {b & 0xffffffff:#x} {p >> 32:#x} {p & 0xffffffff:#x} {s >> 32:#x} {s & 0xffffffff:#x}"
                         for b, p, s in d["dma_ranges"])
        node = (f"\t{label}bus {{   /* how {d['name']} sees memory for DMA */\n"
                f'\t\tcompatible = "simple-bus";\n\t\t#address-cells = <2>;\n\t\t#size-cells = <2>;\n'
                f"\t\tranges;\n\t\tdma-ranges = <{cells}>;\n\n"
                + "".join("\t" + line + "\n" if line.strip() else "\n" for line in node.rstrip("\n").splitlines())
                + "\t};\n")
    return clk + node


def load_board(name):
    """Read board/<name>/board.toml (name may also be one of a board's aliases) and its SoC's soc.toml."""
    global GUEST_GICD, GUEST_GICC, GUEST_GICC_SIZE
    found = None
    for d in boards():
        with open(os.path.join(BOARD_ROOT, d, "board.toml"), "rb") as f:
            bt = tomllib.load(f)
        if d == name or name in table(bt, "board", "").get("aliases", []):
            found = d, bt
            break
    if not found:
        raise ConfigError(f"platform.board '{name}' not supported: no board/{name}/board.toml "
                          f"(available: {', '.join(boards()) or 'none'})")
    d, bt = found
    w = f"board/{d}/board.toml"
    try:
        known(bt, w, ("board", "gic", "uart", "qemu", "cpu", "device"))
        b = table(bt, "board", w, required=True)
        known(b, f"{w} [board]", ("description", "soc", "nova_board", "aliases", "cpus", "cpu", "ram", "gic"))
        soc = string(need(b, "soc", w), f"{w} board.soc")
        st = load_soc(soc, w)
        sw = f"soc/{soc}/soc.toml"
        s = table(st, "soc", sw, required=True)
        known(s, f"{sw} [soc]", ("description", "cpus", "cpu", "gic", "standalone", "uart_driver"))
        # The board's tables on top of the SoC's: e.g. a board adds qemu_serial to a SoC UART
        hw = merge({k: st[k] for k in ("gic", "uart", "cpu", "device") if k in st},
                   {k: bt[k] for k in ("gic", "uart", "cpu", "device") if k in bt})
        w = f"{w} + {sw}"
        # The guests' GIC: the SoC's, or the board's (e.g. QEMU's virt machine runs either)
        gen = string(b.get("gic", s.get("gic", "gicv2")), f"{w} gic")
        if gen not in VPLAT:
            raise ConfigError(f"gic '{gen}': no virtual platform for it (supported: {', '.join(VPLAT)})")
        g = table(hw, "gic", w, required=gen == "gicv2")      # GICv2: the core's GICV pages, mapped
        known(g, f"{w} [gic]", ("gicv_page0", "gicv_page1"))
        bd = {"dir": d, "soc": soc, "description": string(b.get("description", d), f"{w} board.description"),
              "soc_description": string(s.get("description", soc), f"{sw} soc.description"),
              "nova_board": string(need(b, "nova_board", w), f"{w} board.nova_board"),
              "cpus": integer(b.get("cpus", need(s, "cpus", sw)), f"{w} cpus"),
              "cpu": string(b.get("cpu", need(s, "cpu", sw)), f"{w} cpu"),
              "gic": gen,
              "standalone": boolean(s.get("standalone", False), f"{sw} soc.standalone"),
              "uart_driver": string(need(s, "uart_driver", sw), f"{sw} soc.uart_driver"),
              "ram": b.get("ram", []),
              "gicv0": addr(need(g, "gicv_page0", w), f"{w} gic.gicv_page0") if gen == "gicv2" else 0,
              "gicv1": addr(need(g, "gicv_page1", w), f"{w} gic.gicv_page1") if gen == "gicv2" else 0,
              "guest_uart": VPLAT[gen]["uart"],
              "iommu": load_iommu(st.get("iommu"), sw), "pl": load_pl(st.get("pl"), sw)}
        # In the Mobius sources the driver must exist; the SDK has prebuilt binaries instead
        if os.path.isdir(os.path.join(REPO_ROOT, "drivers")) and \
                not os.path.isdir(os.path.join(REPO_ROOT, "drivers", "uart", bd["uart_driver"])):
            raise ConfigError(f"{sw}: soc.uart_driver '{bd['uart_driver']}': there is no drivers/uart/{bd['uart_driver']}/")
        if not re.fullmatch(r"[a-z0-9.+-]+", bd["cpu"]):
            raise ConfigError(f"{w}: cpu '{bd['cpu']}' is not a CPU name like cortex-a53")
        GUEST_GICD = VPLAT[gen]["gicd"]
        GUEST_GICC = VPLAT[gen]["gicc"]
        GUEST_GICC_SIZE = VPLAT_GICC_SIZE[gen]
        UARTS.clear()
        for un, u in table(hw, "uart", w, required=True).items():
            known(u, f"{w} [uart.{un}]", ("phys", "intid", "qemu_serial"))
            UARTS[un] = {"phys": addr(need(u, "phys", w), f"{w} uart.{un}.phys"),
                         "intid": integer(need(u, "intid", w), f"{w} uart.{un}.intid"),
                         "qemu_serial": integer(u.get("qemu_serial", -1), f"{w} uart.{un}.qemu_serial")}
        cpu = table(hw, "cpu", w)
        known(cpu, f"{w} [cpu]", ("id_regs",))
        bd["id_regs"] = []
        for rn, rv in table(cpu, "id_regs", f"{w} [cpu]").items():
            if rn not in ID_REGS:
                raise ConfigError(f"{w} cpu.id_regs: unknown register {rn} (known: {', '.join(ID_REGS)})")
            bd["id_regs"].append((rn, integer(rv, f"{w} cpu.id_regs.{rn}")))
        bd["devices"] = load_devices(table(hw, "device", w), w)
        q = table(bt, "qemu", w)
        known(q, f"{w} [qemu]", ("machine", "memory", "sd_drive", "args"))
        bd["qemu_machine"] = string(q.get("machine", ""), f"{w} qemu.machine")
        bd["qemu_memory"] = string(q.get("memory", "1G"), f"{w} qemu.memory")
        bd["qemu_sd_drive"] = string(q.get("sd_drive", ""), f"{w} qemu.sd_drive")
        bd["qemu_args"] = string(q.get("args", ""), f"{w} qemu.args")      # more QEMU options, e.g. -cpu
    except ConfigError as e:
        raise ConfigError(f"board '{d}': {e}")
    return bd


def load(path):
    global CONFIG_DIR
    CONFIG_DIR = os.path.dirname(os.path.abspath(path))
    with open(path, "rb") as f:
        cfg = tomllib.load(f)

    known(cfg, "", ("platform", "nova", "boot", "vmm", "debug", "vm", "vnet", "device"))
    plat = table(cfg, "platform", "", required=True)
    nova = table(cfg, "nova", "")
    boot = table(cfg, "boot", "")
    vmm = table(cfg, "vmm", "")
    dbg = table(cfg, "debug", "")
    known(plat, "platform", ("board", "cpus", "ram"))
    known(nova, "nova", ("load_addr", "cmdline"))
    known(boot, "boot", ("image_addr", "guest_addr", "fit_addr", "fit_size"))
    known(vmm, "vmm", ("console",))
    known(dbg, "debug", ("gdb", "gdb_vm", "gdb_port"))

    c = {}
    c["bd"] = load_board(string(need(plat, "board", "platform"), "platform.board"))
    c["board"] = c["bd"]["dir"]

    # The configuration's own devices (docs/pl-passthrough-plan.md): its hardware design's IP in the PL,
    # with the catalog's keys. They add to the board's catalog; they must lie in the SoC's PL.
    own = load_devices(table(cfg, "device", ""), "the configuration", files_root=CONFIG_DIR)
    pl = c["bd"]["pl"]
    for name, d in own.items():
        dw = f"[device.{name}]"
        if name in c["bd"]["devices"]:
            raise ConfigError(f"{dw}: board '{c['board']}' has a device '{name}' already: give yours another name")
        if not pl:
            raise ConfigError(f"{dw}: the SoC has no programmable logic: a configuration's devices are PL IP")
        for b, z in d["reg"]:
            if not any(wb <= b and b + z <= wb + wz for wb, wz in pl["windows"]):
                raise ConfigError(f"{dw}: reg [{b:#x}, {z:#x}] is not in a PL window of the SoC ("
                                  + ", ".join(f"{wb:#x}-{wb + wz:#x}" for wb, wz in pl["windows"]) + ")")
        for i in d["intids"]:
            if i not in pl["interrupts"]:
                raise ConfigError(f"{dw}: interrupt {i} is not a PL-to-PS interrupt of the SoC")
        d["custom"] = True
        c["bd"]["devices"][name] = d
    c["cpus"] = integer(plat.get("cpus", c["bd"]["cpus"]), "platform.cpus")
    banks = plat.get("ram", c["bd"]["ram"])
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
    c["fit_addr"] = addr(boot.get("fit_addr", 0x20000000), "boot.fit_addr")
    c["fit_size"] = size(boot.get("fit_size", FIT_RESERVE), "boot.fit_size")

    uart_names = " | ".join(UARTS)
    c["vmm_console"] = string(vmm.get("console", "uart0"), "vmm.console")
    if c["vmm_console"] not in list(UARTS) + ["none"]:
        raise ConfigError(f"vmm.console must be {uart_names} | none")

    c["gdb"] = string(dbg.get("gdb", "none"), "debug.gdb")
    if c["gdb"] not in list(UARTS) + ["none"]:
        raise ConfigError(f"debug.gdb must be {uart_names} | none")
    if c["gdb"] != "none" and c["gdb"] == c["vmm_console"]:
        raise ConfigError(f"debug.gdb: {c['gdb']} is the console UART (vmm.console); give gdb its own UART")
    c["gdb_vm_name"] = dbg.get("gdb_vm")

    # Virtual networks (docs/virtio-net-plan.md): [[vnet]], which [[vm.vnic]] adapters are on
    nets = cfg.get("vnet", [])
    if isinstance(nets, dict):
        nets = [nets]
    if not isinstance(nets, list) or not all(isinstance(n, dict) for n in nets):
        raise ConfigError("vnet must be [[vnet]] tables")
    c["vnets"] = []
    for k, n in enumerate(nets):
        known(n, f"vnet[{k}]", ("name",))
        name = string(need(n, "name", f"vnet[{k}]"), f"vnet[{k}].name")
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,30}", name):
            raise ConfigError(f"vnet[{k}].name '{name}': letters, digits, '_' and '-', starting with a letter")
        if name in [x["name"] for x in c["vnets"]]:
            raise ConfigError(f"two [[vnet]] are named '{name}'")
        c["vnets"].append({"name": name})
    c["gdb_port"] = integer(dbg.get("gdb_port", GDB_PORT_DEFAULT), "debug.gdb_port")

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
        v = load_vm(vm, "vm" if single else f"vm[{i}]", i, next_image, c["bd"]["guest_uart"])
        c["vms"].append(v)
        next_image = (v["image_addr"] + v["image_size"] + 2 * MiB - 1) & ~(2 * MiB - 1)   # default: pack after this one

    c["gdb_vm"] = 0
    if c["gdb_vm_name"] is not None:
        names = [v["name"] for v in c["vms"]]
        if c["gdb_vm_name"] not in names:
            raise ConfigError(f"debug.gdb_vm '{c['gdb_vm_name']}' is not a VM (VMs: {', '.join(names)})")
        c["gdb_vm"] = names.index(c["gdb_vm_name"])

    validate(c)
    return c


def check_vplat_header(gen):
    """include/mobius/vplat_<gen>.h is what guests are built against: it must say what VPLAT says."""
    path = os.path.join(REPO_ROOT, "include", "mobius", f"vplat_{gen}.h")
    try:
        text = open(path).read()
    except OSError as e:
        raise ConfigError(f"{path}: {e.strerror} (the virtual platform header for {gen})")
    defs = {m.group(1): int(m.group(2), 0)
            for m in re.finditer(r"^#define\s+(\w+)\s+(0x[0-9a-fA-F]+|\d+)\b", text, re.M)}
    for key, name in VPLAT_HEADER_KEYS.items():
        if gen == "gicv3" and key == "gicc":
            name = "MOBIUS_VPLAT_GICR"                  # GICv3: the redistributor is there
        if defs.get(name) != VPLAT[gen][key]:
            raise ConfigError(f"{path}: {name} is {defs.get(name)!r}, but VPLAT['{gen}']['{key}'] in "
                              f"tools/novacfg.py is {VPLAT[gen][key]:#x}: make them agree")


def validate(c):
    page = 4096
    vp = VPLAT[c["bd"]["gic"]]
    check_vplat_header(c["bd"]["gic"])
    if c["nova_addr"] % NOVA_ALIGN:
        raise ConfigError("nova.load_addr must be 16 MiB aligned")
    if c["image_addr"] % (2 * MiB):
        raise ConfigError("boot.image_addr must be 2 MiB aligned (U-Boot 'booti' moves the image otherwise)")
    if c["fit_addr"] % (2 * MiB):
        raise ConfigError("boot.fit_addr must be 2 MiB aligned")
    if VMM_AREA_OFF + len(c["vms"]) * VMM_AREA > IMAGE_RESERVE:
        raise ConfigError(f"too many VMs for the per-VM VMM areas in the boot image reserve")

    names, cores = {}, {}
    c["shared_cores"] = cores
    for v in c["vms"]:
        w = v["where"]
        if v["name"] in names:
            raise ConfigError(f"two VMs are named '{v['name']}'")
        names[v["name"]] = v
        if not 0 <= v["cpu"] < c["cpus"]:
            raise ConfigError(f"{w}: cpu {v['cpu']} out of range (0..{c['cpus'] - 1})")
        cores.setdefault(v["cpu"], []).append(v["name"])     # VMs on one core take turns (docs/core-sharing-plan.md)
        if not 1 <= v["prio"] <= 126:
            raise ConfigError(f"{w}: priority must be 1..126 (127 is reserved for the root task)")
        if not 1 <= v["budget"] <= 0xFFFF:
            raise ConfigError(f"{w}: budget_ms must be 1..65535")
        if v["os"] == "standalone" and not c["bd"]["standalone"]:
            raise ConfigError(f"{w}: os = \"standalone\" (a Vitis standalone BSP VM, built for the ZynqMP) needs "
                              f"a Xilinx SoC; soc '{c['bd']['soc']}' doesn't have one")
        if v["os"] == "linux" and v["size"] < LINUX_MIN_RAM:
            raise ConfigError(f"{w}: a Linux VM needs at least {LINUX_MIN_RAM // MiB} MiB of memory.size")
        if v["image_addr"] % page:
            raise ConfigError(f"{w}: image_addr must be 4 KiB aligned")
        if v["image_size"] % page or not 0 < v["image_size"] <= v["size"]:
            raise ConfigError(f"{w}: image_size must be 4 KiB aligned and at most memory.size "
                              f"(the image is copied into the VM's RAM)")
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
            raise ConfigError(f"{w}: console.backend must be one of the board's UARTs: {' | '.join(UARTS)}")
        if c["vmm_console"] != "none" and v["con_backend"] != c["vmm_console"]:
            raise ConfigError(f"{w}: console.backend is {v['con_backend']}, but all VMs share the serialized "
                              f"console on vmm.console ({c['vmm_console']}); per-VM UARTs are not supported yet")

        if v["virtio_gpa"] % page:
            raise ConfigError(f"{w}: console.virtio_addr must be 4 KiB aligned")
        if not 32 <= v["virtio_irq"] < 96 or v["virtio_irq"] == 27:
            raise ConfigError(f"{w}: console.virtio_irq must be an SPI INTID 32..95")

        # A FreeRTOS image is built against the virtual platform header: its devices are where that says
        if v["os"] == "freertos":
            for key, val, what in (("uart", v["con_gpa"], "console.guest_addr"),
                                   ("virtio", v["virtio_gpa"], "console.virtio_addr"),
                                   ("virtio_irq", v["virtio_irq"], "console.virtio_irq")):
                if val != vp[key]:
                    raise ConfigError(f"{w}: {what} = {val:#x}, but FreeRTOS guests are built for the virtual "
                                      f"platform's {vp[key]:#x} (include/mobius/vplat_{c['bd']['gic']}.h): "
                                      f"leave it out or set it to that")

        # Guest-physical layout: RAM must not collide with emulated devices
        gdev = [("virtual UART", v["con_gpa"], page), ("virtio-console", v["virtio_gpa"], page),
                ("vGICD", GUEST_GICD, 0x10000), ("vGICC/vGICR", GUEST_GICC, GUEST_GICC_SIZE)]
        if v["vsock_cid"]:
            gdev.append(("virtio-vsock", vp["vsock"], page))
            if v["virtio_gpa"] == vp["vsock"]:
                raise ConfigError(f"{w}: console.virtio_addr is the virtio-vsock device's page {vp['vsock']:#x}")
        for name, base, sz in gdev:
            if overlap(base, sz, v["gpa"], v["size"]):
                raise ConfigError(f"{w}: guest RAM overlaps the guest {name} at {base:#x}")
        if overlap(v["con_gpa"], page, GUEST_GICD, GUEST_GICC + GUEST_GICC_SIZE - GUEST_GICD):
            raise ConfigError(f"{w}: console.guest_addr collides with the guest GIC")
        if overlap(v["virtio_gpa"], page, GUEST_GICD, GUEST_GICC + GUEST_GICC_SIZE - GUEST_GICD) or \
                v["virtio_gpa"] == v["con_gpa"]:
            raise ConfigError(f"{w}: console.virtio_addr collides with the virtual UART or the guest GIC")

    # Virtual sockets: unique CIDs; a link exists if both ends allow it (no peers list = every vsock VM)
    vsock_vms = [v for v in c["vms"] if v["vsock_cid"]]
    by_name, cids = {v["name"]: v for v in vsock_vms}, {}
    for v in vsock_vms:
        w = v["where"]
        if not 3 <= v["vsock_cid"] <= 0xFFFF_FFFE:
            raise ConfigError(f"{w}: vsock.cid must be 3..0xfffffffe (0-2 are reserved by the virtio spec)")
        if v["vsock_cid"] in cids:
            raise ConfigError(f"{w} and vm '{cids[v['vsock_cid']]}' both have vsock.cid {v['vsock_cid']}")
        cids[v["vsock_cid"]] = v["name"]
        for n in v["vsock_peer_names"] or []:
            if n not in by_name:
                raise ConfigError(f"{w}: vsock.peers names '{n}', which is not a VM with [vm.vsock]")
            if n == v["name"]:
                raise ConfigError(f"{w}: vsock.peers lists the VM itself")

    def allows(a, b):
        return a["vsock_peer_names"] is None or b["name"] in a["vsock_peer_names"]

    for i, a in enumerate(c["vms"]):
        for j, b in enumerate(c["vms"]):
            if i != j and a["vsock_cid"] and b["vsock_cid"] and allows(a, b) and allows(b, a):
                a["vsock_peers"] |= 1 << j

    # Network adapters (docs/virtio-net-plan.md): each on a [[vnet]] that exists, unique MACs and
    # addresses, at most vnic_max per VM; each gets its device page, interrupt and net ring area
    nets = {n["name"]: [] for n in c["vnets"]}
    macs, addrs = {}, {}
    for i, v in enumerate(c["vms"]):
        if len(v["vnics"]) > vp["vnic_max"]:
            raise ConfigError(f"{v['where']}: {len(v['vnics'])} [[vm.vnic]], at most {vp['vnic_max']} per VM")
        for k, n in enumerate(v["vnics"]):
            w = n["where"]
            if n["vnet"] not in nets:
                raise ConfigError(f"{w}.vnet = \"{n['vnet']}\": there is no [[vnet]] of that name")
            nets[n["vnet"]].append(f"{v['name']}.vnic[{k}]")
            if n["mac"] == "auto":
                h = hashlib.sha256(f"{v['name']}/{k}".encode()).digest()
                n["mac_bytes"] = bytes([0x02, 0x4D]) + h[:4]       # locally administered, unicast
            else:
                m = re.fullmatch(r"([0-9A-Fa-f]{2})(:[0-9A-Fa-f]{2}){5}", n["mac"])
                if not m:
                    raise ConfigError(f"{w}.mac = \"{n['mac']}\": six hex bytes like 02:00:00:00:00:10, or \"auto\"")
                n["mac_bytes"] = bytes(int(x, 16) for x in n["mac"].split(":"))
                if n["mac_bytes"][0] & 1:
                    raise ConfigError(f"{w}.mac = \"{n['mac']}\" is a multicast address")
                if n["mac_bytes"] == bytes(6):
                    raise ConfigError(f"{w}.mac must not be 00:00:00:00:00:00")
            n["mac_text"] = ":".join(f"{b:02x}" for b in n["mac_bytes"])
            if n["mac_bytes"] in macs:
                raise ConfigError(f"{w} and {macs[n['mac_bytes']]} have the same MAC {n['mac_text']}")
            macs[n["mac_bytes"]] = w
            if n["ipv4"] is not None:
                if v["os"] != "linux":
                    raise ConfigError(f"{w}.ipv4: only Linux VMs are configured by Mobius (configure it in the guest)")
                if k != 0:
                    raise ConfigError(f"{w}.ipv4: only the first adapter's address is set by Mobius for now "
                                      "(the kernel's ip= option configures one interface); configure this one in the guest")
                try:
                    iface = ipaddress.IPv4Interface(n["ipv4"])
                except ValueError as e:
                    raise ConfigError(f"{w}.ipv4 = \"{n['ipv4']}\": {e} (like \"10.0.0.2/24\")")
                if "/" not in n["ipv4"]:
                    raise ConfigError(f"{w}.ipv4 = \"{n['ipv4']}\": give the prefix too, like \"10.0.0.2/24\"")
                key = (n["vnet"], iface.ip)
                if key in addrs:
                    raise ConfigError(f"{w} and {addrs[key]} both have {iface.ip} on vnet {n['vnet']}")
                addrs[key] = w
                n["ipv4_iface"] = iface

            n["gpa"] = vp["vnic"] + k * page
            n["irq"] = vp["vnic_irq"] + k
            n["ring_phys"] = c["image_addr"] + VMM_AREA_OFF + i * VMM_AREA + VMM_PROG_MAX + k * NET_RING_AREA
            n["ring_size"] = NET_RING_AREA
            if overlap(v["gpa"], v["size"], n["gpa"], page):
                raise ConfigError(f"{w}: guest RAM overlaps the adapter's page {n['gpa']:#x}")
            if n["gpa"] in (v["con_gpa"], v["virtio_gpa"]):
                raise ConfigError(f"{w}: the adapter's page {n['gpa']:#x} is the VM's virtual UART or virtio-console")
    for name, users in nets.items():
        if not users:
            raise ConfigError(f"[[vnet]] '{name}' has no [[vm.vnic]] on it")
    c["vnet_members"] = nets

    # Devices (pass-through, docs/passthrough.md): from the board's catalog, one owner each;
    # devices that share an interrupt or a register page go to the same VM; a device's pages (mapped
    # at the same guest address) must not collide with the VM's RAM or virtual devices, with RAM, or
    # with the UARTs and GIC pages Mobius uses itself
    cat = c["bd"]["devices"]
    owner = {}
    for v in c["vms"]:
        w = v["where"]
        v["devices"] = []
        if len(v["device_names"]) > VM_MAX_DEVS:
            raise ConfigError(f"{w}: {len(v['device_names'])} devices, at most {VM_MAX_DEVS} per VM")
        for name in v["device_names"]:
            if name not in cat:
                raise ConfigError(f"{w}.devices: board '{c['board']}' has no device '{name}' "
                                  f"(its devices: {', '.join(cat) or 'none'})")
            if owner.get(name) == v["name"]:
                raise ConfigError(f"{w}.devices: device '{name}' is listed twice")
            if name in owner:
                raise ConfigError(f"{w}.devices: device '{name}' is also given to vm '{owner[name]}': "
                                  "a device belongs to one VM")
            owner[name] = v["name"]
            if v["device_dts"].get(name) and v["os"] != "linux":
                raise ConfigError(f"{w}.devices: '{name}' has dts, which only a Linux VM's device tree uses")
            v["devices"].append(dict(cat[name], children=v["device_dts"].get(name, "")))
            if cat[name]["dma"] and v["gpa"] != v["phys"] and not (c["bd"]["iommu"] and cat[name]["stream"] is not None):
                raise ConfigError(f"{w}.devices: '{name}' does DMA, and without an IOMMU it uses physical addresses: "
                                  f"the VM's RAM must be identity mapped (memory.guest_base = phys_base = {v['phys']:#x}). "
                                  "The VM can then reach all memory through the device: trust it as much as Mobius")
            rng = cat[name]["dma_ranges"]
            if rng and not any(p <= v["phys"] and v["phys"] + v["size"] <= p + s for _, p, s in rng):
                raise ConfigError(f"{w}.devices: '{name}' reaches only part of memory for DMA ("
                                  + ", ".join(f"{p:#x}-{p + s:#x}" for _, p, s in rng)
                                  + f"): the VM's RAM ({v['phys']:#x}-{v['phys'] + v['size']:#x}) must lie there")
    for a_name, a_vm in owner.items():
        for b_name, b_vm in owner.items():
            if a_vm == b_vm:
                continue
            da, db = cat[a_name], cat[b_name]
            shared = set(da["intids"]) & set(db["intids"])
            if shared:
                raise ConfigError(f"devices '{a_name}' (vm '{a_vm}') and '{b_name}' (vm '{b_vm}') share "
                                  f"interrupt {min(shared)}: give them to the same VM")
            for ab, asz in da["reg"]:
                for bb, bsz in db["reg"]:
                    if overlap(ab, asz, bb, bsz):
                        raise ConfigError(f"devices '{a_name}' (vm '{a_vm}') and '{b_name}' (vm '{b_vm}') share "
                                          f"the register page {max(ab, bb):#x}: give them to the same VM")
    # The IOMMU: one stream match group per device with a stream ID, one context bank per VM that has one
    iommu, smg, ctx = c["bd"]["iommu"], 0, 0
    for v in c["vms"]:
        streams = [d for d in v["devices"] if d["stream"] is not None]
        for d in streams:
            d["smg"], d["ctx"] = smg, ctx
            smg += 1
        ctx += bool(streams)
    if iommu and (smg > iommu["stream_groups"] or ctx > iommu["contexts"]):
        raise ConfigError(f"the devices with DMA need {smg} IOMMU stream groups and {ctx} contexts; "
                          f"the SoC has {iommu['stream_groups']} and {iommu['contexts']}")
    mobius_pages = [(f"UART {u} (vmm.console)", UARTS[u]["phys"] & ~0xFFF, page) for u in {c["vmm_console"]} if u in UARTS]
    if c["gdb"] in UARTS:
        mobius_pages.append((f"UART {c['gdb']} (debug.gdb)", UARTS[c["gdb"]]["phys"] & ~0xFFF, page))
    if c["bd"]["gic"] == "gicv2":
        mobius_pages += [("GICV page 0", c["bd"]["gicv0"], page), ("GICV page 1", c["bd"]["gicv1"], page)]
    for v in c["vms"]:
        w = v["where"]
        guest = [("RAM (memory.guest_base + size)", v["gpa"], v["size"]), ("virtual UART", v["con_gpa"], page),
                 ("virtio-console", v["virtio_gpa"], page), ("vGICD", GUEST_GICD, 0x10000),
                 ("vGICC/vGICR", GUEST_GICC, GUEST_GICC_SIZE)]
        if v["vsock_cid"]:
            guest.append(("virtio-vsock", vp["vsock"], page))
        guest += [(f"network adapter vnic[{k}]", n["gpa"], page) for k, n in enumerate(v["vnics"])]
        for d in v["devices"]:
            for base, sz in d["reg"]:
                for what, gb, gsz in guest:
                    if overlap(base, sz, gb, gsz):
                        raise ConfigError(f"{w}: device '{d['name']}' at {base:#x} collides with the VM's {what} "
                                          f"at {gb:#x} (a device appears at its own address in the VM)")
                for what, hb, hsz in mobius_pages:
                    if overlap(base, sz, hb, hsz):
                        raise ConfigError(f"{w}: device '{d['name']}' at {base:#x} is the {what}, which Mobius uses")
                for rb, rsz in c["ram"]:
                    if overlap(base, sz, rb, rsz):
                        raise ConfigError(f"{w}: device '{d['name']}' at {base:#x} lies in platform.ram")

    # Host-physical layout: nothing may overlap, everything inside RAM
    def in_ram(base, sz):
        return any(b <= base and base + sz <= b + s for b, s in c["ram"])

    regions = [
        ("NOVA (nova.load_addr + 64 MiB)", c["nova_addr"], NOVA_SPAN),
        ("boot image (boot.image_addr + 16 MiB reserve)", c["image_addr"], IMAGE_RESERVE),
        ("FIT image staging area (boot.fit_addr + boot.fit_size)", c["fit_addr"], c["fit_size"]),
    ]
    for v in c["vms"]:
        regions.append((f"{v['where']} RAM (memory.phys_base + size)", v["phys"], v["size"]))
        regions.append((f"{v['where']} image area (image_addr + image_size)", v["image_addr"], v["image_size"]))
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

    def wbin(name, data):
        p = os.path.join(out, name)
        old = open(p, "rb").read() if os.path.exists(p) else None
        if old != data:
            with open(p, "wb") as f:
                f.write(data)

    # The VMM: only what is the same for every configuration of this board. Everything
    # else comes from the configuration DTB at boot (docs/config-dtb.md, config_dts).
    board_con = next(iter(UARTS.values()))["phys"]
    vmm = hdr + f"""#define CFG_BOARD_NAME          "{c['board']}"
#define CFG_BOARD_CONSOLE_PHYS  {board_con:#x}UL   /* the board's first UART: errors before the DTB is read */
#define CFG_VM_GICD_GPA         {GUEST_GICD:#x}UL
#define CFG_VM_GICC_GPA         {GUEST_GICC:#x}UL
#define CFG_VM_VSOCK_GPA        {VPLAT[c['bd']['gic']]['vsock']:#x}UL   /* virtio-vsock (docs/vsock-plan.md) */
#define CFG_VM_VSOCK_INTID      {VPLAT[c['bd']['gic']]['vsock_irq']}
"""
    w("vmm_config.h", vmm)
    w("config.dts", config_dts(c, c["src"]))

    for v in c["vms"]:
        w(os.path.join(v["name"], "guest_config.h"), hdr + f"""#define CFG_VM_NAME             "{v['name']}"
#define CFG_VM_CPU              {v['cpu']}
#define CFG_RAM_BASE            {v['gpa']:#x}
#define CFG_RAM_SIZE            {v['size']:#x}
#define CFG_IMAGE_MAX           {v['image_size']:#x}       /* the largest <vm>.img (header included) this VM takes */
#define CFG_RAM_PHYS            {v['phys']:#x}
#define CFG_UART_BASE           {v['con_gpa']:#x}
#define CFG_CONSOLE_BACKEND     "{v['con_backend']}"
#define CFG_GICD_BASE           {GUEST_GICD:#x}
#define CFG_GICC_BASE           {GUEST_GICC:#x}
#define CFG_VIRTIO_BASE         {v['virtio_gpa']:#x}
#define CFG_VIRTIO_IRQ          {v['virtio_irq']}
""")

    for v in c["vms"]:
        if v["os"] == "linux":
            w(os.path.join(v["name"], "linux.dts"), linux_dts(c, v))

    cmd = c["nova_cmdline"].replace('"', "")
    # QEMU -serial arguments in the board's UART order: console on stdio, gdb on a TCP port
    nser = max([u["qemu_serial"] for u in UARTS.values()] + [-1]) + 1
    ser = ["null"] * nser
    for name, u in UARTS.items():
        if u["qemu_serial"] < 0:
            continue
        if name == c["vmm_console"]:
            ser[u["qemu_serial"]] = "mon:stdio"
        elif name == c["gdb"]:
            ser[u["qemu_serial"]] = "tcp::$(GDB_PORT),server,nowait"
    mk = f"""# Generated by tools/novacfg.py - do not edit
BOARD_NAME      := {c['board']}
SOC             := {c['bd']['soc']}
CPU             := {c['bd']['cpu']}
UART_DRIVER     := {c['bd']['uart_driver']}
BOARD           := {c['bd']['nova_board']}
GDB_UART        := {c['gdb']}
GDB_PORT        ?= {c['gdb_port']}
QEMU_MACHINE    := {c['bd']['qemu_machine']}
QEMU_MEMORY     := {c['bd']['qemu_memory']}
QEMU_SD_DRIVE   := {c['bd']['qemu_sd_drive']}
QEMU_EXTRA      := {c['bd']['qemu_args']}
QEMU_SERIAL      = {' '.join('-serial ' + x for x in ser)}
NOVA_PHYS       := {c['nova_addr']:#x}
BOOT_IMAGE_PHYS := {c['image_addr']:#x}
FIT_ADDR        := {c['fit_addr']:#x}
CONFIG_DTB_ADDR := {c['image_addr'] + CONFIG_DTB_OFF:#x}
CONFIG_DTB_MAX  := {CONFIG_DTB_MAX:#x}
NOVA_IMG_ADDR   := {c['image_addr'] + NOVA_IMG_OFF:#x}
FIT_SIZE        := {c['fit_size']:#x}
NOVA_CMDLINE    := {cmd}
QEMU_SMP        := {c['cpus']}
VMM_CONSOLE     := {c['vmm_console']}
VMS             := {' '.join(v['name'] for v in c['vms'])}
"""
    for v in c["vms"]:
        mk += (f"VM_{v['name']}_IMAGE_ADDR := {v['image_addr']:#x}\n"
               f"VM_{v['name']}_OS := {v['os']}\nVM_{v['name']}_RAM_GPA := {v['gpa']:#x}\n"
               f"VM_{v['name']}_RAM_SIZE := {v['size']:#x}\n")
        if v["image"]:
            mk += f"VM_{v['name']}_IMAGE := {v['image']}\n"
        elif v["os"] == "linux":
            mk += f"VM_{v['name']}_KERNEL := {v['kernel']}\nVM_{v['name']}_INITRAMFS := {v['initramfs']}\n"
    w("config.mk", mk)

    # Boot shim: built once per board. It only needs the board's first UART at build time;
    # everything for this configuration is in the boot parameter block (boot_params.bin).
    board_con = next(iter(UARTS.values()))["phys"]
    w("boot_config.h", hdr + f"""#define CFG_BOARD_CONSOLE_PHYS  {board_con:#x}   /* shim messages if the boot parameters name no UART */
""")
    wbin("boot_params.bin", boot_params(c))


def config_dts(c, src):
    """The configuration DTB's source (docs/config-dtb.md): what the root task reads at boot"""
    def u64(*xs):
        return "/bits/ 64 <" + " ".join(f"{x:#x}" for x in xs) + ">"

    def dt_name(n):
        return n.lower().replace("_", "-")

    names = [v["name"] for v in c["vms"]]
    t = ("/dts-v1/;\n"
         f"/* Generated by tools/novacfg.py from {os.path.basename(src)} - do not edit.\n"
         " * The Mobius configuration DTB: docs/config-dtb.md. */\n"
         "/ {\n"
         '\tcompatible = "mobius,config-v1";\n'
         f'\tmobius,board = "{c["board"]}";\n\n'
         "\tuarts {\n")
    for name, u in UARTS.items():
        t += f"\t\t{name} {{\n\t\t\taddr = {u64(u['phys'])};\n\t\t\tintid = <{u['intid']}>;\n\t\t}};\n"
    t += "\t};\n\n"
    if c["vmm_console"] in UARTS:
        t += f'\tconsole {{\n\t\tuart = "{c["vmm_console"]}";\n\t}};\n\n'
    if c["gdb"] in UARTS:
        t += (f'\tgdb {{\n\t\tuart = "{c["gdb"]}";\n'
              f'\t\tvm = "{names[c["gdb_vm"]]}";\n\t}};\n\n')
    if c["bd"]["gic"] == "gicv3":
        t += "\tgic {\n\t\tversion = <3>;   /* a virtual GICv3: no GICV to map */\n\t};\n\n"
    else:
        t += f"\tgic {{\n\t\tgicv = {u64(c['bd']['gicv0'], c['bd']['gicv1'])};   /* GICV page 0, page 1 */\n\t}};\n\n"
    if c["bd"]["iommu"]:
        t += (f'\tiommu {{\n\t\ttype = "{c["bd"]["iommu"]["type"]}";\n'
              f"\t\tmmio = {u64(c['bd']['iommu']['phys'])};\n\t}};\n\n")
    t += "\tcpu-id-regs {\n"
    for n, v in c["bd"]["id_regs"]:
        t += f"\t\t{dt_name(n)} = {u64(v)};\n"
    t += "\t};\n\n"
    if c["vnets"]:
        t += "\tvnets {\n" + "".join(f"\t\t{n['name']} {{\n\t\t}};\n" for n in c["vnets"]) + "\t};\n\n"
    t += "\tvms {\n"
    for i, v in enumerate(c["vms"]):
        peers = [names[j] for j in range(len(names)) if v["vsock_peers"] >> j & 1]
        t += (f"\t\tvm{i} {{\n"
              f'\t\t\tvm-name = "{v["name"]}";\n'
              f'\t\t\tos = "{v["os"]}";\n'
              f"\t\t\tcpu = <{v['cpu']}>;\n"
              f"\t\t\tpriority = <{v['prio']}>;\n"
              f"\t\t\tbudget-ms = <{v['budget']}>;\n"
              f"\t\t\tram = {u64(v['phys'], v['size'])};   /* host-physical base, size */\n"
              f"\t\t\tram-gpa = {u64(v['gpa'])};\n"
              f"\t\t\timage = {u64(v['image_addr'], v['image_size'])};   /* where the loader puts it, max size */\n"
              f"\t\t\tvmm = {u64(c['image_addr'] + VMM_AREA_OFF + i * VMM_AREA, VMM_PROG_MAX)};\n"
              f"\t\t\trings = {u64(c['image_addr'] + VMM_AREA_OFF + (i + 1) * VMM_AREA - RING_AREA, RING_AREA)};\n"
              f'\t\t\tconsole = "{v["con_backend"]}";\n'
              f"\t\t\tconsole-gpa = {u64(v['con_gpa'])};\n"
              + ("\t\t\tconsole-prefix;\n" if v["con_prefix"] else "")
              + f"\t\t\tvirtio = {u64(v['virtio_gpa'])};\n"
              f"\t\t\tvirtio-irq = <{v['virtio_irq']}>;\n")
        if v["vsock_cid"]:
            t += f"\t\t\tvsock-cid = <{v['vsock_cid']}>;\n"
            if peers:
                t += "\t\t\tvsock-peers = " + ", ".join(f'"{p}"' for p in peers) + ";\n"
        for k, n in enumerate(v["vnics"]):
            t += (f"\t\t\tvnic{k} {{\n"
                  f'\t\t\t\tvnet = "{n["vnet"]}";\n'
                  f"\t\t\t\tmac = [{' '.join(f'{b:02x}' for b in n['mac_bytes'])}];\n"
                  f"\t\t\t\tmmio = {u64(n['gpa'])};\n"
                  f"\t\t\t\tirq = <{n['irq']}>;\n"
                  f"\t\t\t\tnet-rings = {u64(n['ring_phys'], n['ring_size'])};\n"
                  "\t\t\t};\n")
        for k, d in enumerate(v["devices"]):
            t += (f"\t\t\tdev{k} {{\n"
                  f'\t\t\t\tdev-name = "{d["name"]}";\n'
                  f"\t\t\t\tmmio = {u64(*[x for r in d['reg'] for x in r])};   /* base, size, ... */\n"
                  + (f"\t\t\t\tintids = <{' '.join(str(i) for i in d['intids'])}>;\n" if d["intids"] else "")
                  + (f"\t\t\t\tedge-intids = <{' '.join(str(i) for i in d['edge'])}>;   /* edge-triggered */\n"
                     if d["edge"] else "")
                  + ("\t\t\t\tdma;\n" if d["dma"] else "")
                  + (f"\t\t\t\tstream = <{d['stream'] | d['stream_mask'] << 16:#x} {d['smg']} {d['ctx']}>;   /* stream ID (mask in bits 31:16), SMMU group, context */\n"
                     if c["bd"]["iommu"] and d["stream"] is not None else "")
                  + "\t\t\t};\n")
        t += "\t\t};\n"
    t += "\t};\n};\n"
    return t


BOOT_PARAMS_MAGIC = 0x5250544F4F42424D       # "MBBOOTPR" (include/mobius/boot_params.h)
BOOT_PARAMS_SIZE = 0x400
BOOT_MAX_IMAGES = 8
BOOT_CMDLINE_MAX = 256


def boot_params(c):
    """The boot parameter block for this configuration (docs/boot-params.md)"""
    if len(c["vms"]) > BOOT_MAX_IMAGES:
        raise ConfigError(f"at most {BOOT_MAX_IMAGES} VMs")
    cmd = c["nova_cmdline"].encode()
    if len(cmd) >= BOOT_CMDLINE_MAX:
        raise ConfigError(f"nova.cmdline is longer than {BOOT_CMDLINE_MAX - 1} characters")
    early = UARTS[c["vmm_console"]]["phys"] if c["vmm_console"] in UARTS else 0
    images = b"".join(struct.pack("<QQ32s", v["image_addr"], v["image_size"], v["name"].encode()[:31])
                      for v in c["vms"])
    images += bytes(48 * (BOOT_MAX_IMAGES - len(c["vms"])))
    body = struct.pack("<QQII", c["nova_addr"], early, len(c["vms"]), 0) + images + cmd.ljust(BOOT_CMDLINE_MAX, bytes(1))
    used = 16 + len(body)
    block = struct.pack("<QII", BOOT_PARAMS_MAGIC, 1, used) + body
    return block.ljust(BOOT_PARAMS_SIZE, bytes(1))


def summary(c):
    print(f"novacfg: board={c['board']} ({c['bd']['description']})  soc={c['bd']['soc']} ({c['bd']['cpu']}, "
          f"{c['bd']['gic']})  NOVA@{c['nova_addr']:#x}  image@{c['image_addr']:#x}  VMs: {len(c['vms'])}")
    for v in c["vms"]:
        what = f"{v['os']} image {v['image']}" if v["image"] else f"linux kernel {v['kernel']}"
        print(f"novacfg: VM '{v['name']}': core {v['cpu']}, prio {v['prio']}, {what}, "
              f"RAM {v['size'] // MiB} MiB phys {v['phys']:#x} -> guest {v['gpa']:#x}, image@{v['image_addr']:#x}, "
              f"console {v['con_backend']} (vUART @ {v['con_gpa']:#x})" +
              (f", vsock CID {v['vsock_cid']}" if v["vsock_cid"] else "") +
              (f", devices {', '.join(d['name'] for d in v['devices'])}" if v["devices"] else ""))
    for cpu, vms in sorted(c["shared_cores"].items()):
        if len(vms) > 1:
            print(f"novacfg: core {cpu} is shared by {', '.join(vms)}: NOVA runs them by priority, "
                  "and VMs of the same priority take turns for their budget")


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    try:
        c = load(sys.argv[1])
        c["src"] = sys.argv[1]
    except (ConfigError, tomllib.TOMLDecodeError, OSError) as e:
        sys.exit(f"novacfg: {sys.argv[1]}: {e}")
    emit(c, sys.argv[2])
    summary(c)


if __name__ == "__main__":
    main()
