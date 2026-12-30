#include "logic.h"
#include "board.h"
#include "hardware/clocks.h"
#include "hardware/dma.h"
#include "hardware/pio.h"

enum { RANGE_OFF, RANGE_DISCHARGING, RANGE_SETTLING, RANGE_READY };
// U7 connector channel -> RP2040 GPIO, through U5 and the series resistors.
static const uint8_t channel_gpio[LOGIC_CHANNELS] = {7, 6, 5, 4, 3, 2, 1, 0};
static uint8_t connector_bits[1U << LOGIC_CHANNELS];
static uint8_t samples[LOGIC_CAPACITY] __attribute__((aligned(4)));
static uint sm, dma_channel, program_offset;
static bool online;
static uint8_t range_state;
static uint16_t range_mv = 3300;
static uint64_t range_deadline, capture_deadline;
static enum logic_state capture_state;
static uint32_t sample_count, sample_rate;

void logic_init(void) {
    output_init(PIN_LOGIC_DISABLE, true);
    output_init(PIN_LOGIC_EN, false);
    output_init(PIN_LOGIC_A0, false);
    output_init(PIN_LOGIC_A1, false);
    sm = pio_claim_unused_sm(pio0, true);
    dma_channel = (uint)dma_claim_unused_channel(true);
    const uint16_t reserve[] = {pio_encode_nop(), pio_encode_nop(), pio_encode_in(pio_pins, 8)};
    const struct pio_program program = {.instructions = reserve, .length = 3, .origin = -1};
    program_offset = (uint)pio_add_program(pio0, &program);
    for (uint pin = PIN_LOGIC_FIRST; pin < PIN_LOGIC_FIRST + LOGIC_CHANNELS; ++pin) {
        pio_gpio_init(pio0, pin);
        gpio_disable_pulls(pin);
    }
    pio_sm_set_consecutive_pindirs(pio0, sm, PIN_LOGIC_FIRST, LOGIC_CHANNELS, false);
    for (uint raw = 0; raw < sizeof(connector_bits); ++raw) {
        for (uint channel = 0; channel < LOGIC_CHANNELS; ++channel) {
            uint gpio_bit = channel_gpio[channel] - PIN_LOGIC_FIRST;
            connector_bits[raw] |= ((raw >> gpio_bit) & 1U) << channel;
        }
    }
}

void logic_abort(void) {
    pio_sm_set_enabled(pio0, sm, false);
    if (capture_state == LOGIC_ARMED) {
        dma_channel_abort(dma_channel);
    }
    pio_sm_clear_fifos(pio0, sm);
    capture_state = LOGIC_IDLE;
    sample_count = 0;
    sample_rate = 0;
}

bool logic_set_range(uint16_t mv) {
    if (mv != 1800 && mv != 3300 && mv != 5000) return false;
    if (mv == range_mv && range_state != RANGE_OFF) return true;
    if (capture_state == LOGIC_ARMED) return false;
    range_mv = mv;
    if (online) {
        gpio_put(PIN_LOGIC_DISABLE, true);
        gpio_put(PIN_LOGIC_EN, false);
        range_deadline = time_us_64() + 50000;
        range_state = RANGE_DISCHARGING;
    }
    return true;
}

void logic_set_online(bool enable) {
    if (online == enable) return;
    online = enable;
    if (enable) {
        logic_set_range(range_mv);
    } else {
        gpio_put(PIN_LOGIC_DISABLE, true);
        gpio_put(PIN_LOGIC_EN, false);
        range_state = RANGE_OFF;
        logic_abort();
    }
}

void logic_poll(void) {
    uint64_t now = time_us_64();
    if (range_state == RANGE_DISCHARGING && now >= range_deadline) {
        gpio_put(PIN_LOGIC_A0, range_mv == 1800);
        gpio_put(PIN_LOGIC_A1, range_mv == 5000);
        gpio_put(PIN_LOGIC_EN, true);
        range_deadline = now + 5000;
        range_state = RANGE_SETTLING;
    } else if (range_state == RANGE_SETTLING && now >= range_deadline) {
        gpio_put(PIN_LOGIC_DISABLE, false);
        range_state = RANGE_READY;
    }
    if (capture_state != LOGIC_ARMED) return;
    if (!dma_channel_is_busy(dma_channel)) {
        pio_sm_set_enabled(pio0, sm, false);
        for (uint32_t i = 0; i < sample_count; ++i) {
            samples[i] = connector_bits[samples[i]];
        }
        capture_state = LOGIC_COMPLETE;
    } else if (now >= capture_deadline) {
        logic_abort();
        capture_state = LOGIC_TIMEOUT;
    }
}

bool logic_start(uint32_t hz, uint32_t count, enum logic_edge edge, uint8_t channel_index) {
    if (!logic_ready() || capture_state == LOGIC_ARMED || hz < LOGIC_MIN_HZ ||
        hz > LOGIC_MAX_HZ || count < 4 || count > LOGIC_CAPACITY || (count & 3) ||
        edge > LOGIC_FALLING || channel_index >= LOGIC_CHANNELS) return false;

    logic_abort();
    unsigned start = program_offset;
    if (edge == LOGIC_IMMEDIATE) {
        start += 2;
    } else {
        const bool rising = edge == LOGIC_RISING;
        const uint pin = channel_gpio[channel_index];
        pio0_hw->instr_mem[program_offset] = pio_encode_wait_gpio(!rising, pin);
        pio0_hw->instr_mem[program_offset + 1] = pio_encode_wait_gpio(rising, pin);
    }
    const uint64_t clock_scaled = (uint64_t)clock_get_hz(clk_sys) * 256;
    const uint32_t divider = (uint32_t)((clock_scaled + hz - 1) / hz);
    pio_sm_config config = pio_get_default_sm_config();
    sm_config_set_in_pins(&config, PIN_LOGIC_FIRST);
    sm_config_set_wrap(&config, program_offset + 2, program_offset + 2);
    sm_config_set_in_shift(&config, true, true, 32);
    sm_config_set_fifo_join(&config, PIO_FIFO_JOIN_RX);
    sm_config_set_clkdiv_int_frac(&config, (uint16_t)(divider >> 8), (uint8_t)divider);
    pio_sm_init(pio0, sm, start, &config);

    dma_channel_config channel = dma_channel_get_default_config(dma_channel);
    channel_config_set_transfer_data_size(&channel, DMA_SIZE_32);
    channel_config_set_read_increment(&channel, false);
    channel_config_set_write_increment(&channel, true);
    channel_config_set_dreq(&channel, pio_get_dreq(pio0, sm, false));
    dma_channel_configure(dma_channel, &channel, samples, &pio0->rxf[sm], count / 4, true);
    sample_count = count;
    sample_rate = (uint32_t)(clock_scaled / divider);
    capture_deadline = time_us_64() + 10000000 + (uint64_t)count * 1000000 / sample_rate;
    capture_state = LOGIC_ARMED;
    pio_sm_set_enabled(pio0, sm, true);
    return true;
}

uint16_t logic_range(void) { return range_mv; }
bool logic_ready(void) { return range_state == RANGE_READY; }
enum logic_state logic_state(void) { return capture_state; }
uint32_t logic_rate(void) { return sample_rate; }
uint32_t logic_count(void) { return sample_count; }
const uint8_t *logic_samples(void) { return samples; }
