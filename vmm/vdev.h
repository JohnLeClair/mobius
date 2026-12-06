/*
 * Emulated guest devices: virtual console UART and GICv2 distributor.
 */
#pragma once

#include <stdbool.h>
#include <stdint.h>

#include "console.h"

/* Virtual console: Cadence-UART-compatible register model, output forwarded to a physical UART */
struct vuart {
    struct uart *backend;
    char const  *prefix;            /* NULL = no line prefix */
    uint32_t     regs[0x48 / 4];
    char         line[160];
    unsigned     len;
    uint64_t     tx_chars;
};

void vuart_init (struct vuart *, struct uart *backend, char const *prefix);
uint64_t vuart_access (struct vuart *, uint64_t off, unsigned size, bool write, uint64_t val);
void vuart_flush (struct vuart *);

/* Virtual GICv2 distributor (register file only; delivery goes through the GICV list registers) */
struct vgicd {
    uint32_t ctlr;
    uint32_t enable[3];             /* INTIDs 0..95 */
    uint8_t  prio[96];
    uint8_t  target[96];
    uint32_t cfg[6];
};

void vgicd_init (struct vgicd *);
uint64_t vgicd_access (struct vgicd *, uint64_t off, unsigned size, bool write, uint64_t val);
bool vgicd_deliverable (struct vgicd const *, unsigned intid);
