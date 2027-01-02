/* Copyright (c) 2026 John LeClair */
/*
 * The Mobius virtual platform, GICv3 flavor: the guest-physical addresses
 * of what the VMM emulates for a VM. The same on every board whose guests
 * get a virtual GICv3 (QEMU's virt machine with gic-version=3; later the TI
 * AM62x), so an image built against this header runs on any of them.
 *
 * The guest's GIC is a GICv3 with one CPU: the distributor and the CPU's
 * redistributor (RD_base, then SGI_base) are emulated by the VMM; the CPU
 * interface is the ICC system registers (ICC_SRE_EL1.SRE reads 1). Affinity
 * routing is always on (GICD_CTLR.ARE), there is one security state
 * (GICD_CTLR.DS), and every interrupt is group 1. The only difference from
 * the GICv2 flavor is the GIC: the devices and their interrupts are the same.
 *
 * Part of the guest-side contract (docs/guest-image-format.md). The values
 * must match VPLAT["gicv3"] in tools/novacfg.py, which checks this file on
 * every build. Linux VMs read theirs from the device tree instead.
 *
 * Plain numbers, no C suffixes: this file is also used by linker scripts
 * and assembly.
 */
#pragma once

#define MOBIUS_VPLAT_GIC_VERSION 3
#define MOBIUS_VPLAT_GICD        0xF9010000    /* GIC distributor, emulated by the VMM (64 KiB) */
#define MOBIUS_VPLAT_GICR        0xF9020000    /* the CPU's redistributor, emulated (RD_base + SGI_base: 128 KiB) */
#define MOBIUS_VPLAT_UART        0xFF000000    /* virtual UART, Cadence UART register layout (4 KiB) */
#define MOBIUS_VPLAT_VIRTIO      0xA0000000    /* virtio-console, virtio-mmio version 2 (4 KiB) */
#define MOBIUS_VPLAT_VIRTIO_IRQ  80            /* its interrupt: INTID 80 = SPI 48, level */
#define MOBIUS_VPLAT_VSOCK       0xA0001000    /* virtio-vsock, virtio-mmio version 2 (4 KiB), if the VM has [vm.vsock] */
#define MOBIUS_VPLAT_VSOCK_IRQ   81            /* its interrupt: INTID 81 = SPI 49, level */
#define MOBIUS_VPLAT_VNIC        0xA0002000    /* network adapters (virtio-net, [[vm.vnic]]): the first, 4 KiB each */
#define MOBIUS_VPLAT_VNIC_IRQ    82            /* the first's interrupt: INTID 82 = SPI 50, level; the next +1 */
#define MOBIUS_VPLAT_VNIC_MAX    2             /* network adapters per VM */
#define MOBIUS_VPLAT_VTIMER_IRQ  27            /* EL1 virtual timer: PPI 27 */
