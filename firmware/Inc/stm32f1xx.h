/* CMSIS naming adapter: keep the installed official STM32F1 device header. */
#ifndef POWER_UTRACE_STM32F1XX_ADAPTER_H
#define POWER_UTRACE_STM32F1XX_ADAPTER_H
#include "stm32f10x.h"
#ifndef USB_BASE
#define USB_BASE 0x40005C00UL
#endif
#ifndef USB_PMAADDR
#define USB_PMAADDR 0x40006000UL
#endif
#endif
