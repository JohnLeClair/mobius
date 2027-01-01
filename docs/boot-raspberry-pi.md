<!-- Copyright (c) 2026 John LeClair -->
# Booting Mobius on a Raspberry Pi 4B or 5

This guide makes the SD card that boots a Mobius image (`.itb`, from
`mobius-build`) on a Raspberry Pi 4 Model B or a Raspberry Pi 5. The boot
goes like this:

```
the Pi's firmware  ->  U-Boot  ->  boot.scr: load the .itb, bootm  ->  Mobius
```

U-Boot comes from Buildroot. If you build your Linux guest with Buildroot
([linux-guest.md](linux-guest.md)), use the same Buildroot folder: it then
gives you the firmware, U-Boot, the board's device tree and the guest.

## What goes on the SD card

The card needs one FAT32 partition (the first one). Copy these files to it:

| File | Raspberry Pi 4B | Raspberry Pi 5 | Where it comes from |
|---|:-:|:-:|---|
| `start4.elf`, `fixup4.dat` | ✓ | | Buildroot, `output/images/rpi-firmware/` (the Pi 5's firmware is in its EEPROM) |
| `overlays/disable-bt.dtbo` | ✓ | | Buildroot, `output/images/rpi-firmware/overlays/` |
| `bcm2711-rpi-4-b.dtb` | ✓ | | Buildroot, `output/images/` |
| `bcm2712-rpi-5-b.dtb`, `bcm2712d0-rpi-5-b.dtb` | | ✓ | Buildroot, `output/images/` |
| `u-boot.bin` | ✓ | ✓ | Buildroot, `output/images/` (step 1) |
| `config.txt` | ✓ | ✓ | you write it (step 2) |
| `boot.scr` | ✓ | ✓ | you make it (step 3) |
| your `.itb`, named `mobius.itb` | ✓ | ✓ | `mobius-build` (step 4) |

If the card isn't FAT32 (cards larger than 32 GB usually come as exFAT),
format it first, for example with Raspberry Pi Imager → Choose OS → Erase.

## 1. U-Boot (Buildroot)

In your Buildroot folder for the board (made from `raspberrypi4_64_defconfig`
or `raspberrypi5_defconfig`, see [linux-guest.md](linux-guest.md) steps 2
and 3), turn U-Boot on:

```bash
make menuconfig
```

| Setting | Where in `make menuconfig` | Value |
|---|---|---|
| `BR2_TARGET_UBOOT` | Bootloaders → U-Boot | on |
| `BR2_TARGET_UBOOT_BUILD_SYSTEM_KCONFIG` | Bootloaders → U-Boot → Build system | Kconfig |
| `BR2_TARGET_UBOOT_BOARD_DEFCONFIG` | Bootloaders → U-Boot → Board defconfig | `rpi_4` (Pi 4B) or `rpi_arm64` (Pi 5) |
| `BR2_TARGET_UBOOT_CONFIG_FRAGMENT_FILES` | Bootloaders → U-Boot → Additional configuration fragment files | the full path of `examples/boot/rpi-uboot.fragment` in this SDK |
| `BR2_TARGET_UBOOT_NEEDS_DTC` | Bootloaders → U-Boot → U-Boot needs dtc | on |
| `BR2_TARGET_UBOOT_FORMAT_BIN` | Bootloaders → U-Boot → U-Boot binary format | u-boot.bin |

[`examples/boot/rpi-uboot.fragment`](../examples/boot/rpi-uboot.fragment)
turns on two U-Boot options that `mobius.itb` needs: `CONFIG_FIT` (it is a
FIT image) and `CONFIG_SHA256` (its parts carry SHA-256 hashes, which
U-Boot checks).

Then build:

```bash
make
```

`output/images/u-boot.bin` is the result. If U-Boot was already built
before you added the fragment, rebuild it from scratch so the fragment is
used: `make uboot-dirclean all`.

## 2. config.txt

The firmware reads `config.txt` and starts U-Boot as its "kernel", in
64-bit mode. Write it in a text editor.

Raspberry Pi 4B:

```
arm_64bit=1
enable_uart=1
dtoverlay=disable-bt
kernel=u-boot.bin
```

`dtoverlay=disable-bt` moves Bluetooth off UART0, so UART0 is free for the
Mobius console on GPIO 14 and 15.

Raspberry Pi 5:

```
arm_64bit=1
enable_uart=1
uart_2ndstage=1
kernel=u-boot.bin
pciex4_reset=0
```

`uart_2ndstage=1` also shows the firmware's own messages on the debug
UART, which helps if the Pi doesn't start. `pciex4_reset=0` keeps the
firmware's setup of PCIe2, the link to the RP1 chip: a VM that owns RP1
(`docs/passthrough.md`, "The Raspberry Pi 5's RP1") needs it, and it does
no harm otherwise.

## 3. boot.scr

U-Boot runs `boot.scr` from the card by itself. It loads the image at the
configuration's `boot.fit_addr` and starts it. `mobius-build` prints that
address when it builds the image:

```
mobius-build:   U-Boot: load mobius.itb at 0x12000000 (boot.fit_addr), then bootm 0x12000000
```

Write `boot.cmd` with that address (here `0x12000000`, from
`examples/rpi5-two-linux.toml`):

```
load ${devtype} ${devnum}:${distro_bootpart} 0x12000000 mobius.itb
bootm 0x12000000
```

and turn it into `boot.scr` with `mkimage` (Ubuntu: `sudo apt install
u-boot-tools`):

```bash
mkimage -A arm64 -T script -C none -n Mobius -d boot.cmd boot.scr
```

Make a new `boot.scr` whenever `boot.fit_addr` changes. The example
configurations use different addresses: `0x0A00_0000` in
`*-two-vms.toml`, `0x1200_0000` in `*-two-linux.toml`.

## 4. The Mobius image

Build the image with the board's device tree (`--fdt`): U-Boot's `bootm`
wants one in the image, although Mobius doesn't use it. Name it
`mobius.itb`, the name in `boot.scr`.

```bash
./mobius-build --config examples/rpi4b-two-vms.toml \
    --release releases/v0.1.0/mobius-rpi4b-0.1.0.tar.gz \
    --fdt <Buildroot>/output/images/bcm2711-rpi-4-b.dtb --out mobius.itb
```

For the Pi 5, use `examples/rpi5-two-vms.toml`, `mobius-rpi5-0.1.0.tar.gz`
and `bcm2712-rpi-5-b.dtb`.

## 5. The SD card

Copy the files of the table above to the card's FAT32 partition. For
example, for a Pi 4B, with the card's partition mounted at `/media/$USER/bootfs`
and `BR` set to your Buildroot folder's `output/images`:

```bash
cp $BR/rpi-firmware/start4.elf $BR/rpi-firmware/fixup4.dat $BR/bcm2711-rpi-4-b.dtb $BR/u-boot.bin /media/$USER/bootfs/
mkdir -p /media/$USER/bootfs/overlays && cp $BR/rpi-firmware/overlays/disable-bt.dtbo /media/$USER/bootfs/overlays/
cp config.txt boot.scr mobius.itb /media/$USER/bootfs/
```

To run another Mobius image later, only `mobius.itb` (and `boot.scr`, if
`boot.fit_addr` changed) need replacing.

## 6. The console and the first boot

The Mobius console is a serial port at 115200 baud, 8N1:
- **Raspberry Pi 4B:** UART0 on the GPIO header, TX on GPIO 14 (pin 8), RX
  on GPIO 15 (pin 10), ground on pin 6. Use a 3.3 V USB serial adapter
  (not 5 V).
- **Raspberry Pi 5:** the debug UART, the small 3-pin connector between the
  two HDMI ports, for example with the Raspberry Pi Debug Probe.

Open the port (for example `picocom -b 115200 /dev/ttyUSB0`), insert the
card and power the Pi on. You should see U-Boot's banner, U-Boot loading
`mobius.itb` (a few seconds for a large image), NOVA's banner, the VMM's
messages and then the Mobius console menu.

## When it doesn't start

| What you see | Why | What to do |
|---|---|---|
| Nothing on the console | wiring, or a wrong `config.txt` | check TX/RX (crossed over), ground, 115200 baud; the Pi 4B needs `enable_uart=1` and `dtoverlay=disable-bt` |
| U-Boot stops at its prompt (`U-Boot>`) | no `boot.scr` on the card, or it couldn't load | type `boot` to try again, or load by hand: `fatload mmc 0 <fit_addr> mobius.itb; bootm <fit_addr>` |
| `** Reading file would overwrite reserved memory **` | the load address is above the RAM U-Boot will use (it keeps to the first RAM bank) | check the address you typed; keep `boot.fit_addr`, `boot.image_addr` and the VMs' `image_addr` below about `0x3000_0000`, as the examples do |
| `Wrong Image Type for bootm command` right after the load | U-Boot built without `CONFIG_FIT` | add `examples/boot/rpi-uboot.fragment` (step 1), `make uboot-dirclean all`, copy the new `u-boot.bin` |
| `sha256 error!`, `Unsupported hash algorithm` or `Bad Data Hash` | U-Boot built without `CONFIG_SHA256` | the same |
| `Starting kernel ...`, then nothing | the image's release doesn't match the board, or a configuration problem | build again with the release archive for this board; check the configuration's `[platform] board` |
