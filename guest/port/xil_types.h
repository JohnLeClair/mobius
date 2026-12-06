/* Stand-in for the Xilinx BSP's xil_types.h (only what portmacro.h needs). */
#pragma once

#include <stdint.h>

typedef void (*XInterruptHandler)(void *data);
