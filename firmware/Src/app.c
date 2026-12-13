#include "board.h"
#include <string.h>
#include <math.h>
device_t g_device;
volatile diagnostics_t g_diag;
static uint64_t window_start, last_index;
static uint32_t window_count, valid_count;
static int64_t sum_current, sum_power;
static int32_t window_min, window_max;
static bool index_seen;
void App_Init(void)
{
    memset(&g_device,0,sizeof(g_device));
    window_start=last_index=0;window_count=valid_count=0;sum_current=sum_power=0;index_seen=false;
    g_device.setpoint_uV=1000000UL; g_device.voltage_step_uV=5000UL;
    g_device.config_rev=1; g_device.stale_us=100000UL;
    g_device.slow_correction=1;
    g_device.range=3; g_device.manual_range=3; g_device.backlight=4;
    g_device.temperature_centi_C=0x7FFF;
    g_device.fast.quality=Q_CAL_INVALID; g_device.precision.quality=Q_CAL_INVALID;
}
void App_OutputBoundary(bool on,uint64_t t)
{
    uint32_t mask=__get_PRIMASK(); __disable_irq();
    if (on) { g_device.on_at_us=t; } else { g_device.off_at_us=t; }
    __set_PRIMASK(mask);
    Counters_Boundary(&g_device.counters,on,t);
}
void App_ResetCounters(void)
{
    Counters_Reset(&g_device.counters,g_device.fast.i_time_us?g_device.fast.i_time_us:Board_TimeUs(),last_index);
    Protocol_Event(0x9001); Ui_Invalidate();
}
void App_LocalTakeover(void)
{
    Power_Stop(0);
    if (g_device.owner==OWNER_REMOTE) { g_device.owner=OWNER_LOCAL; Calibration_Abort(); Protocol_Event(0x9005); }
}
void App_Key(uint8_t key,uint8_t event)
{
    if (key==KEY_BACK && event==KEY_LONG) {
        App_LocalTakeover(); Ui_SetPage(PAGE_LIVE); Ui_OutputStopped(); return;
    }
    Ui_Key(key,event);
}
void App_OnFast(const fast_sample_t *s)
{
    uint16_t q=s->quality;
    if (index_seen && s->index!=last_index+1U) { q|=Q_GAP; }
    index_seen=true; last_index=s->index;
    if (s->raw_i>=4090U) { q=(uint16_t)((q&~Q_I_VALID)|Q_I_CLIPPED); }
    if (s->raw_v>=4090U) { q=(uint16_t)((q&~Q_V_VALID)|Q_V_CLIPPED); }
    if (g_device.range_mode && g_device.manual_range!=s->range) { q=(uint16_t)((q&~Q_I_VALID)|Q_I_CLIPPED); }
    fast_sample_t qualified=*s; qualified.quality=(uint8_t)q;
    g_device.fast_i=s->raw_i; g_device.fast_v=s->raw_v;
    g_device.nominal_v_uV=(uint32_t)(((uint64_t)s->raw_v*6600000ULL+2047U)/4095U);
    if (s->range<=3U) {
        int64_t nominal=((int32_t)s->raw_i-248)*161172LL;
        for (uint8_t r=3;r>s->range;--r) { nominal/=10; }
        g_device.nominal_i_nA=(int32_t)nominal;
        static const int32_t limits[4]={400000,4000000,40000000,400000000};
        if(nominal>limits[s->range]){q=(uint16_t)((q&~Q_I_VALID)|Q_I_CLIPPED);qualified.quality=(uint8_t)q;}
    }
    Calibration_Convert(1,s->range,(int16_t)s->raw_i,(int16_t)s->raw_v,q,&g_device.fast);
    g_device.fast.i_time_us=s->t_us; g_device.fast.v_time_us=s->t_us;
    g_device.fast_quality=g_device.fast.quality;
    if (!window_start) { window_start=s->t_us-(s->t_us%100000ULL); }
    if (s->t_us>=window_start+100000ULL) {
        g_device.window_total_us=100000U;
        g_device.window_valid_us=valid_count*FAST_PERIOD_US;
        if (valid_count) {
            g_device.average_nA=(int32_t)(sum_current/(int64_t)valid_count);
            g_device.average_nW=sum_power/(int64_t)valid_count;
            g_device.minimum_nA=window_min; g_device.maximum_nA=window_max;
        } else { g_device.average_nA=g_device.minimum_nA=g_device.maximum_nA=0; g_device.average_nW=0; }
        window_start=s->t_us-(s->t_us%100000ULL);
        window_count=valid_count=0; sum_current=sum_power=0;
    }
    ++window_count;
    if ((g_device.fast.quality&(Q_I_VALID|Q_V_VALID))==(Q_I_VALID|Q_V_VALID)) {
        int32_t current=g_device.fast.current_nA;
        if (!valid_count || current<window_min) { window_min=current; }
        if (!valid_count || current>window_max) { window_max=current; }
        sum_current+=current; sum_power+=(int64_t)current*g_device.fast.voltage_uV/1000000LL; ++valid_count;
    }
    Counters_Push(&g_device.counters,&g_device.fast,s->index);
    Protocol_OnFast(&qualified); Protocol_OnMeasurement(&g_device.fast); Ui_OnSample(&qualified);
    Power_RuleSample(&g_device.fast);
    Range_OnSample(s);
}
void App_OnPrecision(int16_t ri,int16_t rv,uint64_t it,uint64_t vt,uint8_t range,bool settled)
{
    uint16_t q=Q_I_VALID|Q_V_VALID;
    if (!settled) { q=(uint16_t)((q&~Q_I_VALID)|Q_SETTLING); }
    if (ri>=32760 || ri<= -32760) { q=(uint16_t)((q&~Q_I_VALID)|Q_I_CLIPPED); }
    if (rv>=32760 || rv<0) { q=(uint16_t)((q&~Q_V_VALID)|Q_V_CLIPPED); }
    if (!vt || it-vt>g_device.stale_us) { q=(uint16_t)((q&~Q_V_VALID)|Q_V_STALE); }
    if (g_device.output==OUTPUT_ON) { q|=Q_OUTPUT_ON; }
    Calibration_Convert(2,range,ri,rv,q,&g_device.precision);
    g_device.precision.i_time_us=it; g_device.precision.v_time_us=vt;
    Protocol_OnMeasurement(&g_device.precision);
    Ui_OnPrecision(&g_device.precision);
}
void App_Task(void)
{
    static uint32_t temp_at;
    if ((uint32_t)(uptime_ms-temp_at)>=1000U) {
        temp_at=uptime_ms;
        uint16_t raw=g_device.temp_raw;
        if (raw>5U && raw<4090U) {
            float resistance=47000.0f*(float)raw/(4095.0f-(float)raw);
            float kelvin=1.0f/(1.0f/298.15f+logf(resistance/10000.0f)/3450.0f);
            float celsius=(kelvin-273.15f)*100.0f;
            g_device.temperature_centi_C=(celsius> -4000.0f && celsius<12500.0f)?(int16_t)celsius:0x7FFF;
        } else { g_device.temperature_centi_C=0x7FFF; }
    }
}
