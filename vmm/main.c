/*
 * NOVA root task: minimal VMM that runs one FreeRTOS guest.
 *
 * All parameters (physical core, guest RAM, console backend, ...) come from
 * vmm_config.h, which tools/novacfg.py generates from the TOML configuration.
 *
 * Structure
 *   - The root EC (on the boot CPU) builds the guest protection domain:
 *     object/host/guest spaces, guest RAM + GICV mappings, the guest image,
 *     one vCPU pinned to CFG_VM_CPU, and its scheduling context.
 *   - The guest is a separate file (freertos-guest.img, see
 *     tools/mkguestimg.py) that the bootloader places at CFG_BOOT_GUEST_PHYS.
 *     The VMM checks its header and copies the binary into guest RAM.
 *   - A local "exit handler" EC on CFG_VM_CPU owns one portal per vCPU event.
 *     NOVA turns every guest exit (MMIO data abort, WFI, virtual timer, ...)
 *     into an IPC to that portal, transferring the guest state selected by
 *     the portal MTD into the handler's UTCB; ipc_reply writes it back.
 *   - Guest console output reaches the physical UART only through this path:
 *     guest store -> stage-2 fault in NOVA -> portal IPC -> VMM vUART model
 *     -> physical UART selected in the TOML.
 */
#include <stdbool.h>
#include <stdint.h>

#include "console.h"
#include "lib.h"
#include "nova.h"
#include "vdev.h"
#include "vmm_config.h"

/* Host-virtual layout of the root task (image itself is linked at 0x400000) */
#define VA_UTCB_EXIT    0x20000000UL    /* UTCB of the vCPU exit-handler EC */
#define VA_UART_VMM     0x21000000UL    /* VMM log UART */
#define VA_UART_VM      0x21010000UL    /* guest console backend UART */
#define VA_GUEST_LOAD   0x100000000UL   /* temporary window onto guest RAM */
#define VA_GUEST_IMG    0x180000000UL   /* temporary window onto the guest image file */

#define PAGE            4096UL
#define VM_EVT_BASE     0               /* event portal base in the guest object space */
#define VTIMER_INTID    27              /* EL1 virtual timer PPI */

#define HCR_RW          (1ULL << 31)
#define SPSR_EL1H_DAIF  0x3c5ULL
#define SCTLR_EL1_RESET 0x30d00800ULL

extern char exit_stack_top[];
extern void vm_exit_entry (void);

static struct hip const *hip;
static unsigned long sel_max;

/* Initial root object space (spec 6.2.3.1) */
#define SEL_NOVA_OBJ    (sel_max - 1)
#define SEL_ROOT_OBJ    (sel_max - 2)
#define SEL_ROOT_PD     (sel_max - 3)
/* NOVA object space (spec 6.1.3.1) */
#define NOVA_SEL_HST    (sel_max - 3)
#define NOVA_SEL_ROOT_HST (sel_max - 8)

static unsigned long sel_next = 64;
static unsigned long sel_nova_hst, sel_root_hst, sel_sm_block, sel_sm_wfi;
static unsigned long sel_gpd, sel_gobj, sel_ghst, sel_ggst, sel_vcpu, sel_vsc, sel_exit_ec;
static uint64_t guest_entry;            /* from the guest image header */

static struct vuart vuart;
static struct uart  vm_uart;
static struct vgicd vgicd;
static bool         vtimer_pending;
static uint64_t     exit_count[EVT_NUM_GST];

static char const *status_name (unsigned s)
{
    static char const *const n[] = { "SUCCESS", "TIMEOUT", "ABORTED", "OVRFLOW", "BAD_HYP", "BAD_CAP",
                                     "BAD_PAR", "BAD_FTR", "BAD_CPU", "BAD_DEV", "MEM_OBJ", "MEM_CAP" };
    return s < sizeof (n) / sizeof (*n) ? n[s] : "?";
}

static void __attribute__((noreturn)) halt (void)
{
    if (sel_sm_block)
        for (;;)
            sm_down (sel_sm_block, 0);
    for (;;)
        asm volatile ("yield");
}

static void check (unsigned s, char const *what)
{
    if (s != S_SUCCESS) {
        vmm_log ("FATAL: %s failed: %s\n", what, status_name (s));
        halt();
    }
}

static unsigned long sel_alloc (void)
{
    return sel_next++;
}

/* Delegate physical memory from the NOVA host space into a host or guest space */
static void map_phys (unsigned long space, uint64_t phys, uint64_t addr, uint64_t size,
                      unsigned perm, unsigned mad, unsigned mco, char const *what)
{
    uint64_t p = phys / PAGE, d = addr / PAGE, n = (size + PAGE - 1) / PAGE;

    while (n) {
        unsigned o = 0;
        while (o < mco && !((p | d) & ((2UL << o) - 1)) && (2UL << o) <= n)
            o++;
        check (ctrl_pd (sel_nova_hst, space, p, d, o, perm, mad), what);
        p += 1UL << o; d += 1UL << o; n -= 1UL << o;
    }
}

static void delegate_obj (unsigned long dst_obj, unsigned long src_sel, unsigned long dst_sel, char const *what)
{
    check (ctrl_pd (SEL_ROOT_OBJ, dst_obj, src_sel, dst_sel, 0, PERM_ALL, 0), what);
}

static void barrier_full (void)
{
    asm volatile ("dsb sy" ::: "memory");
}

/* ------------------------------------------------------------------------- */
/* vCPU exit handling (runs in the exit-handler EC on CFG_VM_CPU)             */
/* ------------------------------------------------------------------------- */

#define MTD_EXIT    (MTD_GPR | MTD_EL2_ELR_SPSR | MTD_EL2_ESR_FAR | MTD_EL2_HPFAR | MTD_TMR | MTD_GIC)
#define MTD_RESUME  (MTD_GPR | MTD_EL2_ELR_SPSR | MTD_GIC)

static struct utcb *const utcb = (struct utcb *)VA_UTCB_EXIT;

static uint32_t vm_fatal (char const *why)
{
    vuart_flush (&vuart);
    vmm_log ("guest '%s' stopped: %s (ESR=%#llx ELR=%#llx FAR=%#llx)\n", CFG_VM_NAME, why,
             (unsigned long long)utcb->el2.esr, (unsigned long long)utcb->el2.elr,
             (unsigned long long)utcb->el2.far);
    return MTD_POISON;
}

static uint32_t vm_startup (void)
{
    memset (utcb, 0, sizeof (*utcb));

    utcb->el2.elr   = guest_entry;              /* from the guest image header */
    utcb->el2.spsr  = SPSR_EL1H_DAIF;           /* EL1h, interrupts masked */
    utcb->el2.hcr   = HCR_RW;                   /* AArch64 EL1; NOVA adds VM/IMO/FMO/TWI/... */
    utcb->el1.sctlr = SCTLR_EL1_RESET;          /* MMU and caches off */
    utcb->sel.gst   = sel_ggst;                 /* attach the guest space (stage-2 tables) */

    vmm_log ("vCPU of '%s' started on core %u at %#llx\n", CFG_VM_NAME, CFG_VM_CPU, (unsigned long long)guest_entry);

    return MTD_GPR | MTD_EL2_ELR_SPSR | MTD_EL2_HCR | MTD_EL1_SCTLR | MTD_EL1_VBAR | MTD_EL1_SP |
           MTD_EL1_ELR_SPSR | MTD_EL1_TTBR | MTD_EL1_TCR | MTD_EL1_MAIR | MTD_TMR | MTD_GIC |
           MTD_SPACES | MTD_ICI;
}

static uint32_t vm_mmio (void)
{
    uint64_t const esr = utcb->el2.esr;
    uint64_t const gpa = (utcb->el2.hpfar & 0xffffffffff0ULL) << 8 | (utcb->el2.far & 0xfff);

    if (!(esr & (1u << 24)))                    /* ISV: instruction syndrome valid */
        return vm_fatal ("unsupported MMIO instruction");

    unsigned const size = 1u << (esr >> 22 & 3);
    unsigned const srt  = esr >> 16 & 31;
    bool const     wnr  = esr >> 6 & 1;
    bool const     sse  = esr >> 21 & 1;
    bool const     sf   = esr >> 15 & 1;
    uint64_t const mask = size == 8 ? ~0ULL : (1ULL << (8 * size)) - 1;

    uint64_t val = wnr && srt != 31 ? utcb->el0.gpr[srt] & mask : 0;

    if (gpa - CFG_VM_CON_GPA < PAGE)
        val = vuart_access (&vuart, gpa - CFG_VM_CON_GPA, size, wnr, val);
    else if (gpa - CFG_VM_GICD_GPA < 0x10000)
        val = vgicd_access (&vgicd, gpa - CFG_VM_GICD_GPA, size, wnr, val);
    else {
        vmm_log ("guest '%s': %s of unmapped GPA %#llx\n", CFG_VM_NAME, wnr ? "write" : "read", (unsigned long long)gpa);
        return vm_fatal ("access to unmapped guest-physical memory");
    }

    if (!wnr && srt != 31) {
        val &= mask;
        if (sse && size < 8 && (val >> (8 * size - 1) & 1))
            val |= ~mask;
        utcb->el0.gpr[srt] = sf ? val : (val & 0xffffffffULL);
    }

    utcb->el2.elr += 4;
    return MTD_RESUME;
}

static bool lr_pending (void)
{
    for (unsigned i = 0; i < 16; i++)
        if (!(utcb->gic.elrsr >> i & 1) && (utcb->gic.lr[i] & LR_STATE_PENDING))
            return true;
    return false;
}

static void vm_wfi (void)
{
    if (vtimer_pending || lr_pending())
        return;

    uint64_t const now = stc_now();
    uint64_t deadline  = now + hip->tmr_frq;                /* no armed timer: re-check after 1s */

    /* Guest virtual counter == STC (CNTVOFF 0, no time offsetting) */
    if ((utcb->tmr.cntv_ctl & 3) == 1)                      /* ENABLE && !IMASK */
        deadline = utcb->tmr.cntv_cval;

    if (deadline > now)
        sm_down (sel_sm_wfi, deadline);                     /* sleeps until TIMEOUT */
}

static void inject_vtimer (void)
{
    if (!vtimer_pending || !vgicd_deliverable (&vgicd, VTIMER_INTID))
        return;

    int slot = -1;
    for (int i = 0; i < 16; i++) {
        uint64_t const lr = utcb->gic.lr[i];
        bool const empty  = utcb->gic.elrsr >> i & 1;
        if (!empty && (lr & 0x3ff) == VTIMER_INTID && (lr & LR_STATE_MASK))
            return;                                         /* still queued */
        if (empty && slot < 0)
            slot = i;
    }

    if (slot < 0)
        return;                                             /* all LRs busy: retry on next exit */

    /* HW=1: the guest's EOI deactivates the physical PPI that NOVA left active */
    utcb->gic.lr[slot] = LR_STATE_PENDING | LR_HW | LR_PRIO (vgicd.prio[VTIMER_INTID]) |
                         LR_PINTID (VTIMER_INTID) | LR_VINTID (VTIMER_INTID);
    vtimer_pending = false;
}

/* Called from vm_exit_entry with the portal ID (= event number) and the MTD */
uint32_t vm_exit (uint64_t evt, uint32_t mtd)
{
    (void)mtd;
    uint32_t reply = MTD_RESUME;
    uint64_t const esr = utcb->el2.esr;

    if (evt < EVT_NUM_GST)
        exit_count[evt]++;

    switch (evt) {

        case EVT_STARTUP:
            return vm_startup();

        case EVT_ARCH_DABT_LOW:
            reply = vm_mmio();
            break;

        case EVT_ARCH_WFX:
            utcb->el2.elr += 4;
            if (!(esr & 1))                                 /* WFI (WFE just yields) */
                vm_wfi();
            break;

        case EVT_VTIMER:
            vtimer_pending = true;
            break;

        case EVT_RECALL:
            break;

        case EVT_ARCH_SMC64:                                /* no firmware services: PSCI NOT_SUPPORTED */
            utcb->el0.gpr[0] = ~0ULL;
            utcb->el2.elr += 4;
            break;

        case EVT_ARCH_HVC64:
            utcb->el0.gpr[0] = ~0ULL;
            break;

        case EVT_ARCH_SYSREG: {                             /* trapped ID/impl-defined registers: RAZ/WI */
            unsigned const rt = esr >> 5 & 31;
            if ((esr & 1) && rt != 31)
                utcb->el0.gpr[rt] = 0;
            utcb->el2.elr += 4;
            break;
        }

        default: {
            char why[48];
            lib_snprintf (why, sizeof (why), "unhandled exit event %#llx", (unsigned long long)evt);
            return vm_fatal (why);
        }
    }

    if (reply & MTD_POISON)
        return reply;

    inject_vtimer();
    return reply;
}

/* ------------------------------------------------------------------------- */
/* Setup (root EC)                                                            */
/* ------------------------------------------------------------------------- */

static void setup_root_caps (void)
{
    sel_nova_hst = sel_alloc();
    sel_root_hst = sel_alloc();

    /* Fetch the NOVA host space (physical memory) and our own host space caps */
    check (ctrl_pd (SEL_NOVA_OBJ, SEL_ROOT_OBJ, NOVA_SEL_HST, sel_nova_hst, 0, PERM_ALL, 0), "get NOVA host space");
    check (ctrl_pd (SEL_NOVA_OBJ, SEL_ROOT_OBJ, NOVA_SEL_ROOT_HST, sel_root_hst, 0, PERM_ALL, 0), "get root host space");

    sel_sm_block = sel_alloc();
    sel_sm_wfi   = sel_alloc();
    check (create_sm (sel_sm_block, SEL_ROOT_PD, 0), "create_sm(block)");
    check (create_sm (sel_sm_wfi, SEL_ROOT_PD, 0), "create_sm(wfi)");
}

static void setup_consoles (void)
{
    if (CFG_VMM_CON_PHYS) {
        map_phys (sel_root_hst, CFG_VMM_CON_PHYS, VA_UART_VMM, PAGE, MEM_R | MEM_W, MAD_DEV, 0, "map VMM UART");
        uart_init (&vmm_uart, VA_UART_VMM, 0);      /* already set up by firmware / shared with NOVA */
    }

    if (CFG_VM_CON_PHYS == CFG_VMM_CON_PHYS)
        vm_uart = vmm_uart;
    else {
        /* Dedicated UART: program the line (115200 8N1) since NOVA/firmware did not */
        map_phys (sel_root_hst, CFG_VM_CON_PHYS, VA_UART_VM, PAGE, MEM_R | MEM_W, MAD_DEV, 0, "map guest UART");
        uart_init (&vm_uart, VA_UART_VM, 1);
    }

    vuart_init (&vuart, &vm_uart, CFG_VM_CON_PREFIX ? "[" CFG_VM_NAME "] " : 0);
    vgicd_init (&vgicd);
}

static void validate_platform (void)
{
    if (hip->signature != 0x41564f4e) {
        vmm_log ("FATAL: bad HIP signature\n");
        halt();
    }

    uint64_t const g0 = CFG_VM_RAM_PHYS, g1 = CFG_VM_RAM_PHYS + CFG_VM_RAM_SIZE;

    if (CFG_VM_CPU > hip->cpu_max) {
        vmm_log ("FATAL: vm.cpu=%u but NOVA brought up only %u core(s)\n", CFG_VM_CPU, hip->cpu_max + 1);
        halt();
    }
    if (g0 < hip->nova_e && hip->nova_p < g1) {
        vmm_log ("FATAL: guest RAM overlaps NOVA [%#llx-%#llx)\n", (unsigned long long)hip->nova_p, (unsigned long long)hip->nova_e);
        halt();
    }
    if (g0 < hip->root_e && hip->root_p < g1) {
        vmm_log ("FATAL: guest RAM overlaps the root task image\n");
        halt();
    }
    if (hip->sel_gst_arch != EVT_NUM_ARCH || hip->sbw_gst == 0) {
        vmm_log ("FATAL: no virtualization support reported by NOVA\n");
        halt();
    }
}

static void setup_guest_pd (void)
{
    sel_gpd  = sel_alloc();
    sel_gobj = sel_alloc();
    sel_ghst = sel_alloc();
    sel_ggst = sel_alloc();

    check (create_pd (sel_gpd,  SEL_ROOT_PD, PD_OP_PD),  "create guest PD");
    check (create_pd (sel_gobj, sel_gpd,     PD_OP_OBJ), "create guest object space");
    check (create_pd (sel_ghst, sel_gpd,     PD_OP_HST), "create guest host space");
    check (create_pd (sel_ggst, sel_gpd,     PD_OP_GST), "create guest space");

    /* Guest RAM: phys -> guest-physical, normal write-back memory */
    map_phys (sel_ggst, CFG_VM_RAM_PHYS, CFG_VM_RAM_GPA, CFG_VM_RAM_SIZE, MEM_RWX, MAD_WB, hip->mco_gst, "map guest RAM");

    /* GIC virtual CPU interface (GICV) appears as the guest's GICC (two 4K pages, 64K aliased on ZynqMP) */
    map_phys (sel_ggst, CFG_PHYS_GICV,           CFG_VM_GICC_GPA,          PAGE, MEM_R | MEM_W, MAD_DEV, 0, "map GICV page 0");
    map_phys (sel_ggst, CFG_PHYS_GICV + 0x10000, CFG_VM_GICC_GPA + PAGE,   PAGE, MEM_R | MEM_W, MAD_DEV, 0, "map GICV page 1");

    /* The virtual UART and GICD pages stay unmapped: accesses trap to the VMM */
}

/* Mobius guest image header, written by tools/mkguestimg.py */
struct guest_img_hdr
{
    char     magic[8];          /* "MOBIUSVM" */
    uint32_t version;           /* 1 */
    uint32_t hdr_size;          /* 128 */
    uint64_t payload_size;      /* bytes of flat binary after the header */
    uint64_t load;              /* guest-physical link address of the binary */
    uint64_t entry;             /* guest-physical entry point */
    uint64_t footprint;         /* memory used from load (incl. .bss / stacks) */
    uint64_t ram_size;          /* guest RAM size it was built for */
    uint64_t uart_gpa;          /* virtual UART address it was built for */
    uint32_t payload_crc;       /* CRC-32 of the binary */
    uint32_t hdr_crc;           /* CRC-32 of bytes 0x00..0x43 */
    char     name[24];
};

_Static_assert (sizeof (struct guest_img_hdr) == 0x60, "guest image header layout");

#define GUEST_HDR_SIZE  128

static uint32_t crc32 (void const *data, uint64_t len)
{
    static uint32_t table[256];
    uint8_t const *p = data;
    uint32_t crc = ~0u;

    if (!table[1])
        for (uint32_t i = 0; i < 256; i++) {
            uint32_t c = i;
            for (unsigned k = 0; k < 8; k++)
                c = c & 1 ? 0xedb88320u ^ (c >> 1) : c >> 1;
            table[i] = c;
        }

    while (len--)
        crc = table[(crc ^ *p++) & 0xff] ^ (crc >> 8);

    return ~crc;
}

static void __attribute__((noreturn)) bad_image (char const *why)
{
    vmm_log ("FATAL: guest image at phys %#lx: %s\n", CFG_BOOT_GUEST_PHYS, why);
    halt();
}

static void load_guest_image (void)
{
    /*
     * Read the image through a non-cacheable window: the bootloader wrote it
     * with its caches on and has cleaned them to DRAM since. The same window
     * type is used to write guest RAM, because the guest starts with its MMU
     * (and therefore its caches) off and must find the data in DRAM.
     */
    map_phys (sel_root_hst, CFG_BOOT_GUEST_PHYS, VA_GUEST_IMG, PAGE, MEM_R, MAD_NC, 0, "map guest image header");
    struct guest_img_hdr h;
    memcpy (&h, (void const *)VA_GUEST_IMG, sizeof (h));
    map_phys (sel_root_hst, CFG_BOOT_GUEST_PHYS, VA_GUEST_IMG, PAGE, 0, MAD_NC, 0, "unmap guest image header");

    if (memcmp (h.magic, "MOBIUSVM", 8))
        bad_image ("no guest image found: load freertos-guest.img there before starting NOVA");
    if (h.version != 1 || h.hdr_size != GUEST_HDR_SIZE)
        bad_image ("unsupported image header version");
    if (crc32 (&h, offsetof (struct guest_img_hdr, hdr_crc)) != h.hdr_crc)
        bad_image ("header checksum mismatch");

    h.name[sizeof (h.name) - 1] = 0;
    vmm_log ("guest image '%s': %llu bytes, load %#llx, entry %#llx, built for %llu MiB RAM\n",
             h.name, (unsigned long long)h.payload_size, (unsigned long long)h.load,
             (unsigned long long)h.entry, (unsigned long long)(h.ram_size >> 20));

    /* The binary is linked for one memory layout; refuse anything else */
    if (h.load != CFG_VM_RAM_GPA) {
        vmm_log ("FATAL: guest is linked at %#llx, but vm.memory.guest_base is %#lx\n",
                 (unsigned long long)h.load, CFG_VM_RAM_GPA);
        bad_image ("built for a different configuration: rebuild it from the same TOML file");
    }
    if (h.ram_size != CFG_VM_RAM_SIZE) {
        vmm_log ("FATAL: guest was built for %llu MiB of RAM, but vm.memory.size is %lu MiB\n",
                 (unsigned long long)(h.ram_size >> 20), CFG_VM_RAM_SIZE >> 20);
        bad_image ("built for a different configuration: rebuild it from the same TOML file");
    }
    if (h.uart_gpa != CFG_VM_CON_GPA) {
        vmm_log ("FATAL: guest expects its UART at %#llx, but vm.console.guest_addr is %#lx\n",
                 (unsigned long long)h.uart_gpa, CFG_VM_CON_GPA);
        bad_image ("built for a different configuration: rebuild it from the same TOML file");
    }
    if (!h.payload_size || h.payload_size > h.footprint || h.footprint > CFG_VM_RAM_SIZE ||
        GUEST_HDR_SIZE + h.payload_size > CFG_GUEST_IMG_MAX)
        bad_image ("image size does not fit guest RAM");
    if (h.entry < h.load || h.entry >= h.load + h.payload_size)
        bad_image ("entry point outside the image");

    /* Copy the binary into guest RAM and check it */
    uint64_t const img_size = GUEST_HDR_SIZE + h.payload_size;
    uint64_t const win      = (h.payload_size + 0x1fffff) & ~0x1fffffUL;

    map_phys (sel_root_hst, CFG_BOOT_GUEST_PHYS, VA_GUEST_IMG, img_size, MEM_R, MAD_NC, 0, "map guest image");
    map_phys (sel_root_hst, CFG_VM_RAM_PHYS, VA_GUEST_LOAD, win, MEM_R | MEM_W, MAD_NC, hip->mco_hst, "map load window");

    memcpy ((void *)VA_GUEST_LOAD, (void const *)(VA_GUEST_IMG + GUEST_HDR_SIZE), h.payload_size);
    barrier_full();                             /* data reached DRAM before the guest runs */
    uint32_t const crc = crc32 ((void const *)VA_GUEST_LOAD, h.payload_size);

    /* Revoke both windows again (zero permissions -> null capability) */
    map_phys (sel_root_hst, CFG_VM_RAM_PHYS, VA_GUEST_LOAD, win, 0, MAD_NC, hip->mco_hst, "unmap load window");
    map_phys (sel_root_hst, CFG_BOOT_GUEST_PHYS, VA_GUEST_IMG, img_size, 0, MAD_NC, 0, "unmap guest image");

    if (crc != h.payload_crc)
        bad_image ("checksum mismatch (corrupt or truncated file)");

    guest_entry = h.entry;
    vmm_log ("loaded guest image: %llu bytes -> phys %#lx (guest %#lx), checksum ok\n",
             (unsigned long long)h.payload_size, CFG_VM_RAM_PHYS, CFG_VM_RAM_GPA);
}

static void setup_vcpu (void)
{
    /* Exit-handler EC: local thread on the vCPU's core, runs only via its portals */
    sel_exit_ec = sel_alloc();
    check (create_ec (sel_exit_ec, SEL_ROOT_PD, VA_UTCB_EXIT, 0, CFG_VM_CPU, (uintptr_t)exit_stack_top, 0),
           "create exit-handler EC");

    /* One portal per guest event, installed in the guest object space at VM_EVT_BASE + event */
    for (unsigned evt = 0; evt < EVT_NUM_GST; evt++) {
        unsigned long const pt = sel_alloc();
        check (create_pt (pt, SEL_ROOT_PD, sel_exit_ec, (uintptr_t)vm_exit_entry), "create_pt");
        check (ctrl_pt (pt, evt, evt == EVT_STARTUP ? 0 : MTD_EXIT), "ctrl_pt");
        delegate_obj (sel_gobj, pt, VM_EVT_BASE + evt, "delegate event portal");
    }

    /* The vCPU itself (AArch64 EL1, FPU enabled, no time offsetting) */
    sel_vcpu = sel_alloc();
    check (create_ec (sel_vcpu, sel_gpd, 0, VM_EVT_BASE, CFG_VM_CPU, 0, EC_GUEST | EC_FPU), "create vCPU");

    /* Binding a scheduling context triggers the STARTUP event */
    sel_vsc = sel_alloc();
    check (create_sc (sel_vsc, sel_gpd, sel_vcpu, CFG_VM_BUDGET_MS, CFG_VM_PRIO), "create vCPU SC");
}

void vmm_main (struct hip const *h)
{
    hip     = h;
    sel_max = 1UL << h->sbw_obj;

    setup_root_caps();
    setup_consoles();

    vmm_log ("NOVA root task / FreeRTOS VMM (ZCU102)\n");
    vmm_log ("NOVA [%#llx-%#llx)  root [%#llx-%#llx)  cores %u  STC %llu Hz\n",
             (unsigned long long)h->nova_p, (unsigned long long)h->nova_e,
             (unsigned long long)h->root_p, (unsigned long long)h->root_e,
             h->cpu_max + 1, (unsigned long long)h->tmr_frq);
    vmm_log ("VM '%s': core %u, prio %u, budget %u ms, RAM %lu MiB @ phys %#lx -> guest %#lx\n",
             CFG_VM_NAME, CFG_VM_CPU, CFG_VM_PRIO, CFG_VM_BUDGET_MS, CFG_VM_RAM_SIZE >> 20,
             CFG_VM_RAM_PHYS, CFG_VM_RAM_GPA);
    vmm_log ("VM '%s': virtual console @ guest %#lx -> %s (%#lx)\n",
             CFG_VM_NAME, CFG_VM_CON_GPA, CFG_VM_CON_NAME, CFG_VM_CON_PHYS);

    validate_platform();
    setup_guest_pd();
    load_guest_image();
    setup_vcpu();

    /* Nothing left to do on the boot core */
    halt();
}
