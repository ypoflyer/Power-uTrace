#include "board.h"
static uint8_t candidate, stable, samples[4], suppressed, repeated, long_fired;
static uint32_t pressed_at[4], next_repeat[4], last_scan;
static bool armed, repeat_enabled;
static uint8_t bits(uint8_t v) { uint8_t n=0; while(v) { n=(uint8_t)(n+(v&1U)); v>>=1; } return n; }
void Keys_Init(void) { candidate=stable=suppressed=repeated=long_fired=0; armed=false; }
void Keys_SetRepeat(bool enabled) { repeat_enabled=enabled; }
void Keys_Task(void)
{
    if ((uint32_t)(uptime_ms-last_scan)<5U) { return; }
    last_scan=uptime_ms; uint8_t raw=(uint8_t)Board_Keys();
    if (!armed) {
        if (raw) { pressed_at[0]=uptime_ms; }
        else if ((uint32_t)(uptime_ms-pressed_at[0])>=20U) { armed=true; }
        return;
    }
    for (uint8_t k=0;k<4U;++k) {
        uint8_t mask=(uint8_t)(1U<<k);
        if ((raw^candidate)&mask) { candidate=(uint8_t)((candidate&~mask)|(raw&mask)); samples[k]=1; }
        else if (samples[k]<4U) { ++samples[k]; }
        if (samples[k]<4U || !((raw^stable)&mask)) { continue; }
        stable=(uint8_t)((stable&~mask)|(raw&mask));
        if (stable&mask) {
            ++g_diag.key_press[k]; pressed_at[k]=uptime_ms; next_repeat[k]=uptime_ms+500U;
            repeated&=(uint8_t)~mask; long_fired&=(uint8_t)~mask;
            if (bits(stable)>1U) { suppressed|=stable; }
        } else {
            if (!((suppressed|repeated|long_fired)&mask)) { App_Key(k,KEY_SHORT); }
            suppressed&=(uint8_t)~mask;
        }
    }
    if (bits(stable)>1U) { suppressed|=stable; }
    if ((stable&8U) && !(long_fired&8U) && (uint32_t)(uptime_ms-pressed_at[3])>=1000U) {
        long_fired|=8U; App_Key(KEY_BACK,KEY_LONG);
    }
    if (repeat_enabled && bits(stable)==1U) {
        for (uint8_t k=1;k<=2;++k) {
            uint8_t mask=(uint8_t)(1U<<k);
            if ((stable&mask) && !(suppressed&mask) && (int32_t)(uptime_ms-next_repeat[k])>=0) {
                repeated|=mask; next_repeat[k]=uptime_ms+((uint32_t)(uptime_ms-pressed_at[k])>=2000U?60U:120U);
                App_Key(k,KEY_REPEAT);
            }
        }
    }
}
