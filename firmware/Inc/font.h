#ifndef POWER_UTRACE_FONT_H
#define POWER_UTRACE_FONT_H
#include <stdint.h>
#ifndef FW_UI_ENGLISH
#define FW_UI_ENGLISH 0
#endif
typedef struct { uint16_t codepoint; uint16_t rows[16]; } ui_glyph_t;
typedef struct { uint16_t codepoint; uint16_t rows[32]; } ui_big_glyph_t;
extern const uint8_t ui_ascii_font[95][16];
extern const ui_glyph_t ui_font[];
extern const uint32_t ui_font_count;
extern const ui_big_glyph_t ui_big_font[];
extern const uint32_t ui_big_font_count;
#endif
