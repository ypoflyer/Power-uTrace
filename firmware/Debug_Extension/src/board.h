#pragma once

#include <stdbool.h>
#include <stdint.h>
#include "pico/stdlib.h"

enum {
    PIN_LOGIC_FIRST = 0,
    PIN_LOGIC_DISABLE = 9,
    PIN_SWD_CLK = 10,
    PIN_SWD_IO = 11,
    PIN_SWD_DIR = 12,
    PIN_RESET_DRIVE = 13,
    PIN_DAP_DISABLE = 14,
    PIN_SWO_RX = 15,
    PIN_LOGIC_A0 = 18,
    PIN_LOGIC_A1 = 19,
    PIN_LOGIC_EN = 20,
    PIN_SWD_VSEL = 21,
    PIN_VTREF = 26,
    PIN_SWD_VIO = 27,
};

static inline void output_init(uint pin, bool level) {
    gpio_init(pin);
    gpio_put(pin, level);
    gpio_set_dir(pin, GPIO_OUT);
}

static inline uint16_t read_le16(const uint8_t *data) {
    return (uint16_t)(data[0] | (uint16_t)data[1] << 8);
}

static inline uint32_t read_le32(const uint8_t *data) {
    return read_le16(data) | (uint32_t)read_le16(data + 2) << 16;
}

static inline void write_le16(uint8_t *data, uint16_t value) {
    data[0] = (uint8_t)value;
    data[1] = (uint8_t)(value >> 8);
}

static inline void write_le32(uint8_t *data, uint32_t value) {
    write_le16(data, (uint16_t)value);
    write_le16(data + 2, (uint16_t)(value >> 16));
}
