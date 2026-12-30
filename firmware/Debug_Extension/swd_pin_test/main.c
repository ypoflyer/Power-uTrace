// SeniorBoard V0.1 bench firmware. Disconnect the DUT before driving both pins.
#include <stdio.h>
#include <string.h>
#include "board.h"
#include "hardware/adc.h"
#include "hardware/clocks.h"
#include "hardware/pio.h"
#include "pico/bootrom.h"
#include "tusb.h"

enum { SYS_HZ = 125000000 };
#ifdef SWD_LOOPBACK
void start_loopback(void);
void measure_loopback(char *reply, size_t size);
#else
enum { STEP_HZ = 200000 };
_Static_assert(PIN_SWD_IO == PIN_SWD_CLK + 1, "SET pins must be contiguous");
_Static_assert(SYS_HZ % STEP_HZ == 0, "PIO divider must be integral");

static void start_waveforms(void) {
    // SET bit 0 = GPIO10 (SWCLK), bit 1 = GPIO11 (SWDIO). One step lasts 5 us.
    const uint16_t steps[] = {
        pio_encode_set(pio_pins, 0), pio_encode_set(pio_pins, 2),
        pio_encode_set(pio_pins, 1), pio_encode_set(pio_pins, 3),
    };
    const struct pio_program program = {.instructions = steps, .length = 4, .origin = -1};
    const uint offset = pio_add_program(pio0, &program);
    const uint sm = pio_claim_unused_sm(pio0, true);
    pio_sm_config config = pio_get_default_sm_config();
    sm_config_set_set_pins(&config, PIN_SWD_CLK, 2);
    sm_config_set_wrap(&config, offset, offset + program.length - 1);
    sm_config_set_clkdiv_int_frac(&config, SYS_HZ / STEP_HZ, 0);
    pio_sm_init(pio0, sm, offset, &config);
    pio_sm_set_consecutive_pindirs(pio0, sm, PIN_SWD_CLK, 2, true);
    pio_gpio_init(pio0, PIN_SWD_CLK);
    pio_gpio_init(pio0, PIN_SWD_IO);
    pio_sm_set_enabled(pio0, sm, true);
}

#endif

static unsigned read_mv(uint channel) {
    adc_select_input(channel);
    (void)adc_read();
    uint32_t total = 0;
    for (unsigned i = 0; i < 4; ++i) total += adc_read();
    return (total * 6600 + 8192) / 16384;
}

static unsigned vio_mv;
static bool driving, boot_pending;
static absolute_time_t boot_deadline;

static void monitor_vio(void) {
    static unsigned stable;
    vio_mv = read_mv(1);
    if (vio_mv < 3000 || vio_mv > 3600) stable = 0;
    else if (stable < 8) ++stable;
    driving = stable == 8;
    gpio_put(PIN_DAP_DISABLE, !driving);
}

// Preserve the Studio updater's STATUS and BOOTSEL handshake over the same CDC port.
static void handle_command(const char *line) {
    char reply[96];
    if (strcmp(line, "STATUS") == 0) {
        snprintf(reply, sizeof(reply), "OK STATUS 1 3300 0 IDLE 0 0 %u %u %u 0\n",
                 read_mv(0), vio_mv, (unsigned)driving);
    } else if (strcmp(line, "BOOTSEL") == 0) {
        gpio_put(PIN_DAP_DISABLE, true);
        boot_pending = true;
        boot_deadline = make_timeout_time_ms(250);
        strcpy(reply, "OK BOOTSEL\n");
    } else {
#ifdef SWD_LOOPBACK
        if (strcmp(line, "LOOPBACK") != 0) strcpy(reply, "ERR SWD_LOOPBACK\n");
        else if (!driving) strcpy(reply, "LOOPBACK VIO_NOT_READY\n");
        else measure_loopback(reply, sizeof(reply));
#else
        strcpy(reply, "ERR SWD_PIN_TEST SWDIO=100kHz SWCLK=50kHz\n");
#endif
    }
    tud_cdc_write_str(reply);
    tud_cdc_write_flush();
}

static void poll_cdc(void) {
    static char line[32];
    static size_t used;
    if (!tud_cdc_connected()) {
        used = 0;
        return;
    }
    if (!tud_cdc_available() || tud_cdc_write_available() < 96) return;
    const int byte = tud_cdc_read_char();
    if (byte == '\r' || byte < 0) return;
    if (byte == '\n') {
        if (used < sizeof(line)) {
            line[used] = 0;
            handle_command(line);
        }
        used = 0;
    } else if (used < sizeof(line)) {
        line[used++] = (char)byte;
    }
}

int main(void) {
    output_init(PIN_DAP_DISABLE, true);
    output_init(PIN_RESET_DRIVE, false);
    output_init(PIN_LOGIC_DISABLE, true);
    output_init(PIN_LOGIC_EN, false);
    output_init(PIN_SWD_VSEL, true);
    set_sys_clock_khz(SYS_HZ / 1000, true);
    adc_init();
    adc_gpio_init(PIN_VTREF);
    adc_gpio_init(PIN_SWD_VIO);
#ifdef SWD_LOOPBACK
    start_loopback();
#else
    output_init(PIN_SWD_DIR, true);
    start_waveforms();
#endif
    if (!tusb_init()) panic("USB initialization failed");
    absolute_time_t next_sample = make_timeout_time_ms(25);
    for (;;) {
        tud_task();
        if (boot_pending) {
            if (time_reached(boot_deadline)) {
                tud_disconnect();
                sleep_ms(20);
                reset_usb_boot(0, 0);
            }
            continue;
        }
        if (time_reached(next_sample)) {
            monitor_vio();
            next_sample = make_timeout_time_ms(1);
        }
        poll_cdc();
    }
}
