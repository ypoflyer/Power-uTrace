#include "board.h"

#define I2C_SCL (1UL << 6)
#define I2C_SDA (1UL << 7)
#define ADS1115_ADDR_W 0x90U
#define ADS1115_ADDR_R 0x91U

static bool scl_high(void)
{
    uint16_t start = (uint16_t)TIM2->CNT;
    GPIOB->BSRR = I2C_SCL;
    while (!(GPIOB->IDR & I2C_SCL)) {
        if ((uint16_t)(TIM2->CNT - start) > 500U) { return false; }
    }
    return true;
}

static bool start_i2c(void)
{
    GPIOB->BSRR = I2C_SDA;
    if (!scl_high()) { return false; }
    Board_DelayUs(3);
    if (!(GPIOB->IDR & I2C_SDA)) { return false; }
    GPIOB->BRR = I2C_SDA;
    Board_DelayUs(3);
    GPIOB->BRR = I2C_SCL;
    return true;
}

static void stop_i2c(void)
{
    GPIOB->BRR = I2C_SDA;
    Board_DelayUs(3);
    (void)scl_high();
    Board_DelayUs(3);
    GPIOB->BSRR = I2C_SDA;
}

static bool write_byte(uint8_t value)
{
    for (uint32_t bit = 0; bit < 8U; ++bit) {
        if (value & 0x80U) { GPIOB->BSRR = I2C_SDA; }
        else { GPIOB->BRR = I2C_SDA; }
        value = (uint8_t)(value << 1);
        Board_DelayUs(3);
        if (!scl_high()) { return false; }
        Board_DelayUs(3);
        GPIOB->BRR = I2C_SCL;
    }
    GPIOB->BSRR = I2C_SDA;
    Board_DelayUs(3);
    if (!scl_high()) { return false; }
    Board_DelayUs(3);
    bool ack = (GPIOB->IDR & I2C_SDA) == 0U;
    GPIOB->BRR = I2C_SCL;
    return ack;
}

static bool read_byte(uint8_t *out, bool ack)
{
    uint8_t value = 0;
    GPIOB->BSRR = I2C_SDA;
    for (uint32_t bit = 0; bit < 8U; ++bit) {
        Board_DelayUs(3);
        if (!scl_high()) { return false; }
        Board_DelayUs(3);
        value = (uint8_t)(((uint32_t)value << 1) | ((GPIOB->IDR & I2C_SDA) ? 1U : 0U));
        GPIOB->BRR = I2C_SCL;
    }
    if (ack) { GPIOB->BRR = I2C_SDA; }
    else { GPIOB->BSRR = I2C_SDA; }
    Board_DelayUs(3);
    if (!scl_high()) { return false; }
    Board_DelayUs(3);
    GPIOB->BRR = I2C_SCL;
    GPIOB->BSRR = I2C_SDA;
    *out = value;
    return true;
}

bool Board_I2cWrite(uint8_t reg, uint16_t value)
{
    bool ok = start_i2c() && write_byte(ADS1115_ADDR_W) && write_byte(reg) &&
              write_byte((uint8_t)(value >> 8)) && write_byte((uint8_t)value);
    stop_i2c();
    return ok;
}

bool Board_I2cRead(uint8_t reg, uint16_t *value)
{
    uint8_t hi = 0, lo = 0;
    bool ok = start_i2c() && write_byte(ADS1115_ADDR_W) && write_byte(reg) && start_i2c() &&
              write_byte(ADS1115_ADDR_R) && read_byte(&hi, true) && read_byte(&lo, false);
    stop_i2c();
    if (ok) { *value = (uint16_t)(((uint16_t)hi << 8) | lo); }
    return ok;
}

bool Board_I2cMemRead(uint8_t address7, uint8_t offset, uint8_t *data, uint16_t length)
{
    if (address7 > 0x7FU || (length && !data)) { return false; }
    bool ok = start_i2c() && write_byte((uint8_t)(address7 << 1)) && write_byte(offset) && start_i2c() &&
              write_byte((uint8_t)(((uint32_t)address7 << 1) | 1UL));
    for (uint16_t i = 0; ok && i < length; ++i) { ok = read_byte(&data[i], i + 1U < length); }
    stop_i2c();
    return ok;
}

bool Board_I2cMemWrite(uint8_t address7, uint8_t offset, const uint8_t *data, uint16_t length)
{
    if (address7 > 0x7FU || (length && !data)) { return false; }
    bool ok = start_i2c() && write_byte((uint8_t)(address7 << 1)) && write_byte(offset);
    for (uint16_t i = 0; ok && i < length; ++i) { ok = write_byte(data[i]); }
    stop_i2c();
    return ok;
}
