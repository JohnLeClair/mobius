# Möbius SDK

Möbius is a hypervisor for Arm boards, built on the
[NOVA microhypervisor](https://github.com/udosteinberg/NOVA). It splits a
board into isolated virtual machines, one per CPU core: FreeRTOS, bare-metal
and Linux guests run side by side, each with its own VMM, a shared serial
console, and optional virtual sockets (vsock) between VMs.

This repository is the **Möbius SDK**: what you need to build a boot image
for your board from **your own guest OS images** and a TOML configuration,
using prebuilt Möbius binaries. It contains no Möbius hypervisor source code.

**Status: in preparation.** There is no release yet. This page describes
where the SDK is going; the tool and the first release archives will follow.

## How it will work

1. Write a configuration (`my-system.toml`): your board, your VMs (core,
   RAM, console), and **where your OS images are**: a FreeRTOS or bare-metal
   image, or a Linux kernel `Image` and initramfs. You build those images
   yourself, with your own tools.
2. Run the build tool:

   ```bash
   mobius-build --config my-system.toml --out my-system.itb
   ```

   It checks the configuration and the images, and packs them with the
   prebuilt Möbius binaries for your board and NOVA into one U-Boot FIT
   image, under the name you choose.
3. Copy the image and your board's boot files to the boot medium (SD card),
   and boot.

The tool will also be available as a Docker image, so the same build runs
on Linux, Windows and macOS with fixed tool versions.

## Boards

Möbius runs today on:

| Board | SoC | Guests run |
|---|---|---|
| AMD Xilinx ZCU102 | Zynq UltraScale+ MPSoC (4x Cortex-A53) | FreeRTOS, bare metal, Linux |
| Raspberry Pi 4 Model B | Broadcom BCM2711 (4x Cortex-A72) | FreeRTOS, Linux |
| Raspberry Pi 5 | Broadcom BCM2712 (4x Cortex-A76) | FreeRTOS, Linux |

What comes next (using all of the RAM, device pass-through) is in
[ROADMAP.md](ROADMAP.md), with a chart of what is done on each board.

## What is in this repository

- `NOVA/`: the NOVA microhypervisor, as a submodule. It is our fork
  ([JohnLeClair/NOVA](https://github.com/JohnLeClair/NOVA), branch
  `mobius-rpi5`) of NOVA with board files added (for example the BCM2712).
  Each Möbius release names the NOVA commit its binaries were built from.

Get it with:

```bash
git clone --recursive https://github.com/JohnLeClair/Mobius.git
```

(or `git submodule update --init` in an existing clone).

## Licences

- **NOVA** is free software under the GNU General Public License version 2
  (see `NOVA/`). Its source is here and on the fork named above.
- **The Möbius binaries** (boot shim, root task, VMM) will be shipped
  prebuilt, under their own licence; their source is not public.
- **The SDK tool**: its licence will be stated here with the first release.
