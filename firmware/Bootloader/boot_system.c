#include "stm32f1xx.h"
#include "boot_layout.h"
#include "tusb.h"

volatile uint32_t bl_millis;

static void set_mode(GPIO_TypeDef *port, uint32_t pin, uint32_t mode)
{
    volatile uint32_t *reg = pin < 8U ? &port->CRL : &port->CRH;
    uint32_t shift = (pin & 7U) * 4U;
    *reg = (*reg & ~(0xFUL << shift)) | (mode << shift);
}

void SystemInit(void)
{
    RCC->APB2ENR |= RCC_APB2ENR_AFIOEN | RCC_APB2ENR_IOPAEN |
                    RCC_APB2ENR_IOPBEN | RCC_APB2ENR_IOPCEN;
    (void)RCC->APB2ENR;
    /* Establish the board's hardware safe state before touching USB or Flash. */
    GPIOB->BRR = (1UL<<14) | (1UL<<15) | (1UL<<8) | (1UL<<9) | (1UL<<5);
    GPIOB->BSRR = 0x1C03UL | (1UL<<6) | (1UL<<7);
    GPIOA->BSRR = (1UL<<8) | (1UL<<4) | (1UL<<10);
    GPIOA->BRR = (1UL<<3) | (1UL<<5) | (1UL<<7) | (1UL<<9) | (1UL<<15);
    GPIOC->BRR = 1UL<<15;
    AFIO->MAPR = AFIO_MAPR_SWJ_CFG_JTAGDISABLE;
    for (uint32_t pin=0; pin<16U; ++pin) {
        set_mode(GPIOB,pin,(pin==2U || pin==3U || pin==4U || pin==13U)?8U:
                              (pin==6U || pin==7U)?6U:2U);
    }
    set_mode(GPIOA,3,2); set_mode(GPIOA,4,8); set_mode(GPIOA,5,2);
    set_mode(GPIOA,7,2); set_mode(GPIOA,8,2); set_mode(GPIOA,9,2);
    set_mode(GPIOA,10,2); set_mode(GPIOA,11,4); set_mode(GPIOA,12,4);
    set_mode(GPIOA,15,8); set_mode(GPIOC,13,4); set_mode(GPIOC,14,4); set_mode(GPIOC,15,6);

    RCC->CR |= RCC_CR_HSION;
    while ((RCC->CR & RCC_CR_HSIRDY)==0U) { }
    RCC->CFGR=0;
    RCC->CR &= ~(RCC_CR_PLLON | RCC_CR_HSEBYP | RCC_CR_CSSON);
    RCC->CR |= RCC_CR_HSEON;
    uint32_t budget=1000000UL;
    while ((RCC->CR & RCC_CR_HSERDY)==0U && --budget) { }
    if (budget) {
        FLASH->ACR=FLASH_ACR_PRFTBE|FLASH_ACR_LATENCY_2;
        RCC->CFGR=RCC_CFGR_PPRE1_DIV2|RCC_CFGR_ADCPRE_DIV6|RCC_CFGR_PLLSRC|RCC_CFGR_PLLMULL9;
        RCC->CR|=RCC_CR_PLLON; budget=1000000UL;
        while ((RCC->CR & RCC_CR_PLLRDY)==0U && --budget) { }
        if (budget) { RCC->CFGR|=RCC_CFGR_SW_PLL; budget=1000000UL;
            while ((RCC->CFGR & RCC_CFGR_SWS)!=RCC_CFGR_SWS_PLL && --budget) { }
        }
    }
    SCB->VTOR=BL_FLASH_BASE;
}

void SysTick_Handler(void) { ++bl_millis; }
void USB_HP_CAN1_TX_IRQHandler(void) { extern void tud_int_handler(uint8_t); tud_int_handler(0); }
void USB_LP_CAN1_RX0_IRQHandler(void) { extern void tud_int_handler(uint8_t); tud_int_handler(0); }
uint32_t tusb_time_millis_api(void) { return bl_millis; }
void dcd_connect(uint8_t port) { (void)port; }
void dcd_disconnect(uint8_t port) { (void)port; }
