/* Stand-in for the Xilinx BSP's xpseudo_asm.h (system register helpers). */
#pragma once

#define mfcp(reg)       ({ uint64_t v_; __asm__ volatile ("mrs %0, " #reg : "=r" (v_)); v_; })
#define mtcp(reg, v)    __asm__ volatile ("msr " #reg ", %0" : : "r" ((uint64_t)(v)))
