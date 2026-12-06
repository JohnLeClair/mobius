/*
 * FreeRTOS configuration for the NOVA guest partition.
 * Platform values (tick rate, heap size, GIC addresses) come from the TOML
 * configuration via the generated guest_config.h.
 */
#pragma once

#include "guest_config.h"

#define configUSE_PREEMPTION                        1
#define configUSE_PORT_OPTIMISED_TASK_SELECTION     1
#define configUSE_TICKLESS_IDLE                     0
#define configCPU_CLOCK_HZ                          1200000000UL
#define configTICK_RATE_HZ                          ( ( TickType_t ) CFG_TICK_HZ )
#define configMAX_PRIORITIES                        8
#define configMINIMAL_STACK_SIZE                    ( ( unsigned short ) 512 )     /* words (8 bytes) */
#define configMAX_TASK_NAME_LEN                     16
#define configTICK_TYPE_WIDTH_IN_BITS               TICK_TYPE_WIDTH_64_BITS
#define configIDLE_SHOULD_YIELD                     1
#define configUSE_TASK_NOTIFICATIONS                1
#define configUSE_MUTEXES                           1
#define configUSE_RECURSIVE_MUTEXES                 1
#define configUSE_COUNTING_SEMAPHORES               1
#define configQUEUE_REGISTRY_SIZE                   0
#define configUSE_QUEUE_SETS                        0
#define configUSE_TIME_SLICING                      1
#define configUSE_NEWLIB_REENTRANT                  0
#define configENABLE_BACKWARD_COMPATIBILITY         0
#define configUSE_APPLICATION_TASK_TAG              0

/* Memory */
#define configSUPPORT_STATIC_ALLOCATION             0
#define configSUPPORT_DYNAMIC_ALLOCATION            1
#define configTOTAL_HEAP_SIZE                       ( ( size_t ) CFG_HEAP_SIZE )
#define configAPPLICATION_ALLOCATED_HEAP            0

/* Hooks */
#define configUSE_IDLE_HOOK                         1       /* WFI -> the VMM parks the vCPU */
#define configUSE_TICK_HOOK                         0
#define configCHECK_FOR_STACK_OVERFLOW              2
#define configUSE_MALLOC_FAILED_HOOK                1
#define configUSE_DAEMON_TASK_STARTUP_HOOK          0

/* Stats / tracing */
#define configGENERATE_RUN_TIME_STATS               0
#define configUSE_TRACE_FACILITY                    0
#define configUSE_STATS_FORMATTING_FUNCTIONS        0

/* Software timers */
#define configUSE_TIMERS                            1
#define configTIMER_TASK_PRIORITY                   ( configMAX_PRIORITIES - 1 )
#define configTIMER_QUEUE_LENGTH                    8
#define configTIMER_TASK_STACK_DEPTH                ( configMINIMAL_STACK_SIZE * 2 )

/* Co-routines (unused) */
#define configUSE_CO_ROUTINES                       0
#define configMAX_CO_ROUTINE_PRIORITIES             1

/* Interrupt controller: guest view of the ZCU102 GIC-400 (vGICD + GICV) */
#define configINTERRUPT_CONTROLLER_BASE_ADDRESS         CFG_GICD_BASE
#define configINTERRUPT_CONTROLLER_CPU_INTERFACE_OFFSET ( CFG_GICC_BASE - CFG_GICD_BASE )
#define configUNIQUE_INTERRUPT_PRIORITIES               32
#define configMAX_API_CALL_INTERRUPT_PRIORITY           18

/* FPU: compiled with -mgeneral-regs-only, tasks opt in via vPortTaskUsesFPU() */
#define configUSE_TASK_FPU_SUPPORT                  1

/* Tick source: EL1 virtual timer */
void vConfigureTickInterrupt( void );
void vClearTickInterrupt( void );
#define configSETUP_TICK_INTERRUPT()                vConfigureTickInterrupt()
#define configCLEAR_TICK_INTERRUPT()                vClearTickInterrupt()

/* Assertions */
void vAssertCalled( const char *pcFile, unsigned long ulLine );
#define configASSERT( x )                           if( ( x ) == 0 ) vAssertCalled( __FILE__, __LINE__ )

/* Optional API functions */
#define INCLUDE_vTaskPrioritySet                    1
#define INCLUDE_uxTaskPriorityGet                   1
#define INCLUDE_vTaskDelete                         1
#define INCLUDE_vTaskSuspend                        1
#define INCLUDE_xTaskDelayUntil                     1
#define INCLUDE_vTaskDelay                          1
#define INCLUDE_xTaskGetSchedulerState              1
#define INCLUDE_xTaskGetCurrentTaskHandle           1
#define INCLUDE_uxTaskGetStackHighWaterMark         1
#define INCLUDE_xTaskGetIdleTaskHandle              0
#define INCLUDE_eTaskGetState                       1
#define INCLUDE_xTimerPendFunctionCall              1
