<!-- Copyright (c) 2026 John LeClair -->
# Möbius roadmap

Features planned for Möbius, and where each one is done, board by board.
A box is ticked when the feature has run on that board, not just built.

| Mark | Meaning |
|---|---|
| ✅ | done: runs on this board, in a release |
| 🔜 | done: runs on this board; it comes with the next release |
| 🟡 | implemented, not yet run on this board (tested only in QEMU, for example) |
| ⬜ | planned |
| ➖ | not on this board (the hardware isn't there) |

## The chart

| Feature | Xilinx Zynq UltraScale+ ⁶ | Raspberry Pi 4B | Raspberry Pi 5 | TI AM62x (GP) ⁹ | TI AM62x (HS) ⁹ ¹⁰ |
|---|:-:|:-:|:-:|:-:|:-:|
| **Boot** | | | | | |
| UEFI boot | | ⬜ | ⬜ | | |
| **Virtual devices** | | | | | |
| virtio-console | ✅ | ✅ | ✅ | ✅ | ⬜ |
| virtio-vsock (virtual sockets between VMs) | ✅ | ✅ | ✅ | ✅ | ⬜ |
| Virtual network adapters (virtio-net) between VMs | ✅ | ✅ | ✅ | ✅ | ⬜ |
| Virtual network adapters to the board's network | ✅ | ✅ | ⬜ ¹ | ⬜ | ⬜ |
| **CPUs** | | | | | |
| VMs with more than one core | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ |
| Several VMs sharing a core | ✅ | ✅ | ✅ | ⬜ | ⬜ |
| **Memory** | | | | | |
| Use all of the board's RAM | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ |
| **Storage** | | | | | |
| Large Linux root file system on SD card or eMMC | ✅ ⁴ | ✅ ⁴ | ✅ ⁴ | ⬜ | ⬜ |
| **Linux VMs** | | | | | |
| Docker (containers) in a Linux VM | ⬜ ⁸ | ⬜ ⁸ | ⬜ ⁸ | ⬜ | ⬜ |
| **Bare-metal and RTOS VMs** | | | | | |
| Native virtual platform (a board's native image runs in a VM, unchanged) | ⬜ ¹³ | ⬜ | ⬜ | ⬜ | ⬜ |
| Single-image FreeRTOS (one build runs in VMs on every board, GICv2 or GICv3) | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ |
| **Simple pass-through** | | | | | |
| GPIO | ✅ | ✅ | ✅ ¹ | ⬜ | ⬜ |
| SPI | 🟡 ⁷ | ✅ | ✅ ¹ | ⬜ | ⬜ |
| I2C | ✅ | ✅ | ✅ ¹ | ⬜ | ⬜ |
| **Complex pass-through** | | | | | |
| PCIe | ⬜ | ⬜ ² | ⬜ | ➖ | ➖ |
| Network adapter | ✅ | ✅ | ✅ ¹ | ⬜ | ⬜ |
| FPGA (PL) | ✅ ¹² | ➖ | ➖ | ➖ | ➖ |
| Display | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ |
| USB | ⬜ | ⬜ ² | ✅ ¹ ¹¹ | ⬜ | ⬜ |
| RP1 devices in different VMs | ➖ | ➖ | ⬜ ¹ | ➖ | ➖ |
| MMC (SD card) | ✅ | ✅ | ✅ | ⬜ | ⬜ |
| eMMC | ➖ | ➖ | ➖ ³ | ⬜ | ⬜ |
| 🛡️ **MÖBIUS VANGUARD: security** ([what it is](#möbius-vanguard)) 🛡️ | | | | | |
| 🛡️ Verified boot of every VM (signed images and configuration) | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ |
| 🛡️ Measured boot (remote attestation) | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ |
| 🛡️ Guest kernel code integrity | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ |
| 🛡️ Read-only after boot | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ |
| 🛡️ System register guard | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ |
| 🛡️ Execution allow-list | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ |
| 🛡️ Communication policy between VMs | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ |
| 🛡️ Secure-side DMA enforcement (PL) | ⬜ | ➖ | ➖ | ➖ | ➖ |
| 🛡️ Security events and audit log | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ |
| 🛡️ Response policies (log, stop, restart, cut off) | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ |
| 🛡️ Health watchdog | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ |
| 🛡️ Timing isolation | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ |
| 🛡️ Production lockdown | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ |
| 🛡️ Signed updates with rollback | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ |

¹ On the Pi 5, these controllers are in the RP1 chip, which is connected
to the BCM2712 over PCIe. A Linux VM owns RP1 as one device, with all of
them: its Ethernet, USB, and the 40-pin header's GPIO, I2C, SPI and UART.
The gateway to the board's network (a Linux VM that owns RP1's Ethernet
and forwards for the others) is still to try.
² On the Pi 4B, USB is the VL805 controller on the SoC's PCIe link: USB
pass-through is PCIe pass-through.
³ None of these boards has eMMC. It comes with boards that do, such as the
Compute Module 4 and TI AM62x boards.
⁴ On the SD card: these boards have no eMMC (see ³).
⁷ Runs in QEMU's ZCU102 model; not tried on the board yet, whose test design
(the Vitis ZCU102 base platform) doesn't enable the SPI controllers.
⁸ Needs the large root file system (above) for the images and their data.
⁶ Zynq UltraScale+ MPSoC devices in general: Mobius uses what they share
(the Cortex-A53 cores, the GIC, the UARTs). Tested on the AMD Xilinx
ZCU102; the release archive is built for it (`mobius-zcu102`).
⁹ The AM62x (four Cortex-A53 cores) has a GICv3 interrupt controller, so
its VMs get Möbius's virtual GICv3: Linux sees an `arm,gic-v3`, and FreeRTOS
images are built for the GICv3 flavor of the virtual platform. In release
0.4.0, for the BeaglePlay (AM625, a GP part; `mobius-beagleplay`,
docs/boot-beagleplay.md), with the board's own boot chain (U-Boot at EL2):
FreeRTOS VMs, Linux VMs, and two Linux VMs with vsock and a virtual network
between them ran on it. Its clocks and power go through TI's system firmware (TI-SCI), which the
boot firmware sets up for the VMs' devices, as on the Zynq UltraScale+. It
has no PCIe.
¹⁰ HS (high-security) AM62x parts boot only images signed with the
product's own keys: Möbius's boot image is signed for them in the same boot
chain.
¹¹ Run with a USB 2 device; a USB 3 device is still to try.

¹² Run on the ZCU102 with a test design: an AXI GPIO (the PL's LEDs and DIP
switches, with their interrupt) and an AXI CDMA whose DMA the SMMU limits
to its VM's RAM. A PL DMA master must make non-secure accesses: the SMMU
doesn't check secure ones.

¹³ On the Zynq UltraScale+, today's virtual platform already uses the
ZynqMP's own GIC and UART0 addresses: a Vitis standalone app built for EL1
non-secure runs in a VM (`os = "standalone"`), with its tick from the
generic timer.

A new board adds a column.

## For every board

| Feature | Status |
|---|:-:|
| Device tree import for pass-through: a command-line tool | ⬜ |
| Device tree import for pass-through: a GUI | ⬜ |
| Formal proof of the Möbius VMM | ⬜ |

**Device tree import for pass-through.** A board's devices that VMs can own
are described in its device catalog (`[device.<name>]` entries: registers,
interrupts, Linux `compatible`, clocks, properties). Writing an entry by hand
means reading the board's device tree. The import tool does it from the
board's `.dtb` or `.dts`: it translates each node's registers through its
parent buses to physical addresses, follows its interrupts to the GIC,
finds devices that share an interrupt or a register page, carries over the
chips on a bus as child nodes, and warns about what a VM can't have or what
must be set up at boot (clocks, resets, pins, DMA channels). Clock rates,
which the device tree doesn't hold, come from the hardware design where
there is one (a Xilinx `.xsa`) or are entered by hand.
- **Command-line tool first:** `mobius-dt-import board.dtb <node>` prints the
  catalog entry and its warnings.
- **Then a GUI:** the device tree as a tree view; tick the nodes to pass
  through, choose the VM for each, edit clock rates, and see conflicts
  (shared interrupts or pages, missing dependencies) as you go. It writes
  the catalog entries and each VM's `devices = [...]`.
- Later, the same tool imports the ZynqMP's FPGA (PL) devices from the
  hardware design.

**Formal proof of the Möbius VMM.** A machine-checked mathematical proof,
built mainly in [Rocq](https://rocq-prover.org/) (formerly Coq), that the
VMM's C code, and the machine code compiled from it, does exactly what its
high-level specification says. From that specification come strong safety
and security properties, for example that one VM can never read or change
another VM's memory or devices. A proof covers what the specification
states and what the proof assumes (such as the NOVA microhypervisor and the
hardware behaving as documented); both will be published with it.

## Running in QEMU

For trying Möbius without a board. Only standard QEMU is needed (for
example Ubuntu's `qemu-system-arm` package), no vendor tools.

| Feature | Status |
|---|:-:|
| `mobius-run-qemu`: run a Möbius image in QEMU | ✅ |
| ZCU102 releases in QEMU's ZCU102 model | ✅ |
| `qemu-virt` board: QEMU's generic `virt` machine (GICv2) | ✅ |
| `qemu-virt-gicv3` board: `virt` with a GICv3 | ✅ ⁵ |

⁵ With Möbius's virtual GICv3, the same as the TI AM62x boards' VMs get.

**`mobius-run-qemu`.** A command in the SDK that boots the image
`mobius-build` made in QEMU, the way U-Boot's `bootm` would on the board:
`mobius-run-qemu my-system.itb`. The board's device tree for
`mobius-build --fdt` becomes optional for images that only run in QEMU.

**ZCU102 releases in QEMU's ZCU102 model.** QEMU's `xlnx-zcu102` machine has
the board's GIC, UARTs and memory map, so the very same ZCU102 release and
image run in QEMU and on the board.

**`qemu-virt` board.** In release 0.4.0 (`mobius-qemu-virt`,
`examples/qemu-virt-two-vms.toml`). QEMU's generic `virt` machine, in every
QEMU on Linux, macOS and Windows, as a board of its own with its own release
archive. It is
the stand-in for the Raspberry Pi boards (QEMU has no usable model of them):
guests are built for the Möbius virtual platform, so a FreeRTOS or Linux VM
tested on `qemu-virt` runs unchanged on a Raspberry Pi 4B or 5; only the
board section and addresses of the configuration differ. The RAM size is
yours to choose.

**`qemu-virt-gicv3` board.** In release 0.4.0 (`mobius-qemu-virt-gicv3`,
`examples/qemu-virt-gicv3-two-vms.toml`). The same with a GICv3: the
stand-in for the TI AM62x boards, which QEMU doesn't model either. Its
guests are built for the GICv3 flavor of the virtual platform, as the
BeaglePlay's are.

## What each feature means

**UEFI boot.** Today the Raspberry Pis start Möbius from U-Boot, which
loads the boot image and jumps to it. With UEFI, the boot image is also a
standard UEFI application (`EFI/BOOT/BOOTAA64.EFI`): the board's UEFI
firmware, U-Boot's own UEFI or the community EDK2 firmware for the Pi,
starts it, it loads its parts itself and then hands the board over to
Möbius. UEFI also brings UEFI Secure Boot: the firmware starts only boot
images signed with your keys.

**virtio-console.** Each Linux VM gets a standard virtio console
(`/dev/hvc0` for the kernel's messages, `/dev/hvc1` for a shell), carried to
the board's serial console. No Möbius-specific driver is needed in the
guest: Linux's own virtio drivers are used.

**virtio-vsock.** Virtual sockets between VMs: a VM opens an `AF_VSOCK`
socket to another VM's address (its CID), as with network sockets but
without a network. The configuration says which VMs may talk to which.
Linux to Linux today.

**Virtual network adapters (virtio-net) between VMs.** Each VM can get one
or more standard virtio network adapters; in Linux they are ordinary
network interfaces (`eth0`, ...) with Linux's own virtio driver. Möbius
connects them through a virtual switch, so VMs talk to each other over
TCP/IP (ping, ssh, HTTP, MQTT) as if they were on a LAN, without any
network hardware. The configuration says which VMs are on which virtual
network, and only those can reach each other.

**Virtual network adapters to the board's network.** A virtual network
that also reaches the board's own Ethernet port, so VMs can talk to other
machines. One VM owns the real network adapter (see "Network adapter"
pass-through below) and forwards between it and the virtual network, as a
bridge, router or firewall, so the other VMs never touch the hardware.
Done on the Zynq UltraScale+ (the ZCU102) and the Raspberry Pi 4B, in
release 0.2.0: a gateway VM owns the Ethernet controller, and Linux in it
routes for the others (docs/passthrough.md, `examples/zcu102-gateway.toml`,
`examples/rpi4b-gateway.toml`).

**VMs with more than one core.** Today each VM runs on one physical core.
The goal is that a VM can have several cores (for example a Linux VM on
two or three of the four), each running one of its virtual CPUs, while
other VMs keep their own cores. Linux in the VM starts its other CPUs the
usual way (PSCI), and its CPUs send each other interrupts through the
virtual GIC. The configuration says which cores each VM gets.

**Several VMs sharing a core.** Done on the Zynq UltraScale+ and both
Raspberry Pis, in release 0.3.0 (`examples/<board>-shared-core.toml`); on
the TI AM62x it is still to try.
Before, each VM had a core of its own, so a board ran at most as many VMs
as it has cores (less the one Möbius uses). Now several VMs can run on the
same core, taking turns: the NOVA microhypervisor's scheduler runs them by
priority, and VMs of the same priority share the core in time slices of
the budget the configuration gives each one. A VM that has nothing to do
(waiting in WFI) gives the core to the others at once. This lets a board
run more VMs than it has cores, for example several small FreeRTOS VMs on
one core.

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

The first way is done on all three boards, in release 0.3.0:
a Linux VM owns the SD card controller and boots its root file system from
the card's second partition (Buildroot's ext4 image), with no initramfs.

**Docker (containers) in a Linux VM.** Run Docker, or another container
engine such as Podman, inside a Linux VM, so applications can be shipped
and updated as container images while the VM keeps them apart from the
rest of the system. The guest kernel needs the container options
(namespaces, cgroups, overlayfs, bridge networking and netfilter), and the
root file system needs the engine (Buildroot has `docker-engine`). The
images and their data need room, so this comes with the large root file
system on SD card or eMMC; containers reach other VMs and the outside
through the VM's network adapters.

**Native virtual platform.** Today every bare-metal or RTOS VM is built for
the Möbius virtual platform: one fixed guest address map (the GIC at
0xF901_0000, the UART at 0xFF00_0000, virtio at 0xA000_0000) on every board
of a GIC generation, so one image runs on all of them. A FreeRTOS or
bare-metal image built for the board itself (its native addresses) should
run in a VM as well, with nothing to configure:
- **The VM's image loader tells the two kinds apart:** a Möbius guest image
  has a Möbius header; a native image is a plain ELF or binary without one.
  The configuration names either the same way (`image = "app.elf"`), and
  `mobius-build` needs nothing more.
- **A native image gets the board's native map:** the VMM puts the VM's
  virtual GIC and UART at the board's real addresses (from the board and
  SoC data, which list them), emulates the board's UART type (Cadence on
  the Zynq UltraScale+, PL011 on the Raspberry Pis, 16550 on the TI AM62x),
  and the guest's RAM at the image's load address. The image's code is not
  changed: Möbius moves its devices, not the image's addresses, so the
  image finds everything where it was built to find it.
- **What stays the user's part:** the image must be built for EL1
  non-secure (not EL3, Vitis's default) and must not need firmware calls
  (SMC: the PMU's power calls, TI-SCI); other devices it uses (for example
  a ZynqMP TTC as its tick) must be passed through to it; and it must be
  built for the board's SoC (a ZCU102 image doesn't run on a BeaglePlay,
  in a VM or natively).
Linux needs none of this: it finds its hardware in the device tree that
Möbius writes, and the board's own kernel runs with the virtio options.

**Single-image FreeRTOS.** Today a FreeRTOS application is built twice, once
for each flavor of the virtual platform: `vplat-gicv2-16M` for VMs on the
Zynq UltraScale+, the Raspberry Pis and `qemu-virt`, and `vplat-gicv3-16M`
for VMs on the TI AM62x and `qemu-virt-gicv3`. The two builds differ only in
how they drive the GIC (GICv2's memory-mapped CPU interface, or GICv3's
system registers and redistributor); every other address is the same. With
this feature, one build runs in a VM on every board:
- **The guest picks its GIC at start-up:** before it touches the GIC, the
  FreeRTOS port layer (`port_nova.c` in mobius-guests) reads one register
  (`ID_AA64PFR0_EL1.GIC`, or the distributor's `GICD_PIDR2`) and uses the
  matching code path from then on. The interrupt entry code (the port's
  `portASM.S`, which picks its GIC instructions at compile time today) gets
  the same run-time choice.
- **Möbius doesn't change:** the VMM already answers those registers for
  the VM's GIC flavor.
- **One image in the SDK:** `examples/images/` holds one `freertos0.img`
  and `freertos1.img` for all boards, with no `gicv3/` folder.
- **The limits stay:** the image is built for the Möbius virtual platform
  (in a VM, not natively; that is the native virtual platform above), and
  for one guest RAM size (16 MiB at 0x4000_0000).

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
    configuration. Later, the secure firmware (TF-A) will block secure PL
    accesses, so a wrong bitstream can't reach around the SMMU.
  - **Display:** the board's display output (ZCU102 DisplayPort, the
    Raspberry Pi HDMI outputs).
  - **USB:** a USB host controller and the devices on it.
  - **RP1 devices in different VMs:** on the Pi 5, the RP1 chip's devices
    (its UARTs, SPI and I2C controllers, GPIO pins, Ethernet, USB) go to
    different VMs, one each, instead of all of RP1 to one Linux VM. Möbius
    sets up RP1's PCIe link and interrupts itself at boot, so no VM touches
    PCIe, and it checks the few registers RP1's devices share (interrupt
    acknowledges, GPIO pins), so a VM reaches only its own. A VM with RP1's
    Ethernet or USB is trusted as much as Möbius (their DMA has no IOMMU);
    a VM with only UARTs, SPI, I2C or GPIO pins needn't be.
  - **MMC:** the SD card controller. The boot loader uses it first; after
    boot one VM owns it.
  - **eMMC:** soldered-on flash, on boards that have it.

A device that does DMA must only reach its own VM's memory. Where the SoC
has an IOMMU in front of the device (the ZynqMP's SMMU), Möbius uses it to
enforce that. Where there is none, the device could reach any memory, so it
should only go to a VM you trust as much as the hypervisor; the docs will
say which devices on which boards that applies to.

## Möbius Vanguard

Möbius Vanguard is the security layer of Möbius: protection that runs below
the guests, in the hypervisor and the VMMs, so a guest can't turn it off,
even after an attacker takes over the guest's kernel. It watches and
enforces from outside the guest, with no agent inside it and no change to
the guest's code, so it works the same for Linux, FreeRTOS and bare-metal
VMs. Möbius already gives the base it builds on: the NOVA microhypervisor
is small, each VM has its own VMM, each VM's memory and devices are its
own (checked when the configuration is built), and DMA is limited to the
VM's RAM where the SoC has an IOMMU. Vanguard adds guarding what runs
inside each VM, proving what was booted, and acting when something goes
wrong.

Security features to implement:

- **Verified boot of every VM:** Möbius checks a signature on each guest
  image, and on the configuration, before it starts a VM, with the keys
  the board's own secure boot uses (the AM62x HS parts, the ZynqMP's
  secure boot). An image that doesn't match doesn't run.
- **Measured boot:** Möbius records a hash of each image and of the
  configuration, so a remote server can check what the board booted
  (remote attestation).
- **Guest kernel code integrity:** the guest kernel's code pages are
  mapped execute-only from below (in the second stage of address
  translation), and its data pages never executable. A guest that tries
  to change its kernel code, or run code from data, is stopped, even with
  full control of its own page tables.
- **Read-only after boot:** guest memory that must not change once the
  guest is up (the kernel's read-only data, its exception vectors, its
  system call table) is locked from below.
- **System register guard:** the VMM traps and checks guest writes to the
  registers that control memory protection (turning off the MMU or WXN,
  moving the exception vectors), and refuses the ones the policy forbids.
- **Execution allow-list:** only known code runs in a guest: each code page
  is checked against a list of hashes (for Linux: the kernel and its
  modules) the first time it is executed.
- **Communication policy:** the configuration says which VMs may talk to
  which (virtio-vsock ports, virtual network links); everything else is
  blocked in the VMMs, not in the guests.
- **Secure-side DMA enforcement:** on the Zynq UltraScale+, programmable
  logic DMA is limited to its VM's memory even when it makes secure
  accesses (with the SMMU's secure side or the DDR memory protection
  units), not only when it is non-secure.
- **Security events and audit log:** every violation (a blocked write, an
  unknown code page, a refused register write, a blocked connection) is
  recorded by Möbius in a log the guests can't change, and can be sent to
  a monitoring VM or a remote server.
- **Response policies:** per VM, the configuration says what happens on a
  violation: log only, stop the VM, restart it from its verified image, or
  cut it off from the other VMs and the network.
- **Health watchdog:** Möbius restarts a VM that stops responding (no
  heartbeat), so one failed or attacked VM doesn't take its service down
  for good.
- **Timing isolation:** VMs that handle secrets get cores of their own
  (no core sharing), which limits what another VM can learn from shared
  caches and timing.
- **Production lockdown:** a release build turns off debug access (the
  GDB stub, the debug console) and rejects configurations that would turn
  it back on.
- **Signed updates with rollback:** new guest images are installed only
  when their signature checks, into a second slot, with a fallback to the
  last good image if the new one doesn't come up.
