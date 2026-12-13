/* Verified YDP200B006-V1 ST7789V2 command sequence; RGB565, landscape. */
#include "board.h"
#define CS (1UL<<9)
#define DC (1UL<<3)
#define EN (1UL<<10)
#define RESET (1UL<<15)
#define BL (1UL<<5)
static bool enabled;
static bool wait_spi(uint32_t mask,uint32_t value)
{
    uint32_t start=uptime_ms;
    while ((SPI1->SR&mask)!=value) { if ((uint32_t)(uptime_ms-start)>5U) { return false; } }
    return true;
}
static bool byte(uint8_t b)
{
    if (!wait_spi(SPI_SR_TXE,SPI_SR_TXE)) { return false; }
    *(__IO uint8_t *)&SPI1->DR=b; return true;
}
static bool command(uint8_t cmd,const uint8_t *data,uint32_t n)
{
    GPIOA->BRR=CS|DC; bool ok=byte(cmd)&&wait_spi(SPI_SR_BSY,0);
    GPIOA->BSRR=DC;
    for (uint32_t i=0;ok && i<n;++i) { ok=byte(data[i]); }
    if (ok) { ok=wait_spi(SPI_SR_BSY,0); } GPIOA->BSRR=CS; return ok;
}
void Lcd_Backlight(uint8_t level)
{
    if (level>8U) { level=8; }
    GPIOB->BRR=BL; Board_DelayUs(3000);
    if (!level || !enabled) { return; }
    uint32_t mask=__get_PRIMASK(); __disable_irq();
    GPIOB->BSRR=BL; Board_DelayUs(30);
    for (uint32_t edge=1;edge<17U-level;++edge) {
        GPIOB->BRR=BL; Board_DelayUs(5); GPIOB->BSRR=BL; Board_DelayUs(5);
    }
    __set_PRIMASK(mask);
}
bool Lcd_Init(void)
{
    GPIOB->BRR=BL; GPIOA->BRR=CS|DC; GPIOC->BRR=RESET; GPIOA->BRR=EN;
    Board_DelayMs(20); GPIOC->BSRR=RESET; Board_DelayMs(150); GPIOA->BSRR=CS;
    RCC->APB2ENR|=RCC_APB2ENR_SPI1EN;
    GPIOA->CRL=(GPIOA->CRL&~((0xFUL<<20)|(0xFUL<<28)))|(0xBUL<<20)|(0xBUL<<28);
    SPI1->CR1=SPI_CR1_MSTR|SPI_CR1_SSM|SPI_CR1_SSI|SPI_CR1_BIDIMODE|SPI_CR1_BIDIOE|
              SPI_CR1_BR_0|SPI_CR1_BR_1|SPI_CR1_SPE; /* 72MHz /16 = 4.5MHz. */
    uint8_t format=0x55, madctl=0x60;
    bool ok=command(0x01,NULL,0); Board_DelayMs(150);
    ok=ok&&command(0x11,NULL,0); Board_DelayMs(120);
    ok=ok&&command(0x3A,&format,1)&&command(0x36,&madctl,1)&&command(0x21,NULL,0)&&command(0x13,NULL,0);
    Board_DelayMs(10); ok=ok&&command(0x29,NULL,0); Board_DelayMs(20);
    enabled=ok;
    if (!ok) { ++g_diag.spi_errors; Lcd_Power(false); }
    return ok;
}
bool Lcd_Line(uint16_t y,const uint16_t *pixels)
{
    if (!enabled || y>=240U) { return false; }
    const uint8_t xr[]={0,0,1,63}; uint8_t yr[]={0,(uint8_t)y,0,(uint8_t)y};
    bool ok=command(0x2A,xr,4)&&command(0x2B,yr,4);
    GPIOA->BRR=CS|DC; ok=ok&&byte(0x2C)&&wait_spi(SPI_SR_BSY,0); GPIOA->BSRR=DC;
    for (uint32_t x=0;ok && x<320U;++x) { ok=byte((uint8_t)(pixels[x]>>8))&&byte((uint8_t)pixels[x]); }
    ok=ok&&wait_spi(SPI_SR_BSY,0); GPIOA->BSRR=CS;
    if (!ok) { ++g_diag.spi_errors; Lcd_Power(false); }
    return ok;
}
void Lcd_Power(bool on)
{
    if (on) { if (!enabled) { (void)Lcd_Init(); } return; }
    Lcd_Backlight(0); SPI1->CR1&=~SPI_CR1_SPE;
    GPIOA->BRR=CS|DC|(1UL<<5)|(1UL<<7); GPIOC->BRR=RESET;
    GPIOA->CRL=(GPIOA->CRL&~((0xFUL<<20)|(0xFUL<<28)))|(2UL<<20)|(2UL<<28);
    GPIOA->BSRR=EN; enabled=false;
}
bool Lcd_IsOn(void) { return enabled; }
