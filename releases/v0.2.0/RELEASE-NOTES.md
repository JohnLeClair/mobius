<!-- Copyright (c) 2026 John LeClair -->
Möbius 0.2.0: device pass-through. Prebuilt Möbius for three boards, to use with `mobius-build` from this repository.

## Files (in this folder, `releases/v0.2.0/`)

| File | Board |
|---|---|
| `mobius-zcu102-0.2.0.tar.gz` | AMD Xilinx ZCU102; also runs in QEMU's ZCU102 model (`mobius-run-qemu`) |
| `mobius-rpi4b-0.2.0.tar.gz` | Raspberry Pi 4 Model B |
| `mobius-rpi5-0.2.0.tar.gz` | Raspberry Pi 5 |
| `SHA256SUMS` | the archives' SHA-256 values |

Each archive holds the boot shim and root task / VMM (`shim.bin`, and `shim-debug.bin` with the gdb stub), NOVA (`nova.img`), a `manifest.toml` with the SHA-256 of every file, and `LICENSES/`.

## New in 0.2.0

- **Device pass-through** ([docs/passthrough.md](../../docs/passthrough.md)): a VM owns one of the board's devices (`devices = [...]` in its `[[vm]]` table). Its registers are mapped into the VM, its interrupts go to the VM's core, and Linux's own driver runs it.
  - ZCU102: PS GPIO, I2C0, I2C1, SPI0, SPI1, and the Ethernet controller GEM3. The SMMU confines GEM3's DMA to its VM's RAM.
  - Raspberry Pi 4B: GPIO, I2C0, I2C1, SPI0, and the Ethernet controller GENET (DMA without an IOMMU: identity-mapped RAM, a trusted VM).
  - Child nodes for a device's bus (an SPI flash, an I2C sensor, an Ethernet PHY): `dts` in the VM's `devices` entry.
- **A gateway to the board's network:** a Linux VM that owns the Ethernet controller forwards for the VMs on its virtual network (routing and NAT are set in Linux). Examples: `examples/zcu102-gateway.toml`, `examples/rpi4b-gateway.toml`; and `examples/rpi4b-io.toml` for GPIO, I2C and SPI.
- **A fix for Linux VMs:** a VM's virtual timer interrupt could stay stuck after a passed-through device's interrupt came close to it; the VM's timer then stopped and Linux hung. The VMM now notices and recovers (it logs "its timer interrupt was stuck ... queued it again").
- The shims' `features` list `passthrough`; `mobius-build` wants it for a configuration with `devices`.

## Try it in QEMU

```bash
sudo apt install qemu-system-arm device-tree-compiler u-boot-tools
git clone https://github.com/JohnLeClair/Mobius.git && cd Mobius
./mobius-build --config examples/zcu102-two-vms.toml --release releases/v0.2.0/mobius-zcu102-0.2.0.tar.gz
./mobius-run-qemu examples/zcu102-two-vms.itb
```

## Notes

- **Licence.** The Möbius binaries are for evaluation: you may use, copy and share them to try out and evaluate Möbius; all other rights reserved; provided as is, without warranty. NOVA is GPL-2.0: its source is [JohnLeClair/NOVA](https://github.com/JohnLeClair/NOVA) at the commit in each archive's `manifest.toml`. libfdt is BSD-2-Clause. Details in each archive's `LICENSES/README.txt`.
- **Testing.** These archives were tested in QEMU (ZCU102 model) with `mobius-build`: the console tests, the gdb stub test, and a Linux VM to its shell. Pass-through ran on the ZCU102 and the Raspberry Pi 4B with images built from the Möbius sources of this release (the devices and the gateways in docs/passthrough.md); the archives themselves have not run on the boards yet, so their manifests say `hardware_tested = false` and `mobius-build` prints a note. More board testing follows.
- **Raspberry Pi 5:** no pass-through yet. Its GPIO, I2C, SPI and Ethernet are in the RP1 chip, behind PCIe.
- **Reproducible.** The same Möbius commit gives byte-identical archives (the commit is in each `manifest.toml`).
