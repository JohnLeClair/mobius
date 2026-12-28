<!-- Copyright (c) 2026 John LeClair -->
# Möbius guest image format

What a guest image must look like for Möbius to load it, and the state a
guest starts in. This is part of the guest-side contract, together with
[`include/mobius/vplat_gicv2.h`](../include/mobius/vplat_gicv2.h) (the virtual
platform's devices) and [`include/mobius/vm_info.h`](../include/mobius/vm_info.h)
(the VM info block). A guest built against these runs in any Möbius VM with
the guest RAM it was built for, on any board with the same GIC generation.

The VMM reads it (its `struct guest_img_hdr`); it is written by
`tools/mkguestimg.py` (version 1) and `tools/mklinuximg.py` (version 2). All
fields are little-endian.

## 1. Version 1: one flat binary (FreeRTOS, bare metal)

A 128-byte header followed by the payload: the guest's flat binary
(`objcopy -O binary` of its ELF), which the VMM copies to the load address.

| Offset | Type | Field |
|---|---|---|
| 0x00 | char[8] | magic `MOBIUSVM` |
| 0x08 | u32 | header version: 1 |
| 0x0c | u32 | header size: 128 |
| 0x10 | u64 | payload size: bytes following the header |
| 0x18 | u64 | load address: guest-physical address the binary is linked at; must be the VM's guest RAM base |
| 0x20 | u64 | entry point (guest-physical), inside the payload |
| 0x28 | u64 | footprint: memory used from the load address, including `.bss` and stacks |
| 0x30 | u64 | guest RAM size the guest was built for |
| 0x38 | u64 | guest-physical address of the virtual UART it was built for |
| 0x40 | u32 | CRC-32 (zlib / IEEE 802.3) of the payload |
| 0x44 | u32 | CRC-32 of header bytes 0x00..0x43 |
| 0x48 | char[24] | image name, NUL-padded (shown in the VMM's log only) |
| 0x60 | | zero (reserved) up to 0x80 |

## 2. Version 2: sections (Linux)

A 256-byte header, the same as version 1 up to 0x5f, then:

| Offset | Type | Field |
|---|---|---|
| 0x08 | u32 | header version: 2 |
| 0x0c | u32 | header size: 256 |
| 0x18 | u64 | load address: the guest RAM base |
| 0x20 | u64 | entry point: the kernel |
| 0x28 | u64 | footprint: end of the highest section (or the kernel's `image_size`) minus the RAM base |
| 0x60 | u64 | x0 at entry: the device tree's guest-physical address |
| 0x68 | u32 | number of sections, 1..4 |
| 0x6c | u32 | reserved |
| 0x70 | 4 × {u64, u64, u64} | per section: offset in the payload, size, guest-physical address |
| 0xd0 | | zero up to 0xfb |
| 0xfc | u32 | CRC-32 of header bytes 0x48..0xfb |

Möbius builds version 2 images itself (`tools/mklinuximg.py`), because the
device tree describes the VM (CPUs, RAM, virtio, GIC), which only Möbius
knows. A Linux developer supplies the kernel `Image` and an initramfs.

## 3. What the VMM checks

Before copying anything, the VMM refuses the image (the VM stays off, with
the reason in its log) unless:

- the magic, version, header size and header CRC(s) are right;
- the load address equals the VM's guest RAM base (`memory.guest_base`);
- the RAM size equals the VM's (`memory.size`);
- the UART address equals the VM's virtual UART (`console.guest_addr`);
- the footprint fits the VM's RAM, and the header plus payload fit its image
  area (`vm.image_size`);
- version 1: the entry point lies inside the payload, and the footprint
  stays out of the **last 4 KiB of RAM** (the VM info block);
- version 2: every section lies inside the payload and guest RAM, and the
  entry point and x0 each lie inside a section;
- the payload CRC matches.

`tools/checkguestimg.py` makes the same checks at build time for a
prebuilt image (`vm.image` in the TOML), so a mismatch stops `make` instead
of showing up on the board.

## 4. How a guest starts

The VMM starts the VM's single vCPU:

- at **EL1h** (AArch64), with **D, A, I and F masked**;
- with the **MMU and caches off** (`SCTLR_EL1` at its reset value);
- at the header's **entry point**;
- with **x0** = the header's x0 (version 2: the device tree; version 1: 0);
- with **x1** = the guest-physical address of the **VM info block**
  (`struct mobius_vm_info`, in the last 4 KiB of guest RAM) for version 1
  images, 0 for version 2 (the arm64 Linux boot protocol);
- all other general-purpose registers 0.

The guest sees the devices of the virtual platform
([`vplat_gicv2.h`](../include/mobius/vplat_gicv2.h)): a Cadence-layout UART,
a GICv2 (emulated distributor, the core's GICV as CPU interface), a
virtio-mmio console and the EL1 virtual timer. PSCI 1.0 is available over
HVC and SMC. Other system registers are emulated or read as zero.

## 5. Building an image

**In the Möbius tree** (the current test guests): `make` builds and
packages each VM's guest from its TOML entry.

**Elsewhere**, with no Möbius configuration:

```bash
# link the guest at GUEST_RAM_BASE for GUEST_RAM_SIZE, leaving the last 4 KiB free
aarch64-none-elf-objcopy -O binary app.elf app.bin
tools/mkguestimg.py app.elf app.bin app.img --ram-size 16M [--name app] [--uart 0xff000000]
```

`--ram-size` is the RAM the binary was linked for; the name defaults to the
ELF's file name and the UART address to the virtual platform's. Point a VM's
`vm.image` at `app.img`: `make` checks it against that VM.

The older form, `tools/mkguestimg.py guest.elf guest.bin guest_config.h out.img`,
takes those values from a VM's generated `guest_config.h` (`make layout`
prints its path) and also checks the image area's size.
