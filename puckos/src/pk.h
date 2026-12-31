// PuckOS: what all of it shares. See ../README.md.
#pragma once

#include <stdarg.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define PK_VERSION "0.1.0"

#define PK_ZONES 6               // the most a block may have (a SimpliAmp has 3)
#define PK_NAME 40               // bytes of a name, its end included
#define PK_WORDS 160             // and of a sentence for the screen

typedef struct { char words[PK_WORDS]; } pk_say;          // something to tell whoever stands there; "" for nothing

static inline float pk_clamp(float v, float low, float high) { return v < low ? low : v > high ? high : v; }
static inline int pk_clampi(int v, int low, int high) { return v < low ? low : v > high ? high : v; }
static inline float pk_abs(float v) { return v < 0 ? -v : v; }

// snprintf that always ends the text, and gives how much of it is there
int pk_format(char *out, size_t size, const char *how, ...) __attribute__((format(printf, 3, 4)));
int pk_vformat(char *out, size_t size, const char *how, va_list more);
void pk_copy(char *out, size_t size, const char *from);
// Printable, no spaces at its ends, whole UTF-8 letters only: a name that may go in a file, on the screen, over the line.
// False when nothing is left of it.
bool pk_clean_name(char *out, size_t size, const char *from);
bool pk_same(const char *a, const char *b);               // but for capitals
bool pk_utf8_ok(const char *s);                           // every byte is part of a whole, valid UTF-8 letter (no overlong/surrogate/>U+10FFFF)
void pk_span(char *out, size_t size, double seconds);     // "45 s", "12 min", "1 h 05 min"
uint32_t pk_crc(const void *data, size_t n);
