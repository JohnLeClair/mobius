/*
 * NOVA microhypervisor user-mode ABI (aarch64) -- hypercalls, HIP, UTCB, MTD.
 * See NOVA/doc/specification.pdf, chapters 4-7.
 */
#pragma once

#include <stdint.h>

/* Hypercall numbers */
enum {
    HC_IPC_CALL, HC_IPC_REPLY, HC_CREATE_PD, HC_CREATE_EC, HC_CREATE_SC, HC_CREATE_PT,
    HC_CREATE_SM, HC_CREATE_DC, HC_CTRL_PD, HC_CTRL_EC, HC_CTRL_SC, HC_CTRL_PT,
    HC_CTRL_SM, HC_CTRL_HW, HC_ASSIGN_DEV, HC_ASSIGN_INT,
};

/* Status codes */
enum {
    S_SUCCESS, S_TIMEOUT, S_ABORTED, S_OVRFLOW, S_BAD_HYP, S_BAD_CAP, S_BAD_PAR,
    S_BAD_FTR, S_BAD_CPU, S_BAD_DEV, S_MEM_OBJ, S_MEM_CAP,
};

/* create_pd operations */
enum { PD_OP_PD, PD_OP_OBJ, PD_OP_HST, PD_OP_GST, PD_OP_DMA, PD_OP_PIO, PD_OP_MSR };

/* create_ec flags */
#define EC_GUEST        (1u << 0)       /* G: guest EC (vCPU) */
#define EC_GLOBAL       (1u << 1)       /* T: global thread (host) / time offsetting (guest) */
#define EC_FPU          (1u << 2)       /* F: FPU access */

/* Memory capability permissions */
#define MEM_R           (1u << 0)
#define MEM_W           (1u << 1)
#define MEM_XU          (1u << 2)
#define MEM_XS          (1u << 3)
#define MEM_RWX         (MEM_R | MEM_W | MEM_XU | MEM_XS)
#define PERM_ALL        0x3fu

/* Memory attribute descriptor: CA[2:0], SH[4:3] */
#define MAD_DEV         0x0u                    /* Device-nGnRnE */
#define MAD_NC          (0x5u | 3u << 3)        /* Normal non-cacheable, inner shareable */
#define MAD_WB          (0x7u | 3u << 3)        /* Normal write-back, inner shareable */

/* Architectural MTD bits */
#define MTD_POISON      (1u <<  0)
#define MTD_ICI         (1u <<  1)
#define MTD_GPR         (1u <<  2)
#define MTD_FPR         (1u <<  3)
#define MTD_EL0_SP      (1u <<  4)
#define MTD_EL0_IDR     (1u <<  5)
#define MTD_A32_SPSR    (1u <<  7)
#define MTD_A32_DIH     (1u <<  8)
#define MTD_EL1_SP      (1u << 10)
#define MTD_EL1_IDR     (1u << 11)
#define MTD_EL1_ELR_SPSR (1u << 12)
#define MTD_EL1_ESR_FAR (1u << 13)
#define MTD_EL1_AFSR    (1u << 14)
#define MTD_EL1_TTBR    (1u << 15)
#define MTD_EL1_TCR     (1u << 16)
#define MTD_EL1_MAIR    (1u << 17)
#define MTD_EL1_VBAR    (1u << 18)
#define MTD_EL1_SCTLR   (1u << 19)
#define MTD_EL1_MDSCR   (1u << 20)
#define MTD_EL2_HCR     (1u << 23)
#define MTD_EL2_IDR     (1u << 24)
#define MTD_EL2_ELR_SPSR (1u << 25)
#define MTD_EL2_ESR_FAR (1u << 26)
#define MTD_EL2_HPFAR   (1u << 27)
#define MTD_TMR         (1u << 29)
#define MTD_GIC         (1u << 30)
#define MTD_SPACES      (1u << 31)

/* Event selectors relative to an EC's event base (guest) */
#define EVT_ARCH_WFX        0x01
#define EVT_ARCH_HVC64      0x16
#define EVT_ARCH_SMC64      0x17
#define EVT_ARCH_SYSREG     0x18
#define EVT_ARCH_IABT_LOW   0x20
#define EVT_ARCH_DABT_LOW   0x24
#define EVT_NUM_ARCH        64          /* HIP SEL_GST/ARCH */
#define EVT_STARTUP         (EVT_NUM_ARCH + 0)
#define EVT_RECALL          (EVT_NUM_ARCH + 1)
#define EVT_VTIMER          (EVT_NUM_ARCH + 2)
#define EVT_NUM_GST         (EVT_NUM_ARCH + 3)

/* Hypervisor Information Page */
struct hip {
    uint32_t signature;
    uint16_t checksum, length;
    uint64_t nova_p, nova_e;
    uint64_t mbuf_p, mbuf_e;
    uint64_t root_p, root_e;
    uint64_t acpi_rsdp;
    uint64_t fbuf_addr, fbuf_size;
    uint32_t fbuf_pixel, fbuf_pitch, fbuf_res_x, fbuf_res_y;
    uint64_t uefi_mmap_addr;
    uint32_t uefi_mmap_size;
    uint16_t uefi_desc_size, uefi_desc_vers;
    uint64_t tmr_frq;
    uint8_t  sbw_obj, sbw_hst, sbw_gst, sbw_dma, sbw_pio, sbw_msr, sbw_r[2];
    uint8_t  mco_obj, mco_hst, mco_gst, mco_dma, mco_pio, mco_msr, mco_r[2];
    uint16_t cpu_bsp, cpu_max, kid_max, reserved;
    uint16_t sel_hst_arch, sel_hst_nova, sel_gst_arch, sel_gst_nova;
    uint64_t features;
    uint16_t spi_num, espi_num;
    uint32_t lpi_num;
    uint16_t smg_num, ctx_num;
};

/* Architectural UTCB layout (spec 7.6.3) */
struct utcb {
    struct { uint64_t gpr[31], sp, tpidr, tpidrro; } el0;
    struct { uint32_t spsr_abt, spsr_fiq, spsr_irq, spsr_und, dacr, ifsr, hstr, reserved; } a32;
    struct {
        uint64_t sp, tpidr, contextidr, elr, spsr, esr, far, afsr0, afsr1;
        uint64_t ttbr0, ttbr1, tcr, mair, amair, vbar, sctlr, mdscr, reserved;
    } el1;
    struct { uint64_t hcr, hcrx, vpidr, vmpidr, elr, spsr, esr, far, hpfar, reserved; } el2;
    struct { uint64_t cntv_cval, cntv_ctl, cntkctl, cntvoff; } tmr;
    struct { uint64_t lr[16]; uint32_t ap0r[4], ap1r[4]; uint32_t elrsr, vmcr; uint64_t reserved; } gic;
    struct { uint64_t gst; } sel;
};

_Static_assert (sizeof (struct utcb) == 0x2e8, "UTCB layout mismatch");
_Static_assert (__builtin_offsetof (struct hip, tmr_frq) == 0x70, "HIP layout mismatch");
_Static_assert (__builtin_offsetof (struct hip, sel_hst_arch) == 0x90, "HIP layout mismatch");

/* List register format in the UTCB (GICv3 ICH_LR_EL2 layout; NOVA converts for GICv2) */
#define LR_STATE_PENDING    (1ULL << 62)
#define LR_STATE_ACTIVE     (2ULL << 62)
#define LR_STATE_MASK       (3ULL << 62)
#define LR_HW               (1ULL << 61)
#define LR_GROUP1           (1ULL << 60)
#define LR_PRIO(p)          ((uint64_t)((p) & 0xff) << 48)
#define LR_PINTID(i)        ((uint64_t)((i) & 0x3ff) << 32)
#define LR_VINTID(i)        ((uint64_t)((i) & 0x3ff))

/* Hypercall primitive: X0 = selector[63:8] | flags[7:4] | number[3:0] */
static inline uint64_t nova_hc (uint64_t x0, uint64_t x1, uint64_t x2, uint64_t x3, uint64_t x4, uint64_t *out1)
{
    register uint64_t r0 asm ("x0") = x0;
    register uint64_t r1 asm ("x1") = x1;
    register uint64_t r2 asm ("x2") = x2;
    register uint64_t r3 asm ("x3") = x3;
    register uint64_t r4 asm ("x4") = x4;
    asm volatile ("svc #0" : "+r" (r0), "+r" (r1), "+r" (r2), "+r" (r3), "+r" (r4) : : "memory");
    if (out1)
        *out1 = r1;
    return r0 & 0xff;
}

#define HC_ID(sel, flags, nr)   ((uint64_t)(sel) << 8 | (uint64_t)((flags) & 0xf) << 4 | (nr))

static inline unsigned create_pd (unsigned long sel, unsigned long pd, unsigned op)
{
    return (unsigned)nova_hc (HC_ID (sel, op, HC_CREATE_PD), pd, 0, 0, 0, 0);
}

static inline unsigned create_ec (unsigned long sel, unsigned long pd, uintptr_t utcb_va, unsigned long evt,
                                  unsigned cpu, uintptr_t sp, unsigned flags)
{
    return (unsigned)nova_hc (HC_ID (sel, flags, HC_CREATE_EC), pd, utcb_va, evt << 16 | (cpu & 0xffff), sp, 0);
}

static inline unsigned create_sc (unsigned long sel, unsigned long pd, unsigned long ec, unsigned budget_ms, unsigned prio)
{
    return (unsigned)nova_hc (HC_ID (sel, 0, HC_CREATE_SC), pd, ec, (uint64_t)(prio & 0x7f) << 16 | (budget_ms & 0xffff), 0, 0);
}

static inline unsigned create_pt (unsigned long sel, unsigned long pd, unsigned long ec, uintptr_t ip)
{
    return (unsigned)nova_hc (HC_ID (sel, 0, HC_CREATE_PT), pd, ec, ip, 0, 0);
}

static inline unsigned create_sm (unsigned long sel, unsigned long pd, uint64_t val)
{
    return (unsigned)nova_hc (HC_ID (sel, 0, HC_CREATE_SM), pd, val, 0, 0, 0);
}

static inline unsigned ctrl_pd (unsigned long src, unsigned long dst, uint64_t ssb, uint64_t dsb,
                                unsigned ord, unsigned pmm, unsigned mad)
{
    return (unsigned)nova_hc (HC_ID (src, 0, HC_CTRL_PD), dst, ssb << 12 | (ord & 0x1f), dsb << 12 | (pmm & 0x3f), mad, 0);
}

static inline unsigned ctrl_pt (unsigned long pt, uintptr_t pid, uint32_t mtd)
{
    return (unsigned)nova_hc (HC_ID (pt, 0, HC_CTRL_PT), pid, mtd, 0, 0, 0);
}

/* Semaphore down (blocking, optional absolute STC timeout; 0 = none) / up */
static inline unsigned sm_down (unsigned long sm, uint64_t timeout_stc)
{
    return (unsigned)nova_hc (HC_ID (sm, 1, HC_CTRL_SM), timeout_stc, 0, 0, 0, 0);
}

static inline unsigned sm_up (unsigned long sm)
{
    return (unsigned)nova_hc (HC_ID (sm, 0, HC_CTRL_SM), 0, 0, 0, 0, 0);
}

static inline uint64_t stc_now (void)
{
    uint64_t v;
    asm volatile ("isb; mrs %0, cntvct_el0" : "=r" (v));
    return v;
}
