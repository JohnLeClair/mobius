/*
 * Minimal freestanding C library shared by the VMM (NOVA root task) and the
 * FreeRTOS guest: string functions and a small printf engine.
 */
#pragma once

#include <stdarg.h>
#include <stddef.h>
#include <stdint.h>

void  *memset (void *, int, size_t);
void  *memcpy (void *, void const *, size_t);
void  *memmove (void *, void const *, size_t);
int    memcmp (void const *, void const *, size_t);
size_t strlen (char const *);

/*
 * Formatted output into a character sink. Supports %c %s %d %i %u %x %X %p %%
 * with optional '0' / '-' / '#' flags, field width and the l / ll / z length modifiers.
 */
typedef void (*lib_putc_t)(void *ctx, char c);

int lib_vformat (lib_putc_t, void *ctx, char const *fmt, va_list);
int lib_vsnprintf (char *buf, size_t len, char const *fmt, va_list);
int lib_snprintf (char *buf, size_t len, char const *fmt, ...) __attribute__((format (printf, 3, 4)));
