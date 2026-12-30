#pragma once

#include <string.h>
#include "board.h"
#include "probe.h"
#include "cmsis_compiler.h"
#include "pico/unique_id.h"

#define CPU_CLOCK               125000000U
#define IO_PORT_WRITE_CYCLES    3U
#define DAP_SWD                 1
#define DAP_JTAG                0
#define DAP_JTAG_DEV_CNT        0
#define DAP_DEFAULT_PORT        1U
#define DAP_DEFAULT_SWJ_CLOCK   1000000U
#define DAP_PACKET_SIZE         64U
#define DAP_PACKET_COUNT        1U
#define SWO_UART                1
#define SWO_MANCHESTER          0
#define SWO_STREAM              0
#define SWO_BUFFER_SIZE         4096U
#define TIMESTAMP_CLOCK         1000000U
#define DAP_UART                0
#define DAP_UART_USB_COM_PORT   0
#define TARGET_FIXED            0
#define DAP_PRODUCT             "Power-uTrace Senior CMSIS-DAP"
#define DAP_VENDOR              "Power-uTrace"
#define EXTENSION_VERSION       "0.1.9"

static inline uint8_t DAP_GetVendorString(char *str) {
    memcpy(str, DAP_VENDOR, sizeof(DAP_VENDOR));
    return sizeof(DAP_VENDOR);
}
static inline uint8_t DAP_GetProductString(char *str) {
    memcpy(str, DAP_PRODUCT, sizeof(DAP_PRODUCT));
    return sizeof(DAP_PRODUCT);
}
static inline uint8_t DAP_GetSerNumString(char *str) {
    pico_get_unique_board_id_string(str, 17);
    return 17;
}
static inline uint8_t DAP_GetProductFirmwareVersionString(char *str) {
    memcpy(str, EXTENSION_VERSION, sizeof(EXTENSION_VERSION));
    return sizeof(EXTENSION_VERSION);
}
static inline uint8_t DAP_GetTargetDeviceVendorString(char *str) { (void)str; return 0; }
static inline uint8_t DAP_GetTargetDeviceNameString(char *str) { (void)str; return 0; }
static inline uint8_t DAP_GetTargetBoardVendorString(char *str) { (void)str; return 0; }
static inline uint8_t DAP_GetTargetBoardNameString(char *str) { (void)str; return 0; }
static inline void PORT_SWD_SETUP(void) { probe_port_on(); }
static inline void PORT_OFF(void) { probe_port_off(); }
static inline void LED_CONNECTED_OUT(uint32_t level) { (void)level; }
static inline void LED_RUNNING_OUT(uint32_t level) { (void)level; }
static inline void DAP_SETUP(void) {}
static inline uint8_t RESET_TARGET(void) {
    if (!probe_connected()) return 0;
    probe_reset_line(false);
    busy_wait_us_32(2000);
    probe_reset_line(true);
    return probe_connected();
}
static inline uint32_t TIMESTAMP_GET(void) { return time_us_32(); }

__STATIC_FORCEINLINE uint32_t PIN_SWCLK_TCK_IN(void) { return gpio_get(PIN_SWD_CLK); }
__STATIC_FORCEINLINE void PIN_SWCLK_TCK_SET(void) { gpio_put(PIN_SWD_CLK, true); }
__STATIC_FORCEINLINE void PIN_SWCLK_TCK_CLR(void) { gpio_put(PIN_SWD_CLK, false); }
__STATIC_FORCEINLINE uint32_t PIN_SWDIO_TMS_IN(void) { return gpio_get(PIN_SWD_IO); }
__STATIC_FORCEINLINE void PIN_SWDIO_TMS_SET(void) { gpio_put(PIN_SWD_IO, true); }
__STATIC_FORCEINLINE void PIN_SWDIO_TMS_CLR(void) { gpio_put(PIN_SWD_IO, false); }
__STATIC_FORCEINLINE uint32_t PIN_SWDIO_IN(void) { return gpio_get(PIN_SWD_IO); }
__STATIC_FORCEINLINE void PIN_SWDIO_OUT(uint32_t bit) { gpio_put(PIN_SWD_IO, bit & 1U); }
__STATIC_FORCEINLINE void PIN_SWDIO_OUT_ENABLE(void) {
    gpio_put(PIN_SWD_DIR, true);
    gpio_set_dir(PIN_SWD_IO, GPIO_OUT);
}
__STATIC_FORCEINLINE void PIN_SWDIO_OUT_DISABLE(void) {
    gpio_set_dir(PIN_SWD_IO, GPIO_IN);
    gpio_put(PIN_SWD_DIR, false);
}
static inline uint32_t PIN_TDI_IN(void) { return 0; }
static inline void PIN_TDI_OUT(uint32_t bit) { (void)bit; }
static inline uint32_t PIN_TDO_IN(void) { return 0; }
static inline uint32_t PIN_nTRST_IN(void) { return 1; }
static inline void PIN_nTRST_OUT(uint32_t bit) { (void)bit; }
static inline uint32_t PIN_nRESET_IN(void) { return !gpio_get_out_level(PIN_RESET_DRIVE); }
static inline void PIN_nRESET_OUT(uint32_t bit) { probe_reset_line(bit & 1U); }

