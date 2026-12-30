#include <stdio.h>
#include "board.h"
#include "hardware/sync.h"

void start_loopback(void) {
    gpio_init(PIN_SWD_IO);
    gpio_set_dir(PIN_SWD_IO, GPIO_IN);
    gpio_pull_down(PIN_SWD_IO);
    output_init(PIN_SWD_DIR, false);  // U9 channel 1, B1 -> A1
    output_init(PIN_SWD_CLK, false);
}

void measure_loopback(char *reply, size_t size) {
    unsigned high = 0, low = 0;
    // Sample both phases of each pulse. Keep IRQs enabled between clock cycles.
    for (unsigned i = 0; i < 256; ++i) {
        const uint32_t irq = save_and_disable_interrupts();
        gpio_put(PIN_SWD_CLK, true);
        busy_wait_us_32(5);
        high += gpio_get(PIN_SWD_IO);
        gpio_put(PIN_SWD_CLK, false);
        busy_wait_us_32(5);
        low += !gpio_get(PIN_SWD_IO);
        restore_interrupts(irq);
    }
    snprintf(reply, size, "LOOPBACK %s HIGH=%u/256 LOW=%u/256\n",
             high == 256 && low == 256 ? "PASS" : "FAIL", high, low);
}
