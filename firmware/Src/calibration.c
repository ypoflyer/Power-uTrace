#include "fw.h"
#include <string.h>
#include <math.h>
#ifndef FW_HOST_TEST
#include "board.h"
#else
void Board_GetUid(uint8_t *uid);
bool Board_CalStoreRead(unsigned slot, uint8_t *blob, uint32_t *rev);
bool Board_CalStoreWrite(unsigned slot, const uint8_t *blob, uint32_t revision);
bool Board_CalLegacyRead(uint8_t *blob, uint32_t *rev);
void Board_AcqPause(bool paused);
#endif
static uint8_t active[CAL_SIZE], staging[CAL_SIZE];
static bool has_staging;
static unsigned active_slot;
static uint32_t base_revision;
static const float nominal_gains[10] = {161.17216f,1611.7216f,16117.216f,161172.16f,
                                      25.0f,250.0f,2500.0f,25000.0f,1611.7216f,250.0f};
static float get_float(const uint8_t *p) { uint32_t v = Wire_Get32(p); float f; memcpy(&f, &v, 4); return f; }
static void put_float(uint8_t *p, float f) { uint32_t v; memcpy(&v, &f, 4); Wire_Put32(p, v); }
uint16_t Calibration_Validate(const uint8_t *b)
{
    uint8_t uid[12]; Board_GetUid(uid);
    if (Wire_Get16(b) != 1U || Wire_Get16(b+2) != 10U || memcmp(b+16,uid,12) ||
        Wire_Get32(b+28) != FAST_CONFIG_ID || Wire_Get32(b+32) != ADS_CONFIG_ID ||
        (Wire_Get32(b+36) & ~1UL) || Wire_Get32(b+40) > 10000000UL ||
        (int32_t)Wire_Get32(b+44) < -1000000L || (int32_t)Wire_Get32(b+44) > 1000000L) { return RES_CAL; }
    for (uint32_t i = 0; i < 10; ++i) {
        const uint8_t *r = b + 48U + i*16U;
        uint8_t source = (i < 4U || i == 8U) ? 1U : 2U;
        uint8_t quantity = i < 8U ? 1U : 2U;
        uint8_t range = i < 8U ? (uint8_t)(i & 3U) : 255U;
        float zero = get_float(r+4), gain = get_float(r+8);
        if (r[0] != source || r[1] != quantity || r[2] != range || (r[3] & ~1U) || Wire_Get16(r+14) ||
            !isfinite(zero) || !isfinite(gain) || gain < nominal_gains[i]*0.25f || gain > nominal_gains[i]*4.0f ||
            /* A fitted voltage zero is an extrapolated intercept, not an ADC
             * sample. It can be slightly negative on a unipolar ADC. */
            zero < (source == 1U ? (quantity == 2U ? -4095.0f : 0.0f) : -32768.0f) ||
            zero > (source == 1U ? 4095.0f : 32767.0f)) { return RES_CAL; }
    }
    return RES_OK;
}
void Calibration_Init(void)
{
    uint8_t candidate[CAL_SIZE]; uint32_t revision;
    bool found = false;
    for (unsigned slot = 0; slot < 2; ++slot) {
        if (Board_CalStoreRead(slot,candidate,&revision) && revision != 0U && Calibration_Validate(candidate) == RES_OK &&
            (!found || revision > Wire_Get32(active+4))) {
            memcpy(active,candidate,CAL_SIZE); active_slot = slot; found = true;
        }
    }
#ifndef FW_APP_RELOCATED
    /* Before repartitioning Flash, preserve a newer record from the old F800 slot. */
    if (Board_CalLegacyRead(candidate,&revision) && revision != 0U &&
        Calibration_Validate(candidate) == RES_OK && (!found || revision > Wire_Get32(active+4))) {
        memcpy(active,candidate,CAL_SIZE);
        active_slot=1U;
        found=true;
        if (!Board_CalStoreWrite(1U,active,revision)) { active_slot=0U; }
    }
#endif
    if (found) { return; }
    memset(active,0,sizeof(active)); Wire_Put16(active,1); Wire_Put16(active+2,10);
    Board_GetUid(active+16); Wire_Put32(active+28,FAST_CONFIG_ID); Wire_Put32(active+32,ADS_CONFIG_ID);
    for (uint32_t i = 0; i < 10; ++i) {
        uint8_t *r = active+48U+i*16U;
        r[0] = (i < 4U || i == 8U) ? 1U : 2U; r[1] = i < 8U ? 1U : 2U; r[2] = i < 8U ? (uint8_t)(i & 3U) : 255U;
        put_float(r+4, i < 4U ? 248.1818f : 0.0f); put_float(r+8,nominal_gains[i]); Wire_Put16(r+12,0x7FFFU);
    }
    active_slot = 1;
}
const uint8_t *Calibration_Get(bool staged) { return staged ? (has_staging ? staging : NULL) : active; }
uint32_t Calibration_Revision(void) { return Wire_Get32(active+4); }
uint32_t Calibration_Crc(void) { return Wire_Crc32(active,CAL_SIZE); }
bool Calibration_IsValid(void)
{
    if (!Calibration_Revision() || !(Wire_Get32(active+36) & 1U)) { return false; }
    for (uint32_t i=0; i<10; ++i) { if (!(active[48U+i*16U+3U]&1U)) { return false; } }
    return true;
}
bool Calibration_Staged(void) { return has_staging; }
uint16_t Calibration_Begin(void)
{
    if (has_staging) { return RES_STATE; }
    memcpy(staging,active,CAL_SIZE); base_revision=Calibration_Revision(); has_staging=true; return RES_OK;
}
uint16_t Calibration_Stage(const uint8_t *b)
{
    if (!has_staging) { return RES_STATE; }
    if (Wire_Get32(b+4) != base_revision) { return RES_CAL; }
    uint16_t result=Calibration_Validate(b); if (result==RES_OK) { memcpy(staging,b,CAL_SIZE); } return result;
}
void Calibration_Abort(void) { has_staging=false; }
uint16_t Calibration_Commit(uint32_t base,uint32_t crc)
{
    if (!has_staging) { return RES_STATE; }
    if (base != base_revision || base != Calibration_Revision() || base == UINT32_MAX ||
        Wire_Crc32(staging,CAL_SIZE) != crc || Calibration_Validate(staging)!=RES_OK) { return RES_CAL; }
    uint8_t candidate[CAL_SIZE]; memcpy(candidate,staging,CAL_SIZE); Wire_Put32(candidate+4,base+1U);
    Board_AcqPause(true);
    bool ok=Board_CalStoreWrite(active_slot^1U,candidate,base+1U);
    Board_AcqPause(false);
    if (!ok) { return RES_FLASH; }
    active_slot^=1U; memcpy(active,candidate,CAL_SIZE); has_staging=false; return RES_OK;
}
void Calibration_Convert(uint8_t source,uint8_t range,int16_t ri,int16_t rv,uint16_t q,measurement_t *out)
{
    out->source=source; out->range=range; out->raw_i=ri; out->raw_v=rv;
    out->current_nA=0; out->voltage_uV=0;
    if (range>3U || source<1U || source>2U) { out->quality=(uint16_t)((q & ~(Q_I_VALID|Q_V_VALID)) | Q_SETTLING); return; }
    const uint8_t *ir=active+48U+((source==1U?0U:4U)+range)*16U;
    const uint8_t *vr=active+48U+(source==1U?8U:9U)*16U;
    bool iv=(ir[3]&1U) && Calibration_Revision() && (Wire_Get32(active+36)&1U);
    bool vv=(vr[3]&1U) && Calibration_Revision();
    float voltage=((float)rv-get_float(vr+4))*get_float(vr+8);
    float current=((float)ri-get_float(ir+4))*get_float(ir+8);
    if (voltage<0.0f || voltage>6000000.0f) { vv=false; q|=Q_V_CLIPPED; }
    if (current < -1000000000.0f || current > 1000000000.0f) { iv=false; q|=Q_I_CLIPPED; }
    if (vv && (q&Q_V_VALID) && !(q&(Q_V_CLIPPED|Q_V_STALE|Q_ADC_ERROR))) { out->voltage_uV=(uint32_t)(voltage+0.5f); }
    else { vv=false; }
    if (Wire_Get32(active+40) && !vv) { iv=false; }
    if (iv && (q&Q_I_VALID) && !(q&(Q_I_CLIPPED|Q_SETTLING|Q_ADC_ERROR))) {
        int64_t self=(int64_t)((uint64_t)out->voltage_uV*Wire_Get32(active+40)/1000000000ULL)+(int32_t)Wire_Get32(active+44);
        out->current_nA=(int32_t)current-(int32_t)self;
    } else { iv=false; }
    if (!iv) { q=(uint16_t)(q&~Q_I_VALID); }
    if (!vv) { q=(uint16_t)(q&~Q_V_VALID); }
    if (!(ir[3]&1U) || !(vr[3]&1U) || !Calibration_Revision() || !(Wire_Get32(active+36)&1U)) { q|=Q_CAL_INVALID; }
    out->quality=q;
}
void Calibration_Preview(const measurement_t *m,uint64_t now,preview_t *out)
{
    memset(out,0,sizeof(*out));out->source=m->source;out->range=m->range;
    if(m->source<1U || m->source>2U || m->range>3U){return;}
    bool estimate=(m->quality&Q_CAL_INVALID)!=0U;
    bool ifresh=m->i_time_us && now>=m->i_time_us && now-m->i_time_us<=g_device.stale_us;
    bool vfresh=m->v_time_us && now>=m->v_time_us && now-m->v_time_us<=g_device.stale_us;
    bool range_ok=m->range==g_device.range && (!g_device.range_mode || m->range==g_device.manual_range);
    uint16_t iblock=Q_SETTLING|Q_I_CLIPPED|Q_GAP|Q_ADC_ERROR;
    uint16_t vblock=Q_V_CLIPPED|Q_GAP|Q_ADC_ERROR|Q_V_STALE;
    if(ifresh && range_ok && !(m->quality&iblock)){
        if(m->quality&Q_I_VALID){out->current_nA=m->current_nA;out->i_ready=true;}
        else if(estimate && (m->source!=1U || (m->raw_i>=0 && m->raw_i<4090)) &&
                m->raw_i> -32760 && m->raw_i<32760){
            uint32_t index=(m->source==1U?0U:4U)+m->range;
            float zero=m->source==1U?248.1818f:0.0f;
            float value=((float)m->raw_i-zero)*nominal_gains[index];
            static const float limits[4]={400000.0f,4000000.0f,40000000.0f,400000000.0f};
            if(value>= -1000000000.0f && value<=limits[m->range]){
                out->current_nA=(int32_t)value;out->i_ready=true;out->i_estimated=true;
            }
        }
    }
    if(vfresh && !(m->quality&vblock)){
        if(m->quality&Q_V_VALID){out->voltage_uV=m->voltage_uV;out->v_ready=true;}
        else if(estimate && m->raw_v>=0 && m->raw_v<(m->source==1U?4090:32760)){
            float value=(float)m->raw_v*nominal_gains[m->source==1U?8U:9U];
            if(value<=6000000.0f){out->voltage_uV=(uint32_t)(value+0.5f);out->v_ready=true;out->v_estimated=true;}
        }
    }
}
