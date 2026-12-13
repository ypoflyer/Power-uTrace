#include "board.h"
uint32_t SystemCoreClock = 8000000UL;
static bool wait_bit(volatile uint32_t *reg, uint32_t bit, uint32_t value)
{
    uint32_t budget = 2000000UL;
    while ((*reg & bit) != value) { if (--budget == 0U) { return false; } }
    return true;
}
void SystemInit(void)
{
    Board_SafeInit();
    RCC->CR |= RCC_CR_HSION;
    (void)wait_bit(&RCC->CR, RCC_CR_HSIRDY, RCC_CR_HSIRDY);
    RCC->CFGR = 0;
    (void)wait_bit(&RCC->CFGR, RCC_CFGR_SWS, 0);
    RCC->CR &= ~(RCC_CR_PLLON | RCC_CR_HSEBYP | RCC_CR_CSSON);
    RCC->CIR = 0x009F0000UL;
    RCC->CR |= RCC_CR_HSEON;
    if (wait_bit(&RCC->CR, RCC_CR_HSERDY, RCC_CR_HSERDY)) {
        FLASH->ACR = FLASH_ACR_PRFTBE | FLASH_ACR_LATENCY_2;
        /* HSE 8 MHz -> PLL x9; APB1 36 MHz, ADC 12 MHz, USB 48 MHz. */
        RCC->CFGR = RCC_CFGR_PPRE1_DIV2 | RCC_CFGR_ADCPRE_DIV6 |
                    RCC_CFGR_PLLSRC | RCC_CFGR_PLLMULL9;
        RCC->CR |= RCC_CR_PLLON;
        if (wait_bit(&RCC->CR, RCC_CR_PLLRDY, RCC_CR_PLLRDY)) {
            RCC->CFGR |= RCC_CFGR_SW_PLL;
            if (wait_bit(&RCC->CFGR, RCC_CFGR_SWS, RCC_CFGR_SWS_PLL)) { RCC->CR |= RCC_CR_CSSON; }
        }
    }
#ifdef FW_APP_RELOCATED
    SCB->VTOR = 0x08003000UL;
#else
    SCB->VTOR = FLASH_BASE;
#endif
}
void SystemCoreClockUpdate(void)
{
    SystemCoreClock = ((RCC->CFGR & RCC_CFGR_SWS) == RCC_CFGR_SWS_PLL) ? 72000000UL : 8000000UL;
}
