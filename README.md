# Mobius — FreeRTOS on the NOVA microhypervisor (Xilinx ZCU102)

Mobius runs one or more FreeRTOS partitions, each a virtual machine on its own
physical core, on the NOVA microhypervisor (`NOVA/`, built with
`BOARD=xilinx_zynq_zcu102`). The VMs, with their core, guest RAM, console,
application and scheduling parameters, come from one TOML file (one `[[vm]]`
table per VM). Each guest's console output goes through a virtual UART: every
guest write traps into NOVA, which passes it to the VMM, which writes it to the
physical UART named in the TOML file.

```
 ┌──────────────── core 0 ───────────────┐   ┌──────── core 1 (vm[0].cpu) ─────────┐
 │ root task / VMM  (EL0, NOVA root PD)   │   │ FreeRTOS VM 'freertos0' (EL1, 1 vCPU)│
 │  builds every guest PD from the TOML,  │   │  guest/app  · vUART · vGICD · GICV   │
 │  then sleeps                           │   └──────────────────┬──────────────────┘
 │                                        │   ┌──────── core 2 (vm[1].cpu) ─────────┐
 │ one exit-handler EC per VM, on that    │   │ FreeRTOS VM 'freertos1' (EL1, 1 vCPU)│
 │ VM's core ◄────────────────────────────┼───│  guest/app2 · vUART · vGICD · GICV   │
 │  vUART models ──► physical UART0/UART1 │   └──────────────────┬──────────────────┘
 └────────────────────────────────────────┘      portal IPC: MMIO abort, WFI, vTimer, …
 ┌────────────────────────── NOVA microhypervisor (EL2) ────────────────────────────────┐
 └──────────────────────────────────────────────────────────────────────────────────────┘
```

## Getting the source

NOVA is a git submodule (upstream `github.com/udosteinberg/NOVA`, pinned to
tag `release-26.43.0`), so clone recursively:

```bash
git clone --recursive <this repository's URL> mobius
```

In an existing clone without NOVA, run `git submodule update --init`. NOVA is
built **unmodified** from that submodule with the compiler it requires (see
[Toolchains](#toolchains)).

The ready-to-boot images of the default (one-VM) configuration,
`build/sd/mobius.bin` and `build/sd/freertos0.img`, are committed for anyone who wants to try the
board without building. Refresh them with `make bootbin` before committing a
new version. `BOOT.BIN` is **not**
committed. Build it locally with `make bootbin` (see "Booting on a ZCU102
board"), or use any `BOOT.BIN` whose U-Boot runs at EL2.

## Requirements

| What | Used for | Where it comes from |
|---|---|---|
| Arm GNU Toolchain 15.2.Rel1, `aarch64-none-elf` (GCC 15.2.1, binutils 2.45.1) | building NOVA | Arm, installed to `~/tools` (see [Toolchains](#toolchains)) |
| Vitis 2024.2 aarch64 compiler (GCC 13.3) | FreeRTOS guest, VMM, boot shim | `/tools/Xilinx/Vitis/2024.2/gnu/aarch64/lin/aarch64-none/` |
| FreeRTOS kernel V10.6.1 + ARM_CA53 port | the guest | Vitis 2024.2: `data/embeddedsw/ThirdParty/bsp/freertos10_xilinx_v1_16` |
| Python 3 | `tools/novacfg.py` (no extra packages, see below) | the OS |
| QEMU ≥ 6.2 (optional) | `make qemu` | the OS (`qemu-system-aarch64`) |

Change the paths with `make VITIS=… CROSS=… ARM_GCC=… NOVA_CROSS=… FREERTOS=…` if
your installs are elsewhere.

## Toolchains

Two compilers are used, one per program:

| Make variable | Builds | Default |
|---|---|---|
| `NOVA_CROSS` | NOVA | `$(ARM_GCC)/bin/aarch64-none-elf-`, with `ARM_GCC ?= ~/tools/arm-gnu-toolchain-15.2.rel1-x86_64-aarch64-none-elf` |
| `CROSS` | FreeRTOS guest, VMM, boot shim | Vitis 2024.2 GCC 13.3 |

NOVA requires GCC ≥ 14.4 and binutils ≥ 2.45, newer than Vitis 2024.2's GCC
13.3 and binutils 2.42. The FreeRTOS guest stays on the Vitis compiler, the one
AMD ships and tests its A53 FreeRTOS port with. Mixing compilers is safe
because the programs are never linked together. The guest talks to NOVA only
through the (virtual) hardware, the VMM only through NOVA's hypercall
interface, and the shim hands over fixed binary formats (Multiboot v2, ELF).
Everything linked into one program comes from one toolchain.

### Installing the NOVA toolchain (Arm GNU Toolchain 15.2.Rel1)

1. Download the **x86_64 Linux host / AArch64 bare-metal target
   (`aarch64-none-elf`)** package and its checksum from
   [Arm GNU Toolchain downloads](https://developer.arm.com/downloads/-/arm-gnu-toolchain-downloads)
   (release 15.2.Rel1). From the command line:

   ```bash
   mkdir -p ~/tools/download && cd ~/tools/download
   ```
   ```bash
   wget https://developer.arm.com/-/media/Files/downloads/gnu/15.2.rel1/binrel/arm-gnu-toolchain-15.2.rel1-x86_64-aarch64-none-elf.tar.xz
   ```
   ```bash
   wget https://developer.arm.com/-/media/Files/downloads/gnu/15.2.rel1/binrel/arm-gnu-toolchain-15.2.rel1-x86_64-aarch64-none-elf.tar.xz.sha256asc
   ```

   The archive is 95,935,004 bytes (91.5 MiB).

2. Check the download against Arm's checksum. It must print `OK`:

   ```bash
   sha256sum -c arm-gnu-toolchain-15.2.rel1-x86_64-aarch64-none-elf.tar.xz.sha256asc
   ```

   Expected SHA-256:
   `66f7ce7c1bf662f589a4caf440812375f3cd8000a033ccf0971127a0726d6921`.

3. Unpack it into `~/tools` (about 465 MiB; no root needed):

   ```bash
   tar -xf arm-gnu-toolchain-15.2.rel1-x86_64-aarch64-none-elf.tar.xz -C ~/tools
   ```

4. Check the versions:

   ```bash
   ~/tools/arm-gnu-toolchain-15.2.rel1-x86_64-aarch64-none-elf/bin/aarch64-none-elf-gcc --version
   ```

   It should report `15.2.1`, and `aarch64-none-elf-as --version` should report
   `2.45.1`. The tarball can be deleted afterwards.

That's all `make` needs: `NOVA_CROSS` points to this location by default. To
install somewhere else, pass `ARM_GCC=/path/to/arm-gnu-toolchain-15.2.rel1-x86_64-aarch64-none-elf`
or a full `NOVA_CROSS=/path/to/bin/aarch64-none-elf-` to `make`. If the
compiler isn't found, `make` stops with a message pointing here.

Building NOVA with this toolchain directly, outside this project's Makefile,
works with NOVA's own makefile:

```bash
make -C NOVA ARCH=aarch64 BOARD=xilinx_zynq_zcu102 PREFIX_aarch64=$HOME/tools/arm-gnu-toolchain-15.2.rel1-x86_64-aarch64-none-elf/bin/aarch64-none-elf-
```

That writes `NOVA/build-aarch64/aarch64-xilinx_zynq_zcu102-nova`, which NOVA's
own `.gitignore` covers.

## Build and run

```bash
make
```

```bash
make qemu
```

`make` produces one boot image plus one image per VM:

| File | Contents | Loaded at |
|---|---|---|
| `build/mobius.bin` (and `.elf`) | boot shim, NOVA, and the root task (VMM) | `boot.image_addr` (0x10000000) |
| `build/<vm name>.img`, e.g. `build/freertos0.img` | one FreeRTOS VM: a 128-byte header plus its flat binary | that VM's `image_addr` (0x11000000, 0x12000000, …) |

Each VM is a separate file, so it can be rebuilt and replaced without
rebuilding NOVA or the VMM (`make guest` builds only the VM images). Its header
records the memory layout the guest was built for: load address, RAM size
and virtual UART address. The VMM refuses a guest built for a different
layout and prints which setting differs. It also refuses a guest whose
checksum doesn't match. A refused VM isn't started; the other VMs still are.
Settings the guest keeps to itself, such as `tick_hz` and `heap_size`, can
differ between builds.

`make qemu` boots everything on QEMU's ZCU102 model with EL2 enabled; UART0 and
UART1 both print to the terminal (quit with `Ctrl-A x`). Use
`make qemu QEMU_SECS=10` for a run with a time limit, and
`make qemu QEMU_IMG_<vm>=path/to/<vm>.img` to run another build of one VM's
image, e.g. `QEMU_IMG_freertos1=other/freertos1.img`.

Two VMs, one per core, each with its own application:

```bash
make CONFIG=config/zcu102-two-vms.toml BUILD=build-2vm qemu
```

To build from a different configuration:

```bash
make CONFIG=config/my-partition.toml BUILD=build-my
```

Expected output (two-VM config, shortened):

```
NOVA Microhypervisor #ec4a879-0x0 (aarch64): ... [gcc 15.2.1]
...
[vmm] NOVA root task / FreeRTOS VMM (ZCU102), 2 VM(s)
[vmm] VM 'freertos0': core 1, prio 64, budget 10 ms, RAM 16 MiB @ phys 0x40000000 -> guest 0x40000000
[vmm] VM 'freertos1': core 2, prio 64, budget 10 ms, RAM 16 MiB @ phys 0x42000000 -> guest 0x40000000
[vmm] 2 of 2 VM(s) started
[freertos0] FreeRTOS V10.6.1 guest 'freertos0' on the NOVA microhypervisor
[freertos1] FreeRTOS V10.6.1 guest 'freertos1' (sensor demo) on the NOVA microhypervisor
[freertos0]   physical core   : 1 (MPIDR_EL1=0x80000001, ...)
[freertos1]   physical core   : 2 (MPIDR_EL1=0x80000002, configured: 2)
[freertos0] heartbeat 1: ticks=100  counter-ms=999  free-heap=223696
[freertos1] report 1: 200 samples  min=2004  max=2603  avg=2301  (tick 2000)
```

## Configuration (`config/*.toml`)

`config/zcu102-freertos.toml` defines one VM; `config/zcu102-two-vms.toml`
defines two. Each VM is a `[[vm]]` table, followed by its own `[vm.memory]`,
`[vm.console]` and `[vm.freertos]` sub-tables:

```toml
[[vm]]
name       = "freertos1"
cpu        = 2                   # its own core
app        = "guest/app2"        # its own application
image_addr = 0x1200_0000         # build/freertos1.img is loaded here

[vm.memory]
phys_base  = 0x4200_0000
size       = "16M"
guest_base = 0x4000_0000         # each VM has its own guest-physical address space

[vm.console]
backend    = "uart0"             # VMs may share a UART: lines are prefixed "[name] "

[vm.freertos]
tick_hz    = 1000
```

| Key | Meaning |
|---|---|
| `platform.board` | NOVA `BOARD=` (only `xilinx_zynq_zcu102`) |
| `platform.cpus`, `[[platform.ram]]` | cores present; DRAM banks that VMs may use (one `[[platform.ram]]` table per bank) |
| `nova.load_addr` | where the shim relocates NOVA (16 MiB aligned; NOVA claims 64 MiB) |
| `nova.cmdline` | NOVA options, e.g. `nosmmu`, `nouart` |
| `boot.image_addr` | load address of `mobius.bin` (2 MiB aligned; 16 MiB reserved) |
| `vmm.console` | VMM log UART: `uart0`, `uart1` or `none` |
| `vm.name` | VM name: console prefix, and image file name `<name>.img` |
| `vm.cpu` | **physical core** the vCPU is pinned to (one VM per core) |
| `vm.app` | **application** source directory; all its `.c` files are built (default `guest/app`) |
| `vm.image_addr` | load address of `<name>.img` (4 KiB aligned; `memory.size` bytes reserved). Defaults to 0x11000000 for the first VM, then right after the previous VM's area |
| `vm.priority`, `vm.budget_ms` | NOVA scheduling context (priority 1–126, time slice) |
| `vm.memory.phys_base` / `size` / `guest_base` | **guest RAM**: host-physical backing, size, guest-physical address (2 MiB aligned) |
| `vm.console.backend` | **console**: physical UART the guest's output goes to (`uart0`/`uart1`) |
| `vm.console.guest_addr` | where the guest sees its virtual UART |
| `vm.console.prefix` | prefix guest lines with `[name] ` |
| `vm.freertos.tick_hz`, `heap_size` | FreeRTOS tick rate and heap |

Older one-VM configs with a single `[vm]` table and `boot.guest_addr` still
work.

`tools/novacfg.py` checks the configuration before anything is built:
- unique VM names, one VM per core, cores in range;
- alignment;
- NOVA, the boot image, and every VM's RAM and image area not overlapping each
  other and inside RAM;
- guest RAM not colliding with the virtual devices;
- each VM's application directory exists.

It then generates, in `build/gen/`:
- `config.mk`;
- `vmm_config.h`, with one entry per VM;
- one `<vm>/guest_config.h` per VM;
- `boot_config.h` and `boot_guests.inc` for the shim.

The VMM, each guest's linker script and page tables, and the boot shim all read
these files, so changing the TOML file and running `make` rebuilds everything
that depends on it. Each VM's guest is built separately in `build/<vm>/guest/`
(the FreeRTOS kernel too, since `FreeRTOSConfig.h` depends on that VM's tick,
heap and RAM).

Addresses are TOML integers (`0x4000_0000`; underscores are allowed). Sizes
are integers in bytes or strings with a K/M/G suffix (`"16M"`). Values are
type-checked, so `cpu = true` or `phys_base = "0x40000000"` is an error, and so
is any key not in the table above. A misspelled key fails the build instead of
silently falling back to its default.

`novacfg.py` reads TOML with Python's `tomllib` (3.11+), then `tomli` if it's
installed, and otherwise with `tools/minitoml.py`. That's a small, strict
reader bundled with the project, so Python 3.10 needs no extra packages. It
supports what configuration files use (tables, arrays of tables, inline
tables, strings, integers, floats, booleans, arrays) and rejects dates and
multi-line strings with an error.

## How it works

**Boot** (`boot/shim.S`). The image is entered at EL2 (U-Boot) or EL3 (QEMU).
The shim first checks that every VM's image is at its `image_addr`. If one
is missing, it names that VM, prints how to load its image, and returns to U-Boot. It then copies NOVA to `nova.load_addr`, cleans the caches to the point of
coherency, and enters NOVA through the **Multiboot v2** protocol, passing the
command line and the root-task ELF as the first module. Two reasons for the shim:
NOVA's default link address for this board runs past the end of the 2 GiB low
DDR, and NOVA's "legacy" launch (x0 = FDT, x1 = root ELF) never records where
the root image ends, so it can't load a root task.

**VMM / root task** (`vmm/`). Using only NOVA hypercalls, the VMM:
1. takes the NOVA host space capability and maps each physical UART it needs,
   once (the VMM log and several VMs may share one);

then, for each VM in turn:

2. creates the guest protection domain with its object, host and guest spaces;
3. maps guest RAM (write-back) and the GIC-400 **GICV** (as the guest's GICC);
4. reads the VM's image header at its `image_addr`, checks it against the
   configuration (load address, RAM size, virtual UART address, size limits,
   header and binary checksums), copies the binary into guest RAM through
   temporary non-cacheable windows, then removes them;
5. creates an exit-handler EC on `vm.cpu` with one portal per vCPU event,
   delegated into the guest's object space at the event base. Portal IDs are
   `VM index << 8 | event`, so one entry point (`vm_exit_entry`) serves every
   VM. It picks that VM's own stack (the handlers sleep independently, so they
   can't share one), and `vm_exit()` picks that VM's state: vUART, vGICD, UTCB
   and WFI semaphore;
6. creates the vCPU (`vm.cpu`) and its scheduling context (`priority`,
   `budget_ms`). Creating the scheduling context triggers the STARTUP event,
   whose reply sets PC (the header's entry point), SPSR, HCR (AArch64 EL1) and
   attaches the guest space.

The exit handler deals with:
- **Data aborts** on the unmapped virtual-UART and vGICD pages. It decodes the
  access from the ESR/HPFAR, runs the device model, and steps past the
  instruction. This is how console output gets out of the guest.
- **WFI**: the handler sleeps on a NOVA semaphore until the guest's
  virtual-timer deadline, so an idle guest uses no CPU.
- **Virtual timer** events: the handler injects PPI 27 through a GIC list
  register with the HW bit set. The guest's EOI then deactivates the physical
  interrupt.
- SMC, HVC and trapped system registers get minimal safe responses. Anything
  else stops the VM with a diagnostic.

**Guest** (`guest/`). FreeRTOS kernel sources, plus `portASM.S`,
`port_asm_vectors.S` and `portmacro.h` taken **unmodified from Vitis**.
`guest/port/` provides stand-ins for the three Xilinx BSP headers those files
include. `port_nova.c` replaces Xilinx's `port.c`, dropping the XScuGic / Xil
BSP dependencies in favour of direct GICv2 accesses, and uses the EL1 virtual
timer as the tick. `crt0.S` and `platform.c` set up EL1, an identity MMU (RAM
write-back, devices nGnRnE), the virtual-UART driver and the tick. Each VM adds
its own application directory (`vm.app`):
- **`guest/app`** runs a heartbeat task, a producer/consumer pair over a queue,
  and a software timer.
- **`guest/app2`** runs a simulated sensor sampler that feeds a stream buffer,
  a reporter that prints min, max and average every 2 s, and a watchdog on an
  event group.

An application provides `main()` and the FreeRTOS hooks (idle → WFI,
malloc-failed, stack-overflow); see either one as a template.

## NOVA build

NOVA is built from the `NOVA/` submodule exactly as upstream ships it
(`release-26.43.0`), with NOVA's own makefile, `BOARD=xilinx_zynq_zcu102` and
`NOVA_CROSS`. Its banner shows the compiler (`[gcc 15.2.1]`). This project's
Makefile only copies the result into the boot image (`objcopy -O binary`) and
works out its relocated entry point; the NOVA binary itself isn't changed.
When `NOVA_CROSS` changes, NOVA is rebuilt from scratch.

Earlier versions of this project (git tag `initial-test-blob`) built NOVA with
the Vitis GCC 13.3 and needed two patches. binutils 2.42 doesn't know six newer
system register names. And GCC 13 miscompiles NOVA's release-build
`assert()`, which becomes `[[assume(X)]]`: in `Ptab::walk` the page-table type
checks disappear, so NOVA's master page table diverges from the one the MMU
uses, and NOVA faults during boot. Neither problem exists with the toolchain
NOVA requires, so the patches are gone. **Don't build NOVA with GCC 13.**

## Booting on a ZCU102 board

The image is started from U-Boot with **`booti`**, and **U-Boot must run at
EL2**: its banner must say `EL Level: EL2`. Don't use `go`: Xilinx's ZynqMP
U-Boot switches to EL1 before jumping to a `go` image. `booti` (the arm64
Linux boot command) keeps EL2 and enters with the MMU and D-cache off. That's
why `mobius.bin` starts with an arm64 Image header. If the image is
entered at EL1 anyway, the shim prints an explanation on UART0 and returns to
the U-Boot prompt.

`make bootbin` builds a suitable SD-card boot image:

```bash
make bootbin
```

It writes `build/sd/BOOT.BIN` (FSBL, PMU firmware, ATF at EL3, U-Boot at
EL2) from the ZCU102 base platform that ships with Vitis 2024.2
(`$(VITIS)/base_platforms/xilinx_zcu102_base_202420_1`), plus copies of
`mobius.bin` and every `<vm>.img`. No bitstream is included, because
the design doesn't use the PL. Copy them all to the FAT partition of the SD card and set the board
to SD boot mode (ZCU102 SW6: ON-OFF-OFF-OFF). To use your own boot components
instead, make sure U-Boot's BIF line has `exception_level=el-2`, as
`build/sd/boot.bif` does.

At the U-Boot prompt (stop autoboot with a key press):

```
fatload mmc 0 0x11000000 freertos0.img          # the VM, at its image_addr
fatload mmc 0 0x10000000 mobius.bin             # shim + NOVA + VMM, at boot.image_addr
booti 0x10000000 - ${fdtcontroladdr}
```

With `config/zcu102-two-vms.toml` (`make CONFIG=config/zcu102-two-vms.toml
BUILD=build-2vm bootbin`, files in `build-2vm/sd/`), load each VM's image at its
own address:

```
fatload mmc 0 0x11000000 freertos0.img
fatload mmc 0 0x12000000 freertos1.img
fatload mmc 0 0x10000000 mobius.bin
booti 0x10000000 - ${fdtcontroladdr}
```

(`tftpboot` works in place of `fatload` for any of the files.)

`booti` needs a device tree argument. The shim ignores it, so U-Boot's own
(`${fdtcontroladdr}`) will do. The image must be loaded at `boot.image_addr`
(2 MiB aligned, so `booti` runs it in place). It is linked there, and the shim
refuses, with a message, to run from anywhere else.

To boot it automatically, set U-Boot's boot command:

```
setenv bootcmd 'fatload mmc 0 0x11000000 freertos0.img && fatload mmc 0 0x10000000 mobius.bin && booti 0x10000000 - ${fdtcontroladdr}'
saveenv
```

For two VMs, add `fatload mmc 0 0x12000000 freertos1.img &&` before loading
`mobius.bin`. Then `boot`, or a power-on with autoboot, runs it. If `booti` prints
`Working FDT set to 0` and `FDT and ATAGS support not compiled in`, it was
given no device tree. That usually means a mistyped `${fdtcontroladdr}`. With
the `BOOT.BIN` from `make bootbin`, `booti 0x10000000 - 0x100000` (the
`system.dtb` that the FSBL loads) works too.

The shim disables interrupts, does all the cache maintenance NOVA needs, and
also accepts entry with the MMU and caches on (EL3 or JTAG entry). NOVA's 64 MiB at
`nova.load_addr` (0x7c000000) overlaps where U-Boot relocated itself (the
top of low DDR), so there is no return to U-Boot once NOVA starts. Secondary cores come up via
ATF's PSCI. UART0 is assumed to be set up by firmware (115200 8N1). A UART
used only by guests (`backend = "uart1"`) is programmed by the VMM for 115200
8N1 from the 100 MHz reference clock.

## Status and limitations

- Runs on a physical ZCU102 (Rev 1.0, zu9eg) with one VM: vanilla NOVA built
  with GCC 15.2.1, `mobius.bin` plus the separate guest image (then called
  `freertos-guest.img`), started through the `bootcmd` shown above
  (`booti` from U-Boot 2024.01 at EL2, Vitis 2024.2 base-platform `BOOT.BIN`).
  The earlier single-file build with NOVA on GCC 13 + patches (git tag
  `initial-test-blob`) ran on the same board.
- **Two VMs** (`config/zcu102-two-vms.toml`) run on the same ZCU102:
  `freertos0` (guest/app, 100 Hz) on core 1 and `freertos1` (guest/app2,
  1000 Hz) on core 2, sharing UART0, started with the two-VM `fatload`/`booti`
  steps above. They ran for 19 minutes with ticks matching the hardware
  counter and a constant free heap.
- Tested on QEMU's `xlnx-zcu102` model, entered at EL3 and at EL2 (GIC-400 with
  virtualization extensions, 4 cores):
  - the default config;
  - two VMs on cores 1 and 2, with different apps, sharing UART0 or on
    UART0/UART1;
  - an alternate one-VM layout: core 3, 32 MiB at phys `0x60000000` → guest
    `0x20000000`, the UART1 backend and a 1000 Hz tick;
  - one VM's image missing or built for another layout.
- Each VM has one vCPU and **its own physical core**. Two VMs on one core is a
  configuration error for now (see Ideas / TODO). With four cores, that's up
  to four VMs. The vGICD models the register file and only the virtual-timer
  PPI is injected; no devices are passed through to the guests.
- The virtual console is output only (the guest sees an always-empty RX FIFO).
- Each VM's guest must be built from the same memory layout as the VMM
  (`vm.memory`, `vm.console.guest_addr`). The VMM checks this at boot and
  refuses a mismatched guest. The console prefix and the VM name in the VMM's
  log come from the VMM's configuration, not from the guest image.
- U-Boot isn't told about the guest images' memory, so nothing stops it from
  placing something else there (for example, when relocating the device tree
  for `booti`). In practice it uses the top of RAM. If that ever changes, the
  VMM's checksum check catches it.

## Ideas / TODO

The multi-VM design and the reasoning behind it are in
[docs/multi-vm-plan.md](docs/multi-vm-plan.md).

- [ ] **Allow two VMs to share a physical core.** NOVA can time-share vCPUs on
      one core by priority and budget (`vm.priority`, `vm.budget_ms`). This
      needs: dropping the one-VM-per-core check in `tools/novacfg.py`; testing
      that the per-core GIC virtual interface and virtual timer are switched
      correctly between the two vCPUs; and documenting how one VM's load affects
      the other's timing.
- [ ] Console input: the virtual UART's RX path (today the guest always sees an
      empty RX FIFO).
- [ ] Device pass-through: map a peripheral (and route its interrupt) to one VM.
- [ ] More than one vCPU per VM (SMP FreeRTOS or another guest OS).

## Layout

```
config/zcu102-freertos.toml   configuration: one VM
config/zcu102-two-vms.toml    configuration: two VMs on cores 1 and 2
tools/novacfg.py              TOML validation + header/make generation
tools/minitoml.py             bundled TOML reader (used when tomllib/tomli are absent)
tools/nova_entry.py           relocated NOVA entry point helper
tools/mkguestimg.py           builds each <vm>.img (header + guest binary)
boot/                         boot shim (Multiboot v2 handoff, NOVA relocation)
vmm/                          NOVA root task: setup, exit handling, vUART/vGICD
guest/                        FreeRTOS config, port layer, startup, platform
guest/app/, guest/app2/       example applications (one per VM, chosen by vm.app)
common/                       tiny libc (string + printf) used by VMM and guest
docs/multi-vm-plan.md         design plan for running several VMs (one per core)
NOVA/                         NOVA microhypervisor sources (upstream submodule, unmodified)
```

## Licensing of the components

- **NOVA** (`NOVA/` submodule) is GPLv2. `mobius.bin` contains a NOVA
  binary built, unmodified, from that source.
- **FreeRTOS** kernel and port files are MIT-licensed. They are not copied into
  this repository; the build takes them from the Vitis installation.
- **`BOOT.BIN`** (built locally by `make bootbin`, not committed) contains
  AMD/Xilinx boot firmware from the Vitis 2024.2 ZCU102 base platform: FSBL and
  PMU firmware, Arm Trusted Firmware and U-Boot 2024.01 (GPLv2). Keep that in
  mind if you distribute it; the matching U-Boot source is AMD's `u-boot-xlnx`
  repository, 2024.2 release (`xilinx-v2024.2`).
- The rest of this repository (VMM, boot shim, guest platform code, tools) has
  no license file yet. Add one before publishing it.
