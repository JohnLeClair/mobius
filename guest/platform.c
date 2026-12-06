/*
 * Guest platform support: stage-1 page tables, virtual console UART driver,
 * virtual timer tick, exception reporting.
 */
#include <stdarg.h>
#include <stdint.h>

#include "FreeRTOS.h"
#include "task.h"
#include "guest_config.h"
#include "lib.h"
#include "platform.h"

/* ------------------------------------------------------------------------- */
/* MMU: 4 GiB identity map with 2 MiB blocks. Guest RAM is normal WB memory, */
/* everything else (vUART, GIC) is Device-nGnRnE and never executable.       */
/* ------------------------------------------------------------------------- */

#define PTE_VALID       (1ULL << 0)
#define PTE_TABLE       (1ULL << 1)
#define PTE_ATTR(i)     ((uint64_t)(i) << 2)
#define PTE_SH_INNER    (3ULL << 8)
#define PTE_AF          (1ULL << 10)
#define PTE_PXN         (1ULL << 53)
#define PTE_UXN         (1ULL << 54)

uint64_t mmu_l1_table[512]    __attribute__((aligned (4096), section (".pgtbl")));
static uint64_t mmu_l2[4][512] __attribute__((aligned (4096), section (".pgtbl")));

/* Runs with the MMU off (stores go straight to memory) */
void mmu_build_tables (void)
{
    for (uint64_t gb = 0; gb < 4; gb++) {

        mmu_l1_table[gb] = (uint64_t)(uintptr_t)mmu_l2[gb] | PTE_TABLE | PTE_VALID;

        for (uint64_t i = 0; i < 512; i++) {
            uint64_t const pa = gb << 30 | i << 21;
            int const ram = pa >= CFG_RAM_BASE && pa < (uint64_t)CFG_RAM_BASE + CFG_RAM_SIZE;

            mmu_l2[gb][i] = pa | PTE_AF | PTE_VALID |
                            (ram ? PTE_ATTR (1) | PTE_SH_INNER : PTE_ATTR (0) | PTE_PXN | PTE_UXN);
        }
    }

    for (uint64_t gb = 4; gb < 512; gb++)
        mmu_l1_table[gb] = 0;

    /* Drop any stale cache lines covering the tables before the walker reads them cacheably */
    for (uintptr_t a = (uintptr_t)mmu_l1_table; a < (uintptr_t)mmu_l1_table + sizeof (mmu_l1_table); a += 64)
        asm volatile ("dc civac, %0" :: "r" (a) : "memory");
    for (uintptr_t a = (uintptr_t)mmu_l2; a < (uintptr_t)mmu_l2 + sizeof (mmu_l2); a += 64)
        asm volatile ("dc civac, %0" :: "r" (a) : "memory");
    asm volatile ("dsb sy" ::: "memory");
}

/* ------------------------------------------------------------------------- */
/* Virtual console: Cadence-UART-compatible device emulated by the VMM       */
/* ------------------------------------------------------------------------- */

#define UART_SR         (0x2c / 4)
#define UART_FIFO       (0x30 / 4)
#define UART_SR_TXFULL  (1u << 4)

static volatile uint32_t *const uart = (volatile uint32_t *)(uintptr_t)CFG_UART_BASE;

static void uart_putc (char c)
{
    while (uart[UART_SR] & UART_SR_TXFULL) ;
    uart[UART_FIFO] = (uint8_t)c;
}

static void uart_puts (char const *s, int n)
{
    for (; n-- > 0; s++) {
        if (*s == '\n')
            uart_putc ('\r');
        uart_putc (*s);
    }
}

void con_printf (char const *fmt, ...)
{
    char buf[200];
    va_list ap;

    va_start (ap, fmt);
    int n = lib_vsnprintf (buf, sizeof (buf), fmt, ap);
    va_end (ap);
    if (n > (int)sizeof (buf) - 1)
        n = sizeof (buf) - 1;

    /* Keep lines from different tasks intact */
    int const sched = xTaskGetSchedulerState() == taskSCHEDULER_RUNNING;
    if (sched)
        vTaskSuspendAll();
    uart_puts (buf, n);
    if (sched)
        xTaskResumeAll();
}

/* ------------------------------------------------------------------------- */
/* RTOS tick: EL1 virtual generic timer (PPI 27)                              */
/* ------------------------------------------------------------------------- */

static uint64_t tick_period;

uint64_t timer_freq (void)
{
    uint64_t f;
    asm volatile ("mrs %0, cntfrq_el0" : "=r" (f));
    return f ? f : 100000000ULL;            /* ZCU102 system counter: 100 MHz */
}

uint64_t timer_count (void)
{
    uint64_t v;
    asm volatile ("isb; mrs %0, cntvct_el0" : "=r" (v));
    return v;
}

void vConfigureTickInterrupt (void)
{
    tick_period = timer_freq() / configTICK_RATE_HZ;

    vPortSetInterruptPriority (VTIMER_INTID, portLOWEST_USABLE_INTERRUPT_PRIORITY);
    vPortEnableInterrupt (VTIMER_INTID);

    asm volatile ("msr cntv_cval_el0, %0" :: "r" (timer_count() + tick_period));
    asm volatile ("msr cntv_ctl_el0, %0; isb" :: "r" (1ULL));      /* ENABLE, unmasked */
}

void vClearTickInterrupt (void)
{
    uint64_t cval;
    asm volatile ("mrs %0, cntv_cval_el0" : "=r" (cval));

    cval += tick_period;
    uint64_t const now = timer_count();
    if (cval <= now)                        /* missed ticks (e.g. vCPU preempted): resync */
        cval = now + tick_period;

    asm volatile ("msr cntv_cval_el0, %0; isb" :: "r" (cval));
}

/* Called by FreeRTOS_IRQ_Handler (portASM.S) with the GICC_IAR value */
void vApplicationIRQHandler (uint32_t ulICCIAR)
{
    uint32_t const id = ulICCIAR & 0x3ff;

    if (id == VTIMER_INTID)
        FreeRTOS_Tick_Handler();
    else if (id != 1023)
        con_printf ("[guest] unexpected interrupt %u\n", id);
}

/* ------------------------------------------------------------------------- */
/* Fatal exception reporting (referenced by port_asm_vectors.S)              */
/* ------------------------------------------------------------------------- */

static void __attribute__((noreturn)) stop (void)
{
    asm volatile ("msr daifset, #0xf");
    for (;;)
        asm volatile ("wfi");
}

void SynchronousInterrupt (void)
{
    uint64_t esr, elr, far;
    asm volatile ("mrs %0, esr_el1; mrs %1, elr_el1; mrs %2, far_el1" : "=r" (esr), "=r" (elr), "=r" (far));
    con_printf ("[guest] synchronous exception: ESR=%#llx ELR=%#llx FAR=%#llx\n",
                (unsigned long long)esr, (unsigned long long)elr, (unsigned long long)far);
    stop();
}

void SErrorInterrupt (void)
{
    con_printf ("[guest] SError\n");
    stop();
}

void vAssertCalled (const char *file, unsigned long line)
{
    asm volatile ("msr daifset, #0xf");
    con_printf ("[guest] ASSERT failed: %s:%lu\n", file, line);
    stop();
}
