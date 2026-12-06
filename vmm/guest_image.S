/* The FreeRTOS guest (flat binary, linked at the guest RAM base) embedded in the VMM */
                .section .rodata.guest, "a"
                .balign 16
                .global guest_image_start, guest_image_end
guest_image_start:
                .incbin GUEST_BIN
guest_image_end:
