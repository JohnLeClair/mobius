<!-- Copyright (c) 2026 John LeClair -->
Möbius 0.1.0, the first release: prebuilt Möbius for three boards, to use with `mobius-build` from this repository.

## Files (in this folder, `releases/v0.1.0/`)

| File | Board |
|---|---|
| `mobius-zcu102-0.1.0.tar.gz` | AMD Xilinx ZCU102; also runs in QEMU's ZCU102 model (`mobius-run-qemu`) |
| `mobius-rpi4b-0.1.0.tar.gz` | Raspberry Pi 4 Model B |
| `mobius-rpi5-0.1.0.tar.gz` | Raspberry Pi 5 |
| `SHA256SUMS` | the archives' SHA-256 values |

Each archive holds the boot shim and root task / VMM (`shim.bin`, and `shim-debug.bin` with the gdb stub), NOVA (`nova.img`), a `manifest.toml` with the SHA-256 of every file, and `LICENSES/`.

## Try it in QEMU

```bash
sudo apt install qemu-system-arm device-tree-compiler u-boot-tools
git clone https://github.com/JohnLeClair/Mobius.git && cd Mobius
./mobius-build --config examples/zcu102-two-vms.toml --release releases/v0.1.0/mobius-zcu102-0.1.0.tar.gz
./mobius-run-qemu examples/zcu102-two-vms.itb
```

Two FreeRTOS VMs start; `0` and Enter at the console menu gives freertos0's shell (`help`, `tasks`, `cpu`).

For Linux VMs, build a kernel and an initramfs with Buildroot from your board's defconfig, as [docs/linux-guest.md](../../docs/linux-guest.md) shows; `examples/zcu102-two-linux.toml` then runs two Linux VMs on a virtual network.

## What runs

- FreeRTOS, bare-metal (ZCU102) and Linux guests, one VM per core, each with its own VMM.
- One serialized console for all VMs (`Ctrl-]` then a VM's number switches, also at the boot menu); virtio-console for Linux VMs.
- Virtual sockets (virtio-vsock) between VMs.
- Virtual networks between VMs (`[[vnet]]`, `[[vm.vnic]]`): virtio-net adapters on a virtual switch, so Linux VMs talk TCP/IP to each other.
- A gdb stub (`shim-debug.bin`, `debug.gdb` in the configuration).

## Notes

- **Licence.** The Möbius binaries are for evaluation: you may use, copy and share them to try out and evaluate Möbius; all other rights reserved; provided as is, without warranty. NOVA is GPL-2.0: its source is [JohnLeClair/NOVA](https://github.com/JohnLeClair/NOVA) at commit `144ddf124bd13fdaac7911809a03e655e9d3f563`. libfdt is BSD-2-Clause. Details in each archive's `LICENSES/README.txt`.
- **Testing.** Tested in QEMU (ZCU102 model): the console, gdb stub and vsock tests, and two Linux VMs (built with Buildroot from `zynqmp_zcu102_defconfig`, as docs/linux-guest.md shows) with ping and vsock between them, all on images built from these archives with `mobius-build`. On a **Raspberry Pi 4B and a Raspberry Pi 5** (2026-12-26), images built from these exact archives ran: two FreeRTOS VMs, and two Linux VMs with login, ping over a virtual network and vsock (on the Pi 4B, a guest built exactly as docs/linux-guest.md says, with the boot files docs/boot-raspberry-pi.md describes). Their manifests were written before those runs and still say `hardware_tested = false`, so `mobius-build` still prints a note. On the **ZCU102** (2026-12-26), images built from these archives booted with `examples/images/zcu102/BOOT.BIN` (docs/boot-zcu102.md): two FreeRTOS VMs, and freertos0 with two Linux VMs.
- **Reproducible.** Built from Möbius commit `a64efda807d9`: the same commit gives byte-identical archives.
