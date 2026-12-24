# Möbius roadmap

Features planned for Möbius, and where each one is done, board by board.
A box is ticked when the feature has run on that board, not just built.

| Mark | Meaning |
|---|---|
| ✅ | done: runs on this board |
| ⬜ | planned |
| ➖ | not on this board (the hardware isn't there) |

## The chart

| Feature | ZCU102 | Raspberry Pi 4B | Raspberry Pi 5 |
|---|:-:|:-:|:-:|
| **Virtual devices** | | | |
| virtio-console | ✅ | ✅ | ✅ |
| virtio-vsock (virtual sockets between VMs) | ✅ | ✅ | ✅ |
| **Memory** | | | |
| Use all of the board's RAM | ⬜ | ⬜ | ⬜ |
| **Storage** | | | |
| Large Linux root file system on SD card or eMMC | ⬜ ⁴ | ⬜ ⁴ | ⬜ ⁴ |
| **Simple pass-through** | | | |
| GPIO | ⬜ | ⬜ | ⬜ ¹ |
| SPI | ⬜ | ⬜ | ⬜ ¹ |
| I2C | ⬜ | ⬜ | ⬜ ¹ |
| **Complex pass-through** | | | |
| PCIe | ⬜ | ⬜ ² | ⬜ |
| Network adapter | ⬜ | ⬜ | ⬜ ¹ |
| FPGA (PL) | ⬜ | ➖ | ➖ |
| Display | ⬜ | ⬜ | ⬜ |
| USB | ⬜ | ⬜ ² | ⬜ ¹ |
| MMC (SD card) | ⬜ | ⬜ | ⬜ |
| eMMC | ➖ | ➖ | ➖ ³ |

¹ On the Pi 5, these controllers are in the RP1 chip, which is connected
to the BCM2712 over PCIe. They need PCIe pass-through first.
² On the Pi 4B, USB is the VL805 controller on the SoC's PCIe link: USB
pass-through is PCIe pass-through.
³ None of these boards has eMMC. It comes with boards that do, such as the
Compute Module 4 and TI AM62x boards.
⁴ On the SD card: these boards have no eMMC (see ³).

A new board adds a column.

## For every board

| Feature | Status |
|---|:-:|
| Formal proof of the Möbius VMM | ⬜ |

**Formal proof of the Möbius VMM.** A machine-checked mathematical proof,
built mainly in [Rocq](https://rocq-prover.org/) (formerly Coq), that the
VMM's C code, and the machine code compiled from it, does exactly what its
high-level specification says. From that specification come strong safety
and security properties, for example that one VM can never read or change
another VM's memory or devices. A proof covers what the specification
states and what the proof assumes (such as the NOVA microhypervisor and the
hardware behaving as documented); both will be published with it.

## What each feature means

**virtio-console.** Each Linux VM gets a standard virtio console
(`/dev/hvc0` for the kernel's messages, `/dev/hvc1` for a shell), carried to
the board's serial console. No Möbius-specific driver is needed in the
guest: Linux's own virtio drivers are used.

**virtio-vsock.** Virtual sockets between VMs: a VM opens an `AF_VSOCK`
socket to another VM's address (its CID), as with network sockets but
without a network. The configuration says which VMs may talk to which.
Linux to Linux today.

**Use all of the board's RAM.** Today a configuration uses part of the RAM
(for example the first 2 GiB on a Pi 5). The goal is that VMs can use all
the RAM the board has, including RAM above 4 GiB (the ZCU102's second DDR
bank, the larger Pi 4B and Pi 5 models).

**Large Linux root file system on SD card or eMMC.** Today a Linux VM's
root file system is an initramfs, packed into the boot image and held in
the VM's RAM, so it must stay small. The goal is a full root file system
(a distribution, your application, its data) in a partition on the SD card
or eMMC, mounted by the VM, so its size is no longer limited by RAM. Two
ways, likely both in time:
- **MMC or eMMC pass-through** (below): one VM owns the controller and
  mounts its root file system directly, with full speed;
- **a virtual disk (virtio-blk):** Möbius gives each VM its own partition
  as a disk, so several VMs can each have a root file system on the same
  card.

**Pass-through** gives one VM a real device: the device's registers are
mapped into that VM, and its interrupts go to that VM. The VM's own driver
runs it (in Linux, the normal driver), with no VMM in between. A device
belongs to one VM; Möbius checks that no two VMs get the same one.

- **Simple pass-through:** GPIO, SPI and I2C controllers. Each is a block of
  registers and an interrupt. (Caveat: on many SoCs a GPIO block covers pins
  that other devices use too; the configuration names which pins a VM gets.)
- **Complex pass-through:** devices that read and write memory themselves
  (DMA), or that need clocks, power or reset set up by firmware:
  - **PCIe:** a PCIe controller and what's behind it.
  - **Network adapter:** the Ethernet controller (ZCU102 GEM, Pi 4B GENET,
    Pi 5 RP1 Ethernet).
  - **FPGA (PL):** your IP in the ZynqMP's programmable logic (its
    registers, interrupts and, where used, DMA), described in the
    configuration.
  - **Display:** the board's display output (ZCU102 DisplayPort, the
    Raspberry Pi HDMI outputs).
  - **USB:** a USB host controller and the devices on it.
  - **MMC:** the SD card controller. The boot loader uses it first; after
    boot one VM owns it.
  - **eMMC:** soldered-on flash, on boards that have it.

A device that does DMA must only reach its own VM's memory. Where the SoC
has an IOMMU in front of the device (the ZynqMP's SMMU), Möbius uses it to
enforce that. Where there is none, the device could reach any memory, so it
should only go to a VM you trust as much as the hypervisor; the docs will
say which devices on which boards that applies to.
