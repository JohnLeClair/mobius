/*
 * NOVA root task layout. NOVA maps the ELF in place (spec 6.2.1), so every
 * PT_LOAD segment must have p_filesz == p_memsz: .bss is folded into .data.
 */
ENTRY(_start)

PHDRS
{
    text PT_LOAD FILEHDR PHDRS FLAGS (5);   /* R-X */
    data PT_LOAD FLAGS (6);                 /* RW- */
}

SECTIONS
{
    . = 0x400000 + SIZEOF_HEADERS;

    .text : { KEEP (*(.text.start)) *(.text .text.*) } :text
    .rodata : { *(.rodata .rodata.*) } :text

    . = ALIGN (4096);

    .data :
    {
        LONG (0x41564f4e)                   /* force PROGBITS */
        *(.data .data.*)
        *(.bss .bss.*) *(COMMON)
        . = ALIGN (4096);
    } :data

    /DISCARD/ : { *(.comment*) *(.note*) *(.eh_frame*) *(.ARM.attributes) }
}
