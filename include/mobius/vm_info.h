/* Copyright (c) 2026 John LeClair */
/*
 * Mobius VM info block: what the VMM tells a guest about its VM at start-up.
 *
 * Part of the guest-side contract (docs/guest-image-format.md): a guest
 * image is built for the virtual platform and a RAM size, not for one VM of
 * one configuration. What differs per VM (its name, physical core, where its
 * RAM is in host memory, its console backend) comes from this block.
 *
 * For every VM without a device tree (FreeRTOS, bare metal) the VMM writes
 * the block into the last 4 KiB of guest RAM before the vCPU starts, and
 * enters the guest with x1 = its guest-physical address. A guest must leave
 * that page alone (its linker script ends at RAM base + size - 4 KiB) and
 * treat the block as read-only. Linux VMs keep x1 = 0 (arm64 boot protocol);
 * their device tree describes the VM.
 *
 * A guest checks magic and version before using the block, and falls back to
 * its own defaults when x1 doesn't point at one (an older VMM). Fields are
 * only ever added at the end; size says how much of it the VMM filled in.
 */
#pragma once

#include <stdint.h>

#define MOBIUS_VM_INFO_MAGIC    0x494d564du         /* "MVMI", little-endian */
#define MOBIUS_VM_INFO_VERSION  1
#define MOBIUS_VM_INFO_PAGE     4096u               /* the block's page: the last one of guest RAM */

struct mobius_vm_info
{
    uint32_t magic;             /* MOBIUS_VM_INFO_MAGIC */
    uint16_t version;           /* MOBIUS_VM_INFO_VERSION */
    uint16_t size;              /* sizeof (struct mobius_vm_info) as the VMM knows it */
    uint32_t cpu;               /* physical core the vCPU runs on (vm.cpu) */
    uint32_t reserved;
    uint64_t ram_gpa;           /* guest RAM: guest-physical base (memory.guest_base) */
    uint64_t ram_size;          /* and size (memory.size) */
    uint64_t ram_phys;          /* host-physical base of guest RAM (memory.phys_base) */
    char name[32];              /* VM name (vm.name), NUL-terminated */
    char console[24];           /* console backend (vm.console.backend, e.g. "uart0"), NUL-terminated */
};

#ifdef __cplusplus
static_assert (sizeof (struct mobius_vm_info) == 96, "mobius_vm_info layout");
#else
_Static_assert (sizeof (struct mobius_vm_info) == 96, "mobius_vm_info layout");
#endif
