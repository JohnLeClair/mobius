/*
 * FreeRTOS guest startup (AArch64, non-secure EL1 under NOVA).
 *
 * The VMM enters the guest at the start of its image (_vector_table, from the
 * Vitis port_asm_vectors.S), whose first instruction branches to _boot.
 */
#define SCTLR_M     (1 << 0)
#define SCTLR_C     (1 << 2)
#define SCTLR_I     (1 << 12)

/* MAIR: attr0 = Device-nGnRnE, attr1 = Normal write-back RW-allocate */
#define MAIR_VAL    0xff00
/* TCR: T0SZ=32 (4 GiB), WB/WB inner-shareable walks, 4K granule, TTBR1 walks disabled, 32-bit PA */
#define TCR_VAL     (32 | (1 << 8) | (1 << 10) | (3 << 12) | (1 << 23))

                .section .text.boot, "ax"
                .global _boot
_boot:
                msr     daifset, #0xf

                ldr     x0, =_el1_stack_top
                mov     sp, x0

                // Enable FP/SIMD at EL1/EL0 (the FreeRTOS IRQ path saves Q registers)
                mov     x0, #(3 << 20)
                msr     cpacr_el1, x0
                isb

                // Identity page tables, built while the MMU is still off
                bl      mmu_build_tables

                ldr     x0, =MAIR_VAL
                msr     mair_el1, x0
                ldr     x0, =TCR_VAL
                msr     tcr_el1, x0
                ldr     x0, =mmu_l1_table
                msr     ttbr0_el1, x0
                isb
                tlbi    vmalle1
                ic      iallu
                dsb     sy
                isb

                mrs     x0, sctlr_el1
                ldr     x1, =(SCTLR_M | SCTLR_C | SCTLR_I)
                orr     x0, x0, x1
                msr     sctlr_el1, x0
                isb

                // Zero .bss (cacheable now)
                ldr     x0, =__bss_start
                ldr     x1, =__bss_end
1:              cmp     x0, x1
                b.hs    2f
                stp     xzr, xzr, [x0], #16
                b       1b
2:
                bl      main
3:              wfi
                b       3b
