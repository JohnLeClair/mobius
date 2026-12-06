/*
 * FreeRTOS guest layout (preprocessed with guest_config.h).
 * The image is linked at the guest-physical RAM base from the TOML configuration.
 */
#include "guest_config.h"

ENTRY(_vector_table)

MEMORY
{
    RAM (rwx) : ORIGIN = CFG_RAM_BASE, LENGTH = CFG_RAM_SIZE
}

SECTIONS
{
    .vectors : { KEEP (*(.vectors)) } > RAM
    .text    : { *(.text.boot) *(.text .text.*) } > RAM
    .rodata  : { *(.rodata .rodata.*) } > RAM
    .data    : ALIGN (16) { *(.data .data.*) . = ALIGN (16); } > RAM

    .pgtbl (NOLOAD) : ALIGN (4096) { *(.pgtbl) } > RAM

    .bss (NOLOAD) : ALIGN (16)
    {
        __bss_start = .;
        *(.bss .bss.*) *(COMMON)
        . = ALIGN (16);
        __bss_end = .;
    } > RAM

    .stack (NOLOAD) : ALIGN (16)
    {
        . += 0x4000;
        _el1_stack_top = .;
    } > RAM

    _end = .;

    /DISCARD/ : { *(.comment*) *(.note*) *(.eh_frame*) *(.ARM.attributes) }
}
