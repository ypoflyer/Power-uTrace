#include "board.h"
static uint8_t channel, conversion_range;
static uint32_t conversion_epoch, deadline_ms, next_poll;
static uint64_t current_time, voltage_time;
static int16_t current_raw, voltage_raw;
static bool waiting, current_settled;
void Ads_Init(void) { channel = 0; waiting = false; deadline_ms = uptime_ms; }
void Ads_Task(void)
{
    uint16_t value;
    if (!waiting) {
        if ((int32_t)(uptime_ms - deadline_ms) < 0) { return; }
        /* Differential AIN0-AIN1 / AIN2 / AIN3, +/-4.096V, 128 SPS, single-shot. */
        uint16_t config = (uint16_t)(0x8383U | ((channel == 0U ? 0U : channel == 1U ? 6U : 7U) << 12));
        conversion_range = g_range_isr; conversion_epoch = g_range_epoch_isr;
        current_settled = (int32_t)(uptime_ms - g_device.range_ready_ms) >= 0;
        if (!Board_I2cWrite(1, config)) { ++g_diag.ads_errors; deadline_ms = uptime_ms + 200U; return; }
        waiting = true; next_poll = uptime_ms + 8U; deadline_ms = uptime_ms + 30U; return;
    }
    if ((int32_t)(uptime_ms - next_poll) < 0) { return; }
    next_poll = uptime_ms + 1U;
    if (!Board_I2cRead(1, &value) || (int32_t)(uptime_ms - deadline_ms) >= 0) {
        ++g_diag.ads_errors; waiting = false; deadline_ms = uptime_ms + 200U; return;
    }
    if (!(value & 0x8000U)) { return; }
    if (!Board_I2cRead(0, &value)) { ++g_diag.ads_errors; waiting = false; return; }
    uint64_t now = Board_TimeUs();
    if (channel == 0U) {
        current_raw = (int16_t)value; current_time = now;
        bool valid = current_settled && (conversion_epoch == g_range_epoch_isr);
        App_OnPrecision(current_raw, voltage_raw, current_time, voltage_time, conversion_range, valid);
    } else if (channel == 1U) { voltage_raw = (int16_t)value; voltage_time = now; }
    else { g_device.reference_uV = (uint32_t)((int32_t)(int16_t)value * 125L); g_device.reference_time_ms=uptime_ms; }
    ++g_diag.ads_samples;
    channel = (uint8_t)((channel + 1U) % 3U); waiting = false; deadline_ms = uptime_ms;
}
