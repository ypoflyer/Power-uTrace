#include "board.h"
#include "tusb.h"
#include "device/dcd.h"
#include <string.h>

/* TinyUSB development VID/PID only. Allocate product IDs before distribution. */
static const tusb_desc_device_t descriptor={
    .bLength=sizeof(tusb_desc_device_t), .bDescriptorType=TUSB_DESC_DEVICE, .bcdUSB=0x0200,
    .bDeviceClass=TUSB_CLASS_MISC, .bDeviceSubClass=MISC_SUBCLASS_COMMON, .bDeviceProtocol=MISC_PROTOCOL_IAD,
    .bMaxPacketSize0=64, .idVendor=0xCAFE, .idProduct=0x4001, .bcdDevice=0x0300,
    .iManufacturer=1, .iProduct=2, .iSerialNumber=3, .bNumConfigurations=1
};
static const uint8_t configuration[]={
    TUD_CONFIG_DESCRIPTOR(1,2,0,TUD_CONFIG_DESC_LEN+TUD_CDC_DESC_LEN,0,500),
    TUD_CDC_DESCRIPTOR(0,4,0x81,8,0x02,0x82,64)
};
uint8_t const *tud_descriptor_device_cb(void) { return (const uint8_t *)&descriptor; }
uint8_t const *tud_descriptor_configuration_cb(uint8_t index) { (void)index; return configuration; }
uint16_t const *tud_descriptor_string_cb(uint8_t index,uint16_t langid)
{
    (void)langid; static uint16_t result[40];
    static const char *const strings[]={"","Power uTrace","Power uTrace Instrument","","Measurement CDC"};
    char serial[25]; const char *s;
    if (index==0U) { result[0]=0x0304; result[1]=0x0409; return result; }
    if (index>=5U) { return NULL; }
    if (index==3U) {
        uint8_t uid[12]; Board_GetUid(uid); static const char hex[]="0123456789ABCDEF";
        for (uint32_t i=0;i<12U;++i) { serial[2U*i]=hex[uid[i]>>4]; serial[2U*i+1U]=hex[uid[i]&15U]; }
        serial[24]=0; s=serial;
    } else { s=strings[index]; }
    uint32_t n=(uint32_t)strlen(s); if (n>39U) { n=39; }
    for (uint32_t i=0;i<n;++i) { result[i+1U]=(uint8_t)s[i]; }
    result[0]=(uint16_t)(0x0300U|((n*2U+2U)&255U)); return result;
}
uint32_t tusb_time_millis_api(void) { return uptime_ms; }
void USB_HP_CAN1_TX_IRQHandler(void) { tud_int_handler(0); }
void USB_LP_CAN1_RX0_IRQHandler(void) { tud_int_handler(0); }
void dcd_connect(uint8_t port) { (void)port; /* External fixed 1.5k D+ pull-up. */ }
void dcd_disconnect(uint8_t port) { (void)port; }
void tud_mount_cb(void) { g_diag.usb_mounted=1; g_diag.usb_suspended=0; Ui_Invalidate(); }
void tud_umount_cb(void) { g_diag.usb_mounted=0; g_diag.usb_dtr=0; Protocol_Disconnect(4); Ui_Invalidate(); }
void tud_suspend_cb(bool remote_wakeup_en)
{
    (void)remote_wakeup_en; g_diag.usb_suspended=1;
    /* Bus-suspend power policy: close the DUT and extinguish the backlight. */
    Power_Stop(0); Lcd_Backlight(0); Protocol_Disconnect(4);
}
void tud_resume_cb(void) { g_diag.usb_suspended=0; Lcd_Backlight(g_device.backlight); Ui_Invalidate(); }
void tud_cdc_line_state_cb(uint8_t itf,bool dtr,bool rts)
{
    (void)itf; (void)rts; g_diag.usb_dtr=dtr?1U:0U;
    if (!dtr) { Protocol_Disconnect(4); }
    Ui_Invalidate();
}
void Usb_Init(void)
{
    if (SystemCoreClock!=72000000UL) { return; }
    /* Force a visible disconnect on warm reset despite the fixed D+ pull-up. */
    GPIOA->BRR=1UL<<12;
    GPIOA->CRH=(GPIOA->CRH&~(0xFUL<<16))|(2UL<<16);
    Board_DelayMs(20);
    GPIOA->CRH=(GPIOA->CRH&~((0xFUL<<12)|(0xFUL<<16)))|(4UL<<12)|(4UL<<16);
    RCC->APB1ENR|=RCC_APB1ENR_USBEN;
    RCC->APB1RSTR|=RCC_APB1RSTR_USBRST; RCC->APB1RSTR&=~RCC_APB1RSTR_USBRST;
    NVIC_SetPriority(USB_HP_CAN1_TX_IRQn,4); NVIC_SetPriority(USB_LP_CAN1_RX0_IRQn,4);
    const tusb_rhport_init_t init={.role=TUSB_ROLE_DEVICE,.speed=TUSB_SPEED_FULL};
    if (!tusb_init(0,&init)) { Power_Stop(FAULT_INTERNAL); }
}
void Usb_Task(void)
{
    if (!tusb_inited()) { return; }
    tud_task();
    uint8_t bytes[64];
    for (uint32_t i=0;i<8U && tud_cdc_available();++i) {
        uint32_t n=tud_cdc_read(bytes,sizeof(bytes));
        if (g_diag.usb_dtr) { Protocol_Feed(bytes,n); }
    }
}
uint32_t Usb_Write(const uint8_t *data,uint32_t len)
{
    if (!Usb_Ready()) { return 0; }
    uint32_t available=tud_cdc_write_available(); if (len>available) { len=available; }
    uint32_t written=tud_cdc_write(data,len); (void)tud_cdc_write_flush(); return written;
}
bool Usb_Ready(void) { return g_diag.usb_mounted && g_diag.usb_dtr && !g_diag.usb_suspended; }
