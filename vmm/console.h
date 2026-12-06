/*
 * VMM console: physical Cadence UART output, serialized across CPUs.
 */
#pragma once

#include <stdint.h>

struct uart {
    volatile uint32_t *regs;        /* mapped register window (NULL = discard output) */
};

void uart_init (struct uart *, uintptr_t va, int program_line);
void uart_write (struct uart *, char const *s, unsigned long n);

void con_lock (void);
void con_unlock (void);

/* VMM log output (prefixed with "[vmm] ") */
extern struct uart vmm_uart;
void vmm_log (char const *fmt, ...) __attribute__((format (printf, 1, 2)));
