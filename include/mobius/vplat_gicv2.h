/* Copyright (c) 2026 John LeClair */
/*
 * The Mobius virtual platform, GICv2 flavour: the guest-physical addresses
 * of what the VMM emulates or maps for a VM. The same on every board with a
 * GICv2 (ZynqMP / ZCU102, BCM2711 / Raspberry Pi 4B), so an image built
 * against this header runs on any of them.
 *
 * Part of the guest-side contract (docs/guest-image-format.md). The
 * values must match VPLAT["gicv2"] in tools/novacfg.py, which checks this
 * file on every build. A FreeRTOS VM must use them (novacfg refuses a
 * console.guest_addr / virtio_addr / virtio_irq that differs); Linux VMs
 * read theirs from the device tree instead.
 *
 * Plain numbers, no C suffixes: this file is also used by linker scripts
 * and assembly.
 */
#pragma once

#define MOBIUS_VPLAT_GICD        0xF9010000    /* GIC distributor, emulated by the VMM (64 KiB) */
#define MOBIUS_VPLAT_GICC        0xF9020000    /* GIC CPU interface: the core's GICV, mapped (8 KiB) */
#define MOBIUS_VPLAT_UART        0xFF000000    /* virtual UART, Cadence UART register layout (4 KiB) */
#define MOBIUS_VPLAT_VIRTIO      0xA0000000    /* virtio-console, virtio-mmio version 2 (4 KiB) */
#define MOBIUS_VPLAT_VIRTIO_IRQ  80            /* its interrupt: INTID 80 = SPI 48, level */
#define MOBIUS_VPLAT_VSOCK       0xA0001000    /* virtio-vsock, virtio-mmio version 2 (4 KiB), if the VM has [vm.vsock] */
#define MOBIUS_VPLAT_VSOCK_IRQ   81            /* its interrupt: INTID 81 = SPI 49, level */
#define MOBIUS_VPLAT_VNIC        0xA0002000    /* network adapters (virtio-net, [[vm.vnic]]): the first, 4 KiB each */
#define MOBIUS_VPLAT_VNIC_IRQ    82            /* the first's interrupt: INTID 82 = SPI 50, level; the next +1 */
#define MOBIUS_VPLAT_VNIC_MAX    2             /* network adapters per VM */
#define MOBIUS_VPLAT_VTIMER_IRQ  27            /* EL1 virtual timer: PPI 27 */
