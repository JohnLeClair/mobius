/*
 * NOVA root task entry points
 */

#include "vmm_config.h"

/*
 * Root EC entry: SP = HVA of the Hypervisor Information Page (spec 7.1.2)
 */
                .section .text.start, "ax"
                .global _start
_start:
                mov     x19, sp
                adrp    x9, root_stack_top
                add     x9, x9, :lo12:root_stack_top
                mov     sp, x9
                mov     x0, x19
                bl      vmm_main
1:              b       1b

/*
 * Portal entry of the vCPU exit-handler ECs (one per VM).
 * NOVA enters here with X0 = portal ID (event number), X1 = MTD.
 * SP is not reset by NOVA, so start from a fresh stack on every exit.
 */
                .text
                .global vm_exit_entry
vm_exit_entry:
                // Portal ID = VM index << 8 | event: each VM's exit handler has its
                // own stack (handlers sleep in sm_down, so they can't share one)
                lsr     x9, x0, #8
                add     x9, x9, #1
                lsl     x9, x9, #14             // (index + 1) * EXIT_STACK_SIZE (16 KiB)
                adrp    x10, exit_stacks
                add     x10, x10, :lo12:exit_stacks
                add     x9, x10, x9
                mov     sp, x9
                bl      vm_exit                 // returns the reply MTD
                mov     w1, w0
                mov     x0, #1                  // ipc_reply
                svc     #0
2:              b       2b

                .bss
                .balign 16
                .space  16384
                .global root_stack_top
root_stack_top:
                .global exit_stacks
exit_stacks:                                    // one 16 KiB stack per VM
                .space  16384 * CFG_VM_COUNT
