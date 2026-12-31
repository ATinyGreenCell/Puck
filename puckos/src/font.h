// Fredoka (SIL Open Font License 1.1, ../../server/src/puck_server/dash/static/fonts/OFL.txt), drawn once in the sizes the
// screen has by tools/make_font.py: font_data.c.
#pragma once

#include <stdint.h>

typedef struct { uint16_t letter; int8_t x, y; uint8_t w, h; uint16_t on; uint32_t at; } pk_glyph;   // on: 1/64 pixel

typedef struct {
    int size, capital, glyphs;
    int digit, big;                          // in the big ones each figure takes this much, 1/64 pixel: a reading doesn't jump about
    const pk_glyph *glyph;                   // by their letter
    const uint8_t *packed;                   // each byte: how bright (high half), and how many of it (low half, + 1)
    uint32_t packed_n;
} pk_face;

extern const pk_face PK_FACES[];
