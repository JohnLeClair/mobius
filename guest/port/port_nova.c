/*
 * FreeRTOS port layer for an AArch64 EL1 guest on the NOVA microhypervisor.
 *
 * Derived from the Vitis FreeRTOS ARM_CA53 port (port.c, Copyright (C)
 * 2014-2021 Xilinx, Inc. / Amazon.com, Inc., MIT license). The context-switch
 * assembly (portASM.S), vector table (port_asm_vectors.S) and portmacro.h are
 * used unmodified from the Vitis installation. What changes here:
 *   - no Xilinx standalone BSP (XScuGic, Xil_Exception*): the GICv2 CPU
 *     interface (backed by the physical GICV) and the distributor (emulated by
 *     the VMM) are programmed directly;
 *   - the RTOS tick comes from the EL1 virtual generic timer (PPI 27), which
 *     NOVA context-switches per vCPU and forwards to the VMM for injection.
 *
 * Permission is hereby granted, free of charge, to any person obtaining a copy
 * of this software and associated documentation files (the "Software"), to deal
 * in the Software without restriction, including without limitation the rights
 * to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
 * copies of the Software, and to permit persons to whom the Software is
 * furnished to do so, subject to the following conditions:
 *
 * The above copyright notice and this permission notice shall be included in all
 * copies or substantial portions of the Software.
 *
 * THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
 * IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
 * FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT.
 */
#include <stdint.h>

#include "FreeRTOS.h"
#include "task.h"

#ifndef configINTERRUPT_CONTROLLER_BASE_ADDRESS
#error configINTERRUPT_CONTROLLER_BASE_ADDRESS must be defined.
#endif
#ifndef configINTERRUPT_CONTROLLER_CPU_INTERFACE_OFFSET
#error configINTERRUPT_CONTROLLER_CPU_INTERFACE_OFFSET must be defined.
#endif
#if configMAX_API_CALL_INTERRUPT_PRIORITY <= ( configUNIQUE_INTERRUPT_PRIORITIES / 2 )
#error configMAX_API_CALL_INTERRUPT_PRIORITY must be greater than ( configUNIQUE_INTERRUPT_PRIORITIES / 2 )
#endif
#if configUSE_PORT_OPTIMISED_TASK_SELECTION == 1 && configMAX_PRIORITIES > 32
#error configMAX_PRIORITIES must be <= 32 with configUSE_PORT_OPTIMISED_TASK_SELECTION
#endif

#ifndef configCLEAR_TICK_INTERRUPT
#define configCLEAR_TICK_INTERRUPT()
#endif

#define portNO_CRITICAL_NESTING         ( ( size_t ) 0 )
#define portUNMASK_VALUE                ( 0xFFUL )
#define portNO_FLOATING_POINT_CONTEXT   ( ( StackType_t ) 0 )
#define portSP_EL0                      ( ( StackType_t ) 0x00 )
#define portEL1                         ( ( StackType_t ) 0x04 )
#define portINITIAL_PSTATE              ( portEL1 | portSP_EL0 )
#define portBINARY_POINT_BITS           ( ( uint8_t ) 0x03 )
#define portAPSR_MODE_BITS_MASK         ( 0x0C )
#define portDAIF_I                      ( 0x80 )
#define portFPU_REGISTER_DOUBLE_WORDS   ( 64 )

/* GIC distributor registers (emulated by the VMM) */
#define GICD_REG(off)                   ( *( volatile uint32_t * ) ( uintptr_t ) ( configINTERRUPT_CONTROLLER_BASE_ADDRESS + ( off ) ) )
#define GICD_REG8(off)                  ( *( volatile uint8_t * ) ( uintptr_t ) ( configINTERRUPT_CONTROLLER_BASE_ADDRESS + ( off ) ) )
#define GICD_CTLR                       0x000
#define GICD_ISENABLER                  0x100
#define GICD_ICENABLER                  0x180
#define GICD_IPRIORITYR                 0x400

/* GIC CPU interface registers (physical GICV mapped by the VMM) */
#define GICC_REG(off)                   ( *( volatile uint32_t * ) ( portINTERRUPT_CONTROLLER_CPU_INTERFACE_ADDRESS + ( off ) ) )
#define GICC_CTLR                       0x00
#define GICC_PMR                        0x04
#define GICC_BPR                        0x08

#define portCLEAR_INTERRUPT_MASK()                                  \
{                                                                   \
    portDISABLE_INTERRUPTS();                                       \
    portICCPMR_PRIORITY_MASK_REGISTER = portUNMASK_VALUE;           \
    __asm volatile ( "DSB SY\nISB SY" ::: "memory" );               \
    portENABLE_INTERRUPTS();                                        \
}

extern void vPortRestoreTaskContext( void );
static void prvTaskExitError( void );

/* State shared with portASM.S */
volatile uint64_t ullCriticalNesting = 9999ULL;
uint64_t ullPortTaskHasFPUContext = pdFALSE;
uint64_t ullPortYieldRequired = pdFALSE;
uint64_t ullPortInterruptNesting = 0;

__attribute__(( used )) const uint64_t ullICCEOIR = portICCEOIR_END_OF_INTERRUPT_REGISTER_ADDRESS;
__attribute__(( used )) const uint64_t ullICCIAR = portICCIAR_INTERRUPT_ACKNOWLEDGE_REGISTER_ADDRESS;
__attribute__(( used )) const uint64_t ullICCPMR = portICCPMR_PRIORITY_MASK_REGISTER_ADDRESS;
__attribute__(( used )) const uint64_t ullMaxAPIPriorityMask = ( configMAX_API_CALL_INTERRUPT_PRIORITY << portPRIORITY_SHIFT );

static int32_t lInterruptControllerInitialised = pdFALSE;

StackType_t *pxPortInitialiseStack( StackType_t *pxTopOfStack, TaskFunction_t pxCode, void *pvParameters )
{
    /* Layout expected by portRESTORE_CONTEXT: X1/X0, X3/X2, ... X29/X28, XZR/X30, PSTATE, ELR, ... */
    static const uint64_t ullFill[ 30 ] = {
        0x0101010101010101ULL, 0, 0x0303030303030303ULL, 0x0202020202020202ULL,
        0x0505050505050505ULL, 0x0404040404040404ULL, 0x0707070707070707ULL, 0x0606060606060606ULL,
        0x0909090909090909ULL, 0x0808080808080808ULL, 0x1111111111111111ULL, 0x1010101010101010ULL,
        0x1313131313131313ULL, 0x1212121212121212ULL, 0x1515151515151515ULL, 0x1414141414141414ULL,
        0x1717171717171717ULL, 0x1616161616161616ULL, 0x1919191919191919ULL, 0x1818181818181818ULL,
        0x2121212121212121ULL, 0x2020202020202020ULL, 0x2323232323232323ULL, 0x2222222222222222ULL,
        0x2525252525252525ULL, 0x2424242424242424ULL, 0x2727272727272727ULL, 0x2626262626262626ULL,
        0x2929292929292929ULL, 0x2828282828282828ULL,
    };

    for( int i = 0; i < 30; i++ )
    {
        pxTopOfStack--;
        *pxTopOfStack = ( i == 1 ) ? ( StackType_t ) pvParameters : ullFill[ i ];
    }

    pxTopOfStack--;
    *pxTopOfStack = ( StackType_t ) 0x00;                   /* XZR (padding) */
    pxTopOfStack--;
    *pxTopOfStack = ( StackType_t ) prvTaskExitError;       /* X30 */
    pxTopOfStack--;
    *pxTopOfStack = portINITIAL_PSTATE;
    pxTopOfStack--;
    *pxTopOfStack = ( StackType_t ) pxCode;                 /* ELR */
    pxTopOfStack--;

#if( configUSE_TASK_FPU_SUPPORT == 1 )
    *pxTopOfStack = portNO_CRITICAL_NESTING;
    pxTopOfStack--;
    *pxTopOfStack = portNO_FLOATING_POINT_CONTEXT;
#elif( configUSE_TASK_FPU_SUPPORT == 2 )
    pxTopOfStack -= ( portFPU_REGISTER_DOUBLE_WORDS - 1 );
    for( int i = 0; i < portFPU_REGISTER_DOUBLE_WORDS; i++ )
        pxTopOfStack[ i ] = 0;
    pxTopOfStack--;
    *pxTopOfStack = portNO_CRITICAL_NESTING;
    pxTopOfStack--;
    *pxTopOfStack = pdTRUE;
    ullPortTaskHasFPUContext = pdTRUE;
#else
#error configUSE_TASK_FPU_SUPPORT must be 1 or 2
#endif

    return pxTopOfStack;
}

static int32_t prvEnsureInterruptControllerIsInitialised( void )
{
    if( lInterruptControllerInitialised != pdTRUE )
    {
        /* CPU interface (GICV): all priorities allowed, no sub-priorities, group 0 enabled (as IRQ) */
        GICC_REG( GICC_PMR ) = portUNMASK_VALUE;
        GICC_REG( GICC_BPR ) = 0;
        GICC_REG( GICC_CTLR ) = 1;

        /* Distributor (vGICD) */
        GICD_REG( GICD_CTLR ) = 1;

        __asm volatile ( "DSB SY\nISB SY" ::: "memory" );
        lInterruptControllerInitialised = pdTRUE;
    }

    return pdPASS;
}

BaseType_t xPortInstallInterruptHandler( uint8_t ucInterruptID, XInterruptHandler pxHandler, void *pvCallBackRef )
{
    /* Interrupt dispatch is done by vApplicationIRQHandler() in the application */
    ( void ) ucInterruptID;
    ( void ) pxHandler;
    ( void ) pvCallBackRef;
    return prvEnsureInterruptControllerIsInitialised();
}

void vPortSetInterruptPriority( uint32_t ulInterruptID, uint32_t ulPriority )
{
    prvEnsureInterruptControllerIsInitialised();
    GICD_REG8( GICD_IPRIORITYR + ulInterruptID ) = ( uint8_t ) ( ulPriority << portPRIORITY_SHIFT );
}

void vPortEnableInterrupt( uint8_t ucInterruptID )
{
    prvEnsureInterruptControllerIsInitialised();
    GICD_REG( GICD_ISENABLER + 4 * ( ucInterruptID / 32 ) ) = 1UL << ( ucInterruptID % 32 );
}

void vPortDisableInterrupt( uint8_t ucInterruptID )
{
    prvEnsureInterruptControllerIsInitialised();
    GICD_REG( GICD_ICENABLER + 4 * ( ucInterruptID / 32 ) ) = 1UL << ( ucInterruptID % 32 );
}

BaseType_t xPortStartScheduler( void )
{
    uint32_t ulAPSR;

    prvEnsureInterruptControllerIsInitialised();

#if( configASSERT_DEFINED == 1 )
    {
        /* Determine the number of priority bits implemented (vGICD models 5) */
        volatile uint8_t *const pucFirstUserPriorityRegister =
            ( volatile uint8_t * ) ( configINTERRUPT_CONTROLLER_BASE_ADDRESS + GICD_IPRIORITYR );
        uint8_t ucOriginalPriority = *pucFirstUserPriorityRegister;
        uint8_t ucMaxPriorityValue;

        *pucFirstUserPriorityRegister = 0xff;
        ucMaxPriorityValue = *pucFirstUserPriorityRegister;
        while( ( ucMaxPriorityValue & 1 ) != 1 )
            ucMaxPriorityValue >>= 1;
        configASSERT( ucMaxPriorityValue >= portLOWEST_INTERRUPT_PRIORITY );
        *pucFirstUserPriorityRegister = ucOriginalPriority;
    }
#endif

    __asm volatile ( "MRS %0, CurrentEL" : "=r" ( ulAPSR ) );
    ulAPSR &= portAPSR_MODE_BITS_MASK;
    configASSERT( ulAPSR == portEL1 );

    if( ulAPSR == portEL1 &&
        ( portICCBPR_BINARY_POINT_REGISTER & portBINARY_POINT_BITS ) <= portMAX_BINARY_POINT_VALUE )
    {
        portDISABLE_INTERRUPTS();
        configSETUP_TICK_INTERRUPT();
        vPortRestoreTaskContext();
    }

    return 0;
}

void vPortEndScheduler( void )
{
    configASSERT( ullCriticalNesting == 1000ULL );
}

void vPortEnterCritical( void )
{
    uxPortSetInterruptMask();
    ullCriticalNesting++;

    if( ullCriticalNesting == 1ULL )
        configASSERT( ullPortInterruptNesting == 0 );
}

void vPortExitCritical( void )
{
    if( ullCriticalNesting > portNO_CRITICAL_NESTING )
    {
        ullCriticalNesting--;
        if( ullCriticalNesting == portNO_CRITICAL_NESTING )
            portCLEAR_INTERRUPT_MASK();
    }
}

void FreeRTOS_Tick_Handler( void )
{
    /* The tick must run at the lowest usable priority */
    configASSERT( portICCRPR_RUNNING_PRIORITY_REGISTER ==
                  ( uint32_t ) ( portLOWEST_USABLE_INTERRUPT_PRIORITY << portPRIORITY_SHIFT ) );

#if( configASSERT_DEFINED == 1 )
    {
        uint32_t ulMaskBits;
        __asm volatile( "mrs %0, daif" : "=r"( ulMaskBits ) :: "memory" );
        configASSERT( ( ulMaskBits & portDAIF_I ) != 0 );
    }
#endif

    portICCPMR_PRIORITY_MASK_REGISTER = ( uint32_t ) ( configMAX_API_CALL_INTERRUPT_PRIORITY << portPRIORITY_SHIFT );
    __asm volatile ( "dsb sy\nisb sy" ::: "memory" );

    configCLEAR_TICK_INTERRUPT();
    portENABLE_INTERRUPTS();

    if( xTaskIncrementTick() != pdFALSE )
        ullPortYieldRequired = pdTRUE;

    portCLEAR_INTERRUPT_MASK();
}

#if( configUSE_TASK_FPU_SUPPORT != 2 )
void vPortTaskUsesFPU( void )
{
    ullPortTaskHasFPUContext = pdTRUE;
}
#endif

void vPortClearInterruptMask( UBaseType_t uxNewMaskValue )
{
    if( uxNewMaskValue == pdFALSE )
        portCLEAR_INTERRUPT_MASK();
}

UBaseType_t uxPortSetInterruptMask( void )
{
    UBaseType_t ulReturn = pdTRUE;

    if( lInterruptControllerInitialised == pdTRUE )
    {
        portDISABLE_INTERRUPTS();

        if( portICCPMR_PRIORITY_MASK_REGISTER != ( uint32_t ) ( configMAX_API_CALL_INTERRUPT_PRIORITY << portPRIORITY_SHIFT ) )
        {
            ulReturn = pdFALSE;
            portICCPMR_PRIORITY_MASK_REGISTER = ( uint32_t ) ( configMAX_API_CALL_INTERRUPT_PRIORITY << portPRIORITY_SHIFT );
            __asm volatile ( "dsb sy\nisb sy" ::: "memory" );
        }

        portENABLE_INTERRUPTS();
    }

    return ulReturn;
}

static void prvTaskExitError( void )
{
    /* Tasks must not return; delete the caller instead */
    vTaskDelete( NULL );
}

#if( configASSERT_DEFINED == 1 )
void vPortValidateInterruptPriority( void )
{
    configASSERT( portICCRPR_RUNNING_PRIORITY_REGISTER >= ( uint32_t ) ( configMAX_API_CALL_INTERRUPT_PRIORITY << portPRIORITY_SHIFT ) );
    configASSERT( ( portICCBPR_BINARY_POINT_REGISTER & portBINARY_POINT_BITS ) <= portMAX_BINARY_POINT_VALUE );
}
#endif
