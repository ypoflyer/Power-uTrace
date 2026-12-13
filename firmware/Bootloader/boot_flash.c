#include "stm32f1xx.h"
#include "boot_layout.h"

static int flash_wait(void)
{
    uint32_t timeout=4000000UL;
    while ((FLASH->SR & FLASH_SR_BSY)!=0U && --timeout) { }
    return timeout!=0U && (FLASH->SR & (FLASH_SR_PGERR|FLASH_SR_WRPRTERR))==0U;
}

static int flash_begin(void)
{
    if (!flash_wait()) { return 0; }
    if ((FLASH->CR & FLASH_CR_LOCK)!=0U) { FLASH->KEYR=0x45670123UL; FLASH->KEYR=0xCDEF89ABUL; }
    FLASH->SR=FLASH_SR_EOP|FLASH_SR_PGERR|FLASH_SR_WRPRTERR;
    return (FLASH->CR & FLASH_CR_LOCK)==0U;
}

static int erase_page(uint32_t address)
{
    if (!flash_wait()) { return 0; }
    FLASH->CR=FLASH_CR_PER; FLASH->AR=address; FLASH->CR=FLASH_CR_PER|FLASH_CR_STRT;
    int ok=flash_wait(); FLASH->CR=0; return ok;
}

static int program_halfword(uint32_t address,uint16_t value)
{
    if (!flash_wait()) { return 0; }
    FLASH->CR=FLASH_CR_PG; *(volatile uint16_t *)address=value;
    int ok=flash_wait(); FLASH->CR=0;
    return ok && *(volatile const uint16_t *)address==value;
}

uint32_t BL_Crc32(const uint8_t *data,uint32_t length)
{
    uint32_t crc=0xFFFFFFFFUL;
    while(length--) { crc^=*data++;
        for(uint32_t bit=0;bit<8U;++bit) { crc=(crc>>1)^((crc&1U)?0xEDB88320UL:0U); }
    }
    return ~crc;
}

int BL_AppValid(void)
{
    const bl_footer_t *footer=(const bl_footer_t *)(BL_APP_BASE+BL_APP_MAX);
    const uint32_t *vectors=(const uint32_t *)BL_APP_BASE;
    uint32_t sp=vectors[0],reset=vectors[1]&~1UL;
    if(footer->magic!=BL_FOOTER_MAGIC || sp<0x20000008UL || sp>0x20005000UL ||
       (sp&7U)!=0U || (vectors[1]&1U)==0U ||
       reset<BL_APP_BASE || reset>=BL_APP_BASE+BL_APP_MAX) { return 0; }
    return BL_Crc32((const uint8_t *)BL_APP_BASE,BL_APP_MAX)==footer->image_crc32;
}

/* No C stack access is permitted after replacing MSP. Reset_Handler expects
 * privileged thread mode and interrupts unmasked, as after a hardware reset. */
__attribute__((naked,noreturn)) static void jump_to_reset(
    uint32_t sp __attribute__((unused)), uint32_t pc __attribute__((unused)))
{
    __asm volatile(
        "msr msp, r0\n"
        "movs r0, #0\n"
        "msr control, r0\n"
        "msr basepri, r0\n"
        "dsb\n"
        "isb\n"
        "cpsie i\n"
        "bx r1\n");
}

void BL_JumpToApp(void)
{
    uint32_t *vectors=(uint32_t *)BL_APP_BASE;
    __disable_irq();
    RCC->APB1ENR&=~RCC_APB1ENR_USBEN; RCC->APB1RSTR|=RCC_APB1RSTR_USBRST;
    SysTick->CTRL=0; SysTick->LOAD=0; SysTick->VAL=0;
    SCB->ICSR=SCB_ICSR_PENDSTCLR_Msk|SCB_ICSR_PENDSVCLR_Msk;
    for(uint32_t i=0;i<8U;++i) { NVIC->ICER[i]=0xFFFFFFFFUL; NVIC->ICPR[i]=0xFFFFFFFFUL; }
    SCB->VTOR=BL_APP_BASE;
    jump_to_reset(vectors[0],vectors[1]);
}

int BL_EraseApp(void)
{
    if(!flash_begin()) { return 0; }
    for(uint32_t a=BL_APP_BASE;a<BL_CAL_BASE;a+=BL_PAGE_SIZE) {
        if(!erase_page(a)) { FLASH->CR|=FLASH_CR_LOCK; return 0; }
    }
    FLASH->CR|=FLASH_CR_LOCK;
    return 1;
}

int BL_WriteApp(uint32_t offset,const uint8_t *data,uint16_t length)
{
    if((offset&1U)!=0U || (length&1U)!=0U || length==0U ||
       offset>BL_APP_MAX || length>BL_APP_MAX-offset || !flash_begin()) { return 0; }
    uint32_t i=0;
    while(i<length) {
        uint16_t word=data[i++];
        if(i<length) { word|=(uint16_t)data[i++]<<8; }
        else { word|=0xFF00U; }
        uint32_t address=BL_APP_BASE+offset+i-((i&1U)?1U:2U);
        if(!program_halfword(address,word)) { FLASH->CR|=FLASH_CR_LOCK; return 0; }
    }
    FLASH->CR|=FLASH_CR_LOCK;
    return 1;
}

int BL_WriteFooter(uint32_t crc32)
{
    if(BL_Crc32((const uint8_t *)BL_APP_BASE,BL_APP_MAX)!=crc32 || !flash_begin()) { return 0; }
    /* The footer is fixed at the end of the slot and written last. */
    if(!program_halfword(BL_APP_BASE+BL_APP_MAX+4U,(uint16_t)crc32) ||
       !program_halfword(BL_APP_BASE+BL_APP_MAX+6U,(uint16_t)(crc32>>16)) ||
       !program_halfword(BL_APP_BASE+BL_APP_MAX,(uint16_t)BL_FOOTER_MAGIC) ||
       !program_halfword(BL_APP_BASE+BL_APP_MAX+2U,(uint16_t)(BL_FOOTER_MAGIC>>16))) { FLASH->CR|=FLASH_CR_LOCK; return 0; }
    FLASH->CR|=FLASH_CR_LOCK;
    return BL_AppValid();
}
