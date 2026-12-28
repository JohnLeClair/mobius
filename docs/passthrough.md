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
| ZCU102 (Zynq UltraScale+) | `gpio` (PS GPIO), `i2c0`, `i2c1`, `spi0`, `spi1`, `gem3` (the RJ45 Ethernet, DMA) |
| Raspberry Pi 4B | `gpio`, `i2c0`, `i2c1` (header pins 3 and 5), `spi0` (header pins 19, 21, 23, 24, 26), `genet` (Ethernet, DMA) |
| Raspberry Pi 5 | none yet (its GPIO, I2C, SPI and Ethernet are in the RP1 chip, behind PCIe) |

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

## Examples

| Example | What |
|---|---|
| `examples/rpi4b-io.toml` | linux0 owns the Pi 4B's GPIO, I2C1 and SPI0 (with an spidev): `gpioset` / `gpioget`, `i2cdetect -y 0`, `spi-pipe` through a MOSI-MISO wire |
| `examples/zcu102-gateway.toml` | linux0 owns GEM3 (behind the SMMU) and is linux1's gateway |
| `examples/rpi4b-gateway.toml` | linux0 owns GENET and is linux1's gateway |

What ran on the boards, with images built from the Mobius sources at 0.2.0:
on the ZCU102, the PS GPIO (the LED DS50, the switch SW19), both I2C buses
and the gateway; on the Pi 4B, GPIO through a wire, I2C1, SPI0 through a
MOSI-MISO wire, and the gateway.
