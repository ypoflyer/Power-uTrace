#pragma once

#include <stdbool.h>
#include <stdint.h>

enum { LOGIC_CHANNELS = 8, LOGIC_CAPACITY = 128 * 1024, LOGIC_MAX_HZ = 12000000, LOGIC_MIN_HZ = 2000 };
enum logic_state { LOGIC_IDLE, LOGIC_ARMED, LOGIC_COMPLETE, LOGIC_TIMEOUT };
enum logic_edge { LOGIC_IMMEDIATE, LOGIC_RISING, LOGIC_FALLING };

void logic_init(void);
void logic_set_online(bool online);
void logic_poll(void);
bool logic_set_range(uint16_t mv);
uint16_t logic_range(void);
bool logic_ready(void);
bool logic_start(uint32_t hz, uint32_t count, enum logic_edge edge, uint8_t channel);
void logic_abort(void);
enum logic_state logic_state(void);
uint32_t logic_rate(void);
uint32_t logic_count(void);
const uint8_t *logic_samples(void);
