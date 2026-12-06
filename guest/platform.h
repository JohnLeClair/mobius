#pragma once

#include <stdint.h>

#define VTIMER_INTID    27

void con_printf (char const *fmt, ...) __attribute__((format (printf, 1, 2)));
uint64_t timer_freq (void);
uint64_t timer_count (void);
void vPortSetInterruptPriority (uint32_t intid, uint32_t prio);
