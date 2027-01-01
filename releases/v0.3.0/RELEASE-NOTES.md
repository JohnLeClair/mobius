<!-- Copyright (c) 2026 John LeClair -->
Möbius 0.3.0: RP1 on the Raspberry Pi 5, your FPGA IP on the ZCU102, and sharing a core. Prebuilt Möbius for three boards, to use with `mobius-build` from this repository.

## Files (in this folder, `releases/v0.3.0/`)

| File | Board |
|---|---|
| `mobius-zcu102-0.3.0.tar.gz` | AMD Xilinx ZCU102; also runs in QEMU's ZCU102 model (`mobius-run-qemu`) |
| `mobius-rpi4b-0.3.0.tar.gz` | Raspberry Pi 4 Model B |
| `mobius-rpi5-0.3.0.tar.gz` | Raspberry Pi 5 |
| `SHA256SUMS` | the archives' SHA-256 values |

Each archive holds the boot shim and root task / VMM (`shim.bin`, and `shim-debug.bin` with the gdb stub), NOVA (`nova.img`), a `manifest.toml` with the SHA-256 of every file, and `LICENSES/`.

## New in 0.3.0

- **RP1 on the Raspberry Pi 5** ([docs/passthrough.md](../../docs/passthrough.md), "The Raspberry Pi 5's RP1"): a Linux VM owns the RP1 chip, behind PCIe: the Ethernet, the USB ports, and the 40-pin header's GPIO, UART0, I2C1 and SPI0. Linux's own PCIe and RP1 drivers run it. RP1 does DMA without an IOMMU, so that VM's RAM is identity mapped and the VM is trusted as much as Möbius. The Pi 5's `config.txt` needs `pciex4_reset=0` ([docs/boot-raspberry-pi.md](../../docs/boot-raspberry-pi.md)). Example: `examples/rpi5-rp1.toml`.
- **Your IP in the ZynqMP's PL (FPGA)** ([docs/passthrough.md](../../docs/passthrough.md), "Your IP in the ZynqMP's PL"): a configuration describes its hardware design's IP in its own `[device.<name>]` tables; a VM owns its registers, its PL-to-PS interrupts and, through the SMMU, its DMA. `mobius-build` checks the IP is in the PL's windows and interrupts. **A PL DMA master must make non-secure accesses** (AxPROT[1] = 1): the SMMU doesn't check secure ones. A test design for Vivado is in `board/zcu102/pl/` (an AXI GPIO, and an AXI CDMA behind `axi_nonsecure.v`). Example: `examples/zcu102-pl.toml`.
- **Sharing a core** ([README](../../README.md), "Sharing a core"): several VMs may have the same `cpu`. NOVA runs them by `priority`, and VMs of the same priority take turns, each for its `budget_ms`. Examples: `examples/<board>-shared-core.toml`.
- **Edge-triggered interrupts for passed-through devices** (`edge_interrupts` in a catalog entry; RP1 uses 64 of them), and up to 80 interrupts per device. The shims' `features` list `edge-interrupts`; `mobius-build` wants it for a configuration that uses them.
- **Stream masks** (`stream_mask`) for DMA masters whose AXI ID bits are part of their SMMU stream ID.
- **A device's own device tree source** (`dts_files` in a catalog entry): for a device that isn't one simple node, such as RP1. A VM's `dts` for such a device holds `&label { ... };` blocks, e.g. an spidev on `&rp1_spi0`.
- **Linux's own breakpoints:** a Linux VM's `WARN()` (a BRK instruction) with no debugger attached now goes to Linux's own handler, which prints its warning and carries on, as on a board without a hypervisor. Before, it stopped the VM. A FreeRTOS or bare-metal VM still stops, with a clear message.
- The SD card controllers (`sd1` on the ZCU102, `emmc2` on the Pi 4B, `sdio1` on the Pi 5) are in the catalogs; the guide for a Linux VM's root file system on the SD card follows.

## Try it in QEMU

```bash
sudo apt install qemu-system-arm device-tree-compiler u-boot-tools
git clone https://github.com/JohnLeClair/Mobius.git && cd Mobius
./mobius-build --config examples/zcu102-two-vms.toml --release releases/v0.3.0/mobius-zcu102-0.3.0.tar.gz
./mobius-run-qemu examples/zcu102-two-vms.itb
```

## Notes

- **License.** The Möbius binaries are for evaluation: you may use, copy and share them to try out and evaluate Möbius; all other rights reserved; provided as is, without warranty. NOVA is GPL-2.0: its source is [JohnLeClair/NOVA](https://github.com/JohnLeClair/NOVA) at the commit in each archive's `manifest.toml`. libfdt is BSD-2-Clause. Details in each archive's `LICENSES/README.txt`.
- **Testing.** These archives were tested in QEMU (ZCU102 model) with `mobius-build`: the console tests, the gdb stub test, a Linux VM to its shell, and two VMs sharing a core. RP1 ran on the Raspberry Pi 5 (Ethernet, USB 2, GPIO, I2C1, SPI0) and the PL test design on the ZCU102 (GPIO and its interrupt, DMA through the SMMU, a blocked copy outside the VM's RAM), with images built from the Möbius sources of this release; the archives themselves have not run on the boards yet, so their manifests say `hardware_tested = false` and `mobius-build` prints a note.
- **Not tried yet:** RP1's UART0 on the header and a USB 3 device on the Pi 5.
- **Reproducible.** The same Möbius commit gives byte-identical archives (the commit is in each `manifest.toml`).
