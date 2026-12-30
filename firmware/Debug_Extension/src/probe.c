#include "board.h"
#include "probe.h"
#include "DAP_config.h"
#include "DAP.h"
#include "hardware/adc.h"
#include "hardware/sync.h"

static volatile bool online, ready, connected;
static volatile uint16_t vtref_mv, vio_mv, manual_mv;
static const uint16_t default_manual_mv = 3300;
static volatile uint64_t command_deadline;
static struct repeating_timer voltage_timer;
static uint16_t candidate, selected;
static uint8_t stable;
static uint64_t switch_deadline;

static void disable_port(void) {
    gpio_put(PIN_DAP_DISABLE, true);
    gpio_put(PIN_RESET_DRIVE, false);
    connected = false;
    DAP_TransferAbort = 1;
}

static void require_stable_voltage(uint64_t now) {
    disable_port();
    ready = false;
    selected = 0;
    stable = 0;
    // The SWD rail remains selected while the translator is disabled.
    switch_deadline = now + 20000;
}

static uint16_t read_mv(uint channel) {
    adc_select_input(channel);
    (void)adc_read();  // Let the ADC settle after switching the high impedance dividers.
    uint32_t total = 0;
    for (unsigned n = 0; n < 4; ++n) total += adc_read();
    return (uint16_t)((total * 6600 + 8192) / 16384);
}

static uint16_t classify(uint16_t mv) {
    if (mv >= 1650 && mv <= 1950) return 1800;
    if (mv >= 3000 && mv <= 3600) return 3300;
    return 0;
}

static bool monitor_voltage(struct repeating_timer *timer) {
    (void)timer;
    const uint64_t now = time_us_64();
    if (command_deadline && now >= command_deadline) DAP_TransferAbort = 1;
    if (!online) return true;
    vtref_mv = read_mv(0);
    vio_mv = read_mv(1);
    // Manual mode uses the requested rail as the reference for VIO readback.
    const uint16_t reference = manual_mv ? manual_mv : vtref_mv;
    const uint16_t range = classify(reference);

    if (selected) {
        if (range != selected) {
            require_stable_voltage(now);
        } else if (now >= switch_deadline) {
            const int difference = (int)reference - vio_mv;
            const int tolerance = selected == 1800 ? 180 : 330;
            if (classify(vio_mv) != selected || difference < -tolerance || difference > tolerance) {
                require_stable_voltage(now);
            } else {
                ready = true;
            }
        }
        return true;
    }

    if (candidate != range) {
        candidate = range;
        stable = 0;
    }
    if (!range) return true;
    if (stable < 8) ++stable;
    if (stable == 8 && now >= switch_deadline) {
        selected = range;
        gpio_put(PIN_SWD_VSEL, range == 3300);
        switch_deadline = now + 5000;
    }
    return true;
}

void probe_init(void) {
    output_init(PIN_DAP_DISABLE, true);
    output_init(PIN_SWD_VSEL, false);
    output_init(PIN_SWD_DIR, false);
    output_init(PIN_RESET_DRIVE, false);
    gpio_init(PIN_SWD_CLK);
    gpio_init(PIN_SWD_IO);
    adc_init();
    adc_gpio_init(PIN_VTREF);
    adc_gpio_init(PIN_SWD_VIO);
    manual_mv = default_manual_mv;
    if (!add_repeating_timer_us(-1000, monitor_voltage, NULL, &voltage_timer)) {
        panic("SWD voltage monitoring unavailable");
    }
}

void probe_set_online(bool enable) {
    const uint32_t irq = save_and_disable_interrupts();
    if (online != enable) {
        online = enable;
        require_stable_voltage(time_us_64());
        manual_mv = enable ? default_manual_mv : 0;
        if (!enable) vtref_mv = vio_mv = 0;
    }
    restore_interrupts(irq);
}

bool probe_set_level(uint16_t mv) {
    if (mv != 0 && mv != 1800 && mv != 3300) return false;
    const uint32_t irq = save_and_disable_interrupts();
    const bool allowed = online && !connected;
    if (allowed && manual_mv != mv) {
        require_stable_voltage(time_us_64());
        manual_mv = mv;
    }
    restore_interrupts(irq);
    return allowed;
}

void probe_release_level(void) {
    const uint32_t irq = save_and_disable_interrupts();
    if (online && !connected && manual_mv != default_manual_mv) {
        require_stable_voltage(time_us_64());
        manual_mv = default_manual_mv;
    }
    restore_interrupts(irq);
}

void probe_port_on(void) {
    const uint32_t irq = save_and_disable_interrupts();
    if (online && ready) {
        gpio_put(PIN_RESET_DRIVE, false);
        gpio_put(PIN_SWD_CLK, true);
        gpio_set_dir(PIN_SWD_CLK, GPIO_OUT);
        gpio_put(PIN_SWD_IO, true);
        gpio_set_dir(PIN_SWD_IO, GPIO_OUT);
        gpio_put(PIN_SWD_DIR, true);
        gpio_put(PIN_DAP_DISABLE, false);
        connected = true;
    }
    restore_interrupts(irq);
}

void probe_port_off(void) {
    const uint32_t irq = save_and_disable_interrupts();
    disable_port();
    gpio_put(PIN_SWD_DIR, false);
    gpio_set_dir(PIN_SWD_CLK, GPIO_IN);
    gpio_set_dir(PIN_SWD_IO, GPIO_IN);
    restore_interrupts(irq);
}

void probe_reset_line(bool released) {
    const uint32_t irq = save_and_disable_interrupts();
    gpio_put(PIN_RESET_DRIVE, connected && !released);
    restore_interrupts(irq);
}

void probe_command_begin(void) {
    const uint32_t irq = save_and_disable_interrupts();
    command_deadline = time_us_64() + 50000;
    restore_interrupts(irq);
}

void probe_command_end(void) {
    const uint32_t irq = save_and_disable_interrupts();
    command_deadline = 0;
    restore_interrupts(irq);
}

bool probe_ready(void) { return ready; }
bool probe_connected(void) { return connected; }
uint16_t probe_vtref(void) { return vtref_mv; }
uint16_t probe_vio(void) { return vio_mv; }
