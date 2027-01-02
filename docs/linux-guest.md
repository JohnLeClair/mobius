<!-- Copyright (c) 2026 John LeClair -->
# Building a Linux guest for Mobius with Buildroot

This guide builds a Linux kernel and a root file system for a Mobius Linux
VM with [Buildroot](https://buildroot.org/), from source. It starts from
your board's stock Buildroot defconfig: you add a few kernel options and a
few Buildroot settings in `menuconfig`, as in any Buildroot project. At the
end you have two files:

| File | What it is |
|---|---|
| `Image` | the Linux kernel (arm64) |
| `rootfs.cpio.gz` | its root file system, as an initramfs |

`examples/*-two-linux.toml` runs two VMs with them, on a virtual network.

## Which defconfig

Start from the stock Buildroot defconfig of your board:

| Board | Buildroot defconfig | Kernel it builds | Mobius example | Release archive |
|---|---|---|---|---|
| Xilinx ZCU102 | `zynqmp_zcu102_defconfig` | Xilinx's linux-xlnx, `xilinx_defconfig` | `examples/zcu102-two-linux.toml` | `mobius-zcu102-0.1.0.tar.gz` |
| Raspberry Pi 4B | `raspberrypi4_64_defconfig` | the Raspberry Pi kernel, `bcm2711_defconfig` | `examples/rpi4b-two-linux.toml` | `mobius-rpi4b-0.1.0.tar.gz` |
| Raspberry Pi 5 | `raspberrypi5_defconfig` | the Raspberry Pi kernel, `bcm2712_defconfig` with 4 KiB pages | `examples/rpi5-two-linux.toml` | `mobius-rpi5-0.1.0.tar.gz` |
| BeaglePlay (TI AM625) | `beagleplay_defconfig` | mainline Linux 6.10, the arm64 `defconfig` | `examples/beagleplay-two-linux.toml` | `mobius-beagleplay-0.4.0.tar.gz` |

A Mobius VM doesn't see the board's devices. It sees the **Mobius virtual
platform**: a GICv2 (a GICv3 on the BeaglePlay, whose SoC has one), the
Arm generic timer, PSCI, a virtual UART and virtio devices, the same on
every board. Mobius writes the VM's device tree. The
board's own drivers in these kernels just stay unused in a VM; what the
kernel needs on top of its defconfig is the drivers for the virtual
platform (step 4).

The rest of what these defconfigs build (U-Boot, firmware, boot files) is
what you need on the board anyway.

## 1. What you need

- A Linux PC (x86-64 or arm64). This guide was tested on Ubuntu 22.04.
- About 15 GB of free disk space per board, and 30 to 90 minutes for the
  first build (Buildroot builds its own cross-compiler first).
- An internet connection: Buildroot downloads the source of everything it
  builds.

Install the packages Buildroot needs
([the Buildroot manual's list](https://buildroot.org/downloads/manual/manual.html#requirement)).

Ubuntu or Debian:

```bash
sudo apt install build-essential bc bzip2 cpio file git gzip libncurses-dev libssl-dev patch perl python3 rsync tar unzip wget
```

Fedora:

```bash
sudo dnf install gcc gcc-c++ make bc bzip2 cpio diffutils file findutils git gzip ncurses-devel openssl-devel patch perl-core python3 rsync tar unzip wget which
```

Don't build as root. You don't need a cross-compiler: Buildroot builds one.

## 2. Get Buildroot

This guide uses Buildroot 2025.02, a long-term support release. Use one
Buildroot folder per board, for example:

```bash
mkdir -p ~/zcu102-buildroot && cd ~/zcu102-buildroot
wget https://buildroot.org/downloads/buildroot-2025.02.tar.gz
tar xf buildroot-2025.02.tar.gz
cd buildroot-2025.02
```

A later 2025.02.x bug-fix release works the same way.

## 3. Load the board's defconfig

One of:

```bash
make zynqmp_zcu102_defconfig       # ZCU102
make raspberrypi4_64_defconfig     # Raspberry Pi 4B
make raspberrypi5_defconfig        # Raspberry Pi 5
```

They use the GNU C Library (glibc) and BusyBox.

## 4. Kernel options (`make linux-menuconfig`)

A Mobius Linux VM needs these kernel options, all **built in** (`*` in
menuconfig, not `M`: nothing loads modules before the root file system is
up). Open the kernel's configuration:

```bash
make linux-menuconfig
```

The first run downloads and unpacks the kernel. In menuconfig, `/` searches
for an option by name (without `CONFIG_`); the number next to a result
jumps to it.

| Option | Where in `make linux-menuconfig` | Why |
|---|---|---|
| `CONFIG_BLK_DEV_INITRD` | General setup → Initial RAM filesystem and RAM disk (initramfs/initrd) support | the root file system is an initramfs |
| `CONFIG_DEVTMPFS` | Device Drivers → Generic Driver Options → Maintain a devtmpfs filesystem to mount at /dev | `/dev` |
| `CONFIG_DEVTMPFS_MOUNT` | same menu → Automount devtmpfs at /dev, after the kernel mounted the rootfs | `/dev` |
| `CONFIG_SERIAL_XILINX_PS_UART` | Device Drivers → Character devices → Serial drivers → Cadence (Xilinx Zynq) UART support | the VM's virtual UART has the Cadence layout on every board: early boot messages (`earlycon=cdns`) |
| `CONFIG_SERIAL_XILINX_PS_UART_CONSOLE` | same menu → Cadence UART console support | same |
| `CONFIG_VIRTIO_MENU` | Device Drivers → Virtio drivers | Mobius's virtual devices are virtio devices |
| `CONFIG_VIRTIO_MMIO` | Device Drivers → Virtio drivers → Platform bus driver for memory mapped virtio devices | on virtio-mmio |
| `CONFIG_VIRTIO_CONSOLE` | Device Drivers → Character devices → Virtio console | the consoles: `/dev/hvc0` (kernel messages) and `/dev/hvc1` (the shell) |
| `CONFIG_VIRTIO_NET` | Device Drivers → Network device support → Virtio network driver | network adapters (`[[vm.vnic]]`) |
| `CONFIG_IP_PNP` | Networking support → Networking options → IP: kernel level autoconfiguration | Mobius sets the first adapter's address with the kernel's `ip=` option |
| `CONFIG_VSOCKETS` | Networking support → Networking options → Virtual Socket protocol | virtual sockets between VMs (`[vm.vsock]`) |
| `CONFIG_VIRTIO_VSOCKETS` | same menu → virtio transport for Virtual Sockets | same |

The network options matter only for VMs with a network adapter, and the
vsock ones only for VMs with `[vm.vsock]`; they do no harm in the others.

What each board's stock kernel configuration lacks:
- **ZCU102** (`xilinx_defconfig`): `CONFIG_VIRTIO_MMIO`,
  `CONFIG_VIRTIO_CONSOLE`, `CONFIG_VIRTIO_NET`, `CONFIG_VSOCKETS` and
  `CONFIG_VIRTIO_VSOCKETS`.
- **Raspberry Pi 4B and 5** (`bcm2711_defconfig`, `bcm2712_defconfig`): the
  two Cadence UART options, `CONFIG_VIRTIO_MMIO`, `CONFIG_VIRTIO_CONSOLE`,
  `CONFIG_VIRTIO_NET` and `CONFIG_VIRTIO_VSOCKETS`. `CONFIG_VSOCKETS` is a
  module (`M`) there: make it built in (`*`).
- **Raspberry Pi 5 only:** keep 4 KiB pages (Kernel Features → Page size →
  4KB). `bcm2712_defconfig` alone uses 16 KiB pages, which don't boot in a
  Mobius VM; `raspberrypi5_defconfig` already switches to 4 KiB with
  `board/raspberrypi/linux-4k-page-size.fragment`.

Leave the rest of the board's configuration as it is.

**Keep your kernel configuration.** `make linux-menuconfig` changes the
configuration in Buildroot's build folder, which `make clean` and
`make linux-dirclean` throw away. Save it as your own kernel defconfig: in
`make menuconfig` → Kernel → Kernel configuration, choose *Using a custom
(def)config file*, set Configuration file path to a file of yours (for
example `board/mobius/linux.config`), then:

```bash
make linux-update-defconfig
```

Keep that file with your project.

**Or use the fragment.** Instead of menuconfig,
[`examples/linux/linux-mobius.fragment`](../examples/linux/linux-mobius.fragment)
in this SDK has the same options as a kernel config fragment. In
`make menuconfig` → Kernel → Additional configuration fragment files, add
its full path. On the Raspberry Pi 5, add it after the 4 KiB page fragment,
separated by a space:

```
board/raspberrypi/linux-4k-page-size.fragment /home/you/Mobius/examples/linux/linux-mobius.fragment
```

## 5. Buildroot settings (`make menuconfig`)

```bash
make menuconfig
```

| Setting | Where in `make menuconfig` | Value |
|---|---|---|
| `BR2_TARGET_ROOTFS_CPIO` | Filesystem images → cpio the root filesystem (for use as an initial RAM filesystem) | on |
| `BR2_TARGET_ROOTFS_CPIO_GZIP` | same → Compression method | gzip |
| `BR2_TARGET_GENERIC_GETTY_PORT` | System configuration → Run a getty (login prompt) after boot → TTY port | `hvc1` |
| `BR2_TARGET_GENERIC_HOSTNAME` | System configuration → System hostname | empty |
| `BR2_SYSTEM_DHCP` | System configuration → Network interface to configure through DHCP | empty |
| `BR2_PACKAGE_SOCAT` | Target packages → Networking applications → socat | on (optional) |

Why:
- **cpio:** Mobius gives a Linux VM its root file system as an initramfs.
  Keep the board's other images (ext4, the SD card image) if you also boot
  Linux on the board directly.
- **getty on `hvc1`:** each Linux VM has two consoles. `hvc0` gets the
  kernel's messages; `hvc1` is where your typing goes when the Mobius
  console is on that VM. The stock defconfigs put the login prompt on the
  board's UART.
- **No host name:** Mobius names each VM that has a network adapter after
  its `name` in the configuration, through the kernel's `ip=` option. A
  host name here would give every VM the same one.
- **No DHCP:** Mobius sets the first network adapter's address through
  `ip=`. The Raspberry Pi defconfigs run a DHCP client on `eth0`, which
  finds no DHCP server on the virtual network and clears that address.
- **socat:** for virtual sockets (`VSOCK-LISTEN`, `VSOCK-CONNECT`) and TCP.

**Or use the fragment.**
[`examples/linux/buildroot-mobius.fragment`](../examples/linux/buildroot-mobius.fragment)
has these settings, to add after the board's defconfig. `MOBIUS_SDK` is
where this SDK is:

```bash
cat configs/zynqmp_zcu102_defconfig $MOBIUS_SDK/examples/linux/buildroot-mobius.fragment > configs/mobius_zcu102_defconfig
make mobius_zcu102_defconfig
```

The `warning: override: reassigning to symbol` lines are expected.

Save your Buildroot configuration as your project's defconfig:

```bash
make savedefconfig BR2_DEFCONFIG=<your project>/buildroot_defconfig
```

## 6. Build

```bash
make
```

The results are in `output/images/`:

```bash
ls -l output/images/Image output/images/rootfs.cpio.gz
```

Check that the kernel options made it in (all should be `=y`):

```bash
grep -E 'CONFIG_(VIRTIO_MMIO|VIRTIO_CONSOLE|SERIAL_XILINX_PS_UART|VIRTIO_NET|IP_PNP|VSOCKETS|VIRTIO_VSOCKETS)=' output/build/linux-*/.config
```

After a change, `make` rebuilds what changed. After `make linux-menuconfig`,
run `make linux-rebuild all`; after changing the fragment list,
`make linux-reconfigure all`.

## 7. Run it on Mobius

Copy the two files to where the example configurations expect them:

```bash
mkdir -p $MOBIUS_SDK/examples/images/linux
cp output/images/Image output/images/rootfs.cpio.gz $MOBIUS_SDK/examples/images/linux/
```

In a Mobius configuration, a Linux VM names them in `[vm.linux]` (paths are
relative to the configuration file):

```toml
[[vm]]
name = "linux0"
os   = "linux"
# ...

[vm.linux]
kernel    = "images/linux/Image"
initramfs = "images/linux/rootfs.cpio.gz"
```

Build the system, for example for the ZCU102:

```bash
cd $MOBIUS_SDK
./mobius-build --config examples/zcu102-two-linux.toml --release releases/v0.1.0/mobius-zcu102-0.1.0.tar.gz
```

The ZCU102 system also runs in QEMU:

```bash
./mobius-run-qemu examples/zcu102-two-linux.itb
```

On a board, add the board's device tree, `--fdt <board.dtb>` (Buildroot
puts it in `output/images/`), and boot the `.itb` with U-Boot: on a
Raspberry Pi as [boot-raspberry-pi.md](boot-raspberry-pi.md) shows (the same
Buildroot folder gives you U-Boot and the firmware), on the ZCU102 as
[boot-zcu102.md](boot-zcu102.md) shows.

At the Mobius menu, `1` and Enter goes to linux0. Log in as `root` (no
password). `Ctrl-]` `2` switches to linux1, and `Ctrl-]` `n` shows the
virtual network's traffic.

The VMs are on the virtual network `lan0`, linux0 at 10.0.0.2 and linux1 at
10.0.0.3:

```
# ping -c 3 10.0.0.3
```

They can also talk over virtual sockets (vsock): linux0's address (CID) is
3 and linux1's is 4. On linux1, start a listener on port 5000 that prints
what it receives (`,fork`: it keeps listening after each connection;
`Ctrl-C` stops it):

```
# socat -u VSOCK-LISTEN:5000,fork STDOUT
```

Leave it running in the foreground: a background job (`&`) that writes to
the console is stopped by the shell ("Stopped (tty output)").

then on linux0:

```
# echo hello | socat - VSOCK-CONNECT:4:5000
```

and switch back to linux1 (`Ctrl-]` `2`): it printed `hello`. A VM's
output while the console is on another VM is kept, and shown when you
switch to it.

`poweroff` stops only that VM; the others run on.

At boot, `Starting network: ip: RTNETLINK answers: File exists` and `FAIL`
are harmless: the kernel has already set up the network from Mobius's
`ip=` option, so Buildroot's network script finds it done.

## What Mobius gives the kernel

Useful if you build your guest another way (Yocto, PetaLinux, your own
kernel tree): the kernel needs the options of step 4, and the root file
system an `/init` and something on `/dev/hvc1`.

Mobius writes the VM's device tree, with this command line:

```
console=hvc0 earlycon=cdns,<virtual UART address> rdinit=/init [ip=<address>:::<netmask>:<VM name>:eth0:off] [vm.linux.bootargs]
```

- `ip=` is there when the VM has a network adapter with an `ipv4` address.
- Add your own options with `bootargs` in `[vm.linux]`.
- `rdinit=/init`: Buildroot's cpio root file system has an `/init` that
  mounts `/dev` and starts BusyBox init. Yours needs one too.
- The login prompt in your own `/etc/inittab`:
  `hvc1::respawn:/sbin/getty -L hvc1 0 vt100`.

### Sizes

The kernel and the unpacked initramfs must fit in the VM's RAM
(`[vm.memory] size`), with room to run. `mobius-build` puts the kernel and
initramfs of every Linux VM into the one boot image (`.itb`), so their
sizes add up; the example configurations leave room for two Linux VMs
(`[boot] fit_size`, and `image_size` on the Raspberry Pis). If your guest
grows, `mobius-build` says what no longer fits.

## Adding to the guest

- **Packages:** `make menuconfig` → Target packages. For example
  Networking applications → dropbear (ssh) or mosquitto (MQTT).
- **Your own files:** System configuration → Root filesystem overlay
  directories. Files in that folder are copied into the root file system.
- **Kernel options:** `make linux-menuconfig`, then `make linux-rebuild all`.

## Licenses

The kernel, BusyBox and the GNU C Library are free software under the GPL
and LGPL. When you ship these images to others, in a product or a download,
those licenses ask you to offer their source too. Buildroot collects it,
with the license texts:

```bash
make legal-info
```

The result is in `output/legal-info/`. The Buildroot manual's chapter on
[legal notice and licensing](https://buildroot.org/downloads/manual/manual.html#legal-info)
explains what it contains.
