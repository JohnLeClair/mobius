/*
 * NOVA root task entry points
 */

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
 * Portal entry of the vCPU exit-handler EC.
 * NOVA enters here with X0 = portal ID (event number), X1 = MTD.
 * SP is not reset by NOVA, so start from a fresh stack on every exit.
 */
                .text
                .global vm_exit_entry
vm_exit_entry:
                adrp    x9, exit_stack_top
                add     x9, x9, :lo12:exit_stack_top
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
                .space  16384
                .global exit_stack_top
exit_stack_top:
