/*
 * FreeRTOS demo application running as a NOVA guest.
 *
 * Everything printed here goes to the virtual console UART; the VMM forwards
 * it to the physical UART selected in the TOML configuration.
 */
#include <stdint.h>

#include "FreeRTOS.h"
#include "queue.h"
#include "task.h"
#include "timers.h"

#include "guest_config.h"
#include "platform.h"

static QueueHandle_t xQueue;

static void prvProducerTask (void *pv)
{
    (void)pv;
    uint32_t n = 0;
    TickType_t xLast = xTaskGetTickCount();

    for (;;) {
        vTaskDelayUntil (&xLast, pdMS_TO_TICKS (500));
        n++;
        xQueueSend (xQueue, &n, portMAX_DELAY);
    }
}

static void prvConsumerTask (void *pv)
{
    (void)pv;
    uint32_t n;

    for (;;)
        if (xQueueReceive (xQueue, &n, portMAX_DELAY) == pdPASS && n % 4 == 0)
            con_printf ("consumer: received message #%u from producer via queue\n", n);
}

static void prvHeartbeatTask (void *pv)
{
    (void)pv;
    uint64_t const t0 = timer_count();
    uint32_t sec = 0;

    for (;;) {
        vTaskDelay (pdMS_TO_TICKS (1000));
        sec++;
        uint64_t const ms = (timer_count() - t0) * 1000 / timer_freq();
        con_printf ("heartbeat %u: ticks=%llu  counter-ms=%llu  free-heap=%u\n", sec,
                    (unsigned long long)xTaskGetTickCount(), (unsigned long long)ms,
                    (unsigned)xPortGetFreeHeapSize());
    }
}

static void prvTimerCallback (TimerHandle_t t)
{
    (void)t;
    con_printf ("software timer: 5 s elapsed\n");
}

int main (void)
{
    uint64_t mpidr, midr;
    asm volatile ("mrs %0, mpidr_el1; mrs %1, midr_el1" : "=r" (mpidr), "=r" (midr));

    con_printf ("\n");
    con_printf ("FreeRTOS %s guest '%s' on the NOVA microhypervisor\n", tskKERNEL_VERSION_NUMBER, CFG_VM_NAME);
    con_printf ("  physical core   : %u (MPIDR_EL1=%#llx, MIDR=%#llx, configured: %u)\n",
                (unsigned)(mpidr & 0xff), (unsigned long long)mpidr, (unsigned long long)midr, CFG_VM_CPU);
    con_printf ("  guest RAM       : %u MiB @ guest-phys %#x (host-phys %#x)\n",
                CFG_RAM_SIZE >> 20, CFG_RAM_BASE, CFG_RAM_PHYS);
    con_printf ("  console         : virtual UART @ %#x -> %s\n", CFG_UART_BASE, CFG_CONSOLE_BACKEND);
    con_printf ("  tick            : %u Hz from the EL1 virtual timer (%llu Hz counter)\n",
                CFG_TICK_HZ, (unsigned long long)timer_freq());
    con_printf ("  heap            : %u KiB\n", CFG_HEAP_SIZE >> 10);

    xQueue = xQueueCreate (4, sizeof (uint32_t));
    configASSERT (xQueue);

    xTaskCreate (prvHeartbeatTask, "heartbeat", configMINIMAL_STACK_SIZE * 2, NULL, 2, NULL);
    xTaskCreate (prvProducerTask,  "producer",  configMINIMAL_STACK_SIZE * 2, NULL, 3, NULL);
    xTaskCreate (prvConsumerTask,  "consumer",  configMINIMAL_STACK_SIZE * 2, NULL, 3, NULL);

    TimerHandle_t t = xTimerCreate ("5s", pdMS_TO_TICKS (5000), pdTRUE, NULL, prvTimerCallback);
    configASSERT (t);
    xTimerStart (t, 0);

    con_printf ("starting scheduler\n");
    vTaskStartScheduler();

    con_printf ("scheduler returned - out of memory?\n");
    for (;;) ;
}

/* Idle: WFI traps to NOVA; the VMM parks the vCPU until the next timer deadline */
void vApplicationIdleHook (void)
{
    asm volatile ("dsb sy; wfi" ::: "memory");
}

void vApplicationMallocFailedHook (void)
{
    con_printf ("malloc failed\n");
    configASSERT (0);
}

void vApplicationStackOverflowHook (TaskHandle_t t, char *name)
{
    (void)t;
    con_printf ("stack overflow in task %s\n", name);
    configASSERT (0);
}
