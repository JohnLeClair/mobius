/*
 * Stand-in for the Xilinx standalone BSP's bspconfig.h, consumed by the
 * unmodified Vitis FreeRTOS ARM_CA53 port files (portASM.S, port_asm_vectors.S,
 * portmacro.h). The guest runs at non-secure EL1 under NOVA, with a GICv2
 * (GIC-400) virtual CPU interface.
 */
#pragma once

#define EL1_NONSECURE   1
#define EL3             0
#define HYP_GUEST       0
