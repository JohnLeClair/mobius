/* Copyright (c) 2026 John LeClair */
/*
 * Mobius boot parameter block: what the boot shim (start of mobius.bin) needs to
 * know about one configuration, before anything can read the configuration
 * DTB (docs/config-dtb.md).
 *
 * The block is 1 KiB at offset 0x40 of mobius.bin, right after the arm64
 * Image header. The shim is built once per board with an empty block
 * (magic and version set, everything else 0); tools/novacfg.py writes the
 * filled-in block for a configuration (gen/boot_params.bin), and the build
 * puts it into the board's shim to make that configuration's mobius.bin.
 * The format is in docs/boot-params.md.
 *
 * All fields are little-endian. Fields are only ever added at the end of
 * the used part; size says how much of the block the writer filled in.
 */
#pragma once

#define MOBIUS_BOOT_PARAMS_OFFSET   0x40
#define MOBIUS_BOOT_PARAMS_SIZE     0x400
#define MOBIUS_BOOT_PARAMS_MAGIC    0x5250544f4f42424d      /* "MBBOOTPR", little-endian */
#define MOBIUS_BOOT_PARAMS_VERSION  1
#define MOBIUS_BOOT_MAX_IMAGES      8                       /* = MOBIUS_MAX_VMS */
#define MOBIUS_BOOT_NAME_MAX        32                      /* image names, with the NUL */
#define MOBIUS_BOOT_CMDLINE_MAX     256                     /* NOVA's command line, with the NUL */

/* Byte offsets, for the shim (assembly) */
#define BP_MAGIC        0x00    /* u64 */
#define BP_VERSION      0x08    /* u32 */
#define BP_SIZE         0x0c    /* u32: bytes used, from the start of the block */
#define BP_NOVA_PHYS    0x10    /* u64: where NOVA is copied to (16 MiB aligned); 0 = not filled in */
#define BP_EARLY_UART   0x18    /* u64: the UART for the shim's error messages; 0 = the board's first */
#define BP_NUM_IMAGES   0x20    /* u32: guest images to check */
#define BP_IMAGES       0x28    /* MOBIUS_BOOT_MAX_IMAGES x { u64 addr, u64 max size, char name[32] } */
#define BP_IMAGE_SIZE   0x30    /* bytes per entry */
#define BP_IMG_ADDR     0x00
#define BP_IMG_MAX      0x08
#define BP_IMG_NAME     0x10
#define BP_CMDLINE      (BP_IMAGES + MOBIUS_BOOT_MAX_IMAGES * BP_IMAGE_SIZE)   /* char[256]: NOVA's command line */
#define BP_USED         (BP_CMDLINE + MOBIUS_BOOT_CMDLINE_MAX)

/*
 * The NOVA part (nova.img): NOVA's binary, unchanged, after a 64-byte header
 * (tools/mknovaimg.py). It is a part of its own in mobius.itb, so the
 * GPL-licensed NOVA stays a separate file from mobius.bin. The boot loader
 * puts it MOBIUS_NOVA_IMAGE_OFFSET above the start of mobius.bin (in the
 * boot image reserve, below U-Boot's ram_top on every board); the shim
 * copies NOVA from there to the boot parameters' NOVA address.
 */
#define MOBIUS_NOVA_IMAGE_OFFSET    0x880000                /* 8.5 MiB: after the configuration DTB */
#define MOBIUS_NOVA_IMAGE_MAX       0x80000                 /* 512 KiB, header included */
#define MOBIUS_NOVA_IMAGE_MAGIC     0x564e535549424f4d      /* "MOBIUSNV", little-endian */
#define MOBIUS_NOVA_IMAGE_VERSION   1
#define NI_MAGIC        0x00    /* u64 */
#define NI_VERSION      0x08    /* u32 */
#define NI_HDR_SIZE     0x0c    /* u32: 64 */
#define NI_SIZE         0x10    /* u64: NOVA's binary, in bytes (padded to 16 in the file) */
#define NI_ENTRY        0x18    /* u64: NOVA's entry point, from the start of its binary */
#define NI_DESC         0x20    /* char[32]: e.g. "NOVA 144ddf12", NUL-terminated */
#define NI_HEADER       0x40

#ifndef __ASSEMBLER__
#include <stdint.h>

struct mobius_boot_image
{
    uint64_t addr;                      /* where the loader puts the image */
    uint64_t max;                       /* the largest it may be (header included) */
    char name[MOBIUS_BOOT_NAME_MAX];    /* its VM's name, for messages */
};

struct mobius_boot_params
{
    uint64_t magic;
    uint32_t version;
    uint32_t size;
    uint64_t nova_phys;
    uint64_t early_uart;
    uint32_t num_images;
    uint32_t reserved;
    struct mobius_boot_image images[MOBIUS_BOOT_MAX_IMAGES];
    char cmdline[MOBIUS_BOOT_CMDLINE_MAX];
};

struct mobius_nova_image
{
    uint64_t magic;
    uint32_t version;
    uint32_t hdr_size;
    uint64_t size;
    uint64_t entry;
    char desc[32];
};

_Static_assert (sizeof (struct mobius_boot_params) == BP_USED, "mobius_boot_params layout");
_Static_assert (sizeof (struct mobius_nova_image) == NI_HEADER, "mobius_nova_image layout");
_Static_assert (BP_USED <= MOBIUS_BOOT_PARAMS_SIZE, "boot parameter block too large");
#endif
