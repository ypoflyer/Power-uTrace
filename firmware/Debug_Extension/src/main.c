#include "hardware/clocks.h"
#include "hardware/watchdog.h"
#include "logic.h"
#include "probe.h"
#include "tusb.h"

void swo_init(void);
void dap_transport_poll(void);
void dap_transport_reset(void);
void logic_protocol_poll(void);
void logic_protocol_reset(void);

static bool active;

static void update_link(bool enabled) {
    if (active == enabled) return;
    active = enabled;
    probe_set_online(enabled);
    logic_set_online(enabled);
    if (!enabled) dap_transport_reset();
    logic_protocol_reset();
}

void tud_mount_cb(void) { update_link(true); }
void tud_umount_cb(void) { update_link(false); }
void tud_suspend_cb(bool remote_wakeup_enabled) {
    (void)remote_wakeup_enabled;
    update_link(false);
}
void tud_resume_cb(void) { update_link(tud_mounted()); }

int main(void) {
    logic_init();
    probe_init();
    set_sys_clock_khz(125000, true);
    swo_init();
    dap_transport_reset();
    if (!tusb_init()) panic("USB initialization failed");
    watchdog_enable(2000, true);

    for (;;) {
        tud_task();
        update_link(tud_mounted() && !tud_suspended());
        if (active) {
            logic_poll();
            dap_transport_poll();
        }
        logic_protocol_poll();
        watchdog_update();
    }
}
