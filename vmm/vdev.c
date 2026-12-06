/*
 * Emulated guest devices: virtual console UART and GICv2 distributor.
 *
 * Every guest access to these guest-physical pages has no stage-2 mapping, so
 * it traps into NOVA as a data abort, which NOVA delivers to the VMM through
 * the vCPU's DABT event portal. The VMM decodes the access and calls into the
 * models below.
 */
#include "lib.h"
#include "vdev.h"

/* ------------------------------------------------------------------------- */
/* Virtual console UART (Cadence UART register layout)                        */
/* ------------------------------------------------------------------------- */

#define VU_CR       0x00
#define VU_MR       0x04
#define VU_IER      0x08
#define VU_IDR      0x0c
#define VU_IMR      0x10
#define VU_ISR      0x14
#define VU_SR       0x2c
#define VU_FIFO     0x30

#define SR_RXEMPTY  (1u << 1)
#define SR_TXEMPTY  (1u << 3)
#define ISR_TXEMPTY (1u << 3)

void vuart_init (struct vuart *v, struct uart *backend, char const *prefix)
{
    memset (v, 0, sizeof (*v));
    v->backend = backend;
    v->prefix  = prefix;
    v->regs[VU_CR / 4] = 0x128;     /* reset value: TX/RX disabled, STOPBRK */
}

void vuart_flush (struct vuart *v)
{
    if (!v->len)
        return;

    con_lock();
    if (v->prefix)
        uart_write (v->backend, v->prefix, strlen (v->prefix));
    uart_write (v->backend, v->line, v->len);
    con_unlock();

    v->len = 0;
}

static void vuart_tx (struct vuart *v, char c)
{
    v->tx_chars++;

    if (c == '\r')
        return;

    v->line[v->len++] = c;

    /* Emit whole lines so output of different partitions does not interleave */
    if (c == '\n' || v->len == sizeof (v->line))
        vuart_flush (v);
}

uint64_t vuart_access (struct vuart *v, uint64_t off, unsigned size, bool write, uint64_t val)
{
    (void)size;

    if (off >= sizeof (v->regs))
        return 0;                                   /* RAZ/WI */

    if (write) {
        switch (off) {
            case VU_FIFO: vuart_tx (v, (char)val); break;
            case VU_IER:  v->regs[VU_IMR / 4] |=  (uint32_t)val; break;
            case VU_IDR:  v->regs[VU_IMR / 4] &= ~(uint32_t)val; break;
            case VU_ISR:  v->regs[VU_ISR / 4] &= ~(uint32_t)val; break;
            case VU_SR: case VU_IMR: break;         /* read-only */
            default:      v->regs[off / 4] = (uint32_t)val; break;
        }
        return 0;
    }

    switch (off) {
        case VU_SR:   return SR_TXEMPTY | SR_RXEMPTY;   /* TX never full, no RX data */
        case VU_ISR:  return ISR_TXEMPTY;
        case VU_FIFO: return 0;
        default:      return v->regs[off / 4];
    }
}

/* ------------------------------------------------------------------------- */
/* Virtual GICv2 distributor                                                  */
/* ------------------------------------------------------------------------- */

#define GICD_CTLR       0x000
#define GICD_TYPER      0x004
#define GICD_IIDR       0x008
#define GICD_ISENABLER  0x100
#define GICD_ICENABLER  0x180
#define GICD_IPRIORITYR 0x400
#define GICD_ITARGETSR  0x800
#define GICD_ICFGR      0xc00
#define GICD_PIDR2      0xfe8

#define VGIC_IRQS       96

void vgicd_init (struct vgicd *d)
{
    memset (d, 0, sizeof (*d));
    d->enable[0] = 0xffff;          /* SGIs are always enabled */
    d->cfg[0]    = 0xaaaaaaaa;      /* SGIs: edge-triggered, read-only */
}

bool vgicd_deliverable (struct vgicd const *d, unsigned intid)
{
    return intid < VGIC_IRQS && (d->ctlr & 1) && (d->enable[intid / 32] >> (intid % 32) & 1);
}

static uint64_t bytes_get (uint8_t const *a, uint64_t idx, unsigned size)
{
    uint64_t v = 0;
    for (unsigned i = 0; i < size && idx + i < VGIC_IRQS; i++)
        v |= (uint64_t)a[idx + i] << (8 * i);
    return v;
}

static void bytes_set (uint8_t *a, uint64_t idx, unsigned size, uint64_t v, uint8_t mask)
{
    for (unsigned i = 0; i < size && idx + i < VGIC_IRQS; i++)
        a[idx + i] = (uint8_t)(v >> (8 * i)) & mask;
}

uint64_t vgicd_access (struct vgicd *d, uint64_t off, unsigned size, bool write, uint64_t val)
{
    uint32_t const v32 = (uint32_t)val;

    if (off == GICD_CTLR) {
        if (write)
            d->ctlr = v32 & 1;
        return d->ctlr;
    }

    if (off == GICD_TYPER)
        return (VGIC_IRQS / 32) - 1;                /* ITLinesNumber, 1 CPU, no security ext. */

    if (off == GICD_IIDR)
        return 0x0200143b;                          /* GIC-400 */

    if (off == GICD_PIDR2)
        return 0x2b;                                /* GICv2 */

    if (off >= GICD_ISENABLER && off < GICD_ISENABLER + VGIC_IRQS / 8) {
        unsigned n = (unsigned)(off - GICD_ISENABLER) / 4;
        if (write)
            d->enable[n] |= v32;
        return d->enable[n];
    }

    if (off >= GICD_ICENABLER && off < GICD_ICENABLER + VGIC_IRQS / 8) {
        unsigned n = (unsigned)(off - GICD_ICENABLER) / 4;
        if (write)
            d->enable[n] &= n ? ~v32 : ~v32 | 0xffff;
        return d->enable[n];
    }

    if (off >= GICD_IPRIORITYR && off < GICD_IPRIORITYR + VGIC_IRQS) {
        if (write)
            bytes_set (d->prio, off - GICD_IPRIORITYR, size, val, 0xf8);   /* 5 priority bits */
        return bytes_get (d->prio, off - GICD_IPRIORITYR, size);
    }

    if (off >= GICD_ITARGETSR && off < GICD_ITARGETSR + VGIC_IRQS) {
        uint64_t idx = off - GICD_ITARGETSR;
        if (write && idx >= 32)
            bytes_set (d->target, idx, size, val, 0x01);
        if (idx < 32)
            return 0x01010101u >> (8 * (4 - (size < 4 ? size : 4))) ;   /* banked: this CPU */
        return bytes_get (d->target, idx, size);
    }

    if (off >= GICD_ICFGR && off < GICD_ICFGR + VGIC_IRQS / 4) {
        unsigned n = (unsigned)(off - GICD_ICFGR) / 4;
        if (write && n >= 2)
            d->cfg[n] = v32;
        return d->cfg[n];
    }

    return 0;                                       /* everything else RAZ/WI */
}
