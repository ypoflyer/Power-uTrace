/* Shared by MCU flash access and host power-cut tests. Marker is written last. */
#include "fw.h"
#include <string.h>
void FlashRecord_Build(uint8_t *record,const uint8_t *blob,uint32_t revision)
{
    Wire_Put32(record,0x43414C31UL);Wire_Put32(record+4,revision);
    Wire_Put32(record+8,Wire_Crc32(blob,CAL_SIZE));Wire_Put32(record+12,~revision);
    memcpy(record+16,blob,CAL_SIZE);Wire_Put16(record+224,0xFFFFU);
}
bool FlashRecord_Read(const uint8_t *p,uint8_t *blob,uint32_t *revision)
{
    uint32_t rev=Wire_Get32(p+4);
    if(Wire_Get32(p)!=0x43414C31UL || !rev || Wire_Get16(p+224)!=0xA55AU ||
       Wire_Get32(p+8)!=Wire_Crc32(p+16,CAL_SIZE) || Wire_Get32(p+12)!=~rev || rev!=Wire_Get32(p+20)){return false;}
    memcpy(blob,p+16,CAL_SIZE);*revision=rev;return true;
}
