#include <string.h>
#include "pico/unique_id.h"
#include "tusb.h"

enum {
    IF_DAP, IF_CDC, IF_CDC_DATA, IF_COUNT,
    STR_LANG = 0, STR_VENDOR, STR_PRODUCT, STR_SERIAL, STR_DAP, STR_CDC,
    USB_MS_REQUEST = 0x20,
    CONFIG_SIZE = TUD_CONFIG_DESC_LEN + TUD_VENDOR_DESC_LEN + TUD_CDC_DESC_LEN,
    BOS_SIZE = TUD_BOS_DESC_LEN + TUD_BOS_MICROSOFT_OS_DESC_LEN,
    MS_OS_SIZE = 178,
};

static const tusb_desc_device_t device = {
    .bLength = sizeof(tusb_desc_device_t),
    .bDescriptorType = TUSB_DESC_DEVICE,
    .bcdUSB = 0x0210,
    .bDeviceClass = TUSB_CLASS_MISC,
    .bDeviceSubClass = MISC_SUBCLASS_COMMON,
    .bDeviceProtocol = MISC_PROTOCOL_IAD,
    .bMaxPacketSize0 = CFG_TUD_ENDPOINT0_SIZE,
    .idVendor = EXT_USB_VID,
    .idProduct = EXT_USB_PID,
    .bcdDevice = 0x0112,
    .iManufacturer = STR_VENDOR,
    .iProduct = STR_PRODUCT,
    .iSerialNumber = STR_SERIAL,
    .bNumConfigurations = 1,
};

static const uint8_t config[] = {
    TUD_CONFIG_DESCRIPTOR(1, IF_COUNT, 0, CONFIG_SIZE, 0, 100),
    TUD_VENDOR_DESCRIPTOR(IF_DAP, STR_DAP, 0x01, 0x81, 64),
    TUD_CDC_DESCRIPTOR(IF_CDC, STR_CDC, 0x82, 8, 0x03, 0x83, 64),
};

static const uint8_t bos[] = {
    TUD_BOS_DESCRIPTOR(BOS_SIZE, 1),
    TUD_BOS_MS_OS_20_DESCRIPTOR(MS_OS_SIZE, USB_MS_REQUEST),
};

#define UTF16(ch) (ch), 0
static const uint8_t ms_os[] = {
    // WinUSB applies only to the CMSIS-DAP interface.
    U16_TO_U8S_LE(10), U16_TO_U8S_LE(0), U32_TO_U8S_LE(0x06030000), U16_TO_U8S_LE(MS_OS_SIZE),
    U16_TO_U8S_LE(8), U16_TO_U8S_LE(1), 0, 0, U16_TO_U8S_LE(MS_OS_SIZE - 10),
    U16_TO_U8S_LE(8), U16_TO_U8S_LE(2), IF_DAP, 0, U16_TO_U8S_LE(MS_OS_SIZE - 18),
    U16_TO_U8S_LE(20), U16_TO_U8S_LE(3), 'W', 'I', 'N', 'U', 'S', 'B', 0, 0,
    0, 0, 0, 0, 0, 0, 0, 0,
    U16_TO_U8S_LE(132), U16_TO_U8S_LE(4), U16_TO_U8S_LE(7), U16_TO_U8S_LE(42),
    UTF16('D'), UTF16('e'), UTF16('v'), UTF16('i'), UTF16('c'), UTF16('e'),
    UTF16('I'), UTF16('n'), UTF16('t'), UTF16('e'), UTF16('r'), UTF16('f'),
    UTF16('a'), UTF16('c'), UTF16('e'), UTF16('G'), UTF16('U'), UTF16('I'),
    UTF16('D'), UTF16('s'), UTF16(0), U16_TO_U8S_LE(80),
    // Standard CMSIS-DAP v2 interface {CDB3B5AD-293B-4663-AA36-1AAE46463776}.
    UTF16('{'), UTF16('C'), UTF16('D'), UTF16('B'), UTF16('3'), UTF16('B'),
    UTF16('5'), UTF16('A'), UTF16('D'), UTF16('-'), UTF16('2'), UTF16('9'),
    UTF16('3'), UTF16('B'), UTF16('-'), UTF16('4'), UTF16('6'), UTF16('6'),
    UTF16('3'), UTF16('-'), UTF16('A'), UTF16('A'), UTF16('3'), UTF16('6'),
    UTF16('-'), UTF16('1'), UTF16('A'), UTF16('A'), UTF16('E'), UTF16('4'),
    UTF16('6'), UTF16('4'), UTF16('6'), UTF16('3'), UTF16('7'), UTF16('7'),
    UTF16('6'), UTF16('}'), UTF16(0), UTF16(0),
};

_Static_assert(sizeof(config) == CONFIG_SIZE, "USB configuration size");
_Static_assert(sizeof(bos) == BOS_SIZE, "USB BOS size");
_Static_assert(sizeof(ms_os) == MS_OS_SIZE, "Microsoft OS descriptor size");

const uint8_t *tud_descriptor_device_cb(void) { return (const uint8_t *)&device; }
const uint8_t *tud_descriptor_configuration_cb(uint8_t index) { return index == 0 ? config : NULL; }
const uint8_t *tud_descriptor_bos_cb(void) { return bos; }

bool tud_vendor_control_xfer_cb(uint8_t rhport, uint8_t stage, const tusb_control_request_t *request) {
    if (stage != CONTROL_STAGE_SETUP) return true;
    if (request->bmRequestType != 0xC0 || request->bRequest != USB_MS_REQUEST ||
        request->wValue != 0 || request->wIndex != 7) return false;
    return tud_control_xfer(rhport, request, (void *)ms_os, sizeof(ms_os));
}

const uint16_t *tud_descriptor_string_cb(uint8_t index, uint16_t language) {
    (void)language;
    static uint16_t descriptor[32];
    static const char *const strings[] = {
        [STR_VENDOR] = "Power-uTrace",
#ifdef SWD_PIN_TEST
        [STR_PRODUCT] = "Power-uTrace SWD Pin Test",
        [STR_DAP] = "SWD Pin Test",
#else
        [STR_PRODUCT] = "Power-uTrace Senior CMSIS-DAP",
        [STR_DAP] = "CMSIS-DAP v2",
#endif
        [STR_CDC] = "Power-uTrace Senior Logic",
    };
    size_t length;
    if (index == STR_LANG) {
        descriptor[1] = 0x0409;
        length = 1;
    } else {
        char serial[17];
        const char *value;
        if (index == STR_SERIAL) {
            pico_get_unique_board_id_string(serial, sizeof(serial));
            value = serial;
        } else {
            if (index >= TU_ARRAY_SIZE(strings) || !strings[index]) return NULL;
            value = strings[index];
        }
        length = strlen(value);
        for (size_t i = 0; i < length; ++i) descriptor[i + 1] = (uint8_t)value[i];
    }
    descriptor[0] = (TUSB_DESC_STRING << 8) | (2 * length + 2);
    return descriptor;
}
