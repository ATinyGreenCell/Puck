#include "nanodrop.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define FIRST_BLACK 2          // pixels 0-24 see no light; the first two aren't settled
#define LAST_BLACK 23
#define FIRST_LIT 26
#define FULL 4095

void nd_init(nd_t *nd)
{
    memset(nd, 0, sizeof(*nd));
}

bool nd_lights(const uint8_t *b, size_t n)
{
    return n >= 2 && b[0] == 0x03 && b[1];
}

bool nd_darkens(const uint8_t *b, size_t n)
{
    return n >= 2 && b[0] == 0x03 && !b[1];
}

const char *nd_refused(const uint8_t *b, size_t n)
{
    // Each with its length: what is missing it would take from the command before, and 0x03 alone after 0x0F 0xFF could
    // light its lamp.
    static const struct { uint8_t what, n; } SAFE[] = {
        {0x01, 1},             // initialise
        {0x02, 3},             // the integration time, in ms, low byte first
        {0x03, 2},             // the lamp
        {0x05, 2},             // read a slot of its memory
        {0x08, 1},             // wake
        {0x09, 1},             // a spectrum
        {0x0F, 2},             // the arm's magnet
        {0xFE, 1},             // how it is
    };
    if (n == 3 && b[0] == 0x02 && (b[1] | b[2] << 8) < 3) return "a NanoDrop's integration time is 3 ms at the least";
    for (size_t i = 0; i < sizeof(SAFE) / sizeof(SAFE[0]); i++)
        if (n == SAFE[i].n && b[0] == SAFE[i].what) return NULL;
    return "not one of the commands a NanoDrop is known to be safe with";
}

int nd_says_lit(const uint8_t *b, size_t n)
{
    // The number of pixels, the integration time (both high byte first), the lamp, and what isn't needed here
    if (n != 16 || (b[0] << 8 | b[1]) != ND_PIXELS) return -1;
    return b[4] != 0;
}

void nd_out(nd_t *nd, const uint8_t *b, size_t n, char *say, size_t room)
{
    if (room) say[0] = '\0';
    if (!n) return;
    switch (b[0]) {
    case 0x01:
        snprintf(say, room, "initialise");
        break;
    case 0x02:
        if (n < 3) break;
        nd->integration_ms = b[1] | b[2] << 8;
        snprintf(say, room, "integration time %d ms", nd->integration_ms);
        break;
    case 0x03:
        if (n < 2) break;
        nd->lamp = nd_lights(b, n);
        nd->flashed |= nd->lamp;
        snprintf(say, room, "lamp %s", nd->lamp ? "on" : "off");
        break;
    case 0x0F:
        if (n < 2) break;
        nd->magnet = b[1] != 0;
        snprintf(say, room, "arm's magnet %s", nd->magnet ? "on (short path)" : "off (1 mm)");
        break;
    case 0x09:
        nd->got = 0;           // a new spectrum follows: whatever was half read before it isn't part of it
        break;
    default:
        break;
    }
}

uint16_t nd_pixel(const nd_t *nd, int px)
{
    // 32 groups of 64 pixels: the group's 64 low bytes, then its 64 high bytes
    const uint8_t *group = nd->raw + (px / 64) * 128;
    return group[px % 64] | group[64 + px % 64] << 8;
}

double nd_nm(const nd_t *nd, int px)
{
    if (nd->have != 0x0F) return 0;
    double p = px;
    return nd->c[0] + p * (nd->c[1] + p * (nd->c[2] + p * nd->c[3]));
}

static bool spectrum(nd_t *nd, char *say, size_t room)
{
    uint32_t black = 0;
    nd->peak = 0;
    nd->peak_px = FIRST_LIT;
    nd->full = 0;
    for (int px = 0; px < ND_PIXELS; px++) {
        uint16_t v = nd_pixel(nd, px);
        if (v > FULL) {
            nd->broken++;
            snprintf(say, room, "a spectrum that isn't one: %u counts at pixel %d", v, px);
            return false;
        }
        if (px >= FIRST_BLACK && px <= LAST_BLACK) black += v;
        if (px < FIRST_LIT) continue;
        if (v > nd->peak) nd->peak = v, nd->peak_px = px;
        if (v == FULL) nd->full++;
    }
    nd->dark = black / (LAST_BLACK - FIRST_BLACK + 1);
    nd->lit = nd->flashed;
    nd->flashed = nd->lamp;
    nd->spectra++;
    char where[24] = "";
    if (nd->have == 0x0F) snprintf(where, sizeof(where), " (%.1f nm)", nd_nm(nd, nd->peak_px));
    snprintf(say, room, "spectrum %u, lamp %s: peak %u at pixel %d%s, dark %u%s", (unsigned)nd->spectra,
             nd->lit ? "on" : "off", nd->peak, nd->peak_px, where, nd->dark, nd->full ? ", TOO BRIGHT" : "");
    return true;
}

bool nd_in(nd_t *nd, uint8_t ep, const uint8_t *b, size_t n, char *say, size_t room)
{
    if (room) say[0] = '\0';
    if (ep == ND_EP_TEXT) {
        // 0x05, the slot, then the number as text, ended by a zero
        if (n > 2 && b[0] == 0x05 && b[1] >= 1 && b[1] <= 4) {
            char number[63];
            size_t k = n - 2 < sizeof(number) - 1 ? n - 2 : sizeof(number) - 1;
            memcpy(number, b + 2, k);
            number[k] = '\0';
            char *end;
            double v = strtod(number, &end);
            if (end != number) {
                nd->c[b[1] - 1] = v;
                nd->have |= 1 << (b[1] - 1);
                if (nd->have == 0x0F) snprintf(say, room, "calibration: %.1f to %.1f nm", nd_nm(nd, 0),
                                               nd_nm(nd, ND_PIXELS - 1));
            }
        }
        return false;
    }
    if (ep != ND_EP_DATA) return false;
    size_t before = nd->got;
    if (before + n > sizeof(nd->raw)) {
        nd->got = 0;
        nd->broken++;
        snprintf(say, room, "more than a spectrum: %u bytes", (unsigned)(before + n));
        return false;
    }
    memcpy(nd->raw + before, b, n);
    nd->got += n;
    if (n == 64) return false;             // more to come
    size_t all = nd->got;                  // a short packet ends it
    nd->got = 0;
    if (all == ND_SPECTRUM + 1 && nd->raw[ND_SPECTRUM] == 0x69) return spectrum(nd, say, room);
    if (all > 1) {                         // (one byte alone: the sync byte of a spectrum nobody waited for)
        nd->broken++;
        snprintf(say, room, "%u bytes that aren't a spectrum", (unsigned)all);
    }
    return false;
}
