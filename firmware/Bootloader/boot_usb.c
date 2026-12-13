#include "boot_layout.h"
#include "stm32f1xx.h"
#include "tusb.h"
#include <string.h>

static const tusb_desc_device_t device_desc={
    .bLength=sizeof(tusb_desc_device_t),.bDescriptorType=TUSB_DESC_DEVICE,.bcdUSB=0x0200,
    .bDeviceClass=TUSB_CLASS_MISC,.bDeviceSubClass=MISC_SUBCLASS_COMMON,.bDeviceProtocol=MISC_PROTOCOL_IAD,
    .bMaxPacketSize0=64,.idVendor=0xCAFE,.idProduct=0x4001,.bcdDevice=0x0400,
    .iManufacturer=1,.iProduct=2,.iSerialNumber=3,.bNumConfigurations=1
};
static const uint8_t config_desc[]={
    TUD_CONFIG_DESCRIPTOR(1,2,0,TUD_CONFIG_DESC_LEN+TUD_CDC_DESC_LEN,0,100),
    TUD_CDC_DESCRIPTOR(0,4,0x81,8,0x02,0x82,64)
};
uint8_t const *tud_descriptor_device_cb(void){return (const uint8_t *)&device_desc;}
uint8_t const *tud_descriptor_configuration_cb(uint8_t i){(void)i;return config_desc;}
uint16_t const *tud_descriptor_string_cb(uint8_t i,uint16_t lang)
{
    (void)lang;static uint16_t out[32];static const char *const names[]={"","XZX","Power-uTrace Bootloader","","Firmware CDC"};
    if(i==0){out[0]=0x0304;out[1]=0x0409;return out;}if(i>=5)return NULL;
    const char *s=names[i];uint32_t n=(uint32_t)strlen(s);out[0]=(uint16_t)(0x0300U+2U*n+2U);
    for(uint32_t j=0;j<n;++j)out[j+1]=(uint8_t)s[j];return out;
}
void tud_mount_cb(void){}
void tud_umount_cb(void){}
void tud_suspend_cb(bool remote){(void)remote;}
void tud_resume_cb(void){}

#define BL_SOF0 0xA5U
#define BL_SOF1 0x5AU
#define BL_FRAME_DATA_MAX 54U
static uint8_t rx[128];static uint16_t used;
static uint32_t update_bytes,update_received,update_crc;
static uint8_t updating;

static uint16_t crc16(const uint8_t *p,uint32_t n)
{
    uint16_t crc=0xFFFFU;while(n--){crc=(uint16_t)(crc ^ (uint16_t)((uint16_t)*p++<<8));for(uint32_t i=0;i<8U;++i){uint32_t v=crc;crc=(uint16_t)((v&0x8000U)?((v<<1)^0x1021U):(v<<1));}}return crc;
}
static uint16_t get16(const uint8_t *p){return (uint16_t)((uint16_t)p[0]|(uint16_t)((uint16_t)p[1]<<8));}
static uint32_t get32(const uint8_t *p){return (uint32_t)p[0]|((uint32_t)p[1]<<8)|((uint32_t)p[2]<<16)|((uint32_t)p[3]<<24);}
static void put16(uint8_t *p,uint16_t v){p[0]=(uint8_t)v;p[1]=(uint8_t)(v>>8);}
static void put32(uint8_t *p,uint32_t v){p[0]=(uint8_t)v;p[1]=(uint8_t)(v>>8);p[2]=(uint8_t)(v>>16);p[3]=(uint8_t)(v>>24);}
void BL_Reply(uint8_t command,uint16_t sequence,const uint8_t *payload,uint16_t length)
{
    uint8_t frame[64];if(length>BL_FRAME_DATA_MAX)return;
    frame[0]=BL_SOF0;frame[1]=BL_SOF1;frame[2]=BL_PROTOCOL_VERSION;frame[3]=(uint8_t)(command|0x80U);
    put16(frame+4,sequence);put16(frame+6,length);if(length)memcpy(frame+8,payload,length);
    put16(frame+8+length,crc16(frame,8U+length));
    (void)tud_cdc_write(frame,10U+length);(void)tud_cdc_write_flush();
}
static void reply_status(uint8_t cmd,uint16_t seq,uint8_t status,const uint8_t *extra,uint16_t extra_len)
{
    uint8_t payload[BL_FRAME_DATA_MAX];if(extra_len>sizeof(payload)-1U)return;payload[0]=status;
    if(extra_len)memcpy(payload+1,extra,extra_len);BL_Reply(cmd,seq,payload,extra_len+1U);
}
static void command(uint8_t cmd,uint16_t seq,const uint8_t *p,uint16_t n)
{
    uint8_t extra[16];
    if(cmd==0x01U && n==0U){
        extra[0]=BL_PROTOCOL_VERSION;extra[1]=(uint8_t)BL_AppValid();put32(extra+2,BL_APP_MAX);
        put32(extra+6,BL_APP_BASE);put32(extra+10,BL_CAL_BASE);
        reply_status(cmd,seq,0,extra,14);return;
    }
    if(cmd==0x10U && n==8U){
        uint32_t size=get32(p),crc=get32(p+4);
        if(size!=BL_APP_MAX){reply_status(cmd,seq,2,NULL,0);return;}
        updating=0;update_bytes=size;update_received=0;update_crc=crc;
        if(!BL_EraseApp()){reply_status(cmd,seq,3,NULL,0);return;}
        updating=1;reply_status(cmd,seq,0,NULL,0);return;
    }
    if(cmd==0x11U && updating && n>=5U && n<=52U){
        uint32_t offset=get32(p);uint16_t count=n-4U;
        if(offset!=update_received || count>update_bytes-update_received || !BL_WriteApp(offset,p+4,count)){
            updating=0;reply_status(cmd,seq,3,NULL,0);return;
        }
        update_received+=count;put32(extra,update_received);reply_status(cmd,seq,0,extra,4);return;
    }
    if(cmd==0x12U && updating && n==0U){
        if(update_received!=update_bytes || !BL_WriteFooter(update_crc)){
            updating=0;reply_status(cmd,seq,4,NULL,0);return;
        }
        updating=0;reply_status(cmd,seq,0,NULL,0);return;
    }
    if(cmd==0x13U && n==0U && BL_AppValid()){
        reply_status(cmd,seq,0,NULL,0);NVIC_SystemReset();
    }
    reply_status(cmd,seq,1,NULL,0);
}
static void parse(void)
{
    while(used>=10U){
        uint16_t start=0;while(start+1U<used && !(rx[start]==BL_SOF0 && rx[start+1U]==BL_SOF1))++start;
        if(start){memmove(rx,rx+start,used-start);used-=start;if(used<10U)return;}
        uint16_t len=get16(rx+6);if(rx[2]!=BL_PROTOCOL_VERSION || len>BL_FRAME_DATA_MAX){memmove(rx,rx+1,--used);continue;}
        uint16_t frame_len=(uint16_t)(10U+len);if(used<frame_len)return;
        if(get16(rx+8U+len)==crc16(rx,8U+len))command(rx[3],get16(rx+4),rx+8,len);
        memmove(rx,rx+frame_len,used-frame_len);used-=frame_len;
    }
}
void BL_UsbInit(void)
{
    /* Fixed external D+ pull-up: force a detach so warm resets enumerate too. */
    GPIOA->BRR=1UL<<12;
    GPIOA->CRH=(GPIOA->CRH&~(0xFUL<<16))|(2UL<<16);
    uint32_t start=bl_millis;
    while((uint32_t)(bl_millis-start)<20U) { }
    GPIOA->CRH=(GPIOA->CRH&~((0xFUL<<12)|(0xFUL<<16)))|(4UL<<12)|(4UL<<16);
    RCC->APB1ENR|=RCC_APB1ENR_USBEN;RCC->APB1RSTR|=RCC_APB1RSTR_USBRST;RCC->APB1RSTR&=~RCC_APB1RSTR_USBRST;
    NVIC_SetPriority(USB_HP_CAN1_TX_IRQn,2);NVIC_SetPriority(USB_LP_CAN1_RX0_IRQn,2);
    const tusb_rhport_init_t init={.role=TUSB_ROLE_DEVICE,.speed=TUSB_SPEED_FULL};(void)tusb_init(0,&init);
}
void BL_UsbTask(void)
{
    tud_task();uint8_t chunk[64];
    while(tud_cdc_available()){
        uint32_t n=tud_cdc_read(chunk,sizeof(chunk));
        for(uint32_t i=0;i<n;++i){if(used<sizeof(rx))rx[used++]=chunk[i];else used=0;}
        parse();
    }
}
