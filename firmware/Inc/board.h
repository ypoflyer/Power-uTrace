#ifndef POWER_UTRACE_BOARD_H
#define POWER_UTRACE_BOARD_H
#include "fw.h"
#include "stm32f10x.h"

extern uint32_t SystemCoreClock;
void SystemCoreClockUpdate(void);
void Board_SafeInit(void);
void Board_EmergencyOff(void);
__NO_RETURN void Board_EnterBootloader(void);
void Board_Init(void);
uint64_t Board_TimeUs(void);
void Board_DelayUs(uint32_t us);
void Board_DelayMs(uint32_t ms);
uint32_t Board_Keys(void);
uint32_t Board_Faults(void);
void Board_SetBuck(bool on);
void Board_SetSwitch(bool on);
void Board_SetPwm(uint16_t compare);
uint16_t Board_GetPwm(void);
void Board_SetRange(uint8_t range);
bool Board_ClearLatches(void);
bool Board_ClearFast(void);
void Board_GetUid(uint8_t *uid);
bool Board_CalStoreRead(unsigned slot, uint8_t *blob, uint32_t *rev);
bool Board_CalStoreWrite(unsigned slot, const uint8_t *blob, uint32_t revision);
bool Board_CalLegacyRead(uint8_t *blob, uint32_t *rev);
void Board_AcqInit(void);
void Board_AcqPause(bool paused);
bool Board_AcqPop(fast_sample_t *out);
uint64_t Board_SampleIndex(void);
void Board_AuxTask(void);
bool Board_I2cWrite(uint8_t reg, uint16_t value);
bool Board_I2cRead(uint8_t reg, uint16_t *value);
bool Board_I2cMemRead(uint8_t address7, uint8_t offset, uint8_t *data, uint16_t length);
bool Board_I2cMemWrite(uint8_t address7, uint8_t offset, const uint8_t *data, uint16_t length);
void Ads_Init(void);
void Ads_Task(void);
bool Lcd_Init(void);
bool Lcd_Line(uint16_t y, const uint16_t *pixels);
void Lcd_Power(bool on);
void Lcd_Backlight(uint8_t level);
bool Lcd_IsOn(void);
void Usb_Init(void);
void Usb_Task(void);
uint32_t Usb_Write(const uint8_t *data, uint32_t len);
bool Usb_Ready(void);
void SysTick_Handler(void);
void TIM2_IRQHandler(void);
void TIM3_IRQHandler(void);
void DMA1_Channel1_IRQHandler(void);
void EXTI15_10_IRQHandler(void);
void USB_HP_CAN1_TX_IRQHandler(void);
void USB_LP_CAN1_RX0_IRQHandler(void);
__NO_RETURN void NMI_Handler(void);
__NO_RETURN void HardFault_Handler(void);
__NO_RETURN void MemManage_Handler(void);
__NO_RETURN void BusFault_Handler(void);
__NO_RETURN void UsageFault_Handler(void);
#endif
