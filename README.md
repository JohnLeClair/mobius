<!-- Copyright (c) 2026 John LeClair -->
<p align="center"><img src="docs/images/mobius-banner.svg" alt="Möbius" width="900"></p>

# Möbius SDK

Möbius is a hypervisor for Arm boards, built on the
[NOVA microhypervisor](https://github.com/udosteinberg/NOVA). It splits a
board into isolated virtual machines, each on a CPU core (VMs may share
one): FreeRTOS, bare-metal and Linux guests run side by side, each with its
own VMM, a shared serial console, and optional industry-standard virtual
networks and virtual sockets (vsock) to communicate between VMs.

<p align="center"><img src="docs/images/mobius-stack.svg" alt="The Möbius stack: guest VMs on top, Möbius Vanguard below them, one VMM per VM and the root task, the NOVA microhypervisor, the board" width="860"></p>

Each VM has its own VMM, and the VMMs and the root task run unprivileged,
on top of NOVA: only NOVA runs at EL2. **Möbius Vanguard**, the security
layer planned between the guests and Möbius, guards what runs inside each
VM from below: verified boot, guest code integrity, a guard on the
registers that control memory protection, a policy on which VMs may talk,
and an audit log with responses. Its features are in
[ROADMAP.md](ROADMAP.md#möbius-vanguard).

This repository is the **Möbius SDK**: what you need to build a boot image
for your board from **your own guest OS images** and a TOML configuration,
using prebuilt Möbius binaries. It contains no Möbius hypervisor source code.

**Status: release 0.4.0** (2027-01-01): release archives for the ZCU102, the
Raspberry Pi 4B, the Raspberry Pi 5, the **BeaglePlay** (TI AM625) and QEMU's
virt machine, in this repository: [`releases/v0.4.0/`](releases/v0.4.0/)
(with `SHA256SUMS` and the [release notes](releases/v0.4.0/RELEASE-NOTES.md)).
New in 0.4.0: the **TI AM62x**, first on the BeaglePlay
([docs/boot-beagleplay.md](docs/boot-beagleplay.md)), with a **virtual
GICv3** for its VMs; and QEMU's generic **virt** machine as a board, with a
GICv2 or a GICv3. The Möbius binaries are for **evaluation**: you may use,
copy and share them to try out and evaluate Möbius (their
`LICENSES/README.txt`). Earlier releases are still in
[`releases/`](releases/). The Docker image will follow.

## Quick start: two VMs in QEMU, no board needed

```bash
sudo apt install qemu-system-arm device-tree-compiler u-boot-tools
git clone https://github.com/JohnLeClair/Mobius.git && cd Mobius
./mobius-build --config examples/zcu102-two-vms.toml --release releases/v0.4.0/mobius-zcu102-0.4.0.tar.gz
./mobius-run-qemu examples/zcu102-two-vms.itb
```

QEMU runs the ZCU102 image in its own model of the board. You get the Möbius
console menu: type `0` and Enter for freertos0, a shell with demo tasks
(try `help`, `tasks`, `cpu`), or `1` for freertos1, a sensor sampler and
reporter. `Ctrl-]` then a VM's number switches VM, `Ctrl-] ?` shows the
console's keys, and `Ctrl-A x` quits QEMU.

The two guests are the example images in `examples/images/`
([their license](examples/images/LICENSE.txt)). They are built for the
Möbius virtual platform, so the same two images run on every board:
`examples/` has the same system for the ZCU102, the Raspberry Pi 4B and
the Raspberry Pi 5. The BeaglePlay (TI AM625, from the next release) has a
GICv3, and its VMs get the GICv3 flavor of the virtual platform: the same
two applications, built for it, are in `examples/images/gicv3/`
([docs/boot-beagleplay.md](docs/boot-beagleplay.md)).

### With Linux: two Linux VMs on a virtual network

Mobius doesn't ship Linux images: you build a kernel and an initramfs with
Buildroot, from your board's stock defconfig, following
**[docs/linux-guest.md](docs/linux-guest.md)**. It lists the packages to
install, and the kernel options and Buildroot settings to add in
`menuconfig`. Copy the two files to `examples/images/linux/`, then:

```bash
./mobius-build --config examples/zcu102-two-linux.toml --release releases/v0.4.0/mobius-zcu102-0.4.0.tar.gz
./mobius-run-qemu examples/zcu102-two-linux.itb
```

freertos0 as above, plus linux0 and linux1, on a virtual network, `lan0`:
linux0 is 10.0.0.2, linux1 10.0.0.3. At the menu, `1` and Enter goes to
linux0 (log in as `root`, `Ctrl-]` `2` for linux1); QEMU boots them in
about a minute. Then try:

```
linux0# ping 10.0.0.3
linux1# socat -u VSOCK-LISTEN:5000,fork STDOUT      # virtual sockets, then:
linux0# echo hello | socat - VSOCK-CONNECT:4:5000
```

`Ctrl-]` `n` shows each network adapter's traffic.
`examples/rpi4b-two-linux.toml` and `examples/rpi5-two-linux.toml` are the
same system on the Raspberry Pis, `examples/beagleplay-two-linux.toml` on the
BeaglePlay.

### Sharing a core

Several VMs may have the same `cpu`, so a board can run more VMs than it
has cores. `examples/<board>-shared-core.toml` puts freertos0 and freertos1
on core 1 (from release 0.3.0):

```bash
./mobius-build --config examples/zcu102-shared-core.toml --release releases/v0.4.0/mobius-zcu102-0.4.0.tar.gz
./mobius-run-qemu examples/zcu102-shared-core.itb
```

NOVA runs the VMs on a core by `priority`. VMs of the same priority take
turns, each for its `budget_ms`, and a VM that waits (an idle FreeRTOS or
Linux) gives the core to the others at once. A higher-priority VM that
never waits keeps the core. What a VM notices is that its timer interrupts
can be late, by up to the budgets of the other ready VMs on the core; with
mostly idle VMs that is small. To keep one VM's timer on time next to a busy
VM, give the busy VM a budget shorter than the other's tick period, or the
VM that must stay on time a higher priority.

## A real-world example

[**Using Möbius: A Real-World Example**](docs/Using-Mobius-A-Real-World-Example.pdf) (PDF): a
secure flight-software platform on one Raspberry Pi 4B. A firewall VM on the
radio link, NASA cFS behind it, and a FreeRTOS sensor VM, each on its own
core. It explains why that design saves size, weight, power and cost and
keeps the parts apart, then builds it step by step: the project folder, the
configuration file, the root file systems with Buildroot, cFS with the
Buildroot SDK, and the connection to OpenC3 COSMOS. The Raspberry Pi 4B is a
learning platform, not a secure one: it has no IOMMU (SMMU) to keep devices
to their own VM's memory. For secure systems, use a board that has one, such
as the Xilinx Zynq UltraScale+ based ZCU102.

## Your own project

Put your configuration and your guest images in a folder of your own:

```
my-project/
  my-system.toml      board, VMs, and image = "freertos0.img" (paths are from this folder)
  freertos0.img
  linux/Image  linux/rootfs.cpio.gz
```

```bash
/path/to/Mobius/mobius-build --config my-project/my-system.toml --release mobius-<board>-<version>.tar.gz
/path/to/Mobius/mobius-run-qemu my-project/my-system.itb          # the ZCU102, in QEMU
```

`mobius-build` writes `my-project/my-system.itb`. For a board, add the
board's device tree (`--fdt <board.dtb>`, from your U-Boot build), copy the
image to the boot medium, and `bootm` it at `boot.fit_addr`. The SD card:
- **ZCU102:** [docs/boot-zcu102.md](docs/boot-zcu102.md). The SDK has a
  ready-made `BOOT.BIN` (`examples/images/zcu102/`), so the card needs only
  `BOOT.BIN`, `boot.scr` and the image; or make your own with Vitis or
  PetaLinux.
- **Raspberry Pi 4B or 5:** [docs/boot-raspberry-pi.md](docs/boot-raspberry-pi.md):
  U-Boot from Buildroot, `config.txt`, `boot.scr` and the image.

## How it works

`mobius-build` needs:
- a **release archive** for your board, `mobius-<board>-<version>.tar.gz`:
  the prebuilt Möbius binaries, NOVA and a manifest (`manifest.toml`) that
  says what they are and holds the SHA-256 of every file;
- a **configuration** (TOML): your board, your VMs (core, RAM, console,
  vsock) and **where your OS images are**. Examples are in `examples/`;
- **your OS images**, built with your own tools: a Möbius guest image
  ([docs/guest-image-format.md](docs/guest-image-format.md)) for FreeRTOS or
  bare metal, or an arm64 Linux kernel `Image` and an initramfs
  ([docs/linux-guest.md](docs/linux-guest.md) builds them with Buildroot);
- for a board, the **board's device tree** (`.dtb`) from your U-Boot build:
  U-Boot's `bootm` wants one in the image (Möbius doesn't use it). Images
  for QEMU don't need it;
- Python 3, `dtc` and `mkimage` (Ubuntu: `sudo apt install
  device-tree-compiler u-boot-tools`); for `mobius-run-qemu`, QEMU (`sudo
  apt install qemu-system-arm`: standard QEMU, no vendor tools).

Then:

```bash
export IMAGES=/path/to/your/images          # the examples use $IMAGES/...
./mobius-build --config examples/zcu102-two-vms.toml \
               --release mobius-zcu102-0.4.0.tar.gz \
               --fdt system.dtb --out my-system.itb
```

`mobius-build`:
1. checks the release: every file against its SHA-256, that it is for the
   configuration's board, and that it reads the formats this tool writes;
2. checks the configuration, and that the release's binaries support
   everything it uses (the debug binary, with the gdb stub, when the
   configuration sets `debug.gdb`);
3. writes the configuration DTB ([docs/config-dtb.md](docs/config-dtb.md))
   and the boot parameter block ([docs/boot-params.md](docs/boot-params.md)),
   and checks each OS image against its VM; it packs each Linux VM with a
   device tree it writes for the VM;
4. packs everything into one U-Boot FIT image, under the name you chose,
   and prints how to boot it.

Copy the image and your board's boot files to the boot medium (SD card)
and, at the U-Boot prompt, load it at `boot.fit_addr` and `bootm` it, for
example `fatload mmc 0 0x20000000 my-system.itb; bootm 0x20000000`.

## Boards

Möbius runs today on:

| Board | SoC | Guests run |
|---|---|---|
| AMD Xilinx ZCU102 | Zynq UltraScale+ MPSoC (4x Cortex-A53) | FreeRTOS, bare metal, Linux |
| Raspberry Pi 4 Model B | Broadcom BCM2711 (4x Cortex-A72) | FreeRTOS, Linux |
| Raspberry Pi 5 | Broadcom BCM2712 (4x Cortex-A76) | FreeRTOS, Linux |
| BeaglePlay | TI AM625 (4x Cortex-A53) | FreeRTOS, Linux |
| QEMU virt machine | (GICv2 or GICv3) | FreeRTOS, Linux |

What comes next (using all of the RAM, more pass-through) is in
[ROADMAP.md](ROADMAP.md), with a chart of what is done on each board.

## What is in this repository

- `mobius-build`: the tool. `mobius-run-qemu`: runs an image in QEMU.
  `tools/`: what they use.
- `board/`, `soc/`: the boards and SoCs Möbius supports (their UARTs, RAM,
  GIC, guest ID registers).
- `include/mobius/`: the guest-side contract (the virtual platform's
  devices, the VM info block) and the boot parameter block.
- `docs/`: the formats (guest images, the configuration DTB, the boot
  parameter block), how to build a Linux guest, device pass-through
  (`docs/passthrough.md`), how to boot each board, and **Using Möbius: A
  Real-World Example** ([`docs/Using-Mobius-A-Real-World-Example.pdf`](docs/Using-Mobius-A-Real-World-Example.pdf)):
  a firewall VM, NASA cFS and a FreeRTOS sensor VM on one Raspberry Pi 4B,
  connected to OpenC3 COSMOS.
- `examples/`: configurations to start from, two example FreeRTOS guest
  images, a ZCU102 `BOOT.BIN` (`examples/images/zcu102/`), the kernel and
  Buildroot settings for Linux guests (`examples/linux/`), and the U-Boot
  settings for the Raspberry Pis (`examples/boot/`).
- `NOVA/`: the NOVA microhypervisor, as a submodule. It is our fork
  ([JohnLeClair/NOVA](https://github.com/JohnLeClair/NOVA), branch
  `mobius-rpi5`) of NOVA with board files added (for example the BCM2712).
  Each Möbius release names the NOVA commit its binaries were built from.

Get it with:

```bash
git clone --recursive https://github.com/JohnLeClair/Mobius.git
```

(or `git submodule update --init` in an existing clone).

## Licenses

- **NOVA** is free software under the GNU General Public License version 2
  (see `NOVA/`). Its source is here and on the fork named above.
- **The Möbius binaries** (boot shim, root task, VMM) will be shipped
  prebuilt, under their own license; their source is not public.
- **The SDK tool**: its license will be stated here with the first release.
