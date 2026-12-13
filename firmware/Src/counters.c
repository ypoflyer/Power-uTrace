/* Pure, host-testable integration. Only fully covered ON intervals count. */
#include "fw.h"
#include <string.h>
#include <limits.h>
static int64_t add_saturating(int64_t a, int64_t b)
{
    if ((b > 0) && (a > INT64_MAX - b)) { return INT64_MAX; }
    if ((b < 0) && (a < INT64_MIN - b)) { return INT64_MIN; }
    return a + b;
}
void Counters_Boundary(counters_t *c, bool on, uint64_t now)
{
    if (c->active && now > c->coverage_us) { c->invalid_us += now - c->coverage_us; }
    c->active = on; c->coverage_us = now; c->have_left = false;
}
void Counters_Reset(counters_t *c, uint64_t now, uint64_t index)
{
    uint32_t epoch = c->epoch + 1U;
    bool active = c->active;
    measurement_t left=c->left;uint64_t left_index=c->left_index;
    bool retain_left=active && c->have_left && c->left.i_time_us==now && left_index==index;
    memset(c, 0, sizeof(*c));
    c->epoch = epoch; c->active = active; c->coverage_us = now;
    c->reset_us = now; c->reset_index = index;
    if(retain_left){c->left=left;c->left_index=left_index;c->have_left=true;}
}
void Counters_Push(counters_t *c, const measurement_t *m, uint64_t index)
{
    const uint16_t required = Q_I_VALID | Q_V_VALID | Q_OUTPUT_ON;
    bool valid = ((m->quality & required) == required) &&
                 !(m->quality&(Q_SETTLING|Q_I_CLIPPED|Q_V_CLIPPED|Q_ADC_ERROR|Q_V_STALE|Q_CAL_INVALID));
    if (!c->active || m->i_time_us <= c->coverage_us) { return; }
    uint64_t dt = m->i_time_us - c->coverage_us;
    bool interval = valid && c->have_left && (index == c->left_index + 1U) &&
                    (c->left.range == m->range) &&
                    !(m->quality & Q_GAP) &&
                    (c->left.i_time_us == c->coverage_us) && (dt == FAST_PERIOD_US);
    if (interval) {
        int64_t q = (int64_t)c->left.current_nA * (int64_t)dt + c->charge_remainder;
        int64_t e = (int64_t)c->left.current_nA * (int64_t)c->left.voltage_uV * (int64_t)dt + c->energy_remainder;
        c->charge_nC = add_saturating(c->charge_nC, q / 1000000LL);
        c->charge_remainder = q % 1000000LL;
        c->energy_nJ = add_saturating(c->energy_nJ, e / 1000000000000LL);
        c->energy_remainder = e % 1000000000000LL;
        c->valid_us += dt;
    } else { c->invalid_us += dt; }
    c->coverage_us = m->i_time_us;
    c->have_left = valid;
    c->left = *m; c->left_index = index;
}
