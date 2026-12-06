/*
 * VMM console: physical Cadence UART (Zynq UltraScale+ UART0/UART1) driver.
 */
#include "console.h"
#include "lib.h"

#define UART_CR         (0x00 / 4)
#define UART_MR         (0x04 / 4)
#define UART_IDR        (0x0c / 4)
#define UART_BAUDGEN    (0x18 / 4)
#define UART_SR         (0x2c / 4)
#define UART_FIFO       (0x30 / 4)
#define UART_BAUDDIV    (0x34 / 4)

#define SR_TXFULL       (1u << 4)
#define CR_TXEN         (1u << 4)
#define CR_RXEN         (1u << 2)
#define CR_TXDIS        (1u << 5)
#define CR_TXRES        (1u << 1)
#define CR_RXRES        (1u << 0)

struct uart vmm_uart;

static volatile uint32_t con_spin;

void con_lock (void)
{
    while (__atomic_exchange_n (&con_spin, 1, __ATOMIC_ACQUIRE))
        while (__atomic_load_n (&con_spin, __ATOMIC_RELAXED))
            asm volatile ("yield");
}

void con_unlock (void)
{
    __atomic_store_n (&con_spin, 0, __ATOMIC_RELEASE);
}

void uart_init (struct uart *u, uintptr_t va, int program_line)
{
    u->regs = (volatile uint32_t *)va;

    if (!u->regs)
        return;

    /* A UART shared with NOVA/firmware keeps its line settings, unless nobody enabled the transmitter */
    if (!program_line && (u->regs[UART_CR] & (CR_TXEN | CR_TXDIS)) == CR_TXEN)
        return;

    /* 115200 8N1 from the 100 MHz UART reference clock (ZCU102 default) */
    u->regs[UART_IDR]     = 0x3fff;
    u->regs[UART_CR]      = CR_TXRES | CR_RXRES;
    u->regs[UART_MR]      = 0x20;           /* 8 data bits, no parity, 1 stop bit */
    u->regs[UART_BAUDGEN] = 124;
    u->regs[UART_BAUDDIV] = 6;
    u->regs[UART_CR]      = CR_TXEN | CR_RXEN;
}

void uart_write (struct uart *u, char const *s, unsigned long n)
{
    if (!u->regs)
        return;

    for (; n--; s++) {
        if (*s == '\n') {
            while (u->regs[UART_SR] & SR_TXFULL) ;
            u->regs[UART_FIFO] = '\r';
        }
        while (u->regs[UART_SR] & SR_TXFULL) ;
        u->regs[UART_FIFO] = (uint8_t)*s;
    }
}

void vmm_log (char const *fmt, ...)
{
    char buf[256];
    va_list ap;

    va_start (ap, fmt);
    int n = lib_vsnprintf (buf, sizeof (buf), fmt, ap);
    va_end (ap);

    if (n > (int)sizeof (buf) - 1)
        n = sizeof (buf) - 1;

    con_lock();
    uart_write (&vmm_uart, "[vmm] ", 6);
    uart_write (&vmm_uart, buf, (unsigned long)n);
    con_unlock();
}
