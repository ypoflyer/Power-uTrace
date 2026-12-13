#include "stm32f1xx.h"
#include "boot_layout.h"
#include "tusb.h"

int main(void)
{
    (void)SysTick_Config(72000UL);
    uint32_t request=*(volatile uint32_t *)BL_REQUEST_ADDR;
    *(volatile uint32_t *)BL_REQUEST_ADDR=0;
    uint32_t key=(GPIOA->IDR&(1UL<<15))!=0U;
    if(BL_AppValid() && request!=BL_REQUEST_MAGIC && !key){BL_JumpToApp();}
    BL_UsbInit();
    for(;;){BL_UsbTask();}
}
