<!-- Copyright (c) 2026 John LeClair -->
# Booting Mobius on a BeaglePlay (TI AM625)

This guide boots a Mobius image (`.itb`, from `mobius-build`) on a
BeagleBoard.org BeaglePlay: a TI AM625 (AM62x family) with four Cortex-A53
cores and 2 GiB of RAM, a GP part (it boots unsigned images). The boot goes
like this:

```
TI's boot ROM -> R5 SPL -> TF-A + OP-TEE + A53 SPL -> U-Boot (at EL2) -> load the .itb, bootm -> Mobius
```

The BeaglePlay's boot chain comes on its eMMC, and it starts U-Boot at EL2,
which Mobius needs: nothing has to be rebuilt. The microSD card only holds
the Mobius image.

From release 0.4.0 (`mobius-beagleplay-<version>.tar.gz`).

## What Mobius gives the VMs

The AM62x has a GICv3 interrupt controller (a GIC-500), so its VMs get
Mobius's **virtual GICv3**. It's the GICv3 flavor of the Mobius virtual
platform (`include/mobius/vplat_gicv3.h`): the same guest addresses as on
every board, but the guests use a GICv3 (the ICC system registers, a
distributor at 0xF901_0000 and the CPU's redistributor at 0xF902_0000):
- **Linux VMs:** nothing to do. Mobius writes an `arm,gic-v3` node in the
  VM's device tree, and any arm64 kernel with `CONFIG_ARM_GIC_V3` (every
  arm64 defconfig) runs.
- **FreeRTOS VMs:** build them for the GICv3 flavor. The example images are
  in `examples/images/gicv3/`. An image built for the GICv2 flavor (the
  ZCU102's and the Raspberry Pis') starts, but then waits for interrupts that
  never come.

## 1. The console

Mobius's console is the BeaglePlay's debug UART, MAIN UART0, on the 3-pin
debug header (TX, RX, GND), 3.3 V, 115200 8N1: the same port as U-Boot's.
Use a 3.3 V USB serial adapter (TX to RX, RX to TX), then open it, for
example with `picocom -b 115200 /dev/ttyUSB0`.

## 2. The Mobius image

```bash
./mobius-build --config examples/beagleplay-two-vms.toml \
    --release releases/v0.4.0/mobius-beagleplay-0.4.0.tar.gz --out mobius.itb
```

(`--fdt`: the BeaglePlay's device tree, for example `k3-am625-beagleplay.dtb`
from your Buildroot build. U-Boot's `bootm` wants one in the image, although
Mobius doesn't use it.) `mobius-build` prints the load address
(`boot.fit_addr`) at the end.

Copy `mobius.itb` to the microSD card's first (FAT) partition.

## 3. Boot it from U-Boot

Insert the card, power the BeaglePlay on, and press Space when U-Boot says
"Press SPACE to abort autoboot". Then, at U-Boot's prompt (`=>`), with the
address `mobius-build` printed:

```
fatload mmc 1:1 0x90000000 mobius.itb
bootm 0x90000000
```

On the BeaglePlay the microSD card is `mmc 1` (`mmc 0` is the eMMC;
`mmc list` shows them). You should see U-Boot verify the image's parts, then
NOVA's banner (`GIC:1` on every core: the GICv3), the VMM's messages and the
Mobius console menu.

## 4. The RAM: what to keep clear

The BeaglePlay's board file (`board/beagleplay/board.toml`) gives
`mobius-build` the RAM that configurations may use, and leaves out what the
boot firmware and U-Boot use:

| Range | Whose |
|---|---|
| 0x8F00_0000-0x9000_0000 | U-Boot's `bootm` copies the board's device tree to just below 0x9000_0000 |
| 0x9C80_0000-0xA000_0000 | the boot firmware: TF-A, OP-TEE, the WKUP R5F's memory, ramoops |
| from about 0xF7EC_0000 | U-Boot itself, until it jumps to Mobius |

`mobius-build` refuses a configuration that puts anything there. The
examples keep what U-Boot loads (the boot image, the image areas and the
`.itb`) between 0x8800_0000 and 0x9C80_0000, the VMs' RAM from 0xA000_0000,
and NOVA at 0xF000_0000.

## Examples

| Example | What |
|---|---|
| `examples/beagleplay-two-vms.toml` | two FreeRTOS VMs (the GICv3 example images) |
| `examples/beagleplay-two-linux.toml` | a FreeRTOS VM and two Linux VMs with vsock and a virtual network between them (`mobius.itb` about 118 MB, at 0x9400_0000) |

The Linux VMs' kernel and root file system: Buildroot's
`beagleplay_defconfig`, as [linux-guest.md](linux-guest.md) says.

What ran on a BeaglePlay (2027-01-01, images built from the Mobius sources
of this release): two FreeRTOS VMs; a Linux VM (Linux 6.10) to its shell;
two Linux VMs pinging each other over the virtual network and talking over
vsock; `poweroff` in one VM while the others run on.

## When it doesn't start

| What you see | Why | What to do |
|---|---|---|
| `mobius: entered at EL1, but NOVA needs EL2` | U-Boot runs at EL1 | use a boot chain whose TF-A starts U-Boot at EL2, as the BeaglePlay's own does |
| `FATAL: VM '...' not started: ... checksum mismatch` | something overwrote that VM's image after U-Boot loaded it | keep the image areas out of the ranges above (`mobius-build` checks it with the BeaglePlay's board file) |
| A FreeRTOS VM prints its banner, then stops | a GICv2 image in a GICv3 VM | use an image built for the GICv3 flavor (`examples/images/gicv3/`) |
