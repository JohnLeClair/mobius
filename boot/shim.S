/*
 * NOVA boot shim for the ZCU102
 *
 * Produces a single flat image (build/nova-freertos.bin) that a bootloader
 * (U-Boot "booti", JTAG/XSDB, or QEMU's generic loader) can place at
 * BOOT_IMAGE_PHYS and jump to at EL2 (or EL3). The FreeRTOS guest is a
 * separate file (freertos-guest.img) loaded at CFG_BOOT_GUEST_PHYS. The shim:
 *
 *   0. checks that a guest image is present (while it can still return to
 *      the bootloader with a message),
 *   1. copies the NOVA microhypervisor (raw binary) to NOVA_PHYS, which must
 *      be 16 MiB aligned and backed by 64 MiB of RAM (NOVA's default link
 *      address on this board would extend past the end of low DDR),
 *   2. cleans + invalidates the data cache to the PoC for everything NOVA
 *      reads before it enables its own MMU (NOVA image, Multiboot info, root
 *      task ELF, guest image), and invalidates the instruction cache,
 *   3. enters NOVA using the Multiboot v2 launch protocol, handing over the
 *      NOVA command line and the root task (VMM) ELF image as module #1.
 *
 * Multiboot v2 is used instead of NOVA's "legacy" (x0=FDT, x1=root) launch
 * because the legacy path does not record the end of the root image.
 *
 * Build-time inputs: boot_config.h (generated from the TOML), and
 * -D NOVA_ENTRY, ROOT_ELF, NOVA_BIN from the Makefile.
 */

#include "boot_config.h"

#define MB2_LOADER_MAGIC    0x36d76289
#define MB2_TAG_END         0
#define MB2_TAG_CMDLINE     1
#define MB2_TAG_MODULE      3

#define XSTR(x)             #x
#define STR(x)              XSTR(x)

#define GUEST_MAGIC         0x4d56535549424f4d  // "MOBIUSVM" (tools/mkguestimg.py)
#define GUEST_PAYLOAD_SIZE  0x10
#define GUEST_HDR_SIZE      128

#define UART0_BASE          0xff000000
#define UART_CR             0x00
#define UART_SR             0x2c
#define UART_SR_TXFULL      4
#define UART_FIFO           0x30

                .section .text.boot, "ax"
                .global _start
/*
 * arm64 Linux "Image" header, so that U-Boot can start the image with
 * "booti", which enters it at EL2 with the MMU and D-cache off. (Xilinx's
 * U-Boot "go" switches to EL1 before jumping, so it can't start NOVA.)
 * Flags: bit 3 = may be placed anywhere, so booti leaves the image where it
 * was loaded as long as that is a 2 MiB-aligned address (BOOT_IMAGE_PHYS).
 */
_start:         b       .Lentry                         // code0
                nop                                     // code1
                .quad   0                               // text_offset
                .quad   _image_size                     // image_size
                .quad   0xa                             // flags: LE, 4K pages, anywhere
                .quad   0, 0, 0                         // reserved
                .ascii  "ARM\x64"                       // magic
                .long   0                               // reserved (PE header offset)

.Lentry:
                // NOVA must be entered at EL2 or EL3. If we got here at EL1, say
                // so on UART0 and return to the caller (U-Boot "go" calls us as
                // a function, so x30/SP are still U-Boot's).
                mrs     x9, currentel
                cmp     x9, #(2 << 2)
                b.hs    .Lel_ok
                adr     x10, msg_el1
                b       .Lfail

                // The shim and NOVA's Multiboot info are linked to run at
                // BOOT_IMAGE_PHYS; refuse to run anywhere else.
.Lel_ok:        adr     x9, _start
                ldr     x10, =_start
                cmp     x9, x10
                b.eq    .Laddr_ok
                adr     x10, msg_addr

.Lfail:         mov     x11, #UART0_BASE
                ldr     w12, [x11, #UART_CR]            // transmitter off? turn it on
                and     w12, w12, #0x30                 // TXDIS | TXEN
                cmp     w12, #0x10
                b.eq    1f
                mov     w12, #0x14                      // TXEN | RXEN
                str     w12, [x11, #UART_CR]
1:              ldrb    w12, [x10], #1
                cbz     w12, 3f
2:              ldr     w13, [x11, #UART_SR]
                tbnz    w13, #UART_SR_TXFULL, 2b
                str     w12, [x11, #UART_FIFO]
                b       1b
3:              mov     x0, #1
                cbz     x30, 4f
                ret
4:              wfe
                b       4b
                // The FreeRTOS guest is a separate file (freertos-guest.img) that
                // must already be at CFG_BOOT_GUEST_PHYS. Check now, while we can
                // still return to the bootloader; the VMM checks it in detail.
.Laddr_ok:      ldr     x20, =CFG_BOOT_GUEST_PHYS
                ldr     x9, [x20]
                ldr     x11, =GUEST_MAGIC
                adr     x10, msg_guest
                cmp     x9, x11
                b.ne    .Lfail
                ldr     x21, [x20, #GUEST_PAYLOAD_SIZE]
                add     x21, x21, #GUEST_HDR_SIZE
                ldr     x9, =CFG_GUEST_IMG_MAX
                adr     x10, msg_guest_size
                cmp     x21, x9
                b.hi    .Lfail
                add     x21, x21, x20                   // x20..x21: guest image

                msr     daifset, #0xf

                // Copy NOVA (16-byte granules; the blob is padded accordingly)
                ldr     x0, =nova_start
                ldr     x1, =nova_end
                ldr     x2, =CFG_NOVA_PHYS
                mov     x3, x2
1:              ldp     x4, x5, [x0], #16
                stp     x4, x5, [x3], #16
                cmp     x0, x1
                b.lo    1b

                // D-cache line size (CTR_EL0.DminLine)
                mrs     x6, ctr_el0
                ubfx    x6, x6, #16, #4
                mov     x7, #4
                lsl     x7, x7, x6
                sub     x8, x7, #1

                // Clean+invalidate relocated NOVA to PoC
                bic     x0, x2, x8
2:              dc      civac, x0
                add     x0, x0, x7
                cmp     x0, x3
                b.lo    2b

                // Clean+invalidate this image (MBI + root ELF) to PoC
                ldr     x0, =_start
                bic     x0, x0, x8
                ldr     x1, =_image_end
3:              dc      civac, x0
                add     x0, x0, x7
                cmp     x0, x1
                b.lo    3b

                // Clean+invalidate the guest image to PoC (the VMM reads it uncached)
                bic     x0, x20, x8
5:              dc      civac, x0
                add     x0, x0, x7
                cmp     x0, x21
                b.lo    5b

                dsb     sy
                ic      iallu
                dsb     sy
                isb

                // Multiboot v2 launch: x0 = magic, x1 = MBI
                ldr     x0, =MB2_LOADER_MAGIC
                ldr     x1, =mbi
                mov     x2, xzr
                ldr     x3, =NOVA_ENTRY
                br      x3

                .ltorg

msg_el1:        .ascii  "\r\nnova-freertos: entered at EL1, but NOVA needs EL2 or EL3.\r\n"
                .ascii  "nova-freertos: start it with 'booti ", STR(CFG_BOOT_IMAGE_PHYS), " - ${fdtcontroladdr}'\r\n"
                .ascii  "nova-freertos: (Xilinx U-Boot's 'go' always switches to EL1), from a U-Boot\r\n"
                .asciz  "nova-freertos: running at EL2 (its banner shows 'EL Level: EL2').\r\n"
msg_guest:      .ascii  "\r\nnova-freertos: no FreeRTOS guest image at ", STR(CFG_BOOT_GUEST_PHYS), ". Load it first:\r\n"
                .ascii  "nova-freertos:   fatload mmc 0 ", STR(CFG_BOOT_GUEST_PHYS), " freertos-guest.img\r\n"
                .byte   0
msg_guest_size: .asciz  "\r\nnova-freertos: the guest image is larger than the guest RAM in this configuration.\r\n"
msg_addr:       .ascii  "\r\nnova-freertos: wrong load address: load nova-freertos.bin at ", STR(CFG_BOOT_IMAGE_PHYS)
                .asciz  ".\r\n"
                .balign 4

/*
 * Multiboot v2 information structure
 */
                .section .rodata.mbi, "a"
                .balign 8
mbi:            .long   mbi_end - mbi                   // total size
                .long   0                               // reserved

#if CFG_NOVA_HAS_CMDLINE
                .balign 8
tag_cmd:        .long   MB2_TAG_CMDLINE
                .long   tag_cmd_end - tag_cmd
                .asciz  CFG_NOVA_CMDLINE
tag_cmd_end:
#endif
                .balign 8
tag_mod:        .long   MB2_TAG_MODULE
                .long   tag_mod_end - tag_mod
                .long   root_start                      // module start (physical)
                .long   root_end                        // module end (physical)
                .asciz  "root"
tag_mod_end:
                .balign 8
                .long   MB2_TAG_END
                .long   8
mbi_end:

/*
 * Payloads
 */
                .section .rodata.root, "a"
                .balign 4096                            // NOVA maps the root ELF in place
root_start:     .incbin ROOT_ELF
root_end:

                .section .rodata.nova, "a"
                .balign 16
nova_start:     .incbin NOVA_BIN
                .balign 16
nova_end:
