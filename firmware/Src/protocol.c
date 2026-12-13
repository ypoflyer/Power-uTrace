/* Project wire v1: bounded COBS stream, idempotent control, serialized TX. */
#include "fw.h"
#include <string.h>
#ifndef FW_HOST_TEST
#include "board.h"
#else
uint64_t Board_TimeUs(void);
uint64_t Board_SampleIndex(void);
void Board_GetUid(uint8_t *uid);
uint32_t Usb_Write(const uint8_t *p,uint32_t n);
bool Usb_Ready(void);
void Board_EnterBootloader(void);
#endif
#define CONTROL_MAX 256U
#define WIRE_MAX 1048U
#define TX_BUDGET 30000UL
typedef struct {uint8_t enabled,source;uint16_t batch_max,seq;uint32_t period_us,wire_rate;uint64_t last_us;} stream_t;
typedef struct {uint16_t length;uint8_t bytes[277];} response_t;
typedef struct {uint16_t opcode,length;uint8_t bytes[40];} event_t;
static stream_t streams[3];
static uint32_t session;
static uint32_t acq_baseline,acq_reported,lost_reported;
static uint16_t expected_seq=1,event_seq;
static uint8_t rx[277],decoded[274],last_request[274],last_response[274];
static uint16_t rx_used,last_request_len,last_response_len,last_seq;
static bool rx_overflow,cache_valid;
static response_t responses[2];static uint8_t response_head,response_tail,response_count;
static event_t events[8];static uint8_t event_head,event_tail,event_count;
static uint8_t tx[WIRE_MAX],raw_frame[1042];static uint16_t tx_length,tx_position;
static uint8_t raw_batch[800],meas_batch[528];static uint16_t raw_count,meas_count;
static uint32_t meas_dropped;
static uint64_t raw_first_index,raw_first_time,raw_last_index,raw_started;
static uint32_t raw_config,raw_cal,meas_config,meas_cal;
#ifdef FW_APP_RELOCATED
static bool boot_pending;
static uint32_t boot_deadline;
#endif

bool Protocol_BootPending(void)
{
#ifdef FW_APP_RELOCATED
    return boot_pending;
#else
    return false;
#endif
}

uint8_t Protocol_StreamMask(void) {return (uint8_t)((streams[0].enabled?1U:0U)|(streams[1].enabled?2U:0U)|(streams[2].enabled?4U:0U));}
uint32_t Protocol_Session(void) {return session;}
void Protocol_Init(void) {
    session=0;expected_seq=1;cache_valid=false;
#ifdef FW_APP_RELOCATED
    boot_pending=false;
#endif
}
static uint16_t build_frame(uint8_t *out,uint8_t kind,uint16_t opcode,uint16_t seq,uint16_t status,const uint8_t *payload,uint16_t length)
{
    raw_frame[0]=1;raw_frame[1]=kind;Wire_Put16(raw_frame+2,opcode);Wire_Put32(raw_frame+4,session);
    Wire_Put16(raw_frame+8,seq);Wire_Put16(raw_frame+10,status);Wire_Put16(raw_frame+12,length);Wire_Put16(raw_frame+14,0);
    if(length) {memcpy(raw_frame+16,payload,length);}
    Wire_Put16(raw_frame+16+length,Wire_Crc16(raw_frame,16U+length));
    uint32_t wire=Wire_CobsEncode(raw_frame,18U+length,out,WIRE_MAX-1U);out[wire++]=0;return (uint16_t)wire;
}
static void queue_response(uint16_t op,uint16_t seq,uint16_t status,const uint8_t *p,uint16_t len)
{
    if(response_count>=2U) {++g_diag.usb_rx_errors;return;}
    response_t *r=&responses[response_head];
    r->length=build_frame(r->bytes,2,op,seq,status,p,len);
    response_head=(uint8_t)((response_head+1U)%2U);++response_count;
}
static void queue_event(uint16_t op,const uint8_t *p,uint16_t n)
{
    if(!session) {return;}
    if(event_count>=8U) {++g_diag.tx_dropped_frames;return;}
    event_t *e=&events[event_head];e->opcode=op;e->length=n;
    if(n) {memcpy(e->bytes,p,n);}
    event_head=(uint8_t)((event_head+1U)%8U);++event_count;
}
static void control_event(uint8_t reason)
{
    uint8_t p[16]={0};Wire_Put64(p,Board_TimeUs());p[8]=g_device.owner;p[9]=reason;Wire_Put32(p+12,session);queue_event(0x9005,p,16);
}
void Protocol_Event(uint16_t opcode)
{
    if(opcode==0x9005U) {control_event(g_device.owner==OWNER_REMOTE?0U:2U);return;}
    if(opcode==0x9006U) {uint8_t p[16];Wire_Put64(p,Board_TimeUs());Wire_Put32(p+8,Calibration_Revision());Wire_Put32(p+12,Calibration_Crc());queue_event(opcode,p,16);return;}
    queue_event(opcode,NULL,0);
}
void Protocol_RangeEvent(uint8_t old,uint8_t next,uint8_t reason)
{
    uint8_t p[24]={0};Wire_Put64(p,Board_TimeUs());Wire_Put64(p+8,Board_SampleIndex());Wire_Put32(p+16,g_device.config_rev);
    p[20]=old;p[21]=next;p[22]=reason;queue_event(0x9003,p,24);
}
static void gap_event(uint16_t stream,uint32_t lost,uint64_t index)
{
    uint8_t p[32]={0};Wire_Put16(p,stream);Wire_Put16(p+2,1);Wire_Put32(p+4,1);Wire_Put64(p+8,index);
    Wire_Put32(p+16,lost);Wire_Put64(p+24,Board_TimeUs());queue_event(0x9004,p,32);
}
void Protocol_Disconnect(uint8_t reason)
{
    bool remote=g_device.owner==OWNER_REMOTE;
    if(remote) {Power_Stop(0);g_device.owner=OWNER_LOCAL;}
    memset(streams,0,sizeof(streams));raw_count=meas_count=0;rx_used=0;rx_overflow=false;
    Calibration_Abort();session=0;cache_valid=false;expected_seq=1;
    response_head=response_tail=response_count=0;event_head=event_tail=event_count=0;tx_length=tx_position=0;
    (void)reason;
}
void Protocol_Summary(uint8_t *p)
{
    memset(p,0,120);uint64_t now=Board_TimeUs();Wire_Put64(p,now);Wire_Put32(p+8,g_device.config_rev);
    Wire_Put32(p+12,Calibration_Revision());Wire_Put32(p+16,g_device.counters.epoch);
    uint32_t flags=(Calibration_IsValid()?1UL:0UL)|(Calibration_Staged()?2UL:0UL)|(g_device.slow_correction?8UL:0UL)|
                   (g_diag.usb_dtr?16UL:0UL)|(g_device.owner==OWNER_REMOTE?32UL:0UL);
    Wire_Put32(p+20,flags);uint32_t faults=g_device.fault_flags;
    if(faults&FAULT_STARTUP) {faults=(faults&~FAULT_STARTUP)|FAULT_INTERNAL;}
    Wire_Put32(p+24,faults);p[28]=g_device.range;p[29]=g_device.output;p[30]=g_device.owner;p[31]=g_device.range_mode;
    Wire_Put32(p+32,g_device.setpoint_uV);Wire_Put32(p+36,g_device.fast.voltage_uV);
    Wire_Put32(p+40,(uint32_t)g_device.average_nA);Wire_Put32(p+44,(uint32_t)g_device.minimum_nA);Wire_Put32(p+48,(uint32_t)g_device.maximum_nA);
    Wire_Put64(p+56,(uint64_t)g_device.average_nW);Wire_Put64(p+64,(uint64_t)g_device.counters.charge_nC);
    Wire_Put64(p+72,(uint64_t)g_device.counters.energy_nJ);Wire_Put64(p+80,g_device.counters.valid_us);
    Wire_Put64(p+88,g_device.counters.invalid_us);Wire_Put32(p+96,g_diag.tx_dropped_frames);Wire_Put32(p+100,g_diag.acq_gap_count-acq_baseline);
    uint64_t age=now-g_device.fast.v_time_us;Wire_Put32(p+104,age>UINT32_MAX?UINT32_MAX:(uint32_t)age);
    Wire_Put16(p+108,(uint16_t)g_device.temperature_centi_C);
    uint16_t quality=g_device.fast.quality;
    if(!g_device.window_valid_us) {quality=(uint16_t)(quality&~(Q_I_VALID|Q_V_VALID));}
    if(age>g_device.stale_us) {quality=(uint16_t)((quality&~(Q_I_VALID|Q_V_VALID))|Q_V_STALE|Q_ADC_ERROR);}
    Wire_Put16(p+110,quality);Wire_Put32(p+112,g_device.window_valid_us);Wire_Put32(p+116,g_device.window_total_us);
}
static void config(uint8_t *p)
{
    memset(p,0,32);Wire_Put32(p,g_device.setpoint_uV);Wire_Put32(p+4,FAST_PERIOD_US);Wire_Put32(p+8,g_device.stale_us);
    Wire_Put32(p+12,g_device.config_rev);Wire_Put32(p+16,Calibration_Revision());p[20]=g_device.range_mode;p[21]=g_device.range;
    p[22]=g_device.slow_correction;p[23]=g_device.owner;p[24]=g_device.output;p[25]=Protocol_StreamMask();
    int32_t remaining=(int32_t)(g_device.lease_deadline_ms-uptime_ms);
    Wire_Put32(p+28,g_device.owner==OWNER_REMOTE && remaining>0?(uint32_t)remaining:0U);
}
static bool remote(void) {return g_device.owner==OWNER_REMOTE;}
static bool zero_reserved(const uint8_t *p,uint32_t n) {for(uint32_t i=0;i<n;++i){if(p[i]){return false;}}return true;}
static uint16_t dispatch(uint16_t op,const uint8_t *p,uint16_t n,uint8_t *out,uint16_t *len)
{
    *len=0;
    if(Protocol_BootPending()){return RES_STATE;}
    switch(op) {
    case 0x0002: {
        if(n){return RES_LENGTH;}memset(out,0,60);
        Wire_Put32(out,0x1FFUL |0x400UL | FEATURE_CURRENT_RULE | FEATURE_BATTERY
#ifdef FW_APP_RELOCATED
                   |0x200UL /* Software entry to installed USB bootloader. */
#endif
        );
        Wire_Put32(out+4,VOLTAGE_MIN_UV);Wire_Put32(out+8,VOLTAGE_MAX_UV);Wire_Put32(out+12,VOLTAGE_STEP_UV);
        static const uint32_t full[]={400000,4000000,40000000,400000000};for(uint32_t i=0;i<4;++i){Wire_Put32(out+16+4U*i,full[i]);}
        Wire_Put16(out+32,1024);Wire_Put16(out+34,128);Wire_Put32(out+36,FAST_PERIOD_US);Wire_Put32(out+40,1);
        out[44]=12;out[45]=16;out[46]=3;Wire_Put32(out+48,10000);Wire_Put32(out+52,FAST_CONFIG_ID);Wire_Put32(out+56,ADS_CONFIG_ID);*len=60;return RES_OK;
    }
    case 0x0003:case 0x0301:if(n){return RES_LENGTH;}Protocol_Summary(out);*len=120;return RES_OK;
    case 0x0004:if(n){return RES_LENGTH;}Wire_Put64(out,Board_TimeUs());*len=8;return RES_OK;
    case 0x0005:if(n!=8U){return RES_LENGTH;}memcpy(out,p,8);Wire_Put64(out+8,Board_TimeUs());Wire_Put64(out+16,Board_TimeUs());*len=24;return RES_OK;
    case 0x0701: {
        if(n!=4U){return RES_LENGTH;}
        uint16_t r=Power_TraceRead(Wire_Get32(p),out);if(!r){*len=40;}return r;
    }
    case 0x0702:
        if(n!=8U){return RES_LENGTH;}if(!remote()){return RES_NOT_REMOTE;}
        return Power_StartRule(Wire_Get32(p),Wire_Get32(p+4));
    case 0x0703:
        if(n){return RES_LENGTH;}Power_RuleResult(out);*len=32;return RES_OK;
    case 0x0704:
        if(n!=4U){return RES_LENGTH;}if(!remote()){return RES_NOT_REMOTE;}
        return Power_LowerVoltage(Wire_Get32(p));
    case 0x0100:if(n){return RES_LENGTH;}config(out);*len=32;return RES_OK;
    case 0x0101:
        if(n){return RES_LENGTH;}g_device.owner=OWNER_REMOTE;g_device.lease_deadline_ms=uptime_ms+3000U;control_event(0);Ui_Invalidate();Wire_Put32(out,3000);*len=4;return RES_OK;
    case 0x0102:
        if(n){return RES_LENGTH;}if(remote()){Power_Stop(0);g_device.owner=OWNER_LOCAL;Calibration_Abort();control_event(1);}Ui_Invalidate();return RES_OK;
    case 0x0103: {
        if(n!=4U){return RES_LENGTH;}if(!remote()){return RES_NOT_REMOTE;}
        uint16_t r=Power_SetVoltage(Wire_Get32(p));if(r){return r;}Wire_Put32(out,g_device.config_rev);Wire_Put32(out+4,g_device.setpoint_uV);*len=8;return RES_OK;
    }
    case 0x0104: {
        if(n!=4U){return RES_LENGTH;}if(p[0]>1U || !zero_reserved(p+1,3)){return RES_PARAM;}if(p[0] && !remote()){return RES_NOT_REMOTE;}
        uint16_t r=Power_Request(p[0]!=0);if(r){return r;}out[0]=g_device.output;memset(out+1,0,3);Wire_Put64(out+4,Board_TimeUs());*len=12;return RES_OK;
    }
    case 0x0105: {
        if(n!=4U){return RES_LENGTH;}if(!remote()){return RES_NOT_REMOTE;}if(Wire_Get16(p+2)){return RES_PARAM;}
        uint16_t r=Range_Set(p[0],p[1]);if(r){return r;}Wire_Put32(out,g_device.config_rev);out[4]=p[0];out[5]=p[1];Wire_Put16(out+6,0);*len=8;return RES_OK;
    }
    case 0x0106:if(n){return RES_LENGTH;}if(!remote()){return RES_NOT_REMOTE;}return Power_ClearFault();
    case 0x0107:
        if(n!=4U){return RES_LENGTH;}if(!remote()){return RES_NOT_REMOTE;}if(p[0]>1U || !zero_reserved(p+1,3)){return RES_PARAM;}
        Power_SetCorrection(p[0]!=0);
        Wire_Put32(out,g_device.config_rev);out[4]=p[0];memset(out+5,0,3);*len=8;return RES_OK;
    case 0x0201: {
        if(n!=8U){return RES_LENGTH;}uint8_t id=p[0],source=p[1];uint16_t batch=Wire_Get16(p+2);uint32_t period=Wire_Get32(p+4);
        if(id<1U || id>3U || !batch){return RES_PARAM;}
        if((id==1U && (source!=1U || batch>128U)) || (id==2U && (source<1U || source>2U || batch>16U)) || (id==3U && (source!=0U || batch!=1U))){return RES_PARAM;}
        if((id==1U && period!=FAST_PERIOD_US) || (id==2U && (period<1000U || period>10000000UL)) || (id==3U && (period<100000UL || period>10000000UL))){return RES_UNSUPPORTED;}
        uint32_t effective_batch=id==1U?(batch<20U?batch:20U):1U;
        uint32_t bytes=id==1U?52U+6U*effective_batch:id==2U?68U:140U;
        uint32_t rate=(uint32_t)(((uint64_t)bytes*1000000ULL+period*effective_batch-1U)/(period*effective_batch));
        uint32_t total=rate;for(uint32_t i=0;i<3U;++i){if(i!=id-1U && streams[i].enabled){total+=streams[i].wire_rate;}}
        if(total>TX_BUDGET){return RES_BANDWIDTH;}
        stream_t *s=&streams[id-1U];memset(s,0,sizeof(*s));s->enabled=1;s->source=source;s->batch_max=batch;s->period_us=period;s->wire_rate=rate;
        if(id==1U){raw_count=0;}if(id==2U){meas_count=0;meas_dropped=0;}
        memcpy(out,p,8);Wire_Put32(out+8,g_device.config_rev);Wire_Put32(out+12,rate);*len=16;return RES_OK;
    }
    case 0x0202:
        if(n!=1U){return RES_LENGTH;}if(p[0]>3U){return RES_PARAM;}
        for(uint32_t i=0;i<3U;++i){if(!p[0] || p[0]==i+1U){streams[i].enabled=0;}}
        if(!p[0] || p[0]==1U){raw_count=0;}if(!p[0] || p[0]==2U){meas_count=0;}
        out[0]=Protocol_StreamMask();*len=1;return RES_OK;
    case 0x0302:
        if(n){return RES_LENGTH;}if(!remote()){return RES_NOT_REMOTE;}App_ResetCounters();
        Wire_Put32(out,g_device.counters.epoch);Wire_Put64(out+4,g_device.counters.reset_us);Wire_Put64(out+12,g_device.counters.reset_index);*len=20;return RES_OK;
    case 0x0401:case 0x0402:
        if(n!=(op==0x0401U?0U:1U)){return RES_LENGTH;}
        if(op==0x0402U){if(!remote()){return RES_NOT_REMOTE;}if(p[0]>5U){return RES_PARAM;}if(p[0]==5U && !g_device.fault_flags){return RES_STATE;}Ui_SetPage(p[0]);}
        out[0]=g_device.page;out[1]=(uint8_t)(g_device.backlight*100U/16U);Wire_Put16(out+2,3);*len=4;return RES_OK;
    case 0x0501: {
        if(n!=1U){return RES_LENGTH;}if(p[0]>1U){return RES_PARAM;}const uint8_t *b=Calibration_Get(p[0]!=0U);if(!b){return RES_STATE;}memcpy(out,b,CAL_SIZE);*len=CAL_SIZE;return RES_OK;
    }
    case 0x0502:case 0x0503:case 0x0504:case 0x0505: {
        uint16_t expected=op==0x0503U?CAL_SIZE:op==0x0504U?8U:0U;if(n!=expected){return RES_LENGTH;}
        if(!remote()){return RES_NOT_REMOTE;}if(g_device.output!=OUTPUT_OFF || Protocol_StreamMask()){return RES_STATE;}
        uint16_t r;
        if(op==0x0502U){r=Calibration_Begin();if(!r){Wire_Put32(out,Calibration_Revision());*len=4;}}
        else if(op==0x0503U){r=Calibration_Stage(p);if(!r){Wire_Put32(out,Wire_Crc32(Calibration_Get(true),CAL_SIZE));*len=4;}}
        else if(op==0x0504U){r=Calibration_Commit(Wire_Get32(p),Wire_Get32(p+4));if(!r){Wire_Put32(out,Calibration_Revision());Wire_Put32(out+4,Calibration_Crc());*len=8;Protocol_Event(0x9006);Ui_Invalidate();}}
        else{Calibration_Abort();r=RES_OK;}return r;
    }
#ifdef FW_APP_RELOCATED
    case 0x0601:
        if(n!=4U){return RES_LENGTH;}if(Wire_Get32(p)!=0x42524C51UL){return RES_PARAM;}
        if(!remote()){return RES_NOT_REMOTE;}
        if(g_device.output!=OUTPUT_OFF || Protocol_StreamMask() || Calibration_Staged()){return RES_STATE;}
        Power_Stop(0);boot_pending=true;boot_deadline=uptime_ms+150U;return RES_OK;
#endif
    default:return RES_UNSUPPORTED;
    }
}
static void hello(const uint8_t *request,uint16_t length)
{
    if(length!=26U || Wire_Get16(request+8)!=0U || Wire_Get32(request+4)!=0U){++g_diag.usb_rx_errors;return;}
    const uint8_t *p=request+16;uint32_t nonce=Wire_Get32(p);
    if(!nonce || p[4]>1U || p[5]<1U || p[4]>p[5] || Wire_Get16(p+6)){++g_diag.usb_rx_errors;return;}
    if(session!=nonce){
        if(g_device.owner==OWNER_REMOTE){Power_Stop(0);g_device.owner=OWNER_LOCAL;}
        memset(streams,0,sizeof(streams));raw_count=meas_count=0;Calibration_Abort();cache_valid=false;expected_seq=1;
        event_head=event_tail=event_count=0;g_diag.tx_dropped_frames=0;session=nonce;
        acq_baseline=acq_reported=g_diag.acq_gap_count;lost_reported=g_diag.acq_lost_samples;
    }
    uint8_t out[32];Board_GetUid(out);out[12]=FW_MAJOR;out[13]=FW_MINOR;out[14]=FW_PATCH;out[15]=1;
    Wire_Put64(out+16,Board_TimeUs());Wire_Put32(out+24,Calibration_Revision());Wire_Put32(out+28,g_device.config_rev);queue_response(1,0,RES_OK,out,32);
}
static void received(uint16_t length)
{
    if(length<18U || decoded[0]!=1U || decoded[1]!=1U || Wire_Get16(decoded+10) || Wire_Get16(decoded+14) ||
       Wire_Get16(decoded+12)>CONTROL_MAX || length!=18U+Wire_Get16(decoded+12) ||
       Wire_Get16(decoded+length-2U)!=Wire_Crc16(decoded,length-2U)){++g_diag.usb_rx_errors;return;}
    ++g_diag.usb_rx_frames;uint16_t op=Wire_Get16(decoded+2),seq=Wire_Get16(decoded+8);
    if(op==1U){hello(decoded,length);return;}
    uint8_t out[256];uint16_t n=0,status=RES_OK;
    if(!session || Wire_Get32(decoded+4)!=session){status=RES_SESSION;}
    else if(cache_valid && seq==last_seq){
        if(length==last_request_len && memcmp(decoded,last_request,length)==0){
            g_device.lease_deadline_ms=uptime_ms+3000U;
            queue_response(op,seq,Wire_Get16(last_response+10),last_response+16,(uint16_t)(last_response_len-18U));return;
        }status=RES_CONFLICT;
    } else if(seq!=expected_seq || !seq){status=RES_SEQ;}
    else if(response_count>=1U && !(op==0x0104U && Wire_Get16(decoded+12)==4U && decoded[16]==0U)){status=RES_BUSY;}
    else {
        g_device.lease_deadline_ms=uptime_ms+3000U;
        status=dispatch(op,decoded+16,Wire_Get16(decoded+12),out,&n);
    }
    if(status){Wire_Put16(out,0);Wire_Put16(out+2,0xFFFF);n=4;}
    if(status!=RES_SESSION && status!=RES_CONFLICT && status!=RES_SEQ && status!=RES_BUSY){
        memcpy(last_request,decoded,length);last_request_len=length;last_seq=seq;cache_valid=true;
        memset(last_response,0,16);Wire_Put16(last_response+10,status);memcpy(last_response+16,out,n);last_response_len=(uint16_t)(18U+n);
        expected_seq=seq==65535U?1U:(uint16_t)(seq+1U);
    }
    queue_response(op,seq,status,out,n);
}
void Protocol_Feed(const uint8_t *data,uint32_t len)
{
    for(uint32_t i=0;i<len;++i){uint8_t c=data[i];
        if(c==0U){if(!rx_overflow && rx_used){uint32_t n=Wire_CobsDecode(rx,rx_used,decoded,sizeof(decoded));if(n){received((uint16_t)n);}else{++g_diag.usb_rx_errors;}}rx_used=0;rx_overflow=false;}
        else if(!rx_overflow){if(rx_used>=sizeof(rx)-1U){rx_overflow=true;++g_diag.usb_rx_errors;rx_used=0;}else{rx[rx_used++]=c;}}
    }
}
static void drop_raw(void)
{
    if(raw_count){++g_diag.tx_dropped_frames;gap_event(1,raw_count,raw_first_index);raw_count=0;}
}
void Protocol_OnFast(const fast_sample_t *s)
{
    stream_t *stream=&streams[0];if(!stream->enabled){return;}
    if(raw_count && (s->index!=raw_last_index+1U || raw_config!=g_device.config_rev || raw_cal!=Calibration_Revision() || raw_count>=stream->batch_max)){drop_raw();}
    if(!raw_count){raw_first_index=s->index;raw_first_time=s->t_us;raw_config=g_device.config_rev;raw_cal=Calibration_Revision();raw_started=s->t_us;}
    uint8_t *p=raw_batch+32U+raw_count*6U;Wire_Put16(p,s->raw_i);Wire_Put16(p+2,s->raw_v);p[4]=s->range;p[5]=s->quality;
    ++raw_count;raw_last_index=s->index;
}
void Protocol_OnMeasurement(const measurement_t *m)
{
    stream_t *s=&streams[1];if(!s->enabled || m->source!=s->source || m->i_time_us-s->last_us<s->period_us){return;}
    s->last_us=m->i_time_us;
    if(meas_count && (meas_config!=g_device.config_rev || meas_cal!=Calibration_Revision() || meas_count>=s->batch_max)){
        meas_dropped+=meas_count;++g_diag.tx_dropped_frames;gap_event(2,meas_count,UINT64_MAX);meas_count=0;
    }
    if(!meas_count){meas_config=g_device.config_rev;meas_cal=Calibration_Revision();}
    uint8_t *p=meas_batch+16U+meas_count*32U;Wire_Put64(p,m->i_time_us);Wire_Put64(p+8,m->v_time_us);
    Wire_Put32(p+16,(uint32_t)m->current_nA);Wire_Put32(p+20,m->voltage_uV);Wire_Put16(p+24,(uint16_t)m->raw_i);
    Wire_Put16(p+26,(uint16_t)m->raw_v);p[28]=m->range;p[29]=m->source;Wire_Put16(p+30,m->quality);++meas_count;
}
void Protocol_Task(void)
{
#ifdef FW_APP_RELOCATED
    /* Give the normal protocol acknowledgement time to leave USB. Closing
     * the host port must not cancel an already acknowledged reset request. */
    if(boot_pending && (int32_t)(uptime_ms-boot_deadline)>=0){
        boot_pending=false;Board_EnterBootloader();
#ifdef FW_HOST_TEST
        return;
#endif
    }
#endif
    if(session && acq_reported!=g_diag.acq_gap_count){
        uint8_t p[32]={0};uint32_t lost=g_diag.acq_lost_samples-lost_reported;
        Wire_Put16(p+2,2);Wire_Put64(p+8,UINT64_MAX);Wire_Put32(p+16,lost?lost:UINT32_MAX);Wire_Put64(p+24,Board_TimeUs());
        queue_event(0x9004,p,32);acq_reported=g_diag.acq_gap_count;lost_reported=g_diag.acq_lost_samples;
    }
    if(g_device.owner==OWNER_REMOTE && (int32_t)(uptime_ms-g_device.lease_deadline_ms)>=0){
        Power_Stop(FAULT_REMOTE);g_device.owner=OWNER_LOCAL;Calibration_Abort();memset(streams,0,sizeof(streams));raw_count=meas_count=0;control_event(3);Ui_Invalidate();
    }
    if(!Usb_Ready()){return;}
    if(tx_position<tx_length){tx_position=(uint16_t)(tx_position+Usb_Write(tx+tx_position,(uint32_t)(tx_length-tx_position)));return;}
    if(tx_length){++g_diag.usb_tx_frames;tx_length=tx_position=0;}
    if(response_count){response_t *r=&responses[response_tail];memcpy(tx,r->bytes,r->length);tx_length=r->length;response_tail=(uint8_t)((response_tail+1U)%2U);--response_count;}
    else if(event_count){
        event_t *e=&events[event_tail];uint8_t snapshot[120];const uint8_t *p=e->bytes;uint16_t n=e->length;
        if(!n){Protocol_Summary(snapshot);p=snapshot;n=120;}
        tx_length=build_frame(tx,4,e->opcode,event_seq++,0,p,n);event_tail=(uint8_t)((event_tail+1U)%8U);--event_count;
    } else if(streams[2].enabled && Board_TimeUs()-streams[2].last_us>=streams[2].period_us){
        uint8_t p[120];Protocol_Summary(p);streams[2].last_us=Board_TimeUs();tx_length=build_frame(tx,3,0x8003,streams[2].seq++,0,p,120);
    } else if(streams[1].enabled && meas_count){
        Wire_Put16(meas_batch,2);Wire_Put16(meas_batch+2,meas_count);Wire_Put32(meas_batch+4,meas_config);Wire_Put32(meas_batch+8,meas_cal);Wire_Put32(meas_batch+12,meas_dropped);
        tx_length=build_frame(tx,3,0x8002,streams[1].seq++,0,meas_batch,(uint16_t)(16U+32U*meas_count));meas_count=0;meas_dropped=0;
    } else if(streams[0].enabled && raw_count && (raw_count>=streams[0].batch_max || Board_TimeUs()-raw_started>=20000ULL)){
        Wire_Put16(raw_batch,1);Wire_Put16(raw_batch+2,raw_count);Wire_Put32(raw_batch+4,raw_config);Wire_Put32(raw_batch+8,raw_cal);
        Wire_Put64(raw_batch+12,raw_first_index);Wire_Put64(raw_batch+20,raw_first_time);Wire_Put32(raw_batch+28,FAST_PERIOD_US);
        tx_length=build_frame(tx,3,0x8001,streams[0].seq++,0,raw_batch,(uint16_t)(32U+6U*raw_count));raw_count=0;
    }
    if(tx_length){tx_position=(uint16_t)Usb_Write(tx,tx_length);}
}
