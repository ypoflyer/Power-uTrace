#ifndef POWER_UTRACE_FW_H
#define POWER_UTRACE_FW_H
#include <stdint.h>
#include <stdbool.h>
#include <stddef.h>

#define FW_MAJOR 0U
#define FW_MINOR 4U
#define FW_PATCH 19U
#define FW_VERSION 0x00041300UL
#define FW_VERSION_TEXT "0.4.19"
#define FEATURE_CURRENT_RULE 0x800UL
#define FEATURE_BATTERY 0x1000UL
#define FAST_PERIOD_US 1000UL
#define FAST_CONFIG_ID 0xF1030101UL
#define ADS_CONFIG_ID  0x11151280UL
#define CAL_SIZE 208U
#define CAL_RECORD_SIZE 226U
#define CAL_FLASH_ADDR 0x0800FC00UL
#define CAL_EEPROM_ADDR 0x50U
#define CAL_EEPROM_PAGE_SIZE 8U
#define VOLTAGE_MIN_UV 800000UL
#define VOLTAGE_MAX_UV 4600000UL
#define VOLTAGE_STEP_UV 5000UL
#define Q_I_VALID 0x0001U
#define Q_V_VALID 0x0002U
#define Q_SETTLING 0x0004U
#define Q_I_CLIPPED 0x0008U
#define Q_V_CLIPPED 0x0010U
#define Q_GAP 0x0020U
#define Q_OUTPUT_ON 0x0040U
#define Q_ADC_ERROR 0x0080U
#define Q_V_STALE 0x0100U
#define Q_CAL_INVALID 0x0200U
#define FAULT_HW 1UL
#define FAULT_SW_OV 2UL
#define FAULT_RANGE 4UL
#define FAULT_INTERNAL 8UL
#define FAULT_REMOTE 16UL
#define FAULT_STARTUP 32UL /* Internal detailed fault: reported as INTERNAL_ERROR on wire. */

enum { OUTPUT_OFF, OUTPUT_STARTING, OUTPUT_ON, OUTPUT_STOPPING, OUTPUT_FAULT };
enum { OWNER_LOCAL, OWNER_REMOTE };
enum { PAGE_LIVE, PAGE_WAVE, PAGE_STATS, PAGE_POWER, PAGE_SYSTEM, PAGE_FAULT };
enum { KEY_OK, KEY_MINUS, KEY_PLUS, KEY_BACK };
enum { KEY_SHORT, KEY_REPEAT, KEY_LONG };
enum { RES_OK, RES_UNSUPPORTED, RES_LENGTH, RES_PARAM, RES_STATE, RES_BUSY,
       RES_NOT_REMOTE, RES_FAULT, RES_CAL, RES_FLASH, RES_SESSION, RES_CONFLICT,
       RES_SEQ, RES_BANDWIDTH };

typedef struct {
    uint64_t index, t_us;
    uint16_t raw_i, raw_v;
    uint8_t range, quality;
} fast_sample_t;
typedef struct {
    uint64_t i_time_us, v_time_us;
    int32_t current_nA;
    uint32_t voltage_uV;
    int16_t raw_i, raw_v;
    uint8_t range, source;
    uint16_t quality;
} measurement_t;
/* Functional I/V view for display and slow voltage control. Never passed to
 * the metrology protocol/counters or used to promote calibration validity. */
typedef struct {
    int32_t current_nA;
    uint32_t voltage_uV;
    uint8_t source, range;
    bool i_ready, v_ready, i_estimated, v_estimated;
} preview_t;
typedef struct {
    int64_t charge_nC, energy_nJ, charge_remainder, energy_remainder;
    uint64_t valid_us, invalid_us, coverage_us, reset_us, reset_index;
    uint32_t epoch;
    bool active, have_left;
    measurement_t left;
    uint64_t left_index;
} counters_t;
typedef struct {
    uint32_t setpoint_uV, config_rev, fault_flags, stale_us;
    uint32_t range_epoch, range_ready_ms, range_changes;
    uint8_t output, owner, range, range_mode, manual_range, slow_correction;
    uint8_t page, backlight, sleep_choice, key_sound;
    uint32_t voltage_step_uV, timeout_ms, lease_deadline_ms;
    uint32_t vpre_uV, reference_uV, vpre_time_ms, reference_time_ms;
    uint64_t on_at_us, off_at_us;
    int16_t temperature_centi_C;
    uint16_t temp_raw, vpre_raw;
    uint16_t fast_i, fast_v;
    uint32_t nominal_v_uV;
    int32_t nominal_i_nA;
    uint16_t fast_quality;
    measurement_t fast, precision;
    int32_t average_nA, minimum_nA, maximum_nA;
    int64_t average_nW;
    uint32_t window_valid_us, window_total_us;
    counters_t counters;
} device_t;
typedef struct {
    uint32_t magic, version, stage, exception, reset_flags, clock_hz;
    uint32_t loop_count, adc_blocks, adc_samples, acq_gap_count, acq_lost_samples;
    uint32_t spi_errors, ads_errors, ads_samples, lcd_frames;
    uint32_t usb_mounted, usb_suspended, usb_dtr, usb_rx_frames, usb_rx_errors;
    uint32_t usb_tx_frames, tx_dropped_frames, power_en_readback, fault_inputs;
    uint32_t key_press[4], test_request, test_result;
} diagnostics_t;
extern device_t g_device;
extern volatile diagnostics_t g_diag;
extern volatile uint32_t uptime_ms;
extern volatile uint32_t g_range_epoch_isr;
extern volatile uint8_t g_range_isr;

void App_Init(void);
void App_Task(void);
void App_OnFast(const fast_sample_t *sample);
void App_OnPrecision(int16_t raw_i, int16_t raw_v, uint64_t itime, uint64_t vtime,
                     uint8_t range, bool settled);
void App_Key(uint8_t key, uint8_t event);
void App_OutputBoundary(bool on, uint64_t t_us);
void App_ResetCounters(void);
void App_LocalTakeover(void);

void Power_Init(void);
void Power_Task(void);
uint16_t Power_SetVoltage(uint32_t uv);
uint16_t Power_LowerVoltage(uint32_t uv);
void Power_SetCorrection(bool enable);
uint16_t Power_Request(bool enable);
void Power_Stop(uint32_t fault);
uint16_t Power_StartRule(uint32_t voltage_uV,uint32_t threshold_nA);
void Power_RuleSample(const measurement_t *sample);
void Power_RuleResult(uint8_t *out);
uint16_t Power_ClearFault(void);
uint16_t Range_Set(uint8_t mode, uint8_t range);
void Range_OnSample(const fast_sample_t *s);
void Range_Apply(uint8_t range, uint8_t reason);
/* Volatile diagnostic history; no Flash writes and no protection changes. */
void Power_Trace(uint8_t event);
uint16_t Power_TraceRead(uint32_t sequence, uint8_t *out);

void Calibration_Init(void);
const uint8_t *Calibration_Get(bool staged);
uint32_t Calibration_Revision(void);
uint32_t Calibration_Crc(void);
bool Calibration_IsValid(void);
uint16_t Calibration_Begin(void);
uint16_t Calibration_Stage(const uint8_t *blob);
uint16_t Calibration_Commit(uint32_t base, uint32_t crc);
void Calibration_Abort(void);
bool Calibration_Staged(void);
uint16_t Calibration_Validate(const uint8_t *blob);
void Calibration_Convert(uint8_t source, uint8_t range, int16_t ri, int16_t rv,
                         uint16_t input_quality, measurement_t *out);
void Calibration_Preview(const measurement_t *sample, uint64_t now, preview_t *out);
void FlashRecord_Build(uint8_t *record,const uint8_t *blob,uint32_t revision);
bool FlashRecord_Read(const uint8_t *record,uint8_t *blob,uint32_t *revision);

void Counters_Boundary(counters_t *c, bool on, uint64_t now);
void Counters_Push(counters_t *c, const measurement_t *m, uint64_t index);
void Counters_Reset(counters_t *c, uint64_t now, uint64_t index);

void Protocol_Init(void);
void Protocol_Task(void);
void Protocol_Feed(const uint8_t *data, uint32_t len);
void Protocol_Disconnect(uint8_t reason);
void Protocol_OnFast(const fast_sample_t *s);
void Protocol_OnMeasurement(const measurement_t *m);
void Protocol_Event(uint16_t opcode);
void Protocol_RangeEvent(uint8_t old_range, uint8_t new_range, uint8_t reason);
void Protocol_Summary(uint8_t *p);
uint8_t Protocol_StreamMask(void);
uint32_t Protocol_Session(void);
bool Protocol_BootPending(void);

void Ui_Init(void);
void Ui_Task(void);
void Ui_Key(uint8_t key, uint8_t event);
void Ui_OnSample(const fast_sample_t *sample);
void Ui_OnPrecision(const measurement_t *sample);
void Ui_Invalidate(void);
void Ui_OutputStopped(void);
void Ui_SetPage(uint8_t page);

void Keys_Init(void);
void Keys_Task(void);
void Keys_SetRepeat(bool enabled);

uint16_t Wire_Get16(const uint8_t *p);
uint32_t Wire_Get32(const uint8_t *p);
uint64_t Wire_Get64(const uint8_t *p);
void Wire_Put16(uint8_t *p, uint16_t v);
void Wire_Put32(uint8_t *p, uint32_t v);
void Wire_Put64(uint8_t *p, uint64_t v);
uint16_t Wire_Crc16(const uint8_t *p, uint32_t len);
uint32_t Wire_Crc32(const uint8_t *p, uint32_t len);
uint32_t Wire_CobsEncode(const uint8_t *src, uint32_t len, uint8_t *dst, uint32_t cap);
uint32_t Wire_CobsDecode(const uint8_t *src, uint32_t len, uint8_t *dst, uint32_t cap);
#endif
