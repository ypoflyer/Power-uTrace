#include "board.h"
#include <string.h>
#define CORRECTION_PERIOD_MS 200U
#define CORRECTION_DEADBAND_UV 3000L
#define CORRECTION_LIMIT 128L
#define FEEDBACK_TIMEOUT_US 500000ULL
#define CORRECTION_LIMIT_TIMEOUT_MS 2000U
#define PWM_COMPARE_MIN 160L
#define PWM_COMPARE_HIGH_V_MIN 132L
#define PWM_HIGH_V_START_UV 4500000UL
#define PWM_COMPARE_MAX 1920L
#define PWM_COMPARE_LOW_V_MAX 1980L
static uint32_t phase_deadline, finer_since, correction_at, overload_since;
static uint32_t correction_limited_at;
static uint64_t feedback_ok_at, corrected_sample_at;
static uint8_t start_phase;
static bool correction_limited;
static uint16_t base_pwm;
static int32_t correction;
enum { RULE_IDLE, RULE_ARMED, RULE_TRIGGERED, RULE_STOPPED };
static struct {
    uint64_t sample_us, cutoff_us;
    uint32_t voltage_uV, threshold_nA;
    int32_t current_nA;
    uint8_t state;
} rule;

uint16_t Power_StartRule(uint32_t voltage_uV,uint32_t threshold_nA)
{
    if (!threshold_nA || threshold_nA>=400000000UL) { return RES_PARAM; }
    if (g_device.output!=OUTPUT_OFF || g_device.range_mode || Calibration_Staged()) { return RES_STATE; }
    const uint8_t *cal=Calibration_Get(false);
    if (!Calibration_Revision() || !(Wire_Get32(cal+36)&1U) || !(cal[179]&1U)) { return RES_CAL; }
    for (uint32_t i=0;i<4U;++i) {
        if (!(cal[51U+16U*i]&1U)) { return RES_CAL; }
    }
    uint16_t result=Power_SetVoltage(voltage_uV);
    if (result) { return result; }
    result=Power_Request(true);
    if (result) { return result; }
    memset(&rule,0,sizeof(rule));
    rule.voltage_uV=voltage_uV; rule.threshold_nA=threshold_nA; rule.state=RULE_ARMED;
    return RES_OK;
}

void Power_RuleSample(const measurement_t *sample)
{
    if (rule.state!=RULE_ARMED || g_device.output!=OUTPUT_ON || g_device.owner!=OWNER_REMOTE) { return; }
    const uint16_t required=Q_I_VALID|Q_OUTPUT_ON;
    const uint16_t rejected=Q_SETTLING|Q_I_CLIPPED|Q_GAP|Q_ADC_ERROR|Q_CAL_INVALID;
    if ((sample->quality&required)!=required || (sample->quality&rejected) ||
        sample->range!=g_device.range || sample->i_time_us<g_device.on_at_us ||
        sample->current_nA<=(int32_t)rule.threshold_nA) { return; }
    uint64_t now=Board_TimeUs();
    if (sample->i_time_us>now || now-sample->i_time_us>g_device.stale_us) { return; }
    rule.sample_us=sample->i_time_us; rule.current_nA=sample->current_nA; rule.state=RULE_TRIGGERED;
    Power_Stop(0);
    rule.cutoff_us=g_device.off_at_us;
}

void Power_RuleResult(uint8_t *out)
{
    memset(out,0,32); out[0]=rule.state;
    Wire_Put32(out+4,rule.voltage_uV); Wire_Put32(out+8,rule.threshold_nA);
    Wire_Put32(out+12,(uint32_t)rule.current_nA);
    Wire_Put64(out+16,rule.sample_us); Wire_Put64(out+24,rule.cutoff_us);
}
/* Fixed wire layout, last 16 events. Read-only USB access survives disconnect,
 * but not reset. ISR logs only after executing the existing safety action. */
static uint8_t trace_records[16][32];
static uint32_t trace_total;
void Power_Trace(uint8_t event)
{
    uint32_t mask=__get_PRIMASK();__disable_irq();
    uint8_t *p=trace_records[trace_total%16U];
    uint64_t now=Board_TimeUs();
    Wire_Put64(p,now);Wire_Put32(p+8,g_device.setpoint_uV);
    Wire_Put32(p+12,g_range_epoch_isr);
    Wire_Put16(p+16,g_device.fast_i);Wire_Put16(p+18,g_device.fast_v);
    Wire_Put16(p+20,g_device.fast_quality);
    uint64_t age=now>=g_device.fast.i_time_us?(now-g_device.fast.i_time_us)/1000U:UINT64_MAX;
    Wire_Put16(p+22,age>65535U?65535U:(uint16_t)age);
    p[24]=event;p[25]=(uint8_t)Board_Faults();p[26]=g_range_isr;
    p[27]=g_device.range_mode?g_device.manual_range:255U;
    p[28]=g_device.output;p[29]=start_phase;
    p[30]=(uint8_t)((GPIOB->IDR>>14)&3U);p[31]=0;
    ++trace_total;__set_PRIMASK(mask);
}
uint16_t Power_TraceRead(uint32_t sequence,uint8_t *out)
{
    uint32_t mask=__get_PRIMASK();__disable_irq();
    uint32_t total=trace_total;
    if(!sequence){sequence=total;}
    if(!sequence || sequence>total || total-sequence>=16U){__set_PRIMASK(mask);return RES_PARAM;}
    Wire_Put32(out,total);Wire_Put32(out+4,sequence);
    memcpy(out+8,trace_records[(sequence-1U)%16U],32);
    __set_PRIMASK(mask);return RES_OK;
}
static int32_t pwm_min_for_voltage(uint32_t uv)
{
    /* 4.600 V needs about 154 counts before trim. */
    return uv>PWM_HIGH_V_START_UV ? PWM_COMPARE_HIGH_V_MIN : PWM_COMPARE_MIN;
}
static int32_t pwm_max_for_voltage(uint32_t uv)
{
    /* 0.800 V needs about 1924 counts before trim; keep the original
     * ceiling for setpoints in the previous operating range. */
    return uv<1000000UL ? PWM_COMPARE_LOW_V_MAX : PWM_COMPARE_MAX;
}
static uint16_t pwm_for_voltage(uint32_t uv)
{
    /* Current R10=66.5k, R11=49.9k, R13=11.3k. Nominal feed-forward only. */
    int64_t numerator=(4930573LL-(int64_t)uv)*2048LL;
    int64_t value=(numerator+2198897LL)/4397794LL;
    int32_t minimum=pwm_min_for_voltage(uv);
    int32_t maximum=pwm_max_for_voltage(uv);
    if (value<minimum) { value=minimum; }
    if (value>maximum) { value=maximum; }
    return (uint16_t)value;
}
void Range_Apply(uint8_t range,uint8_t reason)
{
    if (range>3U) { return; }
    uint8_t old=g_device.range;
    Power_Trace(6);
    Board_SetRange(range); g_device.range=range;
    Power_Trace(7);
    g_device.range_epoch=g_range_epoch_isr; g_device.range_ready_ms=uptime_ms+10U;
    finer_since=0;
    if (old!=range) { ++g_device.range_changes; Protocol_RangeEvent(old,range,reason); }
}
void Power_Init(void)
{
    memset(&rule,0,sizeof(rule));
    trace_total=0;
    Board_SetSwitch(false); Board_SetBuck(false); Board_SetPwm(2048);
    g_device.output=OUTPUT_OFF; g_device.range=3; g_device.manual_range=3;
    Range_Apply(3,3);
    if (Board_Faults()&2U) { Power_Stop(FAULT_HW); }
}
uint16_t Power_SetVoltage(uint32_t uv)
{
    if (uv<VOLTAGE_MIN_UV || uv>VOLTAGE_MAX_UV || uv%VOLTAGE_STEP_UV) { return RES_PARAM; }
    if (uv==g_device.setpoint_uV) { return RES_OK; }
    if (rule.state==RULE_ARMED) { return RES_STATE; }
    Power_Trace(1);
    bool restart=g_device.output==OUTPUT_ON || g_device.output==OUTPUT_STARTING;
    if (restart) { Power_Stop(0); }
    g_device.setpoint_uV=uv; ++g_device.config_rev; correction=0;
    if (restart) { return Power_Request(true); }
    return RES_OK;
}
/* Small downward steps for battery simulation, with the output connected. */
uint16_t Power_LowerVoltage(uint32_t uv)
{
    if (uv<VOLTAGE_MIN_UV || uv>g_device.setpoint_uV || uv%VOLTAGE_STEP_UV ||
        g_device.setpoint_uV-uv>25000UL) { return RES_PARAM; }
    if (g_device.output!=OUTPUT_ON || g_device.fault_flags || rule.state==RULE_ARMED ||
        (Board_Faults()&2U)) { return RES_STATE; }
    if (uv==g_device.setpoint_uV) { return RES_OK; }
    uint16_t next=pwm_for_voltage(uv);
    int32_t pwm=(int32_t)next+correction;
    int32_t minimum=pwm_min_for_voltage(uv);
    if (pwm<minimum && g_device.setpoint_uV>PWM_HIGH_V_START_UV && uv<=PWM_HIGH_V_START_UV) {
        /* Discard excess upward trim when leaving the extended range. */
        pwm=minimum;
    }
    if (pwm<minimum || pwm>pwm_max_for_voltage(uv)) { return RES_STATE; }
    correction=pwm-(int32_t)next;
    base_pwm=next; g_device.setpoint_uV=uv; ++g_device.config_rev;
    Board_SetPwm((uint16_t)pwm);
    correction_limited=false; correction_at=uptime_ms+CORRECTION_PERIOD_MS;
    Power_Trace(1); Ui_Invalidate();
    return RES_OK;
}

void Power_SetCorrection(bool enable)
{
    if ((g_device.slow_correction!=0U)==enable) { return; }
    g_device.slow_correction=enable?1U:0U; ++g_device.config_rev;
    /* Keep the present PWM on a diagnostic toggle; never restart the output. */
    feedback_ok_at=Board_TimeUs(); corrected_sample_at=0;
    correction_at=uptime_ms+CORRECTION_PERIOD_MS; correction_limited=false;
    Ui_Invalidate(); Protocol_Event(0x9001);
}
uint16_t Power_Request(bool enable)
{
    if (!enable) { Power_Stop(0); return RES_OK; }
    if (Protocol_BootPending()) { return RES_STATE; }
    if (g_device.output==OUTPUT_ON || g_device.output==OUTPUT_STARTING) { return RES_OK; }
    if (g_device.fault_flags || (Board_Faults()&2U)) { return RES_FAULT; }
    if (g_diag.clock_hz!=72000000UL || g_diag.adc_samples==0U || g_device.reference_uV<2300000UL ||
        g_device.reference_uV>2700000UL || (uint32_t)(uptime_ms-g_device.reference_time_ms)>1000U ||
        (g_device.fast.i_time_us && Board_TimeUs()-g_device.fast.i_time_us>100000ULL)) { return RES_STATE; }
    Board_SetSwitch(false); Board_SetBuck(false); Range_Apply(3,3);
    base_pwm=pwm_for_voltage(g_device.setpoint_uV); correction=0; Board_SetPwm(base_pwm);
    correction_limited=false; corrected_sample_at=0; feedback_ok_at=0;
    g_device.output=OUTPUT_STARTING; start_phase=1; phase_deadline=uptime_ms+80U;
    Power_Trace(2);
    Protocol_Event(0x9001); Ui_Invalidate(); return RES_OK;
}
void Power_Stop(uint32_t fault)
{
    Board_SetSwitch(false); Board_SetBuck(false);
    if (rule.state==RULE_ARMED) { rule.state=RULE_STOPPED; }
    if (g_device.output==OUTPUT_ON) { App_OutputBoundary(false,Board_TimeUs()); }
    start_phase=0; correction=0; overload_since=0; Board_SetPwm(2048);
    correction_at=0; correction_limited=false; feedback_ok_at=corrected_sample_at=0;
    uint8_t previous=g_device.output;
    if (fault) { g_device.fault_flags|=fault; }
    g_device.output=g_device.fault_flags?OUTPUT_FAULT:OUTPUT_OFF;
    Power_Trace(11);
    if (previous!=g_device.output || fault) { Protocol_Event(fault?0x9002:0x9001); Ui_Invalidate(); }
}
uint16_t Power_ClearFault(void)
{
    if (g_device.output==OUTPUT_ON || g_device.output==OUTPUT_STARTING || g_device.nominal_v_uV>500000UL) { return RES_STATE; }
    Range_Apply(3,3);
    if (!Board_ClearLatches()) { g_device.fault_flags|=FAULT_HW; return RES_FAULT; }
    g_device.fault_flags=0; g_device.output=OUTPUT_OFF; Protocol_Event(0x9001); Ui_SetPage(PAGE_LIVE); return RES_OK;
}
uint16_t Range_Set(uint8_t mode,uint8_t range)
{
    if (rule.state==RULE_ARMED) { return RES_STATE; }
    if (mode>1U || (mode==0U && range!=255U) || (mode==1U && range>3U)) { return RES_PARAM; }
    if (g_device.output==OUTPUT_STARTING) { return RES_STATE; }
    if (g_device.range_mode==mode && (!mode ||
        (g_device.manual_range==range && g_device.range==range && !(Board_Faults()&1U)))) { return RES_OK; }
    if(mode && (Board_Faults()&1U) && !Board_ClearFast()) { return RES_FAULT; }
    g_device.range_mode=mode; g_device.manual_range=mode?range:3U; ++g_device.config_rev;
    if (!mode) { Range_Apply(3,0); return RES_OK; }
    Range_Apply(range,2); return RES_OK;
}
void Range_OnSample(const fast_sample_t *s)
{
    if (g_device.output!=OUTPUT_ON || s->range>3U || (s->quality&(Q_SETTLING|Q_ADC_ERROR)) ||
        (int32_t)(uptime_ms-g_device.range_ready_ms)<0) { return; }
    if (s->raw_i>1923U && s->range<3U) {
        if (!g_device.range_mode) { Range_Apply((uint8_t)(s->range+1U),0); }
        return;
    }
    if (g_device.range_mode || s->range==0U) { finer_since=0; return; }
    static const uint32_t finer_limit[4]={0,200000,2000000,20000000};
    int64_t nominal=(int64_t)((int32_t)s->raw_i-248)*161172LL;
    for (uint8_t r=3;r>s->range;--r) { nominal/=10; }
    /* Conservative 2-LSB uncertainty, and 50 ms hysteresis before a finer shunt. */
    int32_t uncertainty=322344; for (uint8_t r=3;r>s->range;--r) { uncertainty/=10; }
    if (nominal+uncertainty < (int64_t)finer_limit[s->range]) {
        if (!finer_since) { finer_since=uptime_ms; }
        if ((uint32_t)(uptime_ms-finer_since)>=50U) {
            if ((Board_Faults()&1U) && !Board_ClearFast()) { finer_since=0; return; }
            Range_Apply((uint8_t)(s->range-1U),1);
        }
    } else { finer_since=0; }
}
static void correct_voltage(void)
{
    if (!g_device.slow_correction) { return; }
    uint64_t now=Board_TimeUs();
    preview_t feedback;
    /* This conversion keeps nominal estimates separate from calibrated VALID
     * measurements. A valid voltage calibration is usable on its own: current
     * calibration and accumulated metrology validity are not control gates. */
    Calibration_Preview(&g_device.precision,now,&feedback);
    bool ready=feedback.v_ready && g_device.precision.source==2U &&
        g_device.precision.range==g_device.range &&
        !(g_device.precision.quality&Q_SETTLING) &&
        g_device.precision.v_time_us>=g_device.on_at_us &&
        (int32_t)((uint32_t)(g_device.precision.v_time_us/1000ULL)-g_device.range_ready_ms)>=0;
    if (ready) { feedback_ok_at=g_device.precision.v_time_us; }
    if (now>=feedback_ok_at && now-feedback_ok_at>=FEEDBACK_TIMEOUT_US) {
        Power_Stop(FAULT_INTERNAL); return;
    }
    if ((int32_t)(uptime_ms-correction_at)<0) { return; }
    correction_at=uptime_ms+CORRECTION_PERIOD_MS;
    if (!ready || (g_device.fast_quality&(Q_SETTLING|Q_I_CLIPPED|Q_V_CLIPPED|Q_GAP|Q_ADC_ERROR)) ||
        g_device.precision.v_time_us==corrected_sample_at) {
        correction_limited=false; return;
    }
    corrected_sample_at=g_device.precision.v_time_us;
    int32_t error=(int32_t)feedback.voltage_uV-(int32_t)g_device.setpoint_uV;
    int32_t step=error>CORRECTION_DEADBAND_UV?1:error< -CORRECTION_DEADBAND_UV?-1:0;
    if (!step) { correction_limited=false; return; }
    int32_t next=correction+step, pwm=(int32_t)base_pwm+next;
    /* One timer count per 200 ms, bounded trim and no integral wind-up at a
     * timer/trim limit. Persistent inability to regulate closes both enables. */
    if (next< -CORRECTION_LIMIT || next>CORRECTION_LIMIT ||
        pwm<pwm_min_for_voltage(g_device.setpoint_uV) || pwm>pwm_max_for_voltage(g_device.setpoint_uV)) {
        if (!correction_limited) { correction_limited=true; correction_limited_at=uptime_ms; }
        if ((uint32_t)(uptime_ms-correction_limited_at)>=CORRECTION_LIMIT_TIMEOUT_MS) {
            Power_Stop(FAULT_INTERNAL);
        }
        return;
    }
    correction_limited=false; correction=next; Board_SetPwm((uint16_t)pwm);
}
void Power_Task(void)
{
    uint32_t inputs=Board_Faults(); g_diag.fault_inputs=inputs;
    g_diag.power_en_readback=(GPIOB->IDR>>14)&3U;
    if ((inputs&2U) && !(g_device.fault_flags&FAULT_HW)) { Power_Stop(FAULT_HW); }
    if (g_device.range_epoch!=g_range_epoch_isr) {
        uint8_t previous=g_device.range; g_device.range=g_range_isr;
        g_device.range_epoch=g_range_epoch_isr; g_device.range_ready_ms=uptime_ms+10U;
        if (previous!=g_device.range) { ++g_device.range_changes; Protocol_RangeEvent(previous,g_device.range,0); }
    }
    if (g_device.output==OUTPUT_STARTING && (int32_t)(uptime_ms-phase_deadline)>=0) {
        if (start_phase==1U) { Board_SetBuck(true); start_phase=2; phase_deadline=uptime_ms+300U;Power_Trace(3); }
        else if (start_phase==2U) {
            uint32_t tolerance=g_device.setpoint_uV/12U+20000UL;
            if ((uint32_t)(uptime_ms-g_device.vpre_time_ms)>150U ||
                g_device.vpre_uV+ tolerance<g_device.setpoint_uV || g_device.vpre_uV>g_device.setpoint_uV+tolerance) { Power_Stop(FAULT_STARTUP); return; }
            Board_SetSwitch(true); start_phase=3; phase_deadline=uptime_ms+50U;
            Power_Trace(4);
        } else {
            uint32_t tolerance=g_device.setpoint_uV/5U+30000U;
            if(g_device.nominal_v_uV+tolerance<g_device.setpoint_uV ||
               g_device.nominal_v_uV>g_device.setpoint_uV+tolerance){Power_Stop(FAULT_STARTUP);return;}
            g_device.output=OUTPUT_ON; start_phase=0; App_OutputBoundary(true,Board_TimeUs());
            feedback_ok_at=g_device.on_at_us; corrected_sample_at=0;
            correction_at=uptime_ms+CORRECTION_PERIOD_MS; correction_limited=false;
            Protocol_Event(0x9001); Ui_Invalidate();
            Power_Trace(5);
            if (g_device.range_mode && g_device.manual_range<3U) {
                if (!(inputs&1U) || Board_ClearFast()) { Range_Apply(g_device.manual_range,2); }
            }
        }
    }
    if (g_device.output==OUTPUT_ON) {
        if(g_device.range==3U && g_device.nominal_i_nA>440000000L){
            if(!overload_since){overload_since=uptime_ms;}
            if((uint32_t)(uptime_ms-overload_since)>=50U){Power_Stop(FAULT_RANGE);return;}
        }else{overload_since=0;}
        if ((uint32_t)(uptime_ms-g_device.reference_time_ms)>1000U || g_device.reference_uV<2300000UL || g_device.reference_uV>2700000UL) { Power_Stop(FAULT_INTERNAL); return; }
        uint32_t margin=g_device.setpoint_uV/8U+50000U;
        if (g_device.nominal_v_uV>g_device.setpoint_uV+margin || g_device.nominal_v_uV>4700000UL) { Power_Stop(FAULT_SW_OV); return; }
        if (g_device.fast.i_time_us && Board_TimeUs()-g_device.fast.i_time_us>100000ULL) { Power_Stop(FAULT_INTERNAL); return; }
        correct_voltage();
    }
}
