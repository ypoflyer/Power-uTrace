#ifndef POWER_UTRACE_BOOT_LAYOUT_H
#define POWER_UTRACE_BOOT_LAYOUT_H
#include <stdint.h>

/* Feasibility layout for STM32F103C8T6 (64 KiB Flash, 1 KiB pages). */
#define BL_FLASH_BASE       0x08000000UL
#define BL_FLASH_END        0x08010000UL
#define BL_BOOT_SIZE        0x00003000UL
#define BL_APP_BASE         (BL_FLASH_BASE + BL_BOOT_SIZE)
#define BL_CAL_BASE         0x0800FC00UL
#define BL_FOOTER_SIZE      8UL
#define BL_APP_MAX          (BL_CAL_BASE - BL_APP_BASE - BL_FOOTER_SIZE)
#define BL_PAGE_SIZE        0x400UL
#define BL_FOOTER_MAGIC     0x46555450UL
#define BL_REQUEST_MAGIC    0x42524C51UL
#define BL_REQUEST_ADDR     0x20004FFCUL
#define BL_PROTOCOL_VERSION 1U

typedef struct {
    uint32_t magic;
    uint32_t image_crc32;
} bl_footer_t;

uint32_t BL_Crc32(const uint8_t *data, uint32_t length);
int BL_AppValid(void);
void BL_JumpToApp(void) __attribute__((noreturn));
int BL_EraseApp(void);
int BL_WriteApp(uint32_t offset, const uint8_t *data, uint16_t length);
int BL_WriteFooter(uint32_t crc32);
void BL_UsbInit(void);
void BL_UsbTask(void);
void BL_Reply(uint8_t command, uint16_t sequence, const uint8_t *data, uint16_t length);
extern volatile uint32_t bl_millis;
void SysTick_Handler(void);
void USB_HP_CAN1_TX_IRQHandler(void);
void USB_LP_CAN1_RX0_IRQHandler(void);
uint32_t tusb_time_millis_api(void);
void dcd_connect(uint8_t port);
void dcd_disconnect(uint8_t port);

#endif
