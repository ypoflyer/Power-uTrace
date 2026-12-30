#include <inttypes.h>
#include <stdio.h>
#include <string.h>
#include "pico/bootrom.h"
#include "pico/time.h"
#include "logic.h"
#include "probe.h"
#include "tusb.h"

static char line[80], reply[128];
static size_t used, reply_offset, reply_size;
static bool discard, open;
static const uint8_t *data;
static uint32_t data_left;
static bool boot_pending;
static absolute_time_t boot_deadline;

void logic_protocol_reset(void) {
    probe_release_level();
    open = false;
    discard = false;
    used = reply_offset = reply_size = data_left = 0;
    if (tud_ready()) {
        tud_cdc_read_flush();
        tud_cdc_write_clear();
    }
}

void tud_cdc_line_state_cb(uint8_t interface, bool dtr, bool rts) {
    (void)interface;
    (void)rts;
    if (!dtr && open) {
        logic_abort();
        logic_protocol_reset();
    }
    open = dtr;
}

static bool decimal(const char *arg, uint32_t *result) {
    if (!arg || !*arg) return false;
    uint32_t value = 0;
    for (; *arg; ++arg) {
        if (*arg < '0' || *arg > '9') return false;
        uint32_t digit = (uint32_t)(*arg - '0');
        if (value > (UINT32_MAX - digit) / 10) return false;
        value = value * 10 + digit;
    }
    *result = value;
    return true;
}

static const char *const states[] = {
    [LOGIC_IDLE] = "IDLE",
    [LOGIC_ARMED] = "ARMED",
    [LOGIC_COMPLETE] = "COMPLETE",
    [LOGIC_TIMEOUT] = "TIMEOUT",
};

static void command(char *input) {
    char *save;
    const char *verb = strtok_r(input, " \t", &save);
    if (!verb) return;
    const char *args[4];
    size_t argc = 0;
    for (; argc < TU_ARRAY_SIZE(args); ++argc) {
        args[argc] = strtok_r(NULL, " \t", &save);
        if (!args[argc]) break;
    }
    strcpy(reply, "ERR SYNTAX\n");
    uint32_t a, b, channel = 0;
    if (strcmp(verb, "STATUS") == 0 && argc == 0) {
        snprintf(reply, sizeof(reply), "OK STATUS 1 %u %u %s %" PRIu32 " %" PRIu32 " %u %u %u %u\n",
            (unsigned)logic_range(), (unsigned)logic_ready(), states[logic_state()],
            logic_rate(), logic_count(), (unsigned)probe_vtref(), (unsigned)probe_vio(),
            (unsigned)probe_ready(), (unsigned)probe_connected());
    } else if (strcmp(verb, "SWD") == 0 && argc == 1) {
        if (strcmp(args[0], "AUTO") == 0) a = 0;
        else if (strcmp(args[0], "1800") == 0) a = 1800;
        else if (strcmp(args[0], "3300") == 0) a = 3300;
        else a = UINT32_MAX;
        if (a == UINT32_MAX) strcpy(reply, "ERR RANGE\n");
        else if (logic_state() == LOGIC_ARMED || !probe_set_level((uint16_t)a)) {
            strcpy(reply, "ERR BUSY\n");
        } else {
            snprintf(reply, sizeof(reply), "OK SWD %s\n", args[0]);
        }
    } else if (strcmp(verb, "RANGE") == 0 && argc == 1 && decimal(args[0], &a)) {
        if (a != 1800 && a != 3300 && a != 5000) strcpy(reply, "ERR RANGE\n");
        else strcpy(reply, logic_set_range((uint16_t)a) ? "OK RANGE\n" : "ERR BUSY\n");
    } else if (strcmp(verb, "CAPTURE") == 0 && argc >= 2 && decimal(args[0], &a) && decimal(args[1], &b)) {
        enum logic_edge edge = LOGIC_IMMEDIATE;
        if (argc == 4 && decimal(args[3], &channel) && !strtok_r(NULL, " \t", &save)) {
            if (strcmp(args[2], "RISE") == 0) edge = LOGIC_RISING;
            else if (strcmp(args[2], "FALL") == 0) edge = LOGIC_FALLING;
        }
        if (argc == 2 || edge != LOGIC_IMMEDIATE) {
            if (logic_state() == LOGIC_ARMED) strcpy(reply, "ERR BUSY\n");
            else if (!logic_ready()) strcpy(reply, "ERR SETTLING\n");
            else if (channel >= LOGIC_CHANNELS || !logic_start(a, b, edge, (uint8_t)channel)) strcpy(reply, "ERR LIMIT\n");
            else snprintf(reply, sizeof(reply), "OK CAPTURE %" PRIu32 " %" PRIu32 "\n",
                logic_rate(), logic_count());
        }
    } else if (strcmp(verb, "READ") == 0 && argc == 2 && decimal(args[0], &a) && decimal(args[1], &b)) {
        if (logic_state() != LOGIC_COMPLETE) strcpy(reply, "ERR NO_DATA\n");
        else if (b == 0 || a >= logic_count() || b > logic_count() - a) strcpy(reply, "ERR LIMIT\n");
        else {
            data = logic_samples() + a;
            data_left = b;
            snprintf(reply, sizeof(reply), "OK DATA %" PRIu32 "\n", b);
        }
    } else if (strcmp(verb, "ABORT") == 0 && argc == 0) {
        logic_abort();
        strcpy(reply, "OK ABORT\n");
    } else if (strcmp(verb, "BOOTSEL") == 0 && argc == 0) {
        if (logic_state() == LOGIC_ARMED || probe_connected()) {
            strcpy(reply, "ERR BUSY\n");
        } else {
            strcpy(reply, "OK BOOTSEL\n");
            boot_pending = true;
            boot_deadline = make_timeout_time_ms(250);
        }
    }
    reply_offset = 0;
    reply_size = strlen(reply);
}

static void send_reply(void) {
    if (reply_offset < reply_size) {
        reply_offset += tud_cdc_write(reply + reply_offset, (uint32_t)(reply_size - reply_offset));
    }
    if (reply_offset == reply_size && data_left) {
        uint32_t written = tud_cdc_write(data, TU_MIN(data_left, tud_cdc_write_available()));
        data += written;
        data_left -= written;
    }
    tud_cdc_write_flush();
}

void logic_protocol_poll(void) {
    if (boot_pending) {
        if (time_reached(boot_deadline)) {
            probe_set_online(false);
            logic_set_online(false);
            tud_disconnect();
            sleep_ms(20);
            reset_usb_boot(0, 0);
        }
        if (tud_cdc_connected()) send_reply();
        return;
    }
    if (!tud_cdc_connected()) return;
    open = true;
    if (reply_offset < reply_size || data_left) {
        send_reply();
        return;
    }
    // Bound work per poll so CDC cannot monopolize the CMSIS-DAP interface.
    for (unsigned budget = 0; budget < sizeof(line) && tud_cdc_available(); ++budget) {
        int byte = tud_cdc_read_char();
        if (byte == '\r') continue;
        if (byte == '\n') {
            if (discard) {
                strcpy(reply, "ERR SYNTAX\n");
                reply_offset = 0;
                reply_size = strlen(reply);
            } else {
                line[used] = 0;
                command(line);
            }
            used = 0;
            discard = false;
            send_reply();
            return;
        }
        if (discard || used == sizeof(line) - 1 || (byte != '\t' && (byte < 32 || byte > 126))) {
            discard = true;
        } else {
            line[used++] = (char)byte;
        }
    }
}
