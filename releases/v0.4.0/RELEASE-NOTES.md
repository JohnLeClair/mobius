<!-- Copyright (c) 2026 John LeClair -->
Möbius 0.4.0: the TI AM62x (BeaglePlay), a virtual GICv3, and QEMU's virt machine. Prebuilt Möbius for six boards, to use with `mobius-build` from this repository.

## Files (in this folder, `releases/v0.4.0/`)

| File | Board |
|---|---|
| `mobius-zcu102-0.4.0.tar.gz` | AMD Xilinx ZCU102; also runs in QEMU's ZCU102 model (`mobius-run-qemu`) |
| `mobius-rpi4b-0.4.0.tar.gz` | Raspberry Pi 4 Model B |
| `mobius-rpi5-0.4.0.tar.gz` | Raspberry Pi 5 |
| `mobius-beagleplay-0.4.0.tar.gz` | BeagleBoard.org BeaglePlay (TI AM625, GP) |
| `mobius-qemu-virt-0.4.0.tar.gz` | QEMU's virt machine with a GICv2 (`mobius-run-qemu`) |
| `mobius-qemu-virt-gicv3-0.4.0.tar.gz` | QEMU's virt machine with a GICv3 (`mobius-run-qemu`) |
| `SHA256SUMS` | the archives' SHA-256 values |

Each archive holds the boot shim and root task / VMM (`shim.bin`, and `shim-debug.bin` with the gdb stub), NOVA (`nova.img`), a `manifest.toml` with the SHA-256 of every file, and `LICENSES/`.

## New in 0.4.0

- **The TI AM62x, on the BeaglePlay** ([docs/boot-beagleplay.md](../../docs/boot-beagleplay.md)): Möbius boots from the board's own U-Boot (at EL2) on its eMMC; the image is loaded from the microSD card. The console is the debug UART (MAIN UART0, a 16550). Examples: `examples/beagleplay-two-vms.toml` (two FreeRTOS VMs) and `examples/beagleplay-two-linux.toml` (a FreeRTOS VM and two Linux VMs with vsock and a virtual network; the Linux guests from Buildroot's `beagleplay_defconfig`, [docs/linux-guest.md](../../docs/linux-guest.md)).
- **A virtual GICv3.** On a SoC whose interrupt controller is a GICv3 (the AM62x's GIC-500), the VMs get the GICv3 flavor of the Möbius virtual platform (`include/mobius/vplat_gicv3.h`): the VMM emulates the distributor and one redistributor per VM, and the guests use the ICC system registers. Linux VMs get an `arm,gic-v3` node and need nothing else. FreeRTOS images are built for this flavor: the example images are in `examples/images/gicv3/`. The configuration DTB's `/gic` has `version = <3>` ([docs/config-dtb.md](../../docs/config-dtb.md)). The shims' `features` list `vgicv3`; `mobius-build` wants it for such a board.
- **QEMU's virt machine as a board:** `qemu-virt` (GICv2: the same guest images as the ZCU102 and the Raspberry Pis) and `qemu-virt-gicv3` (the virtual GICv3: the same guest images as the BeaglePlay), in any standard QEMU. Examples: `examples/qemu-virt-two-vms.toml`, `examples/qemu-virt-gicv3-two-vms.toml`, with `mobius-run-qemu`. A board's `qemu.args` gives QEMU's other options (here `-cpu cortex-a53 -smp 4`).
- A board can set the guests' GIC (`gic` in its `[board]` table) over its SoC's.

## Try it in QEMU

```bash
sudo apt install qemu-system-arm device-tree-compiler u-boot-tools
git clone https://github.com/JohnLeClair/Mobius.git && cd Mobius
./mobius-build --config examples/qemu-virt-gicv3-two-vms.toml --release releases/v0.4.0/mobius-qemu-virt-gicv3-0.4.0.tar.gz
./mobius-run-qemu examples/qemu-virt-gicv3-two-vms.itb
```

## Notes

- **License.** The Möbius binaries are for evaluation: you may use, copy and share them to try out and evaluate Möbius; all other rights reserved; provided as is, without warranty. NOVA is GPL-2.0: its source is [JohnLeClair/NOVA](https://github.com/JohnLeClair/NOVA) at the commit in each archive's `manifest.toml`. libfdt is BSD-2-Clause. Details in each archive's `LICENSES/README.txt`.
- **Testing.** These archives were tested in QEMU with `mobius-build`: on the ZCU102 model, the console tests, the gdb stub test, a Linux VM to its shell and two VMs sharing a core. The BeaglePlay ran with images built from the Möbius sources of this release (two FreeRTOS VMs; a Linux VM; two Linux VMs pinging each other and talking over vsock); the archives themselves have not run on the boards yet, so their manifests say `hardware_tested = false` and `mobius-build` prints a note.
- **Not on the AM62x yet:** device pass-through (its catalog), the SD card, sharing a core (untried), and HS parts (signed images).
- **Reproducible.** The same Möbius commit gives byte-identical archives (the commit is in each `manifest.toml`).
