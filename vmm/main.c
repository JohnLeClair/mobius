/*
 * NOVA root task: minimal VMM that runs one or more FreeRTOS guests.
 *
 * All parameters (VMs with their physical core, guest RAM, console backend,
 * ...) come from vmm_config.h, which tools/novacfg.py generates from the TOML
 * configuration: CFG_VMS holds one struct vm_cfg per [[vm]] entry.
 *
 * Structure (per VM)
 *   - The root EC (on the boot CPU) builds the guest protection domain:
 *     object/host/guest spaces, guest RAM + GICV mappings, the guest image,
 *     one vCPU pinned to the VM's core, and its scheduling context.
 *   - Each guest is a separate file (<vm>.img, see tools/mkguestimg.py) that
 *     the bootloader places at the VM's image_addr. The VMM checks its header
 *     and copies the binary into guest RAM. A VM whose image is missing or
 *     doesn't match its configuration is not started; the others still are.
 *   - A local "exit handler" EC on the VM's core owns one portal per vCPU
 *     event. NOVA turns every guest exit (MMIO data abort, WFI, virtual timer,
 *     ...) into an IPC to that portal, transferring the guest state selected
 *     by the portal MTD into the handler's UTCB; ipc_reply writes it back.
 *     Portal IDs are (VM index << 8 | event), so one entry point serves all
 *     VMs; each VM's handler has its own UTCB and stack (vm_exit_entry).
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
#define VA_UTCB_EXIT    0x20000000UL    /* UTCBs of the exit-handler ECs, one page per VM */
#define VA_UART         0x21000000UL    /* physical UARTs, 64 KiB apart */
#define VA_GUEST_LOAD   0x100000000UL   /* temporary window onto guest RAM */
#define VA_GUEST_IMG    0x180000000UL   /* temporary window onto a guest image file */

#define PAGE            4096UL
#define VM_EVT_BASE     0               /* event portal base in the guest object space */
#define VTIMER_INTID    27              /* EL1 virtual timer PPI */
#define PT_ID(vm, evt)  ((uintptr_t)(vm) << 8 | (evt))

#define HCR_RW          (1ULL << 31)
#define SPSR_EL1H_DAIF  0x3c5ULL
#define SCTLR_EL1_RESET 0x30d00800ULL

/* One VM as configured in the TOML (initialised from CFG_VMS) */
struct vm_cfg
{
    char const *name;
    unsigned    cpu, prio, budget_ms;
    uint64_t    ram_phys, ram_gpa, ram_size;
    uint64_t    con_gpa, con_phys;
    char const *con_name;
    int         con_prefix;
    uint64_t    image_phys, image_max;
};

/* Run-time state of one VM */
struct vm
{
    struct vm_cfg const *cfg;
    unsigned      idx;
    bool          started;
    unsigned long sel_gpd, sel_gobj, sel_ghst, sel_ggst, sel_vcpu, sel_vsc, sel_exit_ec, sel_sm_wfi;
    uint64_t      entry;                /* from the guest image header */
    struct utcb  *utcb;                 /* of its exit-handler EC */
    struct vuart  vuart;
    struct vgicd  vgicd;
    char          prefix[32];
    bool          vtimer_pending;
    uint64_t      exit_count[EVT_NUM_GST];
};

static struct vm_cfg const vm_cfgs[CFG_VM_COUNT] = CFG_VMS;
static struct vm vms[CFG_VM_COUNT];

extern void vm_exit_entry (void);
extern char exit_stacks[];              /* CFG_VM_COUNT stacks of EXIT_STACK_SIZE (start.S) */
#define EXIT_STACK_SIZE 16384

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
static unsigned long sel_nova_hst, sel_root_hst, sel_sm_block;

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
/* Physical UARTs (each mapped and initialised once, shared by VMM and VMs)   */
/* ------------------------------------------------------------------------- */

static struct { uint64_t phys; struct uart uart; } uarts[4];
static unsigned uart_count;

static struct uart *get_uart (uint64_t phys)
{
    for (unsigned i = 0; i < uart_count; i++)
        if (uarts[i].phys == phys)
            return &uarts[i].uart;

    if (uart_count == sizeof (uarts) / sizeof (*uarts)) {
        vmm_log ("FATAL: too many UARTs\n");
        halt();
    }

    unsigned const i = uart_count++;
    uintptr_t const va = VA_UART + i * 0x10000;
    uarts[i].phys = phys;
    map_phys (sel_root_hst, phys, va, PAGE, MEM_R | MEM_W, MAD_DEV, 0, "map UART");

    /* The VMM's UART is shared with NOVA/firmware (keep its line settings); program others (115200 8N1) */
    uart_init (&uarts[i].uart, va, phys != CFG_VMM_CON_PHYS);
    return &uarts[i].uart;
}

/* ------------------------------------------------------------------------- */
/* vCPU exit handling (runs in each VM's exit-handler EC, on the VM's core)   */
/* ------------------------------------------------------------------------- */

#define MTD_EXIT    (MTD_GPR | MTD_EL2_ELR_SPSR | MTD_EL2_ESR_FAR | MTD_EL2_HPFAR | MTD_TMR | MTD_GIC)
#define MTD_RESUME  (MTD_GPR | MTD_EL2_ELR_SPSR | MTD_GIC)

static uint32_t vm_fatal (struct vm *vm, char const *why)
{
    struct utcb *const utcb = vm->utcb;

    vuart_flush (&vm->vuart);
    vmm_log ("guest '%s' stopped: %s (ESR=%#llx ELR=%#llx FAR=%#llx)\n", vm->cfg->name, why,
             (unsigned long long)utcb->el2.esr, (unsigned long long)utcb->el2.elr,
             (unsigned long long)utcb->el2.far);
    return MTD_POISON;
}

static uint32_t vm_startup (struct vm *vm)
{
    struct utcb *const utcb = vm->utcb;

    memset (utcb, 0, sizeof (*utcb));

    utcb->el2.elr   = vm->entry;                /* from the guest image header */
    utcb->el2.spsr  = SPSR_EL1H_DAIF;           /* EL1h, interrupts masked */
    utcb->el2.hcr   = HCR_RW;                   /* AArch64 EL1; NOVA adds VM/IMO/FMO/TWI/... */
    utcb->el1.sctlr = SCTLR_EL1_RESET;          /* MMU and caches off */
    utcb->sel.gst   = vm->sel_ggst;             /* attach the guest space (stage-2 tables) */

    vmm_log ("vCPU of '%s' started on core %u at %#llx\n", vm->cfg->name, vm->cfg->cpu,
             (unsigned long long)vm->entry);

    return MTD_GPR | MTD_EL2_ELR_SPSR | MTD_EL2_HCR | MTD_EL1_SCTLR | MTD_EL1_VBAR | MTD_EL1_SP |
           MTD_EL1_ELR_SPSR | MTD_EL1_TTBR | MTD_EL1_TCR | MTD_EL1_MAIR | MTD_TMR | MTD_GIC |
           MTD_SPACES | MTD_ICI;
}

static uint32_t vm_mmio (struct vm *vm)
{
    struct utcb *const utcb = vm->utcb;
    uint64_t const esr = utcb->el2.esr;
    uint64_t const gpa = (utcb->el2.hpfar & 0xffffffffff0ULL) << 8 | (utcb->el2.far & 0xfff);

    if (!(esr & (1u << 24)))                    /* ISV: instruction syndrome valid */
        return vm_fatal (vm, "unsupported MMIO instruction");

    unsigned const size = 1u << (esr >> 22 & 3);
    unsigned const srt  = esr >> 16 & 31;
    bool const     wnr  = esr >> 6 & 1;
    bool const     sse  = esr >> 21 & 1;
    bool const     sf   = esr >> 15 & 1;
    uint64_t const mask = size == 8 ? ~0ULL : (1ULL << (8 * size)) - 1;

    uint64_t val = wnr && srt != 31 ? utcb->el0.gpr[srt] & mask : 0;

    if (gpa - vm->cfg->con_gpa < PAGE)
        val = vuart_access (&vm->vuart, gpa - vm->cfg->con_gpa, size, wnr, val);
    else if (gpa - CFG_VM_GICD_GPA < 0x10000)
        val = vgicd_access (&vm->vgicd, gpa - CFG_VM_GICD_GPA, size, wnr, val);
    else {
        vmm_log ("guest '%s': %s of unmapped GPA %#llx\n", vm->cfg->name, wnr ? "write" : "read",
                 (unsigned long long)gpa);
        return vm_fatal (vm, "access to unmapped guest-physical memory");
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

static bool lr_pending (struct utcb const *utcb)
{
    for (unsigned i = 0; i < 16; i++)
        if (!(utcb->gic.elrsr >> i & 1) && (utcb->gic.lr[i] & LR_STATE_PENDING))
            return true;
    return false;
}

static void vm_wfi (struct vm *vm)
{
    struct utcb *const utcb = vm->utcb;

    if (vm->vtimer_pending || lr_pending (utcb))
        return;

    uint64_t const now = stc_now();
    uint64_t deadline  = now + hip->tmr_frq;                /* no armed timer: re-check after 1s */

    /* Guest virtual counter == STC (CNTVOFF 0, no time offsetting) */
    if ((utcb->tmr.cntv_ctl & 3) == 1)                      /* ENABLE && !IMASK */
        deadline = utcb->tmr.cntv_cval;

    if (deadline > now)
        sm_down (vm->sel_sm_wfi, deadline);                 /* sleeps until TIMEOUT */
}

static void inject_vtimer (struct vm *vm)
{
    struct utcb *const utcb = vm->utcb;

    if (!vm->vtimer_pending || !vgicd_deliverable (&vm->vgicd, VTIMER_INTID))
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
    utcb->gic.lr[slot] = LR_STATE_PENDING | LR_HW | LR_PRIO (vm->vgicd.prio[VTIMER_INTID]) |
                         LR_PINTID (VTIMER_INTID) | LR_VINTID (VTIMER_INTID);
    vm->vtimer_pending = false;
}

/* Called from vm_exit_entry with the portal ID (= VM index << 8 | event) and the MTD */
uint32_t vm_exit (uint64_t id, uint32_t mtd)
{
    (void)mtd;

    if ((id >> 8) >= CFG_VM_COUNT)
        return MTD_POISON;

    struct vm *const vm = &vms[id >> 8];
    struct utcb *const utcb = vm->utcb;
    uint64_t const evt = id & 0xff;
    uint32_t reply = MTD_RESUME;
    uint64_t const esr = utcb->el2.esr;

    if (evt < EVT_NUM_GST)
        vm->exit_count[evt]++;

    switch (evt) {

        case EVT_STARTUP:
            return vm_startup (vm);

        case EVT_ARCH_DABT_LOW:
            reply = vm_mmio (vm);
            break;

        case EVT_ARCH_WFX:
            utcb->el2.elr += 4;
            if (!(esr & 1))                                 /* WFI (WFE just yields) */
                vm_wfi (vm);
            break;

        case EVT_VTIMER:
            vm->vtimer_pending = true;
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
            return vm_fatal (vm, why);
        }
    }

    if (reply & MTD_POISON)
        return reply;

    inject_vtimer (vm);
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
    check (create_sm (sel_sm_block, SEL_ROOT_PD, 0), "create_sm(block)");
}

static void setup_consoles (void)
{
    if (CFG_VMM_CON_PHYS)
        vmm_uart = *get_uart (CFG_VMM_CON_PHYS);

    for (unsigned i = 0; i < CFG_VM_COUNT; i++) {
        struct vm *const vm = &vms[i];
        if (vm->cfg->con_prefix)
            lib_snprintf (vm->prefix, sizeof (vm->prefix), "[%s] ", vm->cfg->name);
        vuart_init (&vm->vuart, get_uart (vm->cfg->con_phys), vm->cfg->con_prefix ? vm->prefix : 0);
        vgicd_init (&vm->vgicd);
    }
}

static void validate_platform (void)
{
    if (hip->signature != 0x41564f4e) {
        vmm_log ("FATAL: bad HIP signature\n");
        halt();
    }
    if (hip->sel_gst_arch != EVT_NUM_ARCH || hip->sbw_gst == 0) {
        vmm_log ("FATAL: no virtualization support reported by NOVA\n");
        halt();
    }
}

/* Checks that need NOVA's view of the machine; false = don't start this VM */
static bool validate_vm (struct vm const *vm)
{
    struct vm_cfg const *const c = vm->cfg;
    uint64_t const g0 = c->ram_phys, g1 = c->ram_phys + c->ram_size;

    if (c->cpu > hip->cpu_max) {
        vmm_log ("FATAL: VM '%s': cpu=%u but NOVA brought up only %u core(s)\n", c->name, c->cpu, hip->cpu_max + 1);
        return false;
    }
    if (g0 < hip->nova_e && hip->nova_p < g1) {
        vmm_log ("FATAL: VM '%s': guest RAM overlaps NOVA [%#llx-%#llx)\n", c->name,
                 (unsigned long long)hip->nova_p, (unsigned long long)hip->nova_e);
        return false;
    }
    if (g0 < hip->root_e && hip->root_p < g1) {
        vmm_log ("FATAL: VM '%s': guest RAM overlaps the root task image\n", c->name);
        return false;
    }
    return true;
}

static void setup_guest_pd (struct vm *vm)
{
    struct vm_cfg const *const c = vm->cfg;

    vm->sel_gpd  = sel_alloc();
    vm->sel_gobj = sel_alloc();
    vm->sel_ghst = sel_alloc();
    vm->sel_ggst = sel_alloc();

    check (create_pd (vm->sel_gpd,  SEL_ROOT_PD, PD_OP_PD),  "create guest PD");
    check (create_pd (vm->sel_gobj, vm->sel_gpd, PD_OP_OBJ), "create guest object space");
    check (create_pd (vm->sel_ghst, vm->sel_gpd, PD_OP_HST), "create guest host space");
    check (create_pd (vm->sel_ggst, vm->sel_gpd, PD_OP_GST), "create guest space");

    /* Guest RAM: phys -> guest-physical, normal write-back memory */
    map_phys (vm->sel_ggst, c->ram_phys, c->ram_gpa, c->ram_size, MEM_RWX, MAD_WB, hip->mco_gst, "map guest RAM");

    /*
     * GIC virtual CPU interface (GICV) appears as the guest's GICC (two 4K pages, 64K aliased on
     * ZynqMP). GICV is banked per core, so every VM sees the interface of the core it runs on.
     */
    map_phys (vm->sel_ggst, CFG_PHYS_GICV,           CFG_VM_GICC_GPA,        PAGE, MEM_R | MEM_W, MAD_DEV, 0, "map GICV page 0");
    map_phys (vm->sel_ggst, CFG_PHYS_GICV + 0x10000, CFG_VM_GICC_GPA + PAGE, PAGE, MEM_R | MEM_W, MAD_DEV, 0, "map GICV page 1");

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

static bool bad_image (struct vm const *vm, char const *why)
{
    vmm_log ("FATAL: VM '%s' not started: image at phys %#llx: %s\n", vm->cfg->name,
             (unsigned long long)vm->cfg->image_phys, why);
    return false;
}

#define MISMATCH "built for a different configuration: rebuild it from the same TOML file"

/* Check this VM's image and copy it into its guest RAM; false = don't start the VM */
static bool load_guest_image (struct vm *vm)
{
    struct vm_cfg const *const c = vm->cfg;

    /*
     * Read the image through a non-cacheable window: the bootloader wrote it
     * with its caches on and has cleaned them to DRAM since. The same window
     * type is used to write guest RAM, because the guest starts with its MMU
     * (and therefore its caches) off and must find the data in DRAM.
     */
    map_phys (sel_root_hst, c->image_phys, VA_GUEST_IMG, PAGE, MEM_R, MAD_NC, 0, "map guest image header");
    struct guest_img_hdr h;
    memcpy (&h, (void const *)VA_GUEST_IMG, sizeof (h));
    map_phys (sel_root_hst, c->image_phys, VA_GUEST_IMG, PAGE, 0, MAD_NC, 0, "unmap guest image header");

    if (memcmp (h.magic, "MOBIUSVM", 8))
        return bad_image (vm, "no guest image found: load it there before starting NOVA");
    if (h.version != 1 || h.hdr_size != GUEST_HDR_SIZE)
        return bad_image (vm, "unsupported image header version");
    if (crc32 (&h, offsetof (struct guest_img_hdr, hdr_crc)) != h.hdr_crc)
        return bad_image (vm, "header checksum mismatch");

    h.name[sizeof (h.name) - 1] = 0;
    vmm_log ("VM '%s': image '%s': %llu bytes, load %#llx, entry %#llx, built for %llu MiB RAM\n",
             c->name, h.name, (unsigned long long)h.payload_size, (unsigned long long)h.load,
             (unsigned long long)h.entry, (unsigned long long)(h.ram_size >> 20));

    /* The binary is linked for one memory layout; refuse anything else */
    if (h.load != c->ram_gpa) {
        vmm_log ("FATAL: VM '%s': guest is linked at %#llx, but memory.guest_base is %#llx\n",
                 c->name, (unsigned long long)h.load, (unsigned long long)c->ram_gpa);
        return bad_image (vm, MISMATCH);
    }
    if (h.ram_size != c->ram_size) {
        vmm_log ("FATAL: VM '%s': guest was built for %llu MiB of RAM, but memory.size is %llu MiB\n",
                 c->name, (unsigned long long)(h.ram_size >> 20), (unsigned long long)(c->ram_size >> 20));
        return bad_image (vm, MISMATCH);
    }
    if (h.uart_gpa != c->con_gpa) {
        vmm_log ("FATAL: VM '%s': guest expects its UART at %#llx, but console.guest_addr is %#llx\n",
                 c->name, (unsigned long long)h.uart_gpa, (unsigned long long)c->con_gpa);
        return bad_image (vm, MISMATCH);
    }
    if (!h.payload_size || h.payload_size > h.footprint || h.footprint > c->ram_size ||
        GUEST_HDR_SIZE + h.payload_size > c->image_max)
        return bad_image (vm, "image size does not fit guest RAM");
    if (h.entry < h.load || h.entry >= h.load + h.payload_size)
        return bad_image (vm, "entry point outside the image");

    /* Copy the binary into guest RAM and check it */
    uint64_t const img_size = GUEST_HDR_SIZE + h.payload_size;
    uint64_t const win      = (h.payload_size + 0x1fffff) & ~0x1fffffUL;

    map_phys (sel_root_hst, c->image_phys, VA_GUEST_IMG, img_size, MEM_R, MAD_NC, 0, "map guest image");
    map_phys (sel_root_hst, c->ram_phys, VA_GUEST_LOAD, win, MEM_R | MEM_W, MAD_NC, hip->mco_hst, "map load window");

    memcpy ((void *)VA_GUEST_LOAD, (void const *)(VA_GUEST_IMG + GUEST_HDR_SIZE), h.payload_size);
    barrier_full();                             /* data reached DRAM before the guest runs */
    uint32_t const crc = crc32 ((void const *)VA_GUEST_LOAD, h.payload_size);

    /* Revoke both windows again (zero permissions -> null capability) */
    map_phys (sel_root_hst, c->ram_phys, VA_GUEST_LOAD, win, 0, MAD_NC, hip->mco_hst, "unmap load window");
    map_phys (sel_root_hst, c->image_phys, VA_GUEST_IMG, img_size, 0, MAD_NC, 0, "unmap guest image");

    if (crc != h.payload_crc)
        return bad_image (vm, "checksum mismatch (corrupt or truncated file)");

    vm->entry = h.entry;
    vmm_log ("VM '%s': loaded %llu bytes -> phys %#llx (guest %#llx), checksum ok\n", c->name,
             (unsigned long long)h.payload_size, (unsigned long long)c->ram_phys, (unsigned long long)c->ram_gpa);
    return true;
}

static void setup_vcpu (struct vm *vm)
{
    struct vm_cfg const *const c = vm->cfg;

    vm->sel_sm_wfi = sel_alloc();
    check (create_sm (vm->sel_sm_wfi, SEL_ROOT_PD, 0), "create_sm(wfi)");

    /* Exit-handler EC: local thread on the vCPU's core, runs only via its portals */
    vm->sel_exit_ec = sel_alloc();
    check (create_ec (vm->sel_exit_ec, SEL_ROOT_PD, (uintptr_t)vm->utcb, 0, c->cpu,
                      (uintptr_t)exit_stacks + (vm->idx + 1) * EXIT_STACK_SIZE, 0),
           "create exit-handler EC");

    /* One portal per guest event, installed in the guest object space at VM_EVT_BASE + event */
    for (unsigned evt = 0; evt < EVT_NUM_GST; evt++) {
        unsigned long const pt = sel_alloc();
        check (create_pt (pt, SEL_ROOT_PD, vm->sel_exit_ec, (uintptr_t)vm_exit_entry), "create_pt");
        check (ctrl_pt (pt, PT_ID (vm->idx, evt), evt == EVT_STARTUP ? 0 : MTD_EXIT), "ctrl_pt");
        delegate_obj (vm->sel_gobj, pt, VM_EVT_BASE + evt, "delegate event portal");
    }

    /* The vCPU itself (AArch64 EL1, FPU enabled, no time offsetting) */
    vm->sel_vcpu = sel_alloc();
    check (create_ec (vm->sel_vcpu, vm->sel_gpd, 0, VM_EVT_BASE, c->cpu, 0, EC_GUEST | EC_FPU), "create vCPU");

    /* Binding a scheduling context triggers the STARTUP event */
    vm->sel_vsc = sel_alloc();
    check (create_sc (vm->sel_vsc, vm->sel_gpd, vm->sel_vcpu, c->budget_ms, c->prio), "create vCPU SC");
    vm->started = true;
}

void vmm_main (struct hip const *h)
{
    hip     = h;
    sel_max = 1UL << h->sbw_obj;

    for (unsigned i = 0; i < CFG_VM_COUNT; i++) {
        vms[i].cfg  = &vm_cfgs[i];
        vms[i].idx  = i;
        vms[i].utcb = (struct utcb *)(VA_UTCB_EXIT + i * PAGE);
    }

    setup_root_caps();
    setup_consoles();

    vmm_log ("NOVA root task / FreeRTOS VMM (ZCU102), %u VM(s)\n", CFG_VM_COUNT);
    vmm_log ("NOVA [%#llx-%#llx)  root [%#llx-%#llx)  cores %u  STC %llu Hz\n",
             (unsigned long long)h->nova_p, (unsigned long long)h->nova_e,
             (unsigned long long)h->root_p, (unsigned long long)h->root_e,
             h->cpu_max + 1, (unsigned long long)h->tmr_frq);

    validate_platform();

    for (unsigned i = 0; i < CFG_VM_COUNT; i++) {
        struct vm *const vm = &vms[i];
        struct vm_cfg const *const c = vm->cfg;

        vmm_log ("VM '%s': core %u, prio %u, budget %u ms, RAM %llu MiB @ phys %#llx -> guest %#llx\n",
                 c->name, c->cpu, c->prio, c->budget_ms, (unsigned long long)(c->ram_size >> 20),
                 (unsigned long long)c->ram_phys, (unsigned long long)c->ram_gpa);
        vmm_log ("VM '%s': virtual console @ guest %#llx -> %s (%#llx), image @ %#llx\n",
                 c->name, (unsigned long long)c->con_gpa, c->con_name, (unsigned long long)c->con_phys,
                 (unsigned long long)c->image_phys);

        if (!validate_vm (vm))
            continue;

        setup_guest_pd (vm);
        if (load_guest_image (vm))
            setup_vcpu (vm);
    }

    unsigned started = 0;
    for (unsigned i = 0; i < CFG_VM_COUNT; i++)
        started += vms[i].started;
    vmm_log ("%u of %u VM(s) started\n", started, CFG_VM_COUNT);

    /* Nothing left to do on the boot core */
    halt();
}
