#include "DAP_config.h"
#include "DAP.h"
#include "hardware/clocks.h"
#include "hardware/irq.h"
#include "hardware/pio.h"
#include "hardware/sync.h"
#include "swo_rx.pio.h"

static uint8_t fifo[SWO_BUFFER_SIZE];
static volatile uint32_t head, tail;
static volatile uint8_t flags;
static volatile uint32_t last_rx_us;
static uint sm, program_offset;
static uint32_t clock_divider;
static bool uart_mode, command_transport;

static void receive(void) {
    const uint32_t stall_mask = 1U << (PIO_FDEBUG_RXSTALL_LSB + sm);
    if (pio1->fdebug & stall_mask) {
        flags |= DAP_SWO_BUFFER_OVERRUN;
        pio1->fdebug = stall_mask;
    }
    while (!pio_sm_is_rx_fifo_empty(pio1, sm)) {
        const uint32_t frame = pio_sm_get(pio1, sm);
        if (!(frame & (1UL << 31))) {
            flags |= DAP_SWO_STREAM_ERROR;
        } else if (head - tail == SWO_BUFFER_SIZE) {
            flags |= DAP_SWO_BUFFER_OVERRUN;
        } else {
            fifo[head++ & (SWO_BUFFER_SIZE - 1)] = (uint8_t)(frame >> 23);
            last_rx_us = time_us_32();
        }
    }
}

void swo_init(void) {
    sm = pio_claim_unused_sm(pio1, true);
    program_offset = (uint)pio_add_program(pio1, &swo_rx_program);
    const uint irq = pio_get_irq_num(pio1, 0);
    irq_set_exclusive_handler(irq, receive);
    irq_set_enabled(irq, true);
}

static void start_capture(void) {
    pio_sm_config config = swo_rx_program_get_default_config(program_offset);
    sm_config_set_in_pins(&config, PIN_SWO_RX);
    sm_config_set_jmp_pin(&config, PIN_SWO_RX);
    sm_config_set_in_shift(&config, true, false, 32);
    sm_config_set_fifo_join(&config, PIO_FIFO_JOIN_RX);
    sm_config_set_clkdiv_int_frac(&config, (uint16_t)(clock_divider >> 8), (uint8_t)clock_divider);
    pio_gpio_init(pio1, PIN_SWO_RX);
    gpio_pull_up(PIN_SWO_RX);
    pio_sm_set_consecutive_pindirs(pio1, sm, PIN_SWO_RX, 1, false);
    pio_sm_init(pio1, sm, program_offset, &config);
    pio1->fdebug = 1U << (PIO_FDEBUG_RXSTALL_LSB + sm);
    flags = DAP_SWO_CAPTURE_ACTIVE;
    pio_set_irq0_source_enabled(pio1, pio_get_rx_fifo_not_empty_interrupt_source(sm), true);
    pio_sm_set_enabled(pio1, sm, true);
}

static void stop(void) {
    if (flags & DAP_SWO_CAPTURE_ACTIVE) {
        pio_set_irq0_source_enabled(pio1, pio_get_rx_fifo_not_empty_interrupt_source(sm), false);
        pio_sm_set_enabled(pio1, sm, false);
        receive();
        gpio_init(PIN_SWO_RX);
        gpio_disable_pulls(PIN_SWO_RX);
    }
    flags &= (uint8_t)~DAP_SWO_CAPTURE_ACTIVE;
}

void swo_reset(void) {
    stop();
    head = tail = last_rx_us = 0;
    flags = 0;
    clock_divider = 0;
    uart_mode = command_transport = false;
}

uint32_t SWO_Transport(const uint8_t *request, uint8_t *response) {
    *response = DAP_ERROR;
    if (!(flags & DAP_SWO_CAPTURE_ACTIVE) && *request <= 1) {
        command_transport = *request == 1;
        *response = DAP_OK;
    }
    return (1U << 16) | 1;
}

uint32_t SWO_Mode(const uint8_t *request, uint8_t *response) {
    *response = DAP_ERROR;
    if (*request <= DAP_SWO_UART) {
        stop();
        uart_mode = *request == DAP_SWO_UART;
        clock_divider = 0;
        head = tail = last_rx_us = 0;
        flags = 0;
        *response = DAP_OK;
    }
    return (1U << 16) | 1;
}

uint32_t SWO_Baudrate(const uint8_t *request, uint8_t *response) {
    uint32_t requested = read_le32(request);
    uint32_t actual = 0;
    if (uart_mode && !(flags & DAP_SWO_CAPTURE_ACTIVE) && requested >= 1200 && requested <= 2000000) {
        // Eight state-machine cycles per SWO bit, with an 8-bit fractional divider.
        const uint32_t scaled_clock = clock_get_hz(clk_sys) * 32U;
        clock_divider = (scaled_clock + requested / 2U) / requested;
        actual = scaled_clock / clock_divider;
    }
    write_le32(response, actual);
    return (4U << 16) | 4;
}

uint32_t SWO_Control(const uint8_t *request, uint8_t *response) {
    bool start = (*request & 1U) != 0;
    *response = DAP_OK;
    if (!start) {
        stop();
    } else if (!clock_divider || !command_transport || !probe_connected()) {
        *response = DAP_ERROR;
    } else if (!(flags & DAP_SWO_CAPTURE_ACTIVE)) {
        head = tail = last_rx_us = 0;
        start_capture();
    }
    return (1U << 16) | 1;
}

static uint8_t get_status(void) {
    uint8_t status = flags;
    flags &= DAP_SWO_CAPTURE_ACTIVE;
    return status;
}

uint32_t SWO_Status(uint8_t *response) {
    uint32_t irq = save_and_disable_interrupts();
    response[0] = get_status();
    write_le32(response + 1, head - tail);
    restore_interrupts(irq);
    return 5;
}

uint32_t SWO_ExtendedStatus(const uint8_t *request, uint8_t *response) {
    uint32_t length = 0;
    uint32_t irq = save_and_disable_interrupts();
    if (*request & 1U) response[length++] = get_status();
    if (*request & 2U) {
        write_le32(response + length, head - tail);
        length += 4;
    }
    if (*request & 4U) {
        write_le32(response + length, head);
        write_le32(response + length + 4, last_rx_us);
        length += 8;
    }
    restore_interrupts(irq);
    return (1U << 16) | length;
}

uint32_t SWO_Data(const uint8_t *request, uint8_t *response) {
    uint32_t irq = save_and_disable_interrupts();
    uint32_t count = command_transport ? head - tail : 0;
    uint32_t requested = read_le16(request);
    if (requested > DAP_PACKET_SIZE - 4) requested = DAP_PACKET_SIZE - 4;
    if (count > requested) count = requested;
    response[0] = get_status();
    write_le16(response + 1, (uint16_t)count);
    for (uint32_t i = 0; i < count; ++i) {
        response[3 + i] = fifo[tail++ & (SWO_BUFFER_SIZE - 1)];
    }
    restore_interrupts(irq);
    return (2U << 16) | (3 + count);
}
