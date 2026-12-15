/* Stripe renderer: 640-byte pixel buffer, no 150KB framebuffer. */
#include "board.h"
#include "font.h"
#include <string.h>
#include <stdio.h>
#define RGB(r,g,b) ((uint16_t)((((r)>>3)<<11)|(((g)>>2)<<5)|((b)>>3)))
#define BG RGB(8,20,22)
#define PANEL RGB(17,40,41)
#define CYAN RGB(104,237,193)
#define BLUE RGB(116,174,239)
#define TEXT RGB(231,237,242)
#define MUTED RGB(125,157,155)
#define AMBER RGB(241,188,107)
#define RED RGB(250,122,131)
#define GRID RGB(38,67,65)
static uint16_t pixels[320];
static uint16_t line_y;
static bool dirty, drawing, first_frame, sleeping, fault_dismissed, wave_paused;
static bool engineering_ui, view_engineering;
#if FW_UI_ENGLISH
#define UI(zh, en) (en)
#else
#define UI(zh, en) (zh)
#endif
static uint8_t mode_ui, selection;
static uint32_t draft, last_action, last_frame, message_until;
#define TREND_BUCKETS 100U
#define RECENT_BUCKETS 10U
#define TREND_PERIOD_US 100000ULL
#define TREND_GAP 1U
/* Display-only statistics. Never feed nominal previews into metrology counters. */
typedef struct {
    int64_t sum;
    int32_t minimum, maximum;
    uint16_t count;
    uint8_t flags, range;
    int32_t average;
} trend_bucket_t;
typedef struct {
    int64_t sum;
    int32_t minimum, maximum, average;
    uint32_t count;
    uint16_t slots;
    uint8_t range;
} trend_window_t;
static trend_bucket_t history[TREND_BUCKETS], bucket;
typedef struct {
    int64_t sum, peak;
    uint16_t count;
} power_bucket_t;
/* The shorter power ring follows the current ring's bucket boundaries. */
static power_bucket_t power_history[RECENT_BUCKETS], power_bucket;
static uint64_t power_run_started_us, last_power_sample_us;
static uint16_t history_count, history_next;
static uint64_t bucket_id, last_sample_us;
static uint32_t trend_revision;
static uint8_t trend_range;
static bool trend_seen, wave_cache_valid, view_wave_paused, wave_fresh;
/* Cache pixel positions once per frame; keep the stripe renderer's small buffer. */
static int16_t wave_y_min[TREND_BUCKETS], wave_y_max[TREND_BUCKETS], wave_y_mean[TREND_BUCKETS];
static uint8_t wave_break[TREND_BUCKETS];
static int16_t wave_zero_y;
static int32_t wave_lower, wave_upper;
static uint32_t wave_unit;
static uint32_t wave_scale;
static char wave_top_label[16], wave_mid_label[16], wave_bottom_label[16];
static char wave_average[24], wave_peak[24], wave_unit_text[8];
static const char *message;
static device_t view;
static uint8_t view_mode, view_selection;
static uint32_t view_draft,view_uptime_seconds;
static uint32_t last_fault_flags;
static const char *view_message;
static char main_number[24], main_unit[16], voltage_number[24], power_number[24], charge_number[24], energy_number[24];
static const char *recent_status;
static char average_number[24], peak_number[24], target_number[24];
static char average_power[24], peak_power[24];
/* Display-only ADS moving mean, fed once per conversion, on every page.
 * 32 slots cover 0.7 seconds at the configured ~27 current conversions/s. */
static bool display_filter_valid;
static int32_t display_current_nA;
static uint64_t display_filter_time_us;
static uint8_t display_filter_range, display_filter_output, display_filter_count, display_filter_next;
static uint32_t display_filter_revision, display_filter_config;
static int32_t display_values[32];
static uint32_t display_times[32];
#define DISPLAY_WINDOW_US 700000UL
static const char *page_name(void)
{
    switch(view.page) {
        case PAGE_WAVE:return UI("电流趋势","Current trend");
        case PAGE_STATS:return UI("累计统计","Session totals");
        case PAGE_POWER:return UI("供电设置","Output settings");
        case PAGE_SYSTEM:return view_engineering?UI("高级设置","Advanced"):UI("系统设置","Settings");
        case PAGE_FAULT:return UI("保护告警","Protection");
        default:return UI("实时测量","Measurements");
    }
}
static const char *const range_names[]={"400uA","4mA","40mA","400mA","AUTO"};
#if !FW_UI_ENGLISH
static uint32_t utf8_next(const char **text)
{
    const uint8_t *p=(const uint8_t *)*text; uint32_t c=*p++;
    if (c>=0xE0U && c<0xF0U) { c=((c&15U)<<12)|((p[0]&63U)<<6)|(p[1]&63U); p+=2; }
    else if (c>=0xC0U && c<0xE0U) { c=((c&31U)<<6)|(p[0]&63U); ++p; }
    *text=(const char *)p; return c;
}
static const ui_glyph_t *glyph(uint32_t cp)
{
    uint32_t lo=0,hi=ui_font_count;
    while(lo<hi) { uint32_t mid=(lo+hi)/2U; if(ui_font[mid].codepoint<cp) {lo=mid+1U;} else {hi=mid;} }
    return (lo<ui_font_count && ui_font[lo].codepoint==cp)?&ui_font[lo]:NULL;
}
#endif
static const ui_big_glyph_t *big_glyph(uint32_t cp)
{
    uint32_t lo=0,hi=ui_big_font_count;
    while(lo<hi) { uint32_t mid=(lo+hi)/2U; if(ui_big_font[mid].codepoint<cp) {lo=mid+1U;} else {hi=mid;} }
    return (lo<ui_big_font_count && ui_big_font[lo].codepoint==cp)?&ui_big_font[lo]:NULL;
}
static void text(int x,int top,const char *s,uint16_t color,uint32_t scale)
{
    if (!s || line_y<top || line_y>=top+(int)(16U*scale)) { return; }
    uint32_t row=((uint32_t)line_y-(uint32_t)top)/scale;
    while(*s && x<320) {
#if FW_UI_ENGLISH
        uint32_t cp=(uint8_t)*s++;
        const ui_glyph_t *g=NULL;
#else
        uint32_t cp=utf8_next(&s);
        const ui_glyph_t *g=cp>=128U?glyph(cp):NULL;
#endif
        const ui_big_glyph_t *large=scale==2U?big_glyph(cp):NULL;
        bool ascii=cp>=32U && cp<=126U;
        uint32_t width=large || g?16U:8U;
        uint32_t glyph_row=large?(uint32_t)line_y-(uint32_t)top:row;
        uint16_t bits=large?large->rows[glyph_row]:g?g->rows[row]:
                      ascii?(uint16_t)(ui_ascii_font[cp-32U][row]<<8):0U;
        for(uint32_t col=0;col<width;++col) {
            if (bits&(0x8000U>>col)) {
                if(large) {int at=x+(int)col;if(at>=0 && at<320){pixels[at]=color;}}
                else {for(uint32_t k=0;k<scale;++k) { int at=x+(int)(col*scale+k); if(at>=0 && at<320) {pixels[at]=color;} }}
            }
        }
        x+=(int)(width*(large?1U:scale));
    }
}
static void rect(int x,int y,int w,int h,uint16_t color)
{
    if((int)line_y<y || (int)line_y>=y+h) {return;}
    for(int i=x<0?0:x;i<x+w && i<320;++i) { pixels[i]=color; }
}
static void fmt_fixed(char *dst,size_t size,int64_t milli,const char *unit)
{
    uint64_t magnitude=milli<0?(uint64_t)(-milli):(uint64_t)milli;
    (void)snprintf(dst,size,"%s%lu.%03lu%s",milli<0?"-":"",(unsigned long)(magnitude/1000U),(unsigned long)(magnitude%1000U),unit);
}
static uint64_t magnitude(int64_t value)
{
    return value<0?(uint64_t)(-(value+1))+1U:(uint64_t)value;
}
static bool fmt_reading(char *dst,size_t size,int64_t value,const char *micro,const char *milli)
{
    uint64_t n=magnitude(value);
    bool use_milli=n>=999950U;
    uint32_t step=use_milli?100000U:100U;
    uint32_t tenths=(uint32_t)((n+step/2U)/step);
    (void)snprintf(dst,size,"%s%lu.%lu%s",value<0 && tenths?"-":"",
                   (unsigned long)(tenths/10U),(unsigned long)(tenths%10U),use_milli?milli:micro);
    return use_milli;
}
static void push_display_current(const preview_t *p,uint64_t now)
{
    if(p->source!=2U){return;}
    if(!p->i_ready) {
        display_filter_count=0;
        return;
    }
    if(!display_filter_valid || p->range!=display_filter_range ||
       g_device.output!=display_filter_output || Calibration_Revision()!=display_filter_revision ||
       g_device.config_rev!=display_filter_config || now<display_filter_time_us ||
       now-display_filter_time_us>=DISPLAY_WINDOW_US) {
        display_filter_count=0;
    }
    if(display_filter_count && now==display_filter_time_us){return;}
    while(display_filter_count && (uint32_t)now-display_times[(display_filter_next+32U-display_filter_count)%32U]>=DISPLAY_WINDOW_US){--display_filter_count;}
    display_values[display_filter_next]=p->current_nA;
    display_times[display_filter_next]=(uint32_t)now;
    display_filter_next=(uint8_t)((display_filter_next+1U)%32U);
    if(display_filter_count<32U){++display_filter_count;}
    int64_t sum=0;
    for(uint32_t i=0;i<display_filter_count;++i){sum+=display_values[(display_filter_next+31U-i)%32U];}
    display_current_nA=(int32_t)(sum/display_filter_count);
    display_filter_valid=true;
    display_filter_time_us=now;
    display_filter_range=p->range;
    display_filter_output=g_device.output;
    display_filter_revision=Calibration_Revision();
    display_filter_config=g_device.config_rev;
}
void Ui_OnPrecision(const measurement_t *m)
{
    preview_t p;Calibration_Preview(m,Board_TimeUs(),&p);
    push_display_current(&p,m->i_time_us);
}
static int32_t peak_current(const trend_window_t *w)
{
    return magnitude(w->minimum)>magnitude(w->maximum)?w->minimum:w->maximum;
}
static uint32_t trend_shift(uint64_t now)
{
    uint64_t wall_id=now/TREND_PERIOD_US;
    if(!trend_seen || wall_id<bucket_id){return TREND_BUCKETS;}
    uint64_t shift=wall_id-bucket_id;
    return shift>=TREND_BUCKETS?TREND_BUCKETS:(uint32_t)shift;
}
static const trend_bucket_t *recent_bucket(uint32_t age,uint32_t shift)
{
    if(!trend_seen){return NULL;}
    if(age<shift || age-shift>=history_count){return NULL;}
    return &history[(history_next+TREND_BUCKETS-1U-(age-shift))%TREND_BUCKETS];
}
static void trend_window(uint32_t slots,uint64_t now,trend_window_t *out)
{
    memset(out,0,sizeof(*out));
    uint32_t shift=trend_shift(now);
    for(uint32_t age=0;age<slots;++age) {
        const trend_bucket_t *b=recent_bucket(age,shift);
        if(!b){continue;}++out->slots;
        if(!b->count){continue;}
        if(!out->count || b->minimum<out->minimum){out->minimum=b->minimum;}
        if(!out->count || b->maximum>out->maximum){out->maximum=b->maximum;}
        if(b->range>out->range){out->range=b->range;}
        out->sum+=b->sum;out->count+=b->count;
    }
    if(out->count){out->average=(int32_t)(out->sum/(int64_t)out->count);}
}
static void recent_power_window(uint64_t now)
{
    int64_t sum=0,peak=0;
    uint32_t count=0,shift=trend_shift(now);
    for(uint32_t age=shift;age<RECENT_BUCKETS && age-shift<history_count;++age) {
        uint32_t index=(history_next+TREND_BUCKETS-1U-(age-shift))%RECENT_BUCKETS;
        const power_bucket_t *b=&power_history[index];
        sum+=b->sum;count+=b->count;
        if(magnitude(b->peak)>magnitude(peak)){peak=b->peak;}
    }
    if(count) {
        fmt_reading(average_power,sizeof(average_power),sum/(int64_t)count," uW"," mW");
        fmt_reading(peak_power,sizeof(peak_power),peak," uW"," mW");
        if(count<1000U){recent_status=UI("有缺口","Gaps");}
    }
}
static uint32_t nice_limit(uint64_t value)
{
    uint32_t decade=1;
    while((uint64_t)decade*10U<value){decade*=10U;}
    if(value<=decade){return decade;}
    if(value<=(uint64_t)decade*2U){return decade*2U;}
    if(value<=(uint64_t)decade*5U){return decade*5U;}
    return decade*10U;
}
static void fmt_axis(char *dst,size_t size,int64_t value)
{
    uint64_t n=magnitude(value);uint32_t decimals=n<wave_unit?3U:n<(uint64_t)wave_unit*10U?2U:n<(uint64_t)wave_unit*100U?1U:0U;
    uint32_t scale=decimals==3U?1000U:decimals==2U?100U:decimals==1U?10U:1U;
    uint64_t rounded=(n*scale+wave_unit/2U)/wave_unit;
    if(!decimals){(void)snprintf(dst,size,"%s%lu",value<0 && rounded?"-":"",(unsigned long)rounded);}
    else{(void)snprintf(dst,size,"%s%lu.%0*lu",value<0 && rounded?"-":"",(unsigned long)(rounded/scale),(int)decimals,(unsigned long)(rounded%scale));}
    if(strchr(dst,'.')) {
        size_t end=strlen(dst);while(end && dst[end-1U]=='0'){dst[--end]='\0';}
        if(end && dst[end-1U]=='.'){dst[end-1U]='\0';}
    }
}
static int16_t trend_y(int64_t value)
{
    int64_t y=155-(int64_t)(((uint64_t)(value-wave_lower)*wave_scale)>>32);
    return (int16_t)(y<64?64:y>155?155:y);
}
static void prepare_trend(uint64_t now)
{
    trend_window_t w;trend_window(TREND_BUCKETS,now,&w);
    wave_fresh=trend_seen && now>=last_sample_us && now-last_sample_us<=view.stale_us;
    static const uint32_t floors[4]={10000U,100000U,1000000U,10000000U};
    uint8_t range=w.count?w.range:view.range;
    uint32_t floor=floors[range<=3U?range:3U];
    uint64_t high=w.maximum>0?(uint64_t)w.maximum:0U;
    uint64_t low=w.minimum<0?magnitude(w.minimum):0U;
    high+=high/10U;low+=low/10U;
    wave_upper=(int32_t)nice_limit(high<floor?floor:high);
    wave_lower=low?-(int32_t)nice_limit(low<floor?floor:low):0;
    wave_scale=(uint32_t)((91ULL<<32)/(uint64_t)((int64_t)wave_upper-wave_lower));
    wave_unit=magnitude(wave_lower)>(uint64_t)wave_upper?(magnitude(wave_lower)>=1000000ULL?1000000U:1000U):(wave_upper>=1000000L?1000000U:1000U);
    strcpy(wave_unit_text,wave_unit==1000U?"uA":"mA");
    fmt_axis(wave_top_label,sizeof(wave_top_label),wave_upper);
    fmt_axis(wave_mid_label,sizeof(wave_mid_label),((int64_t)wave_upper+wave_lower)/2);
    fmt_axis(wave_bottom_label,sizeof(wave_bottom_label),wave_lower);
    wave_zero_y=trend_y(0);
    if(w.count){
        fmt_reading(wave_average,sizeof(wave_average),w.average," uA"," mA");
        fmt_reading(wave_peak,sizeof(wave_peak),peak_current(&w)," uA"," mA");
    }
    else{strcpy(wave_average,"---");strcpy(wave_peak,"---");}
    uint32_t shift=trend_shift(now);
    for(uint32_t i=0;i<TREND_BUCKETS;++i) {
        const trend_bucket_t *b=recent_bucket(TREND_BUCKETS-1U-i,shift);
        wave_y_min[i]=wave_y_max[i]=wave_y_mean[i]=-1;wave_break[i]=TREND_GAP;
        if(!b || !b->count){continue;}
        wave_y_min[i]=trend_y(b->minimum);wave_y_max[i]=trend_y(b->maximum);
        wave_y_mean[i]=trend_y(b->average);wave_break[i]=b->flags;
    }
    wave_cache_valid=true;
}
static void prepare_view(void)
{
    view=g_device; view_mode=mode_ui; view_selection=selection; view_draft=draft;view_uptime_seconds=uptime_ms/1000U;
    view_engineering=engineering_ui;
    view_wave_paused=wave_paused;
    view_message=(message && (int32_t)(uptime_ms-message_until)<0)?message:NULL;
    uint64_t now=Board_TimeUs();
    if(view.page==PAGE_LIVE) {
        preview_t reading;
        Calibration_Preview(&view.precision,now,&reading);
        const bool on=view.output==OUTPUT_ON;
        const bool clipped=on && ((view.precision.range==view.range && (view.precision.quality&Q_I_CLIPPED)) ||
                                  (view.range_mode && view.range!=view.manual_range));
        const bool held=on && !clipped && !reading.i_ready && display_filter_valid &&
                        display_filter_output==view.output && display_filter_range==view.range &&
                        display_filter_revision==Calibration_Revision() &&
                        display_filter_config==view.config_rev && now>=display_filter_time_us &&
                        now-display_filter_time_us<DISPLAY_WINDOW_US;
        preview_t shown=reading;
        shown.i_ready=on && !clipped && (reading.i_ready || held);
        if(shown.i_ready && display_filter_valid && display_filter_count &&
           display_filter_output==view.output && display_filter_range==view.range &&
           display_filter_revision==Calibration_Revision() && display_filter_config==view.config_rev) {
            shown.current_nA=display_current_nA;
        } else if(held) {shown.current_nA=display_current_nA;shown.range=view.range;}
        if(shown.i_ready) {
            bool milli=fmt_reading(main_number,sizeof(main_number),shown.current_nA,"","");
            strcpy(main_unit,milli?"mA":"uA");
        } else {
            strcpy(main_number,clipped?"OL":"---");
            main_unit[0]='\0';
        }
        fmt_fixed(target_number,sizeof(target_number),view.setpoint_uV/1000U," V");
        preview_t voltage_reading=reading;
        if(!voltage_reading.v_ready){Calibration_Preview(&view.fast,now,&voltage_reading);}
        if(voltage_reading.v_ready){fmt_fixed(voltage_number,sizeof(voltage_number),voltage_reading.voltage_uV/1000U," V");}
        else{strcpy(voltage_number,"--- V");}
        trend_window_t recent;trend_window(RECENT_BUCKETS,now,&recent);
        bool fresh=trend_seen && now>=last_sample_us && now-last_sample_us<=view.stale_us;
        if(recent.slots==RECENT_BUCKETS && recent.count && fresh) {
            fmt_reading(average_number,sizeof(average_number),recent.average," uA"," mA");
            fmt_reading(peak_number,sizeof(peak_number),peak_current(&recent)," uA"," mA");
            recent_status=recent.count>=1000U?NULL:UI("有缺口","Gaps");
        } else {
            strcpy(average_number,"---");strcpy(peak_number,"---");
            recent_status=recent.slots<RECENT_BUCKETS && fresh?UI("采集中","Wait"):UI("无数据","None");
        }
        strcpy(average_power,"---");strcpy(peak_power,"---");
        if(on && !clipped && recent.slots==RECENT_BUCKETS && view.on_at_us==power_run_started_us && now>=view.on_at_us &&
           now-view.on_at_us>=RECENT_BUCKETS*TREND_PERIOD_US && last_power_sample_us &&
           now>=last_power_sample_us && now-last_power_sample_us<=view.stale_us) {
            recent_power_window(now);
        }
        if(on && !clipped && reading.i_ready && reading.v_ready) {
            int64_t nw=(int64_t)reading.current_nA*reading.voltage_uV/1000000LL;
            fmt_reading(power_number,sizeof(power_number),nw," uW"," mW");
        } else {strcpy(power_number,"---");}
    } else if(view.page==PAGE_STATS) {
        if(Calibration_IsValid()) {
            fmt_fixed(charge_number,sizeof(charge_number),view.counters.charge_nC/3600LL,"");
            fmt_fixed(energy_number,sizeof(energy_number),view.counters.energy_nJ/3600000LL,"");
        } else {strcpy(charge_number,"---");strcpy(energy_number,"---");}
    }
    if(view.page==PAGE_WAVE && (!wave_paused || !wave_cache_valid)){prepare_trend(now);}
}
static const char *state_name(void)
{
    switch(view.output) {
        case OUTPUT_ON:return UI("输出开启","Output on");
        case OUTPUT_STARTING:return UI("正在开启","Starting");
        case OUTPUT_STOPPING:return UI("正在关闭","Stopping");
        case OUTPUT_FAULT:return UI("故障关闭","Fault");
        default:return UI("输出关闭","Output off");
    }
}
static void footer(void)
{
    const char *a=UI("设置","Setup"),*b=UI("上一页","Prev"),*c=UI("下一页","Next"),*d=UI("首页","Home");
    if(view_mode==2U) {a=UI("应用","Apply");b="-";c="+";d=UI("取消","Cancel");}
    else if(view_mode==1U) {
        d=UI("返回","Back");b=UI("上一项","Prev");c=UI("下一项","Next");a=UI("编辑","Edit");
        if(view_engineering && view_selection==1U){a=UI("查看","Info");}
        else if(view.page==PAGE_SYSTEM && view_selection==3U){a=UI("进入","Open");}
    }
    else if(view_mode==3U) {a=UI("确认清零","Reset");b=c=NULL;d=UI("取消","Cancel");}
    else if(view.page==PAGE_LIVE) {
        d=UI("首页","Home");
        a=view.fault_flags?UI("查看故障","Details"):
            (view.output==OUTPUT_ON || view.output==OUTPUT_STARTING)?UI("关闭输出","Turn off"):
            view.owner==OWNER_REMOTE?NULL:UI("开启输出","Turn on");
    }
    else if(view.page==PAGE_WAVE) {a=view_wave_paused?UI("继续","Resume"):UI("暂停","Pause");}
    else if(view.page==PAGE_STATS) {a=UI("清零累计","Reset");}
    else if(view.page==PAGE_FAULT) {a=UI("解除故障","Clear");b=c=NULL;}
    rect(0,216,320,24,GRID);
    for(int i=1;i<4;++i) {rect(i*80,216,1,24,BG);}
    /* Physical left-to-right order: BACK, PLUS, MINUS, OK. */
    text(8,220,d,TEXT,1);text(88,220,c,TEXT,1);text(168,220,b,TEXT,1);text(248,220,a,CYAN,1);
}
static void plot(void)
{
    const int x=72,y=64,width=236,height=92;
    rect(x,y,width,height,PANEL);
    for(int col=0;col<=4;++col) {rect(x+width*col/4,y,1,height,GRID);}
    for(int row=0;row<=2;++row) {rect(x,y+(height-1)*row/2,width,1,GRID);}
    if(wave_lower<0){rect(x,wave_zero_y,width,1,MUTED);}
    if(line_y<y || line_y>=y+height){return;}
    for(uint32_t i=0;i<TREND_BUCKETS;++i) {
        if(wave_y_mean[i]<0){continue;}
        int x1=x+(int)((2U*i+1U)*(uint32_t)width/(2U*TREND_BUCKETS));
        if((int)line_y>=wave_y_max[i] && (int)line_y<=wave_y_min[i]){pixels[x1]=BLUE;}
        if((int)line_y==wave_y_mean[i]){pixels[x1]=CYAN;}
        if(!i || wave_y_mean[i-1U]<0 || wave_break[i] || wave_break[i-1U]){continue;}
        int x0=x+(int)((2U*i-1U)*(uint32_t)width/(2U*TREND_BUCKETS));
        int y0=wave_y_mean[i-1U],y1=wave_y_mean[i];
        for(int at=x0;at<=x1;++at) {
            int ya=y0+(y1-y0)*(at-x0)/(x1-x0);
            int yb=at==x1?ya:y0+(y1-y0)*(at+1-x0)/(x1-x0);
            int low=ya<yb?ya:yb,high=ya>yb?ya:yb;
            if((int)line_y>=low && (int)line_y<=high){pixels[at]=CYAN;}
        }
    }
}
static void body_live(void)
{
    text(12,34,view.range_mode?UI("工程手动","Manual"):UI("自动量程","Auto"),view.range_mode?AMBER:MUTED,1);
    text(96,34,range_names[view.range<=3U?view.range:3U],CYAN,1);
    text(156,34,"ADS",MUTED,1);
    rect(12,56,180,62,PANEL);
    text(20,67,main_number,CYAN,2);
    text(168,85,main_unit,CYAN,1);
    rect(12,126,296,66,PANEL);
    text(20,130,UI("近1秒统计","Last 1 s"),MUTED,1);
    text(104,130,UI("电流","Current"),MUTED,1);
    text(212,130,UI("功率","Power"),MUTED,1);
    text(252,130,recent_status,AMBER,1);
    text(20,151,UI("平均","Avg"),MUTED,1);text(68,151,average_number,TEXT,1);
    text(20,173,UI("峰值","Peak"),MUTED,1);text(68,173,peak_number,CYAN,1);
    text(192,151,average_power,TEXT,1);text(192,173,peak_power,CYAN,1);
    rect(202,30,106,92,PANEL);
    text(210,30,UI("目标电压","Set voltage"),MUTED,1);text(210,45,target_number,TEXT,1);
    text(210,60,UI("实际电压","DUT voltage"),MUTED,1);text(210,75,voltage_number,CYAN,1);
    text(210,90,UI("瞬时功率","Inst. power"),MUTED,1);text(210,105,power_number,TEXT,1);
}
static void body_wave(void)
{
    text(12,35,UI("近10秒","Last 10 s"),MUTED,1);
    text(100,35,view_wave_paused?UI("暂停显示","Paused"):wave_fresh?UI("实时","Live"):UI("无数据","No data"),view_wave_paused || !wave_fresh?AMBER:CYAN,1);
    text(212,35,UI("电流","Current"),MUTED,1);text(280,35,wave_unit_text,CYAN,1);
    plot();
    text(64-(int)strlen(wave_top_label)*8,57,wave_top_label,MUTED,1);
    text(64-(int)strlen(wave_mid_label)*8,102,wave_mid_label,MUTED,1);
    text(64-(int)strlen(wave_bottom_label)*8,148,wave_bottom_label,MUTED,1);
    text(72,159,"-10s",MUTED,1);text(178,159,"-5s",MUTED,1);text(292,159,"0s",MUTED,1);
    text(12,179,UI("平均","Avg"),MUTED,1);text(52,179,wave_average,TEXT,1);
    text(164,179,UI("峰值","Peak"),MUTED,1);text(204,179,wave_peak,CYAN,1);
}
static void body_stats(void)
{
    char s[48];rect(12,36,142,72,PANEL);rect(166,36,142,72,PANEL);
    text(20,42,UI("累计电荷 uAh","Charge uAh"),MUTED,1);
    text(20,69,charge_number,CYAN,strlen(charge_number)>8U?1U:2U);
    text(174,42,UI("累计能量 mWh","Energy mWh"),MUTED,1);
    text(174,69,energy_number,TEXT,strlen(energy_number)>8U?1U:2U);
    uint64_t secs=view.counters.valid_us/1000000ULL;
    (void)snprintf(s,sizeof(s),UI("有效时长 %lu:%02lu:%02lu","Valid time %lu:%02lu:%02lu"),(unsigned long)(secs/3600U),(unsigned long)((secs/60U)%60U),(unsigned long)(secs%60U));text(12,122,s,TEXT,1);
    uint64_t total=view.counters.valid_us+view.counters.invalid_us;
    uint32_t coverage=total?(uint32_t)(view.counters.valid_us*100U/total):0U;
    (void)snprintf(s,sizeof(s),UI("覆盖率 %lu%%  缺口 %lu","Coverage %lu%%  Gaps %lu"),(unsigned long)coverage,(unsigned long)g_diag.acq_gap_count);text(12,145,s,MUTED,1);
    text(12,169,UI("确认键清零本次累计","Press OK to reset totals"),MUTED,1);
}
static void setting_row(uint8_t row,int y,const char *label,const char *value,uint16_t color)
{
    bool selected=view_mode && view_selection==row;
    if(selected){rect(12,y-3,296,36,view_mode==2U?RGB(65,48,26):PANEL);}
    text(20,y+3,label,MUTED,1);text(170,y+3,value,selected && view_mode==2U?AMBER:color,1);
}
static void body_power(void)
{
    char value[24];
    uint32_t target=view_mode==2U && view_selection==0U?view_draft:view.setpoint_uV;
    fmt_fixed(value,sizeof(value),target/1000U," V");
    setting_row(0,38,UI("目标电压","Set voltage"),value,CYAN);
    uint32_t step=view_mode==2U && view_selection==1U?view_draft:view.voltage_step_uV;
    fmt_fixed(value,sizeof(value),step/1000U," V");
    setting_row(1,80,UI("调压步长","Voltage step"),value,CYAN);
    text(20,137,view.range_mode?UI("工程手动","Manual range"):UI("自动量程","Auto range"),view.range_mode?AMBER:MUTED,1);
    text(170,137,range_names[view.range<=3U?view.range:3U],view.range_mode?AMBER:CYAN,1);
    text(12,174,view_mode==2U?UI("编辑草稿 确认后应用","Press OK to apply"):UI("档位设置见系统高级设置","Range mode in Advanced"),MUTED,1);
}
static void body_system(void)
{
    char value[24];
    const char *sleep_values[]={UI("永不","Never"),UI("30秒","30 s"),UI("60秒","60 s"),UI("120秒","120 s")};
    uint32_t level=view_mode==2U && view_selection==0U?view_draft:view.backlight;
    uint32_t sleep=view_mode==2U && view_selection==1U?view_draft:view.sleep_choice;
    (void)snprintf(value,sizeof(value),"%lu/16 (%lu%%)",(unsigned long)level,(unsigned long)(level*100U/16U));
    setting_row(0,36,UI("背光亮度","Brightness"),value,CYAN);
    setting_row(1,74,UI("自动息屏","Screen timeout"),sleep_values[sleep<4U?sleep:0U],CYAN);
    setting_row(2,112,UI("按键音","Key tone"),UI("不可用","Unavailable"),AMBER);
    setting_row(3,150,UI("高级设置","Advanced"),UI("进入","Open"),CYAN);
}
static void body_engineering(void)
{
    char value[32];
    text(12,34,UI("手动档仅用于校准与调试","Manual for calibration and debug"),AMBER,1);
    uint32_t range=view_mode==2U?view_draft:(view.range_mode?view.manual_range+1U:0U);
    setting_row(0,68,UI("量程模式","Range mode"),range?range_names[range-1U]:"AUTO",CYAN);
    setting_row(1,110,UI("设备信息","Device info"),"FW " FW_VERSION_TEXT,CYAN);
    (void)snprintf(value,sizeof(value),UI("实际量程 %s","Active range %s"),range_names[view.range<=3U?view.range:3U]);
    text(12,157,value,MUTED,1);
    text(12,177,UI("保护优先 可强制回退","Protection can change range"),MUTED,1);
}
static void body_fault(void)
{
    char s[22];
    text(20,39,UI("输出已关闭","Output shut off"),RED,2);
    text(20,84,(view.fault_flags&FAULT_HW)?UI("硬件锁存","Hardware protection"):UI("输出请求失败","Output request failed"),AMBER,1);
    (void)snprintf(s,sizeof(s),"FAULT %08lX",(unsigned long)view.fault_flags);text(20,108,s,TEXT,1);
    text(20,134,UI("请检查负载与接线","Check load and wiring"),MUTED,1);
    text(20,158,UI("解除后确认 输出保持关闭","Clear fault; output stays off"),MUTED,1);
}
static void compose(void)
{
    for(uint32_t x=0;x<320U;++x) {pixels[x]=BG;}
    rect(0,0,320,27,PANEL);text(12,5,page_name(),TEXT,1);
    text(220,5,view.owner==OWNER_REMOTE?"REMOTE":"LOCAL",view.owner==OWNER_REMOTE?AMBER:CYAN,1);
    if(view.page==PAGE_LIVE) {body_live();} else if(view.page==PAGE_WAVE) {body_wave();}
    else if(view.page==PAGE_STATS) {body_stats();} else if(view.page==PAGE_POWER) {body_power();}
    else if(view.page==PAGE_SYSTEM) {if(view_engineering){body_engineering();}else{body_system();}} else {body_fault();}
    rect(0,197,320,19,PANEL);
    text(8,198,state_name(),view.output==OUTPUT_ON?CYAN:view.output==OUTPUT_FAULT?RED:MUTED,1);
    char state[24];(void)snprintf(state,sizeof(state),"RUN %lus",(unsigned long)(view_uptime_seconds));text(164,198,state,MUTED,1);
    footer();
    if(view_mode==3U) {
        rect(20,66,280,106,PANEL);
        text(36,80,UI("清零本次累计？","Reset session totals?"),AMBER,1);
        text(36,114,UI("确认清零 / 返回取消","OK to reset / Back to cancel"),TEXT,1);
    }
    if(view_message) {rect(8,172,304,24,PANEL);text(16,176,view_message,AMBER,1);}
}
void Ui_Init(void) {dirty=true;drawing=false;first_frame=true;sleeping=false;last_action=uptime_ms;mode_ui=selection=0;engineering_ui=false;history_count=history_next=0;trend_range=255;trend_seen=wave_cache_valid=false;last_sample_us=0;wave_paused=false;message=NULL;display_filter_valid=false;display_current_nA=0;display_filter_time_us=0;display_filter_count=display_filter_next=0;fault_dismissed=false;last_fault_flags=0;g_device.page=g_device.fault_flags?PAGE_FAULT:PAGE_LIVE;}
void Ui_Invalidate(void) {dirty=true;}
static void show_message(const char *s) {message=s;message_until=uptime_ms+2500U;dirty=true;if(sleeping && !g_diag.usb_suspended){sleeping=false;last_action=uptime_ms;Lcd_Backlight(g_device.backlight);}}
void Ui_OutputStopped(void) {show_message(UI("输出已关闭","Output shut off"));}
void Ui_SetPage(uint8_t page) {if(page<=5U){g_device.page=page;mode_ui=0;engineering_ui=false;dirty=true;}}
void Ui_OnSample(const fast_sample_t *s)
{
    uint64_t id=s->t_us/TREND_PERIOD_US;uint32_t revision=Calibration_Revision();
    if(!trend_seen || revision!=trend_revision) {
        trend_seen=true;trend_revision=revision;history_count=history_next=0;bucket_id=id;
        last_sample_us=0;trend_range=255;memset(&bucket,0,sizeof(bucket));bucket.flags=TREND_GAP;
        memset(power_history,0,sizeof(power_history));memset(&power_bucket,0,sizeof(power_bucket));
        power_run_started_us=last_power_sample_us=0;
    }
    if(s->t_us<=last_sample_us){bucket.flags|=TREND_GAP;return;}
    bool powered=(s->quality&Q_OUTPUT_ON) && g_device.output==OUTPUT_ON && s->t_us>=g_device.on_at_us;
    if(powered && power_run_started_us!=g_device.on_at_us) {
        memset(power_history,0,sizeof(power_history));memset(&power_bucket,0,sizeof(power_bucket));
        power_run_started_us=g_device.on_at_us;last_power_sample_us=0;
    }
    if(id>bucket_id) {
        uint64_t steps=id-bucket_id;
        if(steps>=RECENT_BUCKETS){memset(power_history,0,sizeof(power_history));}
        if(steps>=TREND_BUCKETS){history_count=history_next=0;}
        else {
            bucket.average=bucket.count?(int32_t)(bucket.sum/(int64_t)bucket.count):0;
            if(steps<RECENT_BUCKETS){power_history[history_next%RECENT_BUCKETS]=power_bucket;}
            history[history_next]=bucket;history_next=(uint16_t)((history_next+1U)%TREND_BUCKETS);
            if(history_count<TREND_BUCKETS){++history_count;}
            for(uint32_t i=1;i<(uint32_t)steps;++i) {
                memset(&power_history[history_next%RECENT_BUCKETS],0,sizeof(power_bucket));
                memset(&history[history_next],0,sizeof(history[0]));history[history_next].flags=TREND_GAP;
                history_next=(uint16_t)((history_next+1U)%TREND_BUCKETS);if(history_count<TREND_BUCKETS){++history_count;}
            }
        }
        memset(&bucket,0,sizeof(bucket));memset(&power_bucket,0,sizeof(power_bucket));bucket_id=id;
    }
    if((last_sample_us && s->t_us-last_sample_us!=FAST_PERIOD_US) || trend_range!=s->range){bucket.flags|=TREND_GAP;}
    last_sample_us=s->t_us;trend_range=s->range;
    preview_t p;Calibration_Preview(&g_device.fast,s->t_us,&p);
    if(!p.i_ready || bucket.count==65535U){bucket.flags|=TREND_GAP;return;}
    if(!bucket.count || p.current_nA<bucket.minimum){bucket.minimum=p.current_nA;}
    if(!bucket.count || p.current_nA>bucket.maximum){bucket.maximum=p.current_nA;}
    if(s->range>bucket.range){bucket.range=s->range;}
    bucket.sum+=p.current_nA;++bucket.count;
    if(powered && p.v_ready) {
        int64_t nw=(int64_t)p.current_nA*p.voltage_uV/1000000LL;
        power_bucket.sum+=nw;
        if(magnitude(nw)>magnitude(power_bucket.peak)){power_bucket.peak=nw;}
        ++power_bucket.count;last_power_sample_us=s->t_us;
    }
}
#ifdef FW_HOST_TEST
void Ui_TestFormatReading(int64_t value,bool power,char *out)
{
    fmt_reading(out,32,value,power?" uW":" uA",power?" mW":" mA");
}
void Ui_TestPowerReadouts(char *out)
{
    prepare_view();
    (void)snprintf(out,96,"%s|%s|%s",average_power,peak_power,power_number);
}
void Ui_TestCurrent(int32_t *out)
{
    out[0]=display_current_nA;out[1]=display_filter_count;out[2]=display_filter_valid;
}
void Ui_TestSmooth(int32_t current,uint64_t now,uint8_t source,uint8_t range,bool ready,int32_t *out)
{
    preview_t p={0};p.current_nA=current;p.source=source;
    p.range=range;p.i_ready=ready;push_display_current(&p,now);*out=display_current_nA;
}
void Ui_TestWindow(uint32_t slots,int32_t *out)
{
    trend_window_t w;trend_window(slots,Board_TimeUs(),&w);
    out[0]=w.average;out[1]=w.minimum;out[2]=w.maximum;out[3]=(int32_t)w.count;out[4]=w.slots;
}
void Ui_TestBucket(uint32_t age,int32_t *out)
{
    const trend_bucket_t *b=recent_bucket(age,trend_shift(Board_TimeUs()));memset(out,0,5U*sizeof(*out));
    if(b){out[0]=b->minimum;out[1]=b->maximum;out[2]=b->count;out[3]=b->flags;out[4]=b->average;}
}
void Ui_TestAxis(int32_t *out) {prepare_view();if(view.page!=PAGE_WAVE){prepare_trend(Board_TimeUs());}out[0]=wave_lower;out[1]=wave_upper;out[2]=(int32_t)wave_unit;}
#endif
static bool write_allowed(void) {if(g_device.owner==OWNER_REMOTE){show_message(UI("长按返回接管","Hold Back to take over"));return false;}return true;}
void Ui_Key(uint8_t key,uint8_t event)
{
    last_action=uptime_ms;
    if(sleeping) {sleeping=false;Lcd_Backlight(g_device.backlight);dirty=true;return;}
    if(event==KEY_REPEAT && mode_ui!=2U) {return;}
    if(g_device.page==PAGE_FAULT) {
        if(key==KEY_BACK){fault_dismissed=true;Ui_SetPage(PAGE_LIVE);}
        else if(key==KEY_OK && write_allowed()){uint16_t r=Power_ClearFault();if(r==RES_OK){fault_dismissed=false;Ui_SetPage(PAGE_LIVE);}else{show_message(UI("故障未解除 保持关闭","Fault remains. Output is off"));}}
        return;
    }
    if(mode_ui==3U) {if(key==KEY_OK && write_allowed()){App_ResetCounters();mode_ui=0;}else if(key==KEY_BACK){mode_ui=0;}dirty=true;return;}
    if(mode_ui==2U) {
        if(key==KEY_BACK){mode_ui=1;dirty=true;return;}
        if(key==KEY_OK) {
            if(!write_allowed()){return;}uint16_t result=RES_OK;
            if(engineering_ui) {result=Range_Set(draft?1U:0U,draft?(uint8_t)(draft-1U):255U);}
            else if(g_device.page==PAGE_POWER) {
                if(selection==0U){result=Power_SetVoltage(draft);}
                else if(selection==1U){g_device.voltage_step_uV=draft;}
            } else if(selection==0U){g_device.backlight=(uint8_t)draft;Lcd_Backlight(g_device.backlight);}
            else {g_device.sleep_choice=(uint8_t)draft;g_device.timeout_ms=draft==1U?30000U:draft==2U?60000U:draft==3U?120000U:0U;}
            mode_ui=1;if(result!=RES_OK){show_message(UI("应用失败 检查状态","Could not apply setting"));}dirty=true;return;
        }
        bool plus=key==KEY_PLUS;if(key!=KEY_PLUS && key!=KEY_MINUS){return;}
        if(g_device.page==PAGE_POWER && selection==0U) {
            uint32_t step=g_device.voltage_step_uV;
            if(plus && draft+step<=VOLTAGE_MAX_UV){draft+=step;}else if(!plus && draft>=VOLTAGE_MIN_UV+step){draft-=step;}
        } else if(g_device.page==PAGE_POWER && selection==1U) {
            if(plus){draft=draft==5000U?50000U:100000U;}else{draft=draft==100000U?50000U:5000U;}
        } else {uint32_t max=engineering_ui?4U:selection==0U?8U:3U;uint32_t min=!engineering_ui && g_device.page==PAGE_SYSTEM && selection==0U?1U:0U;if(plus && draft<max){++draft;}else if(!plus && draft>min){--draft;}}
        dirty=true;return;
    }
    if(mode_ui==1U) {
        uint8_t count=engineering_ui || g_device.page==PAGE_POWER?2U:4U;
        if(key==KEY_BACK){if(engineering_ui){engineering_ui=false;selection=3;}else{mode_ui=0;}}else if(key==KEY_MINUS){selection=(uint8_t)((selection+count-1U)%count);}else if(key==KEY_PLUS){selection=(uint8_t)((selection+1U)%count);}
        else if(key==KEY_OK) {
            if(engineering_ui && selection==1U){show_message("FW " FW_VERSION_TEXT " / FAST 1kHz");return;}
            if(!engineering_ui && g_device.page==PAGE_SYSTEM && selection==2U){show_message(UI("按键音不可用","Key tone unavailable"));return;}
            if(!engineering_ui && g_device.page==PAGE_SYSTEM && selection==3U){engineering_ui=true;selection=0;dirty=true;return;}
            if(!write_allowed()){return;}mode_ui=2;
            if(engineering_ui){draft=g_device.range_mode?g_device.manual_range+1U:0U;}
            else if(g_device.page==PAGE_POWER){draft=selection==0U?g_device.setpoint_uV:g_device.voltage_step_uV;}
            else{draft=selection==0U?g_device.backlight:g_device.sleep_choice;}
        }dirty=true;return;
    }
    if(key==KEY_MINUS){Ui_SetPage((uint8_t)((g_device.page+4U)%5U));}
    else if(key==KEY_PLUS){Ui_SetPage((uint8_t)((g_device.page+1U)%5U));}
    else if(key==KEY_BACK){Ui_SetPage(PAGE_LIVE);}
    else if(key==KEY_OK) {
        if(g_device.page==PAGE_LIVE) {
            if(g_device.output==OUTPUT_ON || g_device.output==OUTPUT_STARTING){Power_Stop(0);}
            else if(g_device.fault_flags){fault_dismissed=false;Ui_SetPage(PAGE_FAULT);}
            else if(write_allowed()){if(Power_Request(true)!=RES_OK){show_message(UI("开启失败 等待参考稳定","Start failed. Wait and retry"));}}
        } else if(g_device.page==PAGE_WAVE){wave_paused=!wave_paused;}
        else if(g_device.page==PAGE_STATS){if(write_allowed()){mode_ui=3;}}
        else{mode_ui=1;selection=0;}
    }dirty=true;
}
void Ui_Task(void)
{
    Keys_SetRepeat(mode_ui==2U);
    if(last_fault_flags!=g_device.fault_flags){
        last_fault_flags=g_device.fault_flags;fault_dismissed=false;
        if(last_fault_flags && sleeping && !g_diag.usb_suspended){sleeping=false;last_action=uptime_ms;Lcd_Backlight(g_device.backlight);}
    }
    if(g_device.fault_flags && !fault_dismissed && g_device.page!=PAGE_FAULT){Ui_SetPage(PAGE_FAULT);}
    if(!g_device.fault_flags){fault_dismissed=false;}
    if(g_diag.usb_suspended){return;}
    if(g_device.timeout_ms && (uint32_t)(uptime_ms-last_action)>=g_device.timeout_ms && !sleeping){sleeping=true;Lcd_Backlight(0);}
    if(!Lcd_IsOn() || sleeping){return;}
    if(!drawing && (dirty || (uint32_t)(uptime_ms-last_frame)>=250U)) {
        prepare_view();line_y=0;drawing=true;dirty=false;
    }
    if(drawing) {
        compose();if(!Lcd_Line(line_y,pixels)){drawing=false;return;}
        if(++line_y>=240U){drawing=false;last_frame=uptime_ms;++g_diag.lcd_frames;if(first_frame){first_frame=false;Lcd_Backlight(g_device.backlight);}}
    }
}
