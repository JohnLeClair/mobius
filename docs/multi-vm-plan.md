# Plan: run two (or more) FreeRTOS VMs on NOVA from the TOML config

This is the design plan for branch `nova-running-two-FreeRtos-images-seperate-CPUs`,
as approved before implementation, kept with the code for reference.

**Outcome:** implemented in commit `4d6ea36` ("Run several FreeRTOS VMs, one per
core, from the TOML config"). Tested in QEMU as described under Verification
(items 1–5), and on the ZCU102 (item 6): both VMs ran for 19 minutes on cores 1
and 2 with correct ticks and no errors. For how to use the
result, see the README: *Configuration*, *Build and run*, *Booting on a ZCU102
board*, and *Ideas / TODO*.

**Differences between the plan and the implementation:**
- **VM image area size.** The plan reserved "header + RAM size" per VM image. With
  that, two 16 MiB VMs at the planned `image_addr` values (0x1100_0000 and
  0x1200_0000) would overlap by 128 bytes. The implementation reserves exactly
  `memory.size` per image: the whole `<vm>.img` file, header included, must fit
  in the VM's RAM size. `novacfg.py`, the shim and the VMM all check that limit.
- **`freertos1` guest-physical address.** The two-VM config gives `freertos1`
  host-physical RAM at 0x4200_0000 but guest-physical address 0x4000_0000, the
  same as `freertos0`. Each VM has its own address space, and this shows it.
- **A refused VM doesn't stop the others.** If one VM's image is missing or
  mismatched, the VMM logs why and skips only that VM. The others still start.
- **QEMU image override.** Per VM, `QEMU_IMG_<vm>=path`. The plan's single
  `QEMU_GUEST_ARGS` is built in the Makefile instead of in `config.mk`.

---

## Context
Mobius currently runs exactly one FreeRTOS VM. The TOML has a single `[vm]` table, and
`tools/novacfg.py` turns it into single `CFG_VM_*` macros. The VMM (`vmm/main.c`) keeps all
VM state in globals: vUART, vGICD, guest entry, capability selectors, the exit-handler
UTCB and stack, and the WFI semaphore. Its exit handler identifies an event only by its
number. The Makefile builds one guest image; the shim checks one.

The goal is to list several VMs in the TOML and have NOVA run all of them. **NOVA
itself needs no change**: it already supports any number of PDs, vCPUs and portals.

Decisions:
- **App per VM:** each VM names its own application directory. A second example app is added.
- **Own core each:** two VMs on one core is a config error for now. Core sharing goes in
  a new README "Ideas / TODO" list.

Estimated effort is moderate: mostly a refactor from "one VM" to "array of VMs", and
the build-system changes are the fiddliest part.

## TOML schema (`config/*.toml`)
- `[vm]` becomes an array of tables, `[[vm]]`. Sub-tables `[vm.memory]`, `[vm.console]`
  and `[vm.freertos]` attach to the most recent `[[vm]]`; standard TOML, and already
  handled by `tools/minitoml.py`'s `descend()`.
- New per-VM keys:
  - `app`: application source directory (default `guest/app`);
  - `image_addr`: where the bootloader loads this VM's image. This replaces the global
    `boot.guest_addr`.
- Backward compatibility: a single `[vm]` table and `boot.guest_addr` are still accepted
  as one VM, so old configs keep working.
- Default `config/zcu102-freertos.toml` stays a one-VM config (board-tested), converted
  to `[[vm]]`.
- New `config/zcu102-two-vms.toml`:
  - `freertos0`: core 1, `guest/app`, 16M at 0x4000_0000, image at 0x1100_0000;
  - `freertos1`: core 2, `guest/app2`, 16M at 0x4200_0000, image at 0x1200_0000;
  - both consoles on uart0 with `[name]` prefixes, so one terminal shows both. uart1 is
    noted as an option.

## Changes

### 1. `tools/novacfg.py`
- `load()` returns `c["vms"]` (a list); the per-VM parsing moves into a `load_vm()`
  helper reusing `table/need/known/addr/size/...`.
- Validation:
  - unique names;
  - **distinct `cpu` per VM** (message: "core sharing not supported yet");
  - every VM's RAM and image region (header + RAM size) checked for overlap with NOVA,
    the boot image and every other VM, and inside `platform.ram`;
  - the `app` directory exists and contains `.c` files;
  - at most `platform.cpus` VMs.
- Generated files:
  - `gen/<vm>/guest_config.h`: one per VM (same contents as today's `guest_config.h`).
  - `gen/vmm_config.h`: `CFG_VM_COUNT`, plus a `CFG_VMS` initializer for a
    `struct vm_cfg` array (name, cpu, prio, budget, RAM phys/gpa/size, console
    gpa/phys/name/prefix, image addr/max). The GIC and VMM-console defines are unchanged.
  - `gen/boot_guests.inc`: an assembly table for the shim, with each VM's image
    address, max size and a ready-made "missing image" message string.
  - `gen/config.mk`:
    - `VMS := freertos0 freertos1`;
    - `VM_<name>_APP`, `VM_<name>_IMAGE_ADDR`;
    - `QEMU_GUEST_ARGS`: one `-device loader` per VM.
- Summary output: one line per VM.

### 2. Makefile
- Replace the single guest build with a `define GUEST_template` instantiated by
  `$(foreach v,$(VMS),$(eval $(call GUEST_template,$(v))))`. Per VM:
  - objects in `$(BUILD)/<vm>/guest/`, compiled with `-I$(GEN)/<vm>`. The kernel, port
    and platform code is rebuilt per VM because `FreeRTOSConfig.h` depends on its
    tick, heap and RAM.
  - App sources: `$(wildcard $(VM_<vm>_APP)/*.c)`.
  - **Path-preserving object names (no `vpath`)**, so two apps can both have `main.c`.
  - `guest.ld` and `guest.elf` per VM, then `mkguestimg.py` writes **`$(BUILD)/<vm>.img`**.
- `all`, `qemu` (using `QEMU_GUEST_ARGS`) and `bootbin` (copies every `<vm>.img` to
  `build/sd/`) iterate over `$(VMS)`. `make guest` builds all images.
- Image naming changes from `freertos-guest.img` to `<vm name>.img`. The U-Boot
  `bootcmd` in the README changes to match.

### 3. VMM: `vmm/main.c`, `vmm/start.S`
- New `struct vm`:
  - `const struct vm_cfg *cfg`;
  - selectors: gpd, gobj, ghst, ggst, vcpu, vsc, exit_ec, sm_wfi;
  - `entry`;
  - `struct vuart vuart`, `struct vgicd vgicd`, `struct uart *backend`;
  - `vtimer_pending`, `exit_count[]`, `struct utcb *utcb`.
- `static struct vm vms[CFG_VM_COUNT]` is filled from `CFG_VMS`.
- All of the following take `struct vm *` instead of using globals: `vm_startup`,
  `vm_mmio`, `vm_wfi`, `inject_vtimer`, `vm_fatal`, `setup_guest_pd`,
  `load_guest_image`, `setup_vcpu`. The logic is unchanged; `CFG_VM_*` reads become
  `vm->cfg->…`.
- Per-VM exit-handler UTCB at `VA_UTCB_EXIT + i * PAGE`.
- **Portal IDs encode the VM:** `ctrl_pt(pt, i << 8 | evt, mtd)`.
  `vm_exit(uint64_t id, …)` decodes `vm = &vms[id >> 8]` and `evt = id & 0xff`. During
  implementation, confirm the portal-ID width in `vmm/nova.h` / the NOVA spec.
- **Per-VM exit stacks:** `start.S` reserves `CFG_VM_COUNT × 16 KiB` (needs
  `vmm_config.h`). `vm_exit_entry` selects the stack from `x0 >> 8` before calling
  `vm_exit`. Each exit handler sleeps in its own `sm_down`, so stacks can't be shared.
- `setup_consoles()`: map and initialise each physical UART once, whether used by the
  VMM log or by several VMs; each VM gets its own vUART with its own prefix.
  `con_lock` (`vmm/console.c`) already serialises writes across cores.
- `validate_platform()`: each VM's cpu must be ≤ `hip->cpu_max` and its RAM must not
  overlap NOVA or the root task.
- `vmm_main()`: for each VM, run `setup_guest_pd` → `load_guest_image` → `setup_vcpu`,
  then halt. The VMs start independently.
- `load_guest_image()` keeps the existing header and CRC checks (`crc32`,
  `struct guest_img_hdr`, `bad_image`), parameterised by the VM's image address and
  layout. Messages name the VM.

### 4. Boot shim: `boot/shim.S`
- Loop over the `boot_guests.inc` table:
  - check each image's magic and size;
  - on failure, print that VM's message (name, address, the `fatload` line) and return
    to U-Boot;
  - clean each image to PoC.
- Use callee-saved registers `x20`+ for the loop (the copy and cache loops use `x0`–`x8`).

### 5. Second example app: `guest/app2/main.c`
A different, small demo, so the two consoles are easy to tell apart:
- event groups and a stream buffer (both already compiled from the kernel);
- a "sensor sampler" task producing values;
- a reporter task printing min, max and average every 2 s.

It reuses `guest/platform.h` (`con_printf`, timer and banner helpers). `guest/app`
stays as it is.

### 6. README
- Configuration: the `[[vm]]` schema and the new keys, with a two-VM example.
- Build: per-VM images. QEMU: `make CONFIG=config/zcu102-two-vms.toml qemu`.
- Board: load each `<vm>.img` at its `image_addr`, with an updated `bootcmd` example.
- How it works: VMM per-VM state, portal-ID encoding, per-VM exit stacks.
- Limitations: one vCPU per VM; one core per VM.
- **New "Ideas / TODO" list:**
  - Allow two VMs to share a physical core, time-shared by NOVA priority/budget. This
    needs a scheduling test and timing notes.
  - Optionally carry over existing limitation items (console input, device
    pass-through).

## Verification
1. `make` with the default one-VM config builds `build/freertos0.img` and
   `build/mobius.bin` with no warnings. `make qemu` shows the heartbeat on core 1.
2. Two-VM config: `make CONFIG=config/zcu102-two-vms.toml BUILD=build-2vm qemu
   QEMU_SECS=10`.
   - Both VMs start, with `[freertos0]` on core 1 (MPIDR …01) and `[freertos1]` on
     core 2 (MPIDR …02).
   - Each runs its own app: heartbeat/queue/timer in one, sampler/reporter in the other.
   - Tick counts track the counter in both.
   - Both consoles share uart0 and their lines don't interleave.
   - The QEMU process sits mostly idle, so WFI parking still works for both.
3. EL2 entry, as with `booti`: same result with `secure=off`.
4. Error cases:
   - one image missing: the shim names that VM and returns;
   - one image built for another config: the VMM refuses that VM;
   - novacfg rejects two VMs on the same core, overlapping RAM or image regions, a
     duplicate name, or a missing app directory.
5. Old-style config (single `[vm]` + `boot.guest_addr`) still builds and boots.
6. On the board:
   - copy `mobius.bin`, `freertos0.img` and `freertos1.img` from `build-2vm/sd/`;
   - load the images at 0x11000000 and 0x12000000 and `mobius.bin` at 0x10000000, then
     `booti 0x10000000 - ${fdtcontroladdr}`;
   - both VMs print on the UART.

## Branch and NOVA
- **Branch:** all work happens on a new branch
  **`nova-running-two-FreeRtos-images-seperate-CPUs`**, created from `main` (`8e769bc`).
  Commits stay on that branch and are pushed only when you ask. `main` and
  `separate-vm-binary` are left untouched and never deleted.
- **No changes to NOVA source code.** The `NOVA/` submodule stays at upstream
  `release-26.43.0`, unmodified, and is built exactly as now (`NOVA_CROSS`, GCC 15.2).
  Every change is in this project's own files: `tools/`, `vmm/`, `boot/`, `guest/`,
  `config/`, `Makefile`, `README.md`.
