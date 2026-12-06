/* Boot image layout: shim code, Multiboot info, root task ELF, NOVA binary */
ENTRY(_start)

SECTIONS
{
    . = BOOT_IMAGE_PHYS;

    .image :
    {
        *(.text.boot)
        *(.rodata.mbi)
        *(.rodata.root)
        *(.rodata.nova)
        . = ALIGN(4096);
    }

    _image_end = .;
    _image_size = _image_end - BOOT_IMAGE_PHYS;

    /DISCARD/ : { *(.comment*) *(.note*) *(.ARM.attributes) }
}
