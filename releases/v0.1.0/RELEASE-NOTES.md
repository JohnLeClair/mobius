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

## What runs

- FreeRTOS, bare-metal (ZCU102) and Linux guests, one VM per core, each with its own VMM.
- One serialized console for all VMs (`Ctrl-]` then a VM's number switches, also at the boot menu); virtio-console for Linux VMs.
- Virtual sockets (virtio-vsock) between VMs.
- A gdb stub (`shim-debug.bin`, `debug.gdb` in the configuration).

## Notes

- **Licence.** The Möbius binaries are for evaluation: you may use, copy and share them to try out and evaluate Möbius; all other rights reserved; provided as is, without warranty. NOVA is GPL-2.0: its source is [JohnLeClair/NOVA](https://github.com/JohnLeClair/NOVA) at commit `144ddf124bd13fdaac7911809a03e655e9d3f563`. libfdt is BSD-2-Clause. Details in each archive's `LICENSES/README.txt`.
- **Testing.** Tested in QEMU (ZCU102 model): the console, gdb stub and vsock tests, and a Linux VM to its shell, all on images built from these archives with `mobius-build`. These exact archives have not been run on a board yet (`hardware_tested = false` in each manifest). During development the same code ran on the ZCU102; on the Raspberry Pi 4B and 5, versions from before the configuration DTB ran (FreeRTOS, Linux, vsock), and this one hasn't yet.
- **Reproducible.** Built from Möbius commit `5a1e7a2da640`: the same commit gives byte-identical archives.
