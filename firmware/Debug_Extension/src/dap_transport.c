#include "DAP_config.h"
#include "DAP.h"
#include "tusb.h"

static uint8_t packet[DAP_PACKET_SIZE];
static uint16_t pending;
static bool had_link;
void swo_reset(void);

static bool transfer_fits(const uint8_t *msg, size_t len) {
    if (len < 3) return false;
    unsigned request = 3, response = 3;
    for (unsigned i = 0; i < msg[2]; ++i) {
        if (request >= len) return false;
        const uint8_t op = msg[request++];
        if (!(op & DAP_TRANSFER_RnW) || (op & DAP_TRANSFER_MATCH_VALUE)) request += 4;
        if ((op & DAP_TRANSFER_RnW) && !(op & DAP_TRANSFER_MATCH_VALUE)) response += 4;
        if (op & DAP_TRANSFER_TIMESTAMP) response += 4;
        if (request > len || response > DAP_PACKET_SIZE) return false;
    }
    return true;
}

static bool sequence_fits(const uint8_t *msg, size_t len) {
    if (len < 2) return false;
    unsigned request = 2, response = 2;
    for (unsigned i = 0; i < msg[1]; ++i) {
        if (request >= len) return false;
        uint8_t op = msg[request++];
        unsigned cycles = op & SWD_SEQUENCE_CLK;
        unsigned bytes = cycles ? (cycles + 7) / 8 : 8;
        if (op & SWD_SEQUENCE_DIN) response += bytes;
        else request += bytes;
        if (request > len || response > DAP_PACKET_SIZE) return false;
    }
    return true;
}

static bool command_fits(const uint8_t *msg, size_t len) {
    switch (msg[0]) {
        case ID_DAP_Info: case ID_DAP_Connect: case ID_DAP_SWD_Configure:
        case ID_DAP_SWO_Transport: case ID_DAP_SWO_Mode: case ID_DAP_SWO_Control:
        case ID_DAP_SWO_ExtendedStatus: return len >= 2;
        case ID_DAP_HostStatus: case ID_DAP_Delay: case ID_DAP_SWO_Data: return len >= 3;
        case ID_DAP_Disconnect: case ID_DAP_ResetTarget: case ID_DAP_SWO_Status: return true;
        case ID_DAP_SWJ_Clock: case ID_DAP_SWO_Baudrate: return len >= 5;
        case ID_DAP_SWJ_Pins: return len >= 7;
        case ID_DAP_TransferConfigure: return len >= 6;
        case ID_DAP_WriteABORT: return len >= 6;
        case ID_DAP_SWJ_Sequence:
            return len >= 2 && len >= 2U + (msg[1] ? (msg[1] + 7U) / 8U : 32U);
        case ID_DAP_SWD_Sequence: return sequence_fits(msg, len);
        case ID_DAP_Transfer: return transfer_fits(msg, len);
        case ID_DAP_TransferBlock: {
            if (len < 5) return false;
            unsigned bytes = 4U * read_le16(msg + 2);
            return msg[4] & DAP_TRANSFER_RnW ? 4U + bytes <= DAP_PACKET_SIZE : 5U + bytes <= len;
        }
        default: return false;
    }
}

void tud_vendor_rx_cb(uint8_t interface, const uint8_t *buffer, uint16_t size) {
    if (interface != 0 || size == 0 || size > sizeof(packet) || pending) return;
    if (buffer[0] == ID_DAP_TransferAbort) {
        DAP_TransferAbort = 1;
        return;
    }
    memcpy(packet, buffer, size);
    pending = size;
}

static bool requires_target(uint8_t command) {
    switch (command) {
        case ID_DAP_ResetTarget: case ID_DAP_SWJ_Pins: case ID_DAP_SWJ_Sequence:
        case ID_DAP_SWD_Sequence: case ID_DAP_Transfer: case ID_DAP_TransferBlock:
        case ID_DAP_WriteABORT: return true;
        default: return false;
    }
}

static uint16_t command(uint8_t *response, size_t length) {
    uint8_t id = packet[0];
    response[0] = id;
    if (!command_fits(packet, length)) {
        response[0] = ID_DAP_Invalid;
        return 1;
    }
    if (id == ID_DAP_Connect && !probe_ready()) return 2;
    if (requires_target(id) && !probe_connected()) {
        if (id == ID_DAP_Transfer) {
            response[2] = DAP_TRANSFER_ERROR;
            return 3;
        }
        if (id == ID_DAP_TransferBlock) {
            response[3] = DAP_TRANSFER_ERROR;
            return 4;
        }
        if (id != ID_DAP_SWJ_Pins) response[1] = DAP_ERROR;
        return 2;
    }
    if (id == ID_DAP_SWJ_Clock) {
        uint32_t hz = read_le32(packet + 1);
        if (hz > 4000000) write_le32(packet + 1, 4000000);
        if (hz < 10000) { response[1] = DAP_ERROR; return 2; }
    }
    if (id == ID_DAP_SWJ_Pins && read_le32(packet + 3) > 20000) write_le32(packet + 3, 20000);
    if (id == ID_DAP_TransferConfigure) {
        if (packet[1] > 32) packet[1] = 32;
        if (read_le16(packet + 2) > 100) write_le16(packet + 2, 100);
        if (read_le16(packet + 4) > 16) write_le16(packet + 4, 16);
    }
    probe_command_begin();
    // The low halfword is the USB response length. Padding short replies
    // to the bulk endpoint size leaves larger WinUSB reads waiting for more.
    const uint16_t size = (uint16_t)DAP_ProcessCommand(packet, response);
    probe_command_end();
    if (id == ID_DAP_Info && packet[1] == DAP_ID_CAPABILITIES) response[2] &= (uint8_t)~(1U << 4);
    if (id == ID_DAP_Connect && !probe_connected()) response[1] = DAP_PORT_DISABLED;
    if (id == ID_DAP_Disconnect) swo_reset();
    return size;
}

void dap_transport_poll(void) {
    if (had_link && !probe_connected()) swo_reset();
    had_link = probe_connected();
    if (!pending || tud_vendor_n_write_available(0) < DAP_PACKET_SIZE) return;
    uint8_t response[DAP_PACKET_SIZE] = {0};
    const uint16_t size = command(response, pending);
    pending = 0;
    tud_vendor_write(response, size);
    had_link = probe_connected();
}

void dap_transport_reset(void) {
    pending = 0;
    had_link = false;
    swo_reset();
    DAP_Setup();
}

