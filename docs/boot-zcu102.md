<!-- Copyright (c) 2026 John LeClair -->
# Booting Mobius on the Xilinx ZCU102

The ZCU102 boots from its SD card like this:

```
boot ROM -> BOOT.BIN: FSBL, PMU firmware, TF-A (EL3), U-Boot (EL2)
         -> boot.scr: load mobius.itb, bootm -> Mobius
```

**U-Boot must run at EL2**, because NOVA, the hypervisor, runs at EL2.
U-Boot's banner shows it: `EL Level: EL2`. A `BOOT.BIN` whose U-Boot runs
at EL1 can't start Mobius (Mobius then prints why on UART0 and returns to
the U-Boot prompt).

There are three ways to get a `BOOT.BIN`:
1. **The one in this SDK**, `examples/images/zcu102/BOOT.BIN`: to start
   quickly on a ZCU102.
2. **Vitis `bootgen`**: from your own hardware design, or to change a part.
3. **PetaLinux**: if your project already uses it.

## 1. Quick start: the SDK's BOOT.BIN

[`examples/images/zcu102/BOOT.BIN`](../examples/images/zcu102/BOOT.BIN) has
the FSBL, PMU firmware and TF-A of AMD's Vitis 2024.2 ZCU102 base platform,
and U-Boot 2024.01 at EL2 (what's in it, its licenses and the source:
[`LICENSE.txt`](../examples/images/zcu102/LICENSE.txt)). Its FSBL sets up
the PS and DDR as the base platform's design does, which suits the ZCU102.

**1. Build the Mobius image.** `mobius-build` prints the address U-Boot
loads it at:

```bash
./mobius-build --config examples/zcu102-two-vms.toml \
    --release releases/v0.1.0/mobius-zcu102-0.1.0.tar.gz \
    --fdt <zcu102.dtb> --out mobius.itb
```

```
mobius-build:   U-Boot: load mobius.itb at 0x20000000 (boot.fit_addr), then bootm 0x20000000
```

`--fdt` is any ZCU102 device tree (`bootm` wants one in the image; Mobius
doesn't use it), for example `zynqmp-zcu102-rev1.0.dtb` from a Buildroot or
PetaLinux build, or `system.dtb` from the Vitis base platform.

**2. Make `boot.scr`**, so U-Boot boots Mobius by itself. Write `boot.cmd`
with the address `mobius-build` printed:

```
load ${devtype} ${devnum}:${distro_bootpart} 0x20000000 mobius.itb
bootm 0x20000000
```

and turn it into `boot.scr` (Ubuntu: `sudo apt install u-boot-tools`):

```bash
mkimage -A arm64 -T script -C none -n Mobius -d boot.cmd boot.scr
```

The example configurations use different addresses: `0x2000_0000` in
`zcu102-two-vms.toml`, `0x1400_0000` in `zcu102-two-linux.toml`. Make a
new `boot.scr` when the address changes.

**3. The SD card.** One FAT32 partition, the first, with three files:

```bash
cp examples/images/zcu102/BOOT.BIN boot.scr mobius.itb /media/$USER/<card>/
```

Remove any other `BOOT.BIN` or `boot.bin` from the card.

**4. Boot.** Set the board to SD boot (SW6: ON-OFF-OFF-OFF), connect the
USB UART (UART0 is the first of the board's four serial ports, 115200 8N1)
and power on. You should see the FSBL, U-Boot's banner with
`EL Level: EL2`, `Verifying Hash Integrity ... sha256+ OK` for each part of
`mobius.itb`, NOVA's banner and the Mobius console menu.

If U-Boot stops at its prompt, type `boot`, or load by hand:

```
fatload mmc 0 0x20000000 mobius.itb
bootm 0x20000000
```

## 2. Your own BOOT.BIN with Vitis bootgen

`bootgen` (in Vitis, `<Vitis>/bin/bootgen`) packs the parts into
`BOOT.BIN`, as a `.bif` file says. This is the `.bif` of the SDK's
`BOOT.BIN` ([`examples/images/zcu102/boot.bif`](../examples/images/zcu102/boot.bif)):

```
the_ROM_image:
{
  [bootloader, destination_cpu=a53-0] fsbl.elf
  [pmufw_image] pmufw.elf
  [destination_cpu=a53-0, exception_level=el-3, trustzone] bl31.elf
  [load=0x00100000] u-boot.dtb
  [destination_cpu=a53-0, exception_level=el-2] u-boot.elf
}
```

`exception_level=el-2` on the U-Boot line is what Mobius needs. Then:

```bash
bootgen -arch zynqmp -image boot.bif -o BOOT.BIN -w on
```

Where the parts come from:
- **`fsbl.elf`, `pmufw.elf`:** built by Vitis from your hardware design
  (`.xsa`): a platform with the `zynqmp_fsbl` and `zynqmp_pmufw`
  applications. The FSBL carries your design's PS and DDR setup, so this
  is the way for your own board or design. For the ZCU102, the base
  platform has them ready: `<Vitis>/base_platforms/xilinx_zcu102_base_202420_1/sw/xilinx_zcu102_base_202420_1/boot/`.
- **`bl31.elf`:** TF-A, from the same base platform, from PetaLinux, or
  built from [Xilinx's arm-trusted-firmware](https://github.com/Xilinx/arm-trusted-firmware)
  (`make PLAT=zynqmp RESET_TO_BL31=1 bl31`).
- **`u-boot.elf`, `u-boot.dtb`:** U-Boot with FIT images and SHA-256
  (`CONFIG_FIT`, `CONFIG_SHA256`), which `xilinx_zynqmp_virt_defconfig`
  has. From [u-boot-xlnx](https://github.com/Xilinx/u-boot-xlnx), with an
  aarch64 cross-compiler:

  ```bash
  make xilinx_zynqmp_virt_defconfig
  make DEVICE_TREE=zynqmp-zcu102-rev1.0
  ```

  (`DEVICE_TREE`: your board's device tree in U-Boot's `arch/arm/dts/`.)
  U-Boot reads `u-boot.dtb` from where the FSBL loads it (`0x00100000`).
  The base platform's `u-boot.elf` (with its `system.dtb` instead of
  `u-boot.dtb`) works too.

Add `[destination_device=pl] <bitstream>.bit` after the PMU firmware line if
your design uses the PL. Then the FSBL and PMU firmware must come from the
same design's XSA (the FSBL sets the PL's clocks and the PS-PL ports):
`xsct board/zcu102/pl/fsbl_pmufw.tcl <design>.xsa <dir>`, with the XSCT of
the Vivado that built the XSA. A VM that owns IP in the PL: see
[docs/passthrough.md](passthrough.md), "Your IP in the ZynqMP's PL".

## 3. Your own BOOT.BIN with PetaLinux

In a PetaLinux project for your hardware design (for example
`petalinux-create project -s xilinx-zcu102-v2024.2-final.bsp`, or
`petalinux-config --get-hw-description <your.xsa>`):

```bash
petalinux-build
petalinux-package boot --u-boot --force
```

The result is `images/linux/BOOT.BIN`. PetaLinux before 2024.1 spells the
second command `petalinux-package --boot --u-boot --force`.

PetaLinux starts U-Boot at EL2 by default: `images/linux/bootgen.bif` has
`exception_level=el-2` on its U-Boot line, and U-Boot's banner says
`EL Level: EL2`. Its U-Boot has FIT images and SHA-256 already.

Use it with `boot.scr` and `mobius.itb` exactly as in section 1.

## Buildroot's boot.bin

Buildroot's `zynqmp_zcu102_defconfig` builds a different kind of boot
image: `boot.bin` with U-Boot SPL instead of the FSBL, and `u-boot.itb`.
On our ZCU102 it didn't start at all (nothing on the UART), also with the
base platform's PS and DDR setup in SPL (`BR2_TARGET_UBOOT_ZYNQMP_PSU_INIT_FILE`).
Use one of the `BOOT.BIN`s above. Buildroot is still the way to build the
Linux guest ([linux-guest.md](linux-guest.md)).

## When it doesn't start

| What you see | Why | What to do |
|---|---|---|
| Nothing on the UART | boot mode, wrong serial port, or the FSBL's DDR setup doesn't suit the board | SW6 ON-OFF-OFF-OFF; try the other serial ports; a `BOOT.BIN` with the FSBL from your board's design |
| U-Boot's banner says `EL Level: EL1` | the `.bif` starts U-Boot at EL1 | `exception_level=el-2` on the U-Boot line |
| U-Boot stops at its prompt | no `boot.scr`, or it failed | `boot`, or `fatload mmc 0 <fit_addr> mobius.itb; bootm <fit_addr>` |
| `Wrong Image Type for bootm command` | U-Boot without FIT images | a U-Boot with `CONFIG_FIT` (`xilinx_zynqmp_virt_defconfig` has it) |
| `sha256 error!` or `Bad Data Hash` | U-Boot without SHA-256, or a damaged `mobius.itb` | a U-Boot with `CONFIG_SHA256`; copy `mobius.itb` again |
| `Starting kernel ...`, then nothing | a release for another board, or a configuration problem | build with `mobius-zcu102-<version>.tar.gz`; check `[platform] board` |
