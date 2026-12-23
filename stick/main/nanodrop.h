// What a NanoDrop ND-1000's USB traffic says, read as it goes by. Puck drives the instrument (server/src/puck_server/
// machines/nanodrop.py, where the protocol is written down): the stick follows along, so it knows when the lamp is
// on, and can say what it saw. Plain C, no ESP-IDF: test/test_nanodrop.py builds it on a computer and holds it
// against Puck's own reading of the same bytes.
#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define ND_VID 0x2457
#define ND_PID 0x1002
#define ND_EP_CMD 0x02
#define ND_EP_DATA 0x82
#define ND_EP_TEXT 0x87
#define ND_PIXELS 2048
#define ND_SPECTRUM 4096       // then one byte more, 0x69, in a packet of its own

typedef struct {
    bool lamp, magnet;         // as it was last told
    bool flashed;              // the lamp has been on since the last spectrum
    int integration_ms;
    double c[4];               // the wavelength cubic, nm by pixel
    uint8_t have;              // which of c[] have been read: bit i
    uint8_t raw[ND_SPECTRUM + 1];
    size_t got;
    uint32_t spectra, broken;  // whole ones and bad ones, since it was plugged in
    // The last whole spectrum:
    uint16_t dark;             // the optically black pixels' mean
    uint16_t peak;             // the brightest lit pixel, and which
    int peak_px;
    int full;                  // pixels at the top of the 12 bits: too much light
    bool lit;                  // the lamp was on for it, or for some of it
} nd_t;

void nd_init(nd_t *nd);      // just plugged in, or just reset

bool nd_lights(const uint8_t *b, size_t n);  // a command (0x02) that turns the lamp on
bool nd_darkens(const uint8_t *b, size_t n); // and one that turns it off

// Why a command isn't passed on, NULL for one that is: only those it is known to be safe with are. Its kind (an Ocean
// Optics USB2000) has others that write to its own memory, where its calibration is, and nobody could give that back.
const char *nd_refused(const uint8_t *b, size_t n);

// What it says of itself when it is asked with 0xFE: 1 its lamp is lit, 0 it isn't, -1 that isn't an answer.
int nd_says_lit(const uint8_t *b, size_t n);

// Bytes sent to it (0x02). What they told it to do goes in say, "" when it isn't worth a line.
void nd_out(nd_t *nd, const uint8_t *b, size_t n, char *say, size_t room);

// One packet from it (0x82 or 0x87), in order, none left out. True when it finished a spectrum; say as above.
bool nd_in(nd_t *nd, uint8_t ep, const uint8_t *b, size_t n, char *say, size_t room);

uint16_t nd_pixel(const nd_t *nd, int px);   // counts, 0-4095, of the spectrum just finished
double nd_nm(const nd_t *nd, int px);        // its wavelength, 0 until the calibration has been read
