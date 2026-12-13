#include "board.h"
#include <string.h>
#define STORE_COMMITTED 0xA55AU
static bool eeprom_wait_ready(void)
{
    for (uint32_t attempt = 0; attempt < 20U; ++attempt) {
        if (Board_I2cMemWrite(CAL_EEPROM_ADDR, 0U, NULL, 0U)) { return true; }
        Board_DelayMs(1U);
    }
    return false;
}
static bool eeprom_write(uint8_t offset,const uint8_t *data,uint16_t length)
{
    while (length) {
        uint16_t page_remaining = (uint16_t)(CAL_EEPROM_PAGE_SIZE - (offset % CAL_EEPROM_PAGE_SIZE));
        uint16_t count = length < page_remaining ? length : page_remaining;
        if (!Board_I2cMemWrite(CAL_EEPROM_ADDR,offset,data,count) || !eeprom_wait_ready()) { return false; }
        offset=(uint8_t)(offset+count);data+=count;length=(uint16_t)(length-count);
    }
    return true;
}
bool Board_CalStoreRead(unsigned slot,uint8_t *blob,uint32_t *rev)
{
    uint8_t record[CAL_RECORD_SIZE];
    if (slot==0U) {
        return FlashRecord_Read((const uint8_t *)CAL_FLASH_ADDR,blob,rev);
    }
    if (slot!=1U || !Board_I2cMemRead(CAL_EEPROM_ADDR,0U,record,sizeof(record))) { return false; }
    return FlashRecord_Read(record,blob,rev);
}
bool Board_CalLegacyRead(uint8_t *blob,uint32_t *rev)
{
#ifdef FW_APP_RELOCATED
    (void)blob;(void)rev;
    return false;
#else
    /* Old firmware used 0x0800F800 as its second internal-Flash journal slot. */
    return FlashRecord_Read((const uint8_t *)0x0800F800UL,blob,rev);
#endif
}
static bool flash_wait(void)
{
    uint32_t timeout=2000000UL;
    while (FLASH->SR&FLASH_SR_BSY) { if (--timeout==0U) { return false; } }
    return (FLASH->SR&(FLASH_SR_PGERR|FLASH_SR_WRPRTERR))==0U;
}
static bool halfword(uint32_t addr,uint16_t value)
{
    FLASH->CR|=FLASH_CR_PG; *(__IO uint16_t *)addr=value;
    bool ok=flash_wait(); FLASH->CR&=~(uint32_t)FLASH_CR_PG;
    return ok && *(const uint16_t *)addr==value;
}
static bool flash_write(const uint8_t *blob,uint32_t revision)
{
    uint8_t record[CAL_RECORD_SIZE]; uint32_t addr=CAL_FLASH_ADDR;
    FlashRecord_Build(record,blob,revision);
    FLASH->KEYR=0x45670123UL; FLASH->KEYR=0xCDEF89ABUL;
    FLASH->SR=FLASH_SR_EOP|FLASH_SR_PGERR|FLASH_SR_WRPRTERR;
    FLASH->CR|=FLASH_CR_PER; FLASH->AR=addr; FLASH->CR|=FLASH_CR_STRT;
    bool ok=flash_wait(); FLASH->CR&=~(uint32_t)FLASH_CR_PER;
    for (uint32_t i=0; ok && i<sizeof(record)-2U; i+=2U) { ok=halfword(addr+i,Wire_Get16(record+i)); }
    if (ok) { ok=memcmp((const void *)addr,record,sizeof(record)-2U)==0; }
    if (ok) { ok=halfword(addr+sizeof(record)-2U,STORE_COMMITTED); }
    FLASH->CR|=FLASH_CR_LOCK;
    uint8_t check[CAL_SIZE]; uint32_t check_rev;
    return ok && Board_CalStoreRead(0U,check,&check_rev) && check_rev==revision && memcmp(check,blob,CAL_SIZE)==0;
}

static bool eeprom_record_write(const uint8_t *blob,uint32_t revision)
{
    uint8_t record[CAL_RECORD_SIZE],invalid[2]={0U,0U};
    uint8_t marker[2];uint32_t check_rev;uint8_t check[CAL_SIZE];
    FlashRecord_Build(record,blob,revision);
    Wire_Put16(marker,STORE_COMMITTED);
    if (!eeprom_write(224U,invalid,sizeof(invalid)) ||
        !eeprom_write(0U,record,224U) ||
        !eeprom_write(224U,marker,sizeof(marker)) ||
        !Board_CalStoreRead(1U,check,&check_rev)) { return false; }
    return check_rev==revision && memcmp(check,blob,CAL_SIZE)==0;
}

bool Board_CalStoreWrite(unsigned slot,const uint8_t *blob,uint32_t revision)
{
    if (g_device.output!=OUTPUT_OFF || Protocol_StreamMask()!=0U || slot>1U || !revision) { return false; }
    if (slot==1U) { return eeprom_record_write(blob,revision); }
    return flash_write(blob,revision);
}
