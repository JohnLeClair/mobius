<!-- Copyright (c) 2026 John LeClair -->
# Device pass-through

A VM can **own** one of the board's devices: a GPIO block, an I2C or SPI
controller, or the Ethernet controller. Its registers are mapped into the VM
at their own address, its interrupts go to the VM's core, and Mobius puts
the device in the device tree it writes for a Linux VM. Linux's own driver
then runs the device, as on a board without a hypervisor. Each device has one
owner.

From release 0.2.0.

## The devices

Each board's devices are listed in its SoC's catalog,
`soc/<soc>/soc.toml` (`[device.<name>]` tables: registers, interrupts, the
Linux driver's `compatible`, clocks).

| Board | Devices |
|---|---|
| ZCU102 (Zynq UltraScale+) | `gpio` (PS GPIO), `i2c0`, `i2c1`, `spi0`, `spi1`, `gem3` (the RJ45 Ethernet, DMA), `sd1` (the SD card slot, DMA) |
| Raspberry Pi 4B | `gpio`, `i2c0`, `i2c1` (header pins 3 and 5), `spi0` (header pins 19, 21, 23, 24, 26), `genet` (Ethernet, DMA), `emmc2` (the SD card slot, DMA) |
| Raspberry Pi 5 | `rp1`: all of the RP1 chip (the Ethernet, the USB ports, the 40-pin header's GPIO, UART0, I2C1 and SPI0), to one Linux VM (below); `sdio1` (the SD card slot, DMA) |

## Configuration

Name the devices in the VM's `[[vm]]` table:

```toml
[[vm]]
name    = "linux0"
os      = "linux"
devices = ["gpio", "i2c1"]
```

A device with chips on its bus (an SPI flash, an I2C sensor, an Ethernet
PHY) takes their device tree nodes in `dts`, as children of the device's
node:

```toml
devices = ["gpio", "i2c1",
           { name = "spi0", dts = 'spidev@0 { compatible = "rohm,dh2228fv"; reg = <0>; spi-max-frequency = <1000000>; };' }]
```

`mobius-build` checks: the device is in the board's catalog, it has one
owner, and devices that share an interrupt or a register page go to the
same VM. On the Pi 4B all I2C controllers share one interrupt, and all SPI
controllers another; `i2c0` and `spi0` share their register page with
i2c3-6 and spi3-6.

## Clocks and pins

A VM can't change clocks or pin functions: they are what the boot firmware
set, and Mobius gives the VM fixed clocks with those rates.

- **ZCU102:** a device must be enabled in the board's hardware design (the
  FSBL takes it out of reset, sets its clock and its pins). The SDK's
  `BOOT.BIN` (`examples/images/zcu102/`) comes from AMD's Vitis ZCU102 base
  platform, which enables the PS GPIO, I2C0, I2C1 and GEM3, but not SPI0 or
  SPI1. The catalog's clock rates are that design's.
- **Raspberry Pi 4B:** `config.txt` pins the core clock the I2C and SPI
  controllers run from, and sets the pin functions:

  ```
  core_freq=500
  core_freq_min=500
  gpio=2-3=a0
  gpio=7-11=a0
  ```

  (I2C1 on GPIO 2/3, SPI0 on GPIO 7-11.) A VM that owns `i2c1` or `spi0`
  doesn't need `gpio`. The VM that owns `gpio` controls every pin's
  function, the console UART's GPIO 14/15 included.

## The guest's drivers

The guest kernel needs the device's driver: the boards' defconfigs have
them. The Raspberry Pi kernel builds the I2C and SPI drivers as modules: in
the VM, `modprobe i2c-bcm2835 i2c-dev spi-bcm2835 spidev`. For the tests
below, add libgpiod's tools and `i2c-tools` / `spi-tools` to the root file
system (Buildroot: Target packages).

## Devices that do DMA: the Ethernet controllers

An Ethernet controller reads and writes memory itself (DMA), at addresses
the guest gives it:

- **ZCU102:** the SMMU (IOMMU) gives the device the VM's own DMA space: it
  reaches only that VM's RAM, at the VM's guest addresses. The VM's RAM can
  be anywhere (`examples/zcu102-gateway.toml`: guest 0x4000_0000, physical
  0x5000_0000).
- **Raspberry Pi 4B:** there is no IOMMU, so the device uses physical
  addresses: the VM's RAM must be identity mapped (`memory.guest_base =
  phys_base`; `mobius-build` checks it), and the device can reach all
  memory. Trust that VM as much as Mobius itself.

The PHY is the board's: give it in the device's `dts` (the examples do).
On the ZCU102 (Rev 1.0) its DP83867 is at MDIO address 12; on the Pi 4B its
BCM54213PE at address 1.

## A gateway to the board's network

A VM that owns the Ethernet controller and has a virtual network adapter
can be the other VMs' gateway. Mobius needs nothing more: forwarding, NAT
and routes are set in the Linux VMs. `examples/zcu102-gateway.toml` and
`examples/rpi4b-gateway.toml` (linux0 is the gateway, linux1 is behind it on
`lan0`):

```
linux0# udhcpc -i eth1                  # the Ethernet controller (eth0 is its lan0 adapter, 10.0.0.1)
linux0# echo 1 > /proc/sys/net/ipv4/ip_forward
linux0# iptables -t nat -A POSTROUTING -o eth1 -j MASQUERADE
linux1# ip route add default via 10.0.0.1
linux1# echo nameserver <your router> > /etc/resolv.conf
linux1# ping 8.8.8.8
```

The gateway's kernel needs NAT (`CONFIG_NF_NAT`, `CONFIG_IP_NF_NAT`,
`CONFIG_IP_NF_TARGET_MASQUERADE`) and its root file system `iptables`. The
outside network must not use `lan0`'s range (10.0.0.0/24). On the Pi 4B the
MAC address is random at each boot.

## The Raspberry Pi 5's RP1

On the Pi 5, the Ethernet, the USB ports and the 40-pin header's devices
are in RP1, a chip connected to the SoC by PCIe. The `rp1` device gives a
Linux VM all of it: the PCIe controller it sits behind (PCIe2), MIP0 (which
turns RP1's PCIe interrupts into SoC interrupts), RP1's registers, and 70
interrupts (64 of them edge-triggered). The VM's Linux then does what it
does on a Pi 5 without a hypervisor: it sets up the PCIe link, finds RP1
(`rp1 0000:01:00.0: chip_id 0x20001927`) and adds RP1's devices.

```toml
[[vm]]
name    = "linux0"
os      = "linux"
devices = [{ name = "rp1", dts = '&rp1_spi0 { spidev@0 { compatible = "rohm,dh2228fv"; reg = <0>; spi-max-frequency = <1000000>; }; };' }]

[vm.memory]
phys_base  = 0x5800_0000
size       = "256M"
guest_base = 0x5800_0000         # identity mapped: RP1 does DMA without an IOMMU
```

- **One VM owns all of RP1.** RP1's devices in different VMs come later.
- **DMA without an IOMMU:** RP1's Ethernet and USB reach memory through
  PCIe, with no IOMMU in the way. So the VM's RAM must be identity mapped
  (`mobius-build` checks it), and the VM can reach all memory: trust it as
  much as Mobius.
- **`config.txt` needs `pciex4_reset=0`** (`docs/boot-raspberry-pi.md`):
  the firmware then leaves PCIe2 set up and out of reset, because the VM
  doesn't own the SoC's reset controller. Linux prints one warning,
  "missing bridge reset controller", with a backtrace: that is expected.
- **The device tree:** Mobius writes RP1's nodes (`soc/bcm2712/rp1.dtsi`)
  and what the Pi 5 board turns on (`board/rpi5/rp1.dtsi`: the Ethernet and
  its PHY, USB, and the header's UART0, I2C1 and SPI0). Chips on RP1's
  buses go in the device's `dts` as `&label { ... };` blocks: `&rp1_spi0`,
  `&rp1_i2c1`, `&rp1_uart0`.
- **The guest:** the Raspberry Pi kernel (`bcm2712_defconfig`, as
  `docs/linux-guest.md` says) has the RP1 drivers. Its I2C and SPI drivers
  are modules: the Buildroot root file system has them.
- **GPIO:** RP1's pins are `gpiochip` 512 and up. A pin is a GPIO only once
  its direction is set (RP1's reset state reads 0), as on a Pi 5 without a
  hypervisor.

What ran on the board: the Ethernet at 1 Gb/s (DHCP, `ping`), a USB 2
storage device, GPIO17 to GPIO27 through a wire, I2C1 (`i2cdetect`), and
SPI0 through a MOSI-MISO wire (`spidev_test`). Not tried yet: UART0 on the
header and a USB 3 device. From release 0.3.0.

## The SD card

A Linux VM can own the board's SD card slot: `sd1` on the ZCU102, `emmc2`
on the Pi 4B, `sdio1` on the Pi 5. The card is the boot card: U-Boot loads
`mobius.itb` from its first (FAT) partition, then Mobius doesn't use the
card again, so the VM gets the controller once the board has booted.

```toml
[[vm]]
name    = "linux0"
os      = "linux"
devices = ["sd1"]                        # emmc2 on the Pi 4B, sdio1 on the Pi 5

[vm.linux]
kernel   = "images/linux/Image"          # no initramfs: the root file system is on the card
bootargs = "root=/dev/mmcblk0p2 rootwait"
```

- **The VM owns the whole card,** the boot partition too: it should leave
  partition 1 alone or mount it read-only (`mount -o ro /dev/mmcblk0p1`).
  Partition 2 is its disk, or its root file system (below).
- **3.3 V high speed:** the card stays at 3.3 V, up to 50 MHz, about 20 MB/s
  (the catalog entries say `no-1-8-v`). The faster UHS modes need 1.8 V,
  and the regulator or GPIO that switches it isn't the VM's.
- **DMA:** on the ZCU102 the SMMU gives the controller the VM's DMA space,
  as for GEM3 (the VM's RAM can be anywhere). On the Pis there is no IOMMU:
  the VM's RAM must be identity mapped, and the VM is trusted as much as
  Mobius. **Pi 4B:** its SD controller reaches only the first 1 GiB of RAM
  on the older BCM2711 (B0): put the VM's RAM there (the example:
  0x2000_0000). The `emmc2` entry is for the B0 (Pi 4B boards before
  revision 1.4); the newer C0 reaches its RAM another way, which Mobius
  doesn't describe yet. `grep Revision /proc/cpuinfo` in Raspberry Pi OS
  shows the board's revision code: revision 1.4 and later end in 4 or more
  (e.g. `c03114`).
- **Without DMA** (PIO), if you need it: `{ name = "emmc2", dts =
  'sdhci-caps-mask = <0x0 0x00480000>;' }`. The data rate stays about the
  same, but the CPU copies every byte. It doesn't make an untrusted VM
  safe: the VM still owns the controller and could start DMA.
- **The guest kernel:** the boards' Buildroot defconfigs have the SD
  drivers (`sdhci-of-arasan`, `sdhci-iproc`, `sdhci-brcmstb`) and ext4
  built in.

### A root file system on the card

Give partition 2 the root file system Buildroot made for the board
(`output/images/rootfs.ext4`), grown to fill the partition. On a Linux PC,
with the card in a reader at `/dev/sdX` (`lsblk` shows which; the wrong
device loses its data):

```bash
sudo umount /dev/sdX2                                   # if the PC mounted it
sudo dd if=<buildroot>/output/images/rootfs.ext4 of=/dev/sdX2 bs=4M conv=fsync
sudo <buildroot>/output/host/sbin/e2fsck -f /dev/sdX2
sudo <buildroot>/output/host/sbin/resize2fs /dev/sdX2
```

This erases what partition 2 held. Use Buildroot's own `e2fsck` and
`resize2fs` (`output/host/sbin`): Buildroot 2025.02 makes ext4 with a
feature (`orphan_file`) that older e2fsprogs, such as Ubuntu 22.04's,
refuse to touch. The kernel and the root file system must come from the
same Buildroot tree (the modules are in `/lib/modules`). The login prompt
must be on `hvc1`, where Mobius sends the keyboard: a tree built as
`docs/linux-guest.md` says has it (`BR2_TARGET_GENERIC_GETTY_PORT="hvc1"`).
Otherwise add it to the card's `/etc/inittab`:

```
hvc1::respawn:/sbin/getty -L hvc1 0 vt100
```

Then the VM's `[vm.linux]` has no `initramfs`, and `bootargs = "root=/dev/mmcblk0p2 rootwait"`.

What ran on the boards: on all three, Linux booted from partition 2, a file
written there was still there after a power cycle, and 64 MiB written and
read back ran at about 19 to 23 MiB/s. From release 0.3.0.

## Your IP in the ZynqMP's PL (FPGA)

On the Zynq UltraScale+, a VM can own IP in the programmable logic (PL):
its registers, its PL-to-PS interrupts and, if it does DMA, its DMA
through the SMMU. Your design is your own, so its IP isn't in the SoC's
catalog: describe it in the configuration, in `[device.<name>]` tables with
the catalog's keys, then name it in the VM's `devices` as usual:

```toml
[device.pl-gpio]
node       = "gpio"
reg        = [[0x8000_0000, 0x1_0000]]   # in a PL window (M_AXI_HPM0_LPD here)
interrupts = [121]                       # pl_ps_irq0[0]
compatible = ["xlnx,xps-gpio-1.00.a"]
clocks     = [["s_axi_aclk", 100_000_000]]
dt         = { "gpio-controller" = true, "#gpio-cells" = 2, "xlnx,is-dual" = 1 }

[device.pl-cdma]
node        = "dma"
reg         = [[0x8001_0000, 0x1_0000]]
interrupts  = [122]
compatible  = ["xlnx,axi-cdma-1.00.a"]
dma         = true
stream      = 0x0E80                     # S_AXI_HP0_FPD's SMMU stream
stream_mask = 0x3F                       # its low AXI ID bits
```

(Shortened: `examples/zcu102-pl.toml` has the full entries, and the CDMA's
`dma-channel` node, with its interrupt, in linux0's `dts`.)

`mobius-build` checks each register range is in one of the PL's windows
(`soc/zynqmp/soc.toml`, `[pl]`: M_AXI_HPM0_LPD, M_AXI_HPM0_FPD and
M_AXI_HPM1_FPD, with their high windows) and each interrupt is a PL-to-PS
one (INTIDs 121-128 and 136-143), besides the usual checks. A name the
catalog has already is an error.

- **Registers:** use M_AXI_HPM0_LPD (0x8000_0000-0x9FFF_FFFF) or the high
  windows. M_AXI_HPM0_FPD's low window (0xA000_0000) is where Mobius puts a
  VM's virtual devices (virtio), so a device there would clash with them.
- **The bitstream** goes into `BOOT.BIN` (`docs/boot-zcu102.md`): the FSBL
  loads it before U-Boot. Build the FSBL and PMU firmware from the same
  design's XSA (`board/zcu102/pl/fsbl_pmufw.tcl`, with the XSCT of the
  Vivado that built it).
- **DMA:** the SMMU gives the IP the VM's DMA space, as for the PS's
  Ethernet: it reaches only that VM's RAM, at the VM's guest addresses. A
  PL master's stream ID is its S_AXI port's (UG1085, "System Memory
  Management Unit") plus its AXI ID bits: give those bits in `stream_mask`.

**A PL DMA master must make non-secure accesses** (AxPROT[1] = 1). The SMMU
checks only non-secure accesses: a secure one (AxPROT[1] = 0) goes around
it, to any address in RAM, with no error. Xilinx's DMA IP, such as the AXI
CDMA, drives AxPROT = 000 (secure). The test design puts
`board/zcu102/pl/axi_nonsecure.v` between the CDMA and the PS's S_AXI
port: wires only, with AxPROT[1] set. Do the same in your design, or use IP
whose AxPROT you can set. Mobius can't see or fix this from software, so
the bitstream must be trusted as much as Mobius.

The test design, `board/zcu102/pl/mobius_pl_test.tcl` (Vivado, the ZCU102
board files): an AXI GPIO on the PL's LEDs and DIP switches, and an AXI
CDMA whose DMA goes through `axi_nonsecure` to S_AXI_HP0_FPD.

```bash
vivado -mode batch -source board/zcu102/pl/mobius_pl_test.tcl -tclargs pl
xsct board/zcu102/pl/fsbl_pmufw.tcl pl/mobius_pl.xsa pl-boot
```

`examples/zcu102-pl.toml` gives its IP to linux0. What ran on the board:
the LEDs and switches (`devmem`, and libgpiod's `gpiomon` for the switch
interrupt), Linux's `dmatest` through the CDMA (0 failures), and a CDMA copy
outside linux0's RAM, which the SMMU stopped. From release 0.3.0.

## Examples

| Example | What |
|---|---|
| `examples/rpi4b-io.toml` | linux0 owns the Pi 4B's GPIO, I2C1 and SPI0 (with an spidev): `gpioset` / `gpioget`, `i2cdetect -y 0`, `spi-pipe` through a MOSI-MISO wire |
| `examples/zcu102-gateway.toml` | linux0 owns GEM3 (behind the SMMU) and is linux1's gateway |
| `examples/rpi4b-gateway.toml` | linux0 owns GENET and is linux1's gateway |
| `examples/zcu102-sd-root.toml`, `examples/rpi4b-sd-root.toml`, `examples/rpi5-sd-root.toml` | linux0 owns the SD card slot, its root file system on the card's partition 2 |
| `examples/rpi5-rp1.toml` | linux0 owns the Pi 5's RP1 (Ethernet, USB, the header's GPIO, I2C1 and SPI0 with an spidev) |
| `examples/zcu102-pl.toml` | linux0 owns the ZCU102 PL test design's AXI GPIO and AXI CDMA (DMA behind the SMMU) |

What ran on the boards, with images built from the Mobius sources at 0.2.0:
on the ZCU102, the PS GPIO (the LED DS50, the switch SW19), both I2C buses
and the gateway; on the Pi 4B, GPIO through a wire, I2C1, SPI0 through a
MOSI-MISO wire, and the gateway.
