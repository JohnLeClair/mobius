<!-- Copyright (c) 2026 John LeClair -->
# The Möbius configuration DTB

The configuration DTB is the system's configuration (its VMs, UARTs, GIC
and guest ID registers) as a flattened device tree: the same binary format
U-Boot and Linux use ([Devicetree Specification](https://www.devicetree.org/specifications/)).
`tools/novacfg.py` writes its source, `gen/config.dts`, from the TOML
configuration; `dtc` makes `config.dtb` from it. The root task reads it at
boot, with libfdt.

**The root task depends on it:** everything it knows about the VMs, the
UARTs, the GIC and the guest ID registers comes from it, so the same root
task and VMM run every configuration of a board.
It checks every value before using it; with a missing or bad DTB it stops
with a message, and no VM starts.

## Where it is

`config.dtb` is loaded at **`boot.image_addr` + 8 MiB** (for example
0x1080_0000 on the ZCU102 configurations), in the 16 MiB reserved for the
boot image, between `mobius.bin` (below 8 MiB) and the VMMs' areas (from
9 MiB). It may be at most 64 KiB. (NOVA's part, `nova.img`, follows at
8.5 MiB: [boot-params.md](boot-params.md).)

The root task finds it without knowing the configuration: `boot.image_addr`
is 2 MiB aligned, and the root task is inside the boot image's first
2 MiB, so the DTB is at (where NOVA says the root task is, rounded down to
2 MiB) + 8 MiB.

- **FIT:** `mobius.itb` holds it as the loadable `config`, so `bootm` puts
  it there with the guest images.
- **QEMU:** `make qemu` and the tests load it with `-device loader`.
- **Separate files:** `make bootbin` copies it to `sd/config.dtb`; load it
  at that address (`fatload mmc 0 <addr> config.dtb`).

The address doesn't come from U-Boot's `x0` (the FIT's `fdt` part): QEMU
starts Möbius with `x0 = 0`, and U-Boot edits that tree for the board
before starting the kernel. A fixed address works the same everywhere.

What the root task logs:

| Log line | Meaning |
|---|---|
| `config DTB at 0x...: N VM(s), N UART(s), N ID register(s)` | read and checked; the VMs start |
| `FATAL: configuration DTB at 0x...: not a device tree (FDT_ERR_BADMAGIC)` | nothing loaded there (an older `mobius.itb`, or a missing file) |
| `FATAL: ...: not a 'mobius,config-v1' tree` | a device tree of another kind, or a future format version |
| `FATAL: ...: it is for board 'rpi5', but this Mobius is built for 'zcu102'` | the DTB of another board |
| `FATAL: ...: vm0: no 'os'` (and similar) | a broken tree: missing or wrong-sized values |
| `FATAL: ...: VM 'a' RAM [...) overlaps VM 'b' RAM` (and similar) | values that can't work together (see below) |

These messages go to the board's first UART (on these boards, the usual
console): the console UART itself comes from the DTB.

What the root task checks, besides the format: the board; cores in range
(several VMs may share one);
priority 1..126 and budget 1..65535 ms; RAM 2 MiB aligned, at least 2 MiB
and below 4 GiB; image, VMM and ring areas 4 KiB aligned (the rings at most
64 KiB); console and virtio pages aligned, virtio interrupt 32..95; guest
RAM not covering the virtual devices; every VM on the serialized console;
vsock CIDs 3..0xfffffffe and unique, peers that have vsock; and in host
memory, no overlap between any VM's areas, NOVA, the root task and the DTB.
It can't check that the areas are inside the board's RAM: `novacfg.py`
does, at build time.

## Format, version 1

Rules:
- The root node's `compatible` names the format: `"mobius,config-v1"`. A
  reader refuses any other value.
- New properties may be added in later versions of the tools; a reader
  ignores properties and nodes it doesn't know. The meaning of an existing
  property never changes: a change that would break older readers gets a
  new `compatible` (`"mobius,config-v2"`).
- Addresses and sizes are 64-bit values (`/bits/ 64 <...>`), host-physical
  unless the name says `-gpa` (guest-physical). Other numbers are 32-bit
  cells. Strings are single NUL-terminated strings, at most 31 characters.
- Standard device tree property names (`reg`, `interrupts`, `name`,
  `phys`, ...) are not used: their rules are for hardware descriptions.

### Root node

| Property | Type | Meaning |
|---|---|---|
| `compatible` | string | `"mobius,config-v1"` |
| `mobius,board` | string | the board (`platform.board`), e.g. `"rpi5"` |

### `/uarts`

One subnode per UART of the board, named after it (`uart0`, `uart10`, ...):

| Property | Type | Meaning |
|---|---|---|
| `addr` | 64-bit | its registers' physical address |
| `intid` | 32-bit | its interrupt (GIC INTID) |

### `/console` (absent if `vmm.console = "none"`)

| Property | Type | Meaning |
|---|---|---|
| `uart` | string | the UART of the serialized console (`vmm.console`); must be in `/uarts` |

### `/gdb` (only if `debug.gdb` is set)

| Property | Type | Meaning |
|---|---|---|
| `uart` | string | the gdb stub's UART; must be in `/uarts` |
| `vm` | string | the VM gdb starts with; must be in `/vms` |

### `/gic`

| Property | Type | Meaning |
|---|---|---|
| `version` | u32 | (optional, from 0.4.0) the guests' GIC: `2` (the default) or `3`, a virtual GICv3 emulated by the VMM (distributor and one redistributor per VM, at the virtual platform's addresses: `include/mobius/vplat_gicv3.h`) |
| `gicv` | 2 × 64-bit | GICv2 only: the GIC virtual CPU interface, page 0 and page 1, mapped as each guest's GICC |

### `/iommu` (only if the SoC has one: `[iommu]` in its `soc.toml`)

| Property | Type | Meaning |
|---|---|---|
| `type` | string | `"smmu-v2"` (an Arm SMMU-500 or the like, which NOVA drives) |
| `mmio` | 64-bit | its registers, physical |

### `/cpu-id-regs`

The CPU ID registers a guest reads (`[cpu.id_regs]` of the SoC and board),
one 64-bit property each, named in lower case with `-`:
`id-aa64pfr0-el1`, `id-aa64pfr1-el1`, `id-aa64dfr0-el1`, `id-aa64dfr1-el1`,
`id-aa64afr0-el1`, `id-aa64afr1-el1`, `id-aa64isar0-el1`,
`id-aa64isar1-el1`, `id-aa64mmfr0-el1`, `id-aa64mmfr1-el1`,
`id-aa64mmfr2-el1`. Registers not listed read as 0. A reader ignores names
it doesn't know.

### `/vms`

One subnode per VM, in configuration order (`vm0`, `vm1`, ...; the node
names carry no meaning):

| Property | Type | Meaning |
|---|---|---|
| `vm-name` | string | the VM's name (`vm.name`), unique |
| `os` | string | `"freertos"`, `"linux"`, `"standalone"`, ... (`vm.os`) |
| `cpu` | 32-bit | its physical core (`vm.cpu`) |
| `priority` | 32-bit | NOVA priority (`vm.priority`) |
| `budget-ms` | 32-bit | NOVA time budget in ms (`vm.budget_ms`) |
| `ram` | 2 × 64-bit | its RAM: base, size (`vm.memory.phys_base`, `size`) |
| `ram-gpa` | 64-bit | where the guest sees its RAM (`vm.memory.guest_base`) |
| `image` | 2 × 64-bit | where its image file is loaded, and the largest it may be (`vm.image_addr`, `image_size`) |
| `vmm` | 2 × 64-bit | its VMM's private memory area: base, size |
| `rings` | 2 × 64-bit | its console rings: base, size |
| `console` | string | its console UART (`vm.console.backend`); must be in `/uarts` |
| `console-gpa` | 64-bit | its virtual UART, guest-physical (`vm.console.guest_addr`) |
| `console-prefix` | empty | present: its console lines get a `[name]` prefix |
| `virtio` | 64-bit | its virtio-console device, guest-physical |
| `virtio-irq` | 32-bit | that device's interrupt (INTID) |
| `vsock-cid` | 32-bit | optional: its vsock address; absent: no vsock device |
| `vsock-peers` | string list | optional: the VMs it may talk to over vsock |

A VM's **network adapters** ([virtio-net-plan.md](virtio-net-plan.md)) are
subnodes of its node, after its properties: `vnic0`, `vnic1` (at most 2):

| Property | Type | Meaning |
|---|---|---|
| `vnet` | string | the virtual network it is on; must be in `/vnets` |
| `mac` | 6 bytes | its MAC address: unicast, unique |
| `mmio` | 64-bit | its virtio-mmio page, guest-physical |
| `irq` | 32-bit | its interrupt (INTID) |
| `net-rings` | 2 × 64-bit | its net ring area: base, size (shared with the root task) |

The **devices it owns** (pass-through, [passthrough.md](passthrough.md))
are subnodes too, after the network adapters: `dev0`, `dev1`, ... (at most 8).
Each is mapped into the VM at its own address:

| Property | Type | Meaning |
|---|---|---|
| `dev-name` | string | its name in the board's catalog (`[device.<name>]`) |
| `mmio` | 2 × 64-bit, 1-4 times | its register ranges: base, size (whole 4 KiB pages, in NOVA's 40-bit guest address space) |
| `intids` | 32-bit, 0-80 times | optional: its interrupts (SPI INTIDs) |
| `edge-intids` | 32-bit, 0-80 times | optional: those of `intids` that are edge-triggered (e.g. an MSI controller's outputs); the others are level-triggered |
| `dma` | empty | present: the device does DMA. Without a stream, the VM's RAM is identity mapped |
| `stream` | 3 × 32-bit | optional (only with `/iommu`): its stream ID, the SMMU stream match group it takes, and its VM's context bank. The VMM puts the device in the VM's DMA space |

### `/vnets` (only if there are virtual networks)

One empty subnode per virtual network (`[[vnet]]`), named after it
(`lan0`, ...). Later properties: an uplink VM, the MTU.

`vmm` and `rings` are laid out by `novacfg.py` (inside the boot image's
reserve); they are in the DTB so that the binary needn't know that layout.

## Example

From `config/rpi5-two-linux.toml` (shortened):

```dts
/dts-v1/;
/ {
	compatible = "mobius,config-v1";
	mobius,board = "rpi5";

	uarts {
		uart10 {
			addr = /bits/ 64 <0x107d001000>;
			intid = <153>;
		};
	};

	console {
		uart = "uart10";
	};

	gic {
		gicv = /bits/ 64 <0x107fffe000 0x107ffff000>;
	};

	cpu-id-regs {
		id-aa64pfr0-el1 = /bits/ 64 <0x11>;
		id-aa64isar0-el1 = /bits/ 64 <0x10000>;
		id-aa64mmfr0-el1 = /bits/ 64 <0x1122>;
	};

	vms {
		vm1 {
			vm-name = "linux0";
			os = "linux";
			cpu = <2>;
			priority = <64>;
			budget-ms = <10>;
			ram = /bits/ 64 <0x58000000 0x10000000>;
			ram-gpa = /bits/ 64 <0x40000000>;
			image = /bits/ 64 <0xa000000 0x2000000>;
			vmm = /bits/ 64 <0x8a00000 0xf0000>;
			rings = /bits/ 64 <0x8af0000 0x10000>;
			console = "uart10";
			console-gpa = /bits/ 64 <0xff000000>;
			console-prefix;
			virtio = /bits/ 64 <0xa0000000>;
			virtio-irq = <80>;
			vsock-cid = <3>;
			vsock-peers = "linux1";
		};
	};
};
```

To look at a built one: `fdtdump build/config.dtb`, or
`dtc -I dtb -O dts build/config.dtb`.
