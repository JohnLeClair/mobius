/*
 * Second FreeRTOS demo application (used by freertos1 in
 * config/zcu102-two-vms.toml): a "sensor" sampler and a reporter.
 *
 *   sampler   reads a simulated sensor every 10 ms and sends the readings
 *             through a stream buffer
 *   reporter  collects readings and prints min / max / average every 2 s
 *   watchdog  waits on an event group that both tasks set, and reports if
 *             either of them stops making progress
 *
 * Output goes to the virtual console UART; the VMM forwards it to the
 * physical UART selected in the TOML configuration.
 */
#include <stdint.h>

#include "FreeRTOS.h"
#include "event_groups.h"
#include "stream_buffer.h"
#include "task.h"

#include "guest_config.h"
#include "platform.h"

#define SAMPLE_PERIOD_MS    10
#define REPORT_PERIOD_MS    2000

#define EVT_SAMPLER_ALIVE   (1u << 0)
#define EVT_REPORTER_ALIVE  (1u << 1)

static StreamBufferHandle_t xSamples;
static EventGroupHandle_t   xAlive;

/* Simulated sensor: a slow triangle wave plus a little pseudo-random noise */
static int32_t read_sensor (void)
{
    static uint32_t lcg = 12345;
    static int32_t  level = 0, step = 3;

    level += step;
    if (level >= 900 || level <= -900)
        step = -step;

    lcg = lcg * 1103515245u + 12345u;
    return 2000 + level + (int32_t)(lcg >> 28) - 8;
}

static void prvSamplerTask (void *pv)
{
    (void)pv;
    TickType_t xLast = xTaskGetTickCount();

    for (;;) {
        vTaskDelayUntil (&xLast, pdMS_TO_TICKS (SAMPLE_PERIOD_MS));
        int32_t const v = read_sensor();
        xStreamBufferSend (xSamples, &v, sizeof (v), 0);
        xEventGroupSetBits (xAlive, EVT_SAMPLER_ALIVE);
    }
}

static void prvReporterTask (void *pv)
{
    (void)pv;
    uint32_t report = 0;

    for (;;) {
        TickType_t const xEnd = xTaskGetTickCount() + pdMS_TO_TICKS (REPORT_PERIOD_MS);
        int32_t vmin = INT32_MAX, vmax = INT32_MIN;
        int64_t sum = 0;
        uint32_t n = 0;

        for (TickType_t now; (now = xTaskGetTickCount()) < xEnd; ) {
            int32_t v;
            if (xStreamBufferReceive (xSamples, &v, sizeof (v), xEnd - now) == sizeof (v)) {
                vmin = v < vmin ? v : vmin;
                vmax = v > vmax ? v : vmax;
                sum += v;
                n++;
            }
        }

        xEventGroupSetBits (xAlive, EVT_REPORTER_ALIVE);
        report++;
        if (n)
            con_printf ("report %u: %u samples  min=%d  max=%d  avg=%d  (tick %llu)\n", report, n,
                        (int)vmin, (int)vmax, (int)(sum / n), (unsigned long long)xTaskGetTickCount());
        else
            con_printf ("report %u: no samples\n", report);
    }
}

static void prvWatchdogTask (void *pv)
{
    (void)pv;

    for (;;) {
        EventBits_t const bits = xEventGroupWaitBits (xAlive, EVT_SAMPLER_ALIVE | EVT_REPORTER_ALIVE,
                                                      pdTRUE, pdTRUE, pdMS_TO_TICKS (3 * REPORT_PERIOD_MS));
        if ((bits & (EVT_SAMPLER_ALIVE | EVT_REPORTER_ALIVE)) != (EVT_SAMPLER_ALIVE | EVT_REPORTER_ALIVE))
            con_printf ("watchdog: %s%s not making progress\n",
                        bits & EVT_SAMPLER_ALIVE ? "" : "sampler ",
                        bits & EVT_REPORTER_ALIVE ? "" : "reporter ");
    }
}

int main (void)
{
    uint64_t mpidr;
    asm volatile ("mrs %0, mpidr_el1" : "=r" (mpidr));

    con_printf ("\n");
    con_printf ("FreeRTOS %s guest '%s' (sensor demo) on the NOVA microhypervisor\n",
                tskKERNEL_VERSION_NUMBER, CFG_VM_NAME);
    con_printf ("  physical core   : %u (MPIDR_EL1=%#llx, configured: %u)\n",
                (unsigned)(mpidr & 0xff), (unsigned long long)mpidr, CFG_VM_CPU);
    con_printf ("  guest RAM       : %u MiB @ guest-phys %#x (host-phys %#x)\n",
                CFG_RAM_SIZE >> 20, CFG_RAM_BASE, CFG_RAM_PHYS);
    con_printf ("  console         : virtual UART @ %#x -> %s\n", CFG_UART_BASE, CFG_CONSOLE_BACKEND);
    con_printf ("  tick            : %u Hz, sampling every %u ms, report every %u ms\n",
                CFG_TICK_HZ, SAMPLE_PERIOD_MS, REPORT_PERIOD_MS);

    xSamples = xStreamBufferCreate (64 * sizeof (int32_t), sizeof (int32_t));
    xAlive   = xEventGroupCreate();
    configASSERT (xSamples && xAlive);

    xTaskCreate (prvSamplerTask,  "sampler",  configMINIMAL_STACK_SIZE * 2, NULL, 4, NULL);
    xTaskCreate (prvReporterTask, "reporter", configMINIMAL_STACK_SIZE * 2, NULL, 3, NULL);
    xTaskCreate (prvWatchdogTask, "watchdog", configMINIMAL_STACK_SIZE * 2, NULL, 2, NULL);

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
