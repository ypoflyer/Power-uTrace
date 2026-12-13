#include "board.h"
int main(void)
{
    g_diag.magic=0x50555433UL; g_diag.version=FW_VERSION; g_diag.stage=1;
    Board_Init(); App_Init();
    Calibration_Init(); Protocol_Init(); Power_Init(); Keys_Init();
    if (SystemCoreClock!=72000000UL) { Power_Stop(FAULT_INTERNAL); }
    (void)Lcd_Init(); Ui_Init();
    if (SystemCoreClock==72000000UL) { Board_AcqInit(); Ads_Init(); Usb_Init(); }
    g_diag.stage=2;
    for (;;) {
        Power_Task(); Keys_Task(); Usb_Task();
        fast_sample_t sample;
        for (uint32_t i=0;i<64U && Board_AcqPop(&sample);++i) { App_OnFast(&sample); Protocol_Task(); }
        Board_AuxTask(); Ads_Task(); App_Task(); Protocol_Task();
        Ui_Task(); ++g_diag.loop_count;
    }
}
