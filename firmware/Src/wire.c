#include "fw.h"
uint16_t Wire_Get16(const uint8_t *p) { return (uint16_t)((uint16_t)p[0] | ((uint16_t)p[1] << 8)); }
uint32_t Wire_Get32(const uint8_t *p) { return (uint32_t)Wire_Get16(p) | ((uint32_t)Wire_Get16(p + 2) << 16); }
uint64_t Wire_Get64(const uint8_t *p) { return (uint64_t)Wire_Get32(p) | ((uint64_t)Wire_Get32(p + 4) << 32); }
void Wire_Put16(uint8_t *p, uint16_t v) { p[0] = (uint8_t)v; p[1] = (uint8_t)(v >> 8); }
void Wire_Put32(uint8_t *p, uint32_t v) { Wire_Put16(p, (uint16_t)v); Wire_Put16(p + 2, (uint16_t)(v >> 16)); }
void Wire_Put64(uint8_t *p, uint64_t v) { Wire_Put32(p, (uint32_t)v); Wire_Put32(p + 4, (uint32_t)(v >> 32)); }
uint16_t Wire_Crc16(const uint8_t *p, uint32_t len)
{
    uint16_t crc = 0xFFFFU;
    while (len-- != 0U) {
        crc ^= (uint16_t)((uint16_t)*p++ << 8);
        for (uint32_t bit = 0; bit < 8U; ++bit) { crc = (uint16_t)((crc & 0x8000U) ? ((uint32_t)crc << 1) ^ 0x1021U : (uint32_t)crc << 1); }
    }
    return crc;
}
uint32_t Wire_Crc32(const uint8_t *p, uint32_t len)
{
    uint32_t crc = 0xFFFFFFFFUL;
    while (len-- != 0U) {
        crc ^= *p++;
        for (uint32_t bit = 0; bit < 8U; ++bit) { crc = (crc >> 1) ^ ((crc & 1U) ? 0xEDB88320UL : 0U); }
    }
    return crc ^ 0xFFFFFFFFUL;
}
uint32_t Wire_CobsEncode(const uint8_t *s, uint32_t len, uint8_t *d, uint32_t cap)
{
    uint32_t read = 0, write = 1, code_at = 0;
    uint8_t code = 1;
    if (cap == 0U) { return 0; }
    while (read < len) {
        if (s[read] == 0U) {
            d[code_at] = code; code = 1; code_at = write++;
            if (write > cap) { return 0; }
        } else {
            if (write >= cap) { return 0; }
            d[write++] = s[read];
            if (++code == 0xFFU) {
                d[code_at] = code; code = 1; code_at = write++;
                if (write > cap) { return 0; }
            }
        }
        ++read;
    }
    if (code_at >= cap) { return 0; }
    d[code_at] = code;
    return write;
}
uint32_t Wire_CobsDecode(const uint8_t *s, uint32_t len, uint8_t *d, uint32_t cap)
{
    uint32_t read = 0, write = 0;
    while (read < len) {
        uint32_t code = s[read++];
        if ((code == 0U) || (read + code - 1U > len)) { return 0; }
        for (uint32_t i = 1; i < code; ++i) {
            if ((write >= cap) || (s[read] == 0U)) { return 0; }
            d[write++] = s[read++];
        }
        if ((code != 0xFFU) && (read < len)) {
            if (write >= cap) { return 0; }
            d[write++] = 0;
        }
    }
    return write;
}
