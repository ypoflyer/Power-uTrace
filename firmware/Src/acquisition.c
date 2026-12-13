#include "board.h"
#include <string.h>
#define DMA_PAIRS 32U
#define RING_SIZE 128U
static volatile uint32_t dma_pairs[DMA_PAIRS];
static fast_sample_t ring[RING_SIZE];
static volatile uint32_t head, tail;
static volatile uint64_t trigger_index;
static uint64_t first_trigger_us;
static uint32_t last_epoch;
static bool running;

static bool adc_calibrate(ADC_TypeDef *adc)
{
    adc->CR2 = ADC_CR2_ADON; Board_DelayUs(10);
    adc->CR2 |= ADC_CR2_RSTCAL;
    uint32_t deadline = uptime_ms + 10U;
    while (adc->CR2 & ADC_CR2_RSTCAL) { if ((int32_t)(uptime_ms - deadline) >= 0) { return false; } }
    adc->CR2 |= ADC_CR2_CAL;
    deadline = uptime_ms + 10U;
    while (adc->CR2 & ADC_CR2_CAL) { if ((int32_t)(uptime_ms - deadline) >= 0) { return false; } }
    return true;
}
void Board_AcqInit(void)
{
    RCC->APB2ENR |= RCC_APB2ENR_ADC1EN | RCC_APB2ENR_ADC2EN;
    RCC->AHBENR |= RCC_AHBENR_DMA1EN;
    RCC->APB1ENR |= RCC_APB1ENR_TIM3EN;
    if (!adc_calibrate(ADC1) || !adc_calibrate(ADC2)) { Power_Stop(FAULT_INTERNAL); return; }
    ADC1->CR1 = ADC_CR1_DUALMOD_1 | ADC_CR1_DUALMOD_2; /* Regular simultaneous. */
    ADC2->CR1 = 0;
    ADC1->SMPR2 = 5UL; ADC2->SMPR2 = 5UL << 3; /* 55.5 cycles, both ADCs. */
    ADC1->SQR1 = 0; ADC1->SQR3 = 0;
    ADC2->SQR1 = 0; ADC2->SQR3 = 1;
    ADC1->CR2 = ADC_CR2_ADON | ADC_CR2_DMA | ADC_CR2_EXTTRIG | ADC_CR2_EXTSEL_2;
    ADC2->CR2 = ADC_CR2_ADON | ADC_CR2_EXTTRIG;
    DMA1_Channel1->CPAR = (uint32_t)&ADC1->DR;
    DMA1_Channel1->CMAR = (uint32_t)dma_pairs;
    DMA1_Channel1->CNDTR = DMA_PAIRS;
    DMA1_Channel1->CCR = DMA_CCR1_PL_1 | DMA_CCR1_MSIZE_1 | DMA_CCR1_PSIZE_1 |
                         DMA_CCR1_MINC | DMA_CCR1_CIRC | DMA_CCR1_HTIE | DMA_CCR1_TCIE | DMA_CCR1_TEIE;
    TIM3->PSC = SystemCoreClock / 1000000UL - 1U; TIM3->ARR = FAST_PERIOD_US - 1U;
    TIM3->EGR = TIM_EGR_UG; TIM3->SR = 0; TIM3->CR2 = TIM_CR2_MMS_1;
    TIM3->DIER = TIM_DIER_UIE;
    NVIC_SetPriority(TIM3_IRQn, 2); NVIC_EnableIRQ(TIM3_IRQn);
    NVIC_SetPriority(DMA1_Channel1_IRQn, 3); NVIC_EnableIRQ(DMA1_Channel1_IRQn);
    Board_AcqPause(false);
}
void Board_AcqPause(bool paused)
{
    TIM3->CR1 = 0; DMA1_Channel1->CCR &= ~(uint32_t)DMA_CCR1_EN;
    running = false;
    if (!paused) {
        head = tail = 0; DMA1_Channel1->CNDTR = DMA_PAIRS;
        DMA1->IFCR = DMA_IFCR_CGIF1; TIM3->CNT = 0; TIM3->SR = 0;
        first_trigger_us = Board_TimeUs() + FAST_PERIOD_US - trigger_index * FAST_PERIOD_US;
        last_epoch = g_range_epoch_isr;
        DMA1_Channel1->CCR |= DMA_CCR1_EN; TIM3->CR1 = TIM_CR1_CEN; running = true;
    }
}
void TIM3_IRQHandler(void)
{
    if (TIM3->SR & TIM_SR_UIF) { TIM3->SR = 0; ++trigger_index; }
}
uint64_t Board_SampleIndex(void)
{
    uint32_t mask = __get_PRIMASK(); __disable_irq(); uint64_t index = trigger_index;
    __set_PRIMASK(mask); return index;
}
static void completed_half(uint32_t offset)
{
    const uint32_t count = DMA_PAIRS / 2U;
    uint64_t end_index = trigger_index;
    uint32_t epoch = g_range_epoch_isr;
    uint8_t range = g_range_isr;
    uint8_t quality = Q_I_VALID | Q_V_VALID;
    if (epoch != last_epoch) { range = 255; quality = Q_SETTLING; }
    last_epoch = epoch;
    if ((int32_t)(uptime_ms - g_device.range_ready_ms) < 0) { quality = (uint8_t)((quality & ~Q_I_VALID) | Q_SETTLING); }
    for (uint32_t i = 0; i < count; ++i) {
        uint32_t next = (head + 1U) & (RING_SIZE - 1U);
        if (next == tail) { ++g_diag.acq_lost_samples; ++g_diag.acq_gap_count; continue; }
        fast_sample_t *s = &ring[head];
        uint32_t value = dma_pairs[offset + i];
        s->index = end_index - count + i;
        s->t_us = first_trigger_us + s->index * FAST_PERIOD_US;
        s->raw_i = (uint16_t)(value & 0xFFFU); s->raw_v = (uint16_t)((value >> 16) & 0xFFFU);
        s->range = range; s->quality = quality;
        if (g_device.on_at_us && s->t_us>=g_device.on_at_us &&
            (g_device.off_at_us<g_device.on_at_us || s->t_us<g_device.off_at_us)) { s->quality|=Q_OUTPUT_ON; }
        __DMB(); head = next;
        ++g_diag.adc_samples;
    }
    ++g_diag.adc_blocks;
}
void DMA1_Channel1_IRQHandler(void)
{
    uint32_t flags = DMA1->ISR; DMA1->IFCR = DMA_IFCR_CGIF1;
    if (flags & DMA_ISR_TEIF1) { ++g_diag.acq_gap_count; GPIOB->BRR = (1UL << 14) | (1UL << 15); return; }
    if ((flags & (DMA_ISR_HTIF1 | DMA_ISR_TCIF1)) == (DMA_ISR_HTIF1 | DMA_ISR_TCIF1)) {
        ++g_diag.acq_gap_count; g_diag.acq_lost_samples += DMA_PAIRS;
        last_epoch = ~g_range_epoch_isr;
        return;
    }
    if (flags & DMA_ISR_HTIF1) { completed_half(0); }
    if (flags & DMA_ISR_TCIF1) { completed_half(DMA_PAIRS / 2U); }
}
bool Board_AcqPop(fast_sample_t *out)
{
    if (tail == head) { return false; }
    *out = ring[tail]; __DMB(); tail = (tail + 1U) & (RING_SIZE - 1U); return true;
}
void Board_AuxTask(void)
{
    static uint32_t deadline;
    if ((int32_t)(uptime_ms - deadline) < 0 || !running || TIM3->CNT<100U || TIM3->CNT>700U) { return; }
    deadline = uptime_ms + 100U;
    /* ADC2 injected auxiliary conversions do not change its regular CH1 sequence. */
    ADC2->SMPR2 |= (7UL << 6) | (7UL << 18);
    ADC2->JSQR = (2UL << 15); ADC2->CR2 |= ADC_CR2_JEXTSEL | ADC_CR2_JEXTTRIG;
    ADC2->SR &= ~(uint32_t)ADC_SR_JEOC; ADC2->CR2 |= ADC_CR2_JSWSTART;
    uint64_t start = Board_TimeUs();
    while (!(ADC2->SR & ADC_SR_JEOC)) { if (Board_TimeUs() - start > 1000U) { return; } }
    g_device.temp_raw = (uint16_t)ADC2->JDR1;
    ADC2->JSQR = (6UL << 15); ADC2->SR &= ~(uint32_t)ADC_SR_JEOC; ADC2->CR2 |= ADC_CR2_JSWSTART;
    start = Board_TimeUs();
    while (!(ADC2->SR & ADC_SR_JEOC)) { if (Board_TimeUs() - start > 1000U) { return; } }
    g_device.vpre_raw = (uint16_t)ADC2->JDR1;
    g_device.vpre_uV = (uint32_t)(((uint64_t)g_device.vpre_raw * 6600000U + 2047U) / 4095U);
    g_device.vpre_time_ms=uptime_ms;
}
