#include "board.h"
#include <string.h>

volatile uint32_t uptime_ms;
volatile uint32_t g_range_epoch_isr;
volatile uint8_t g_range_isr = 3;
static volatile uint64_t time_high;
#ifdef FW_APP_RELOCATED
void Board_EnterBootloader(void)
{
    __disable_irq();
    Board_EmergencyOff();
    *(volatile uint32_t *)0x20004FFCUL=0x42524C51UL;
    __DSB();
    NVIC_SystemReset();
}
#endif
static void mode(GPIO_TypeDef *p, uint32_t pin, uint32_t value)
{
    volatile uint32_t *reg = pin < 8U ? &p->CRL : &p->CRH;
    uint32_t shift = (pin & 7U) * 4U;
    *reg = (*reg & ~(0xFUL << shift)) | (value << shift);
}
void Board_EmergencyOff(void)
{
    GPIOB->BRR = (1UL << 14) | (1UL << 15) | (1UL << 8) | (1UL << 9);
    GPIOB->BSRR = 0x1C03UL;
    if ((RCC->APB2ENR & RCC_APB2ENR_TIM1EN) != 0U) { TIM1->BDTR &= ~TIM_BDTR_MOE; }
    GPIOA->BSRR = 1UL << 8;
    mode(GPIOA, 8, 2);
}
void Board_SafeInit(void)
{
    RCC->APB2ENR |= RCC_APB2ENR_AFIOEN | RCC_APB2ENR_IOPAEN | RCC_APB2ENR_IOPBEN | RCC_APB2ENR_IOPCEN;
    (void)RCC->APB2ENR;
    Board_EmergencyOff();
    GPIOB->BRR = (1UL << 5) | (1UL << 2) | (1UL << 3) | (1UL << 4) | (1UL << 13);
    GPIOB->BSRR = (1UL << 6) | (1UL << 7);
    GPIOA->BRR = (1UL << 3) | (1UL << 5) | (1UL << 7) | (1UL << 9) | (1UL << 15);
    GPIOA->BSRR = (1UL << 4) | (1UL << 10);
    GPIOC->BRR = 1UL << 15;
    AFIO->MAPR = AFIO_MAPR_SWJ_CFG_JTAGDISABLE;
    for (uint32_t pin = 0; pin < 3; ++pin) { mode(GPIOA, pin, 0); }
    mode(GPIOA, 6, 0); mode(GPIOA, 3, 2); mode(GPIOA, 4, 8);
    mode(GPIOA, 5, 2); mode(GPIOA, 7, 2); mode(GPIOA, 9, 2); mode(GPIOA, 10, 2); mode(GPIOA, 15, 8);
    mode(GPIOA, 11, 4); mode(GPIOA, 12, 4);
    for (uint32_t pin = 0; pin < 16; ++pin) {
        if ((pin == 2U) || (pin == 3U) || (pin == 4U) || (pin == 13U)) { mode(GPIOB, pin, 8); }
        else if ((pin == 6U) || (pin == 7U)) { mode(GPIOB, pin, 6); }
        else { mode(GPIOB, pin, 2); }
    }
    mode(GPIOC, 13, 4); mode(GPIOC, 14, 4); mode(GPIOC, 15, 6);
}
void Board_Init(void)
{
    SystemCoreClockUpdate();
    g_diag.clock_hz = SystemCoreClock;
    g_diag.reset_flags = RCC->CSR; RCC->CSR |= RCC_CSR_RMVF;
    NVIC_SetPriorityGrouping(3);
    /* Keep sample indices and their timebase together when a debugger halts. */
    DBGMCU->CR |= DBGMCU_CR_DBG_TIM2_STOP | DBGMCU_CR_DBG_TIM3_STOP;
    RCC->APB1ENR |= RCC_APB1ENR_TIM2EN;
    TIM2->PSC = SystemCoreClock / 1000000UL - 1U;
    TIM2->ARR = 0xFFFFU; TIM2->EGR = TIM_EGR_UG; TIM2->SR = 0;
    TIM2->DIER = TIM_DIER_UIE; TIM2->CR1 = TIM_CR1_CEN;
    NVIC_SetPriority(TIM2_IRQn, 1); NVIC_EnableIRQ(TIM2_IRQn);
    (void)SysTick_Config(SystemCoreClock / 1000U); NVIC_SetPriority(SysTick_IRQn, 6);
    RCC->APB2ENR |= RCC_APB2ENR_TIM1EN;
    TIM1->PSC = 0; TIM1->ARR = 2047; TIM1->CCR1 = 2048;
    TIM1->CCMR1 = TIM_CCMR1_OC1M_1 | TIM_CCMR1_OC1M_2 | TIM_CCMR1_OC1PE;
    TIM1->CCER = TIM_CCER_CC1E; TIM1->CR1 = TIM_CR1_ARPE;
    TIM1->EGR = TIM_EGR_UG; TIM1->BDTR = TIM_BDTR_MOE; TIM1->CR1 |= TIM_CR1_CEN;
    mode(GPIOA, 8, 0xBU);
    AFIO->EXTICR[3] = (AFIO->EXTICR[3] & ~0xFF0UL) | 0x220UL; /* EXTI13/14 -> PC. */
    EXTI->IMR |= (1UL << 13) | (1UL << 14);
    EXTI->RTSR |= (1UL << 13) | (1UL << 14);
    EXTI->FTSR &= ~((1UL << 13) | (1UL << 14));
    EXTI->PR = (1UL << 13) | (1UL << 14);
    NVIC_SetPriority(EXTI15_10_IRQn, 0); NVIC_EnableIRQ(EXTI15_10_IRQn);
}
void SysTick_Handler(void) { ++uptime_ms; }
void TIM2_IRQHandler(void) { if (TIM2->SR & TIM_SR_UIF) { TIM2->SR = 0; time_high += 65536ULL; } }
uint64_t Board_TimeUs(void)
{
    uint32_t mask = __get_PRIMASK(); __disable_irq();
    uint64_t high = time_high; uint32_t low = TIM2->CNT;
    if (TIM2->SR & TIM_SR_UIF) { high += 65536ULL; low = TIM2->CNT; }
    __set_PRIMASK(mask); return high + low;
}
void Board_DelayUs(uint32_t us)
{
    uint16_t start = (uint16_t)TIM2->CNT;
    while ((uint16_t)((uint16_t)TIM2->CNT - start) < us) { __NOP(); }
}
void Board_DelayMs(uint32_t ms)
{
    uint32_t start = uptime_ms;
    while ((uint32_t)(uptime_ms - start) < ms) { __WFI(); }
}
uint32_t Board_Keys(void)
{
    uint32_t a = GPIOA->IDR, b = GPIOB->IDR;
    return ((b >> 13) & 1U) | (((b >> 3) & 1U) << 1) | (((b >> 4) & 1U) << 2) | (((a >> 15) & 1U) << 3);
}
uint32_t Board_Faults(void) { return (GPIOC->IDR >> 13) & 3U; }
void Board_SetBuck(bool on) { if (on) { GPIOB->BSRR = 1UL << 14; } else { GPIOB->BRR = 1UL << 14; } }
void Board_SetSwitch(bool on) { if (on) { GPIOB->BSRR = 1UL << 15; } else { GPIOB->BRR = 1UL << 15; } }
void Board_SetPwm(uint16_t compare) { TIM1->CCR1 = compare > 2048U ? 2048U : compare; }
uint16_t Board_GetPwm(void) { return (uint16_t)TIM1->CCR1; }
void Board_SetRange(uint8_t range)
{
    if (range > 3U) { range = 3; }
    uint32_t mask = __get_PRIMASK(); __disable_irq();
    GPIOB->BSRR = 0x1C00UL; /* Bypass all first; then select exactly one shunt. */
    GPIOB->BSRR = ((uint32_t)(range & 3U)) | ((uint32_t)((~range) & 3U) << 16);
    if (range < 3U) { GPIOB->BRR = 1UL << (10U + range); }
    g_range_isr = range; ++g_range_epoch_isr;
    __set_PRIMASK(mask);
}
bool Board_ClearFast(void)
{
    Power_Trace(9);
    GPIOB->BSRR = 1UL << 8; Board_DelayUs(10); GPIOB->BRR = 1UL << 8;
    Board_DelayUs(10);Power_Trace(10); return (Board_Faults() & 1U) == 0U;
}
bool Board_ClearLatches(void)
{
    Board_SetBuck(false); Board_SetSwitch(false); Board_SetRange(3);
    GPIOB->BSRR = (1UL << 8) | (1UL << 9); Board_DelayUs(10);
    GPIOB->BRR = (1UL << 8) | (1UL << 9); Board_DelayUs(20);
    return Board_Faults() == 0U;
}
void EXTI15_10_IRQHandler(void)
{
    uint32_t pending = EXTI->PR;
    EXTI->PR = pending & ((1UL << 13) | (1UL << 14));
    if (pending & (1UL << 14)) { GPIOB->BRR = (1UL << 14) | (1UL << 15); }
    if (pending & (1UL << 13)) {
        GPIOB->BSRR = 0x1C03UL;
        g_range_isr = 3; ++g_range_epoch_isr;
        Power_Trace(8);
    }
}
void Board_GetUid(uint8_t *uid) { memcpy(uid, (const void *)0x1FFFF7E8UL, 12); }
static __NO_RETURN void stop_exception(uint32_t code)
{
    __disable_irq(); Board_EmergencyOff();
    GPIOB->BRR = 1UL << 5; GPIOA->BSRR = 1UL << 10;
    if (RCC->APB2ENR & RCC_APB2ENR_SPI1EN) { SPI1->CR1 &= ~SPI_CR1_SPE; }
    GPIOA->BRR = (1UL << 3) | (1UL << 5) | (1UL << 7) | (1UL << 9);
    mode(GPIOA, 5, 2); mode(GPIOA, 7, 2); GPIOC->BRR = 1UL << 15;
    g_diag.exception = code; g_diag.stage = 0xEE;
    for (;;) { __NOP(); }
}
void NMI_Handler(void) { stop_exception(2); }
void HardFault_Handler(void) { stop_exception(3); }
void MemManage_Handler(void) { stop_exception(4); }
void BusFault_Handler(void) { stop_exception(5); }
void UsageFault_Handler(void) { stop_exception(6); }
