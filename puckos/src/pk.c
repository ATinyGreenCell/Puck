#include "pk.h"

#include <ctype.h>
#include <stdio.h>
#include <string.h>

int pk_vformat(char *out, size_t size, const char *how, va_list more)
{
    if (!size) return 0;
    int n = vsnprintf(out, size, how, more);
    if (n < 0) { out[0] = 0; return 0; }
    return n < (int)size ? n : (int)size - 1;
}

int pk_format(char *out, size_t size, const char *how, ...)
{
    va_list more;
    va_start(more, how);
    int n = pk_vformat(out, size, how, more);
    va_end(more);
    return n;
}

void pk_copy(char *out, size_t size, const char *from)
{
    if (!size) return;
    size_t n = strlen(from);
    if (n >= size) {
        n = size - 1;
        while (n && ((unsigned char)from[n] & 0xC0) == 0x80) n--;       // (never half a letter)
    }
    memmove(out, from, n);
    out[n] = 0;
}

static int letter_bytes(const unsigned char *s)            // of the letter that begins here; 0: none that is whole
{
    if (s[0] < 0x80) return 1;
    int n = (s[0] & 0xE0) == 0xC0 ? 2 : (s[0] & 0xF0) == 0xE0 ? 3 : (s[0] & 0xF8) == 0xF0 ? 4 : 0;
    if (!n) return 0;
    for (int i = 1; i < n; i++)
        if ((s[i] & 0xC0) != 0x80) return 0;
    // No overlong form, no surrogate (U+D800..U+DFFF), nothing past U+10FFFF: those aren't whole letters either.
    if (n == 2 && s[0] < 0xC2) return 0;                                            // C0 AF and the like
    if (n == 3 && (s[0] == 0xE0 ? s[1] < 0xA0 : s[0] == 0xED && s[1] >= 0xA0)) return 0;             // overlong, or ED A0 80
    if (n == 4 && (s[0] == 0xF0 ? s[1] < 0x90 : s[0] == 0xF4 ? s[1] >= 0x90 : s[0] > 0xF4)) return 0;  // overlong, or F4 90 80 80 up
    return n;
}

bool pk_utf8_ok(const char *s)
{
    for (const unsigned char *p = (const unsigned char *)s; *p;) {
        int n = letter_bytes(p);
        if (!n) return false;
        p += n;
    }
    return true;
}

bool pk_clean_name(char *out, size_t size, const char *from)
{
    size_t n = 0;
    const unsigned char *s = (const unsigned char *)from;
    bool gap = false;
    while (*s) {
        int k = letter_bytes(s);
        if (!k) { s++; continue; }
        if (k == 1 && (*s <= ' ' || *s == 0x7F)) { gap = n > 0; s++; continue; }
        if (n + (size_t)k + (gap ? 1 : 0) >= size) break;
        if (gap) out[n++] = ' ';
        gap = false;
        memcpy(out + n, s, (size_t)k);
        n += (size_t)k;
        s += k;
    }
    if (size) out[n] = 0;
    return n > 0;
}

bool pk_same(const char *a, const char *b)
{
    for (; *a && *b; a++, b++)
        if (tolower((unsigned char)*a) != tolower((unsigned char)*b)) return false;
    return *a == *b;
}

void pk_span(char *out, size_t size, double seconds)
{
    if (seconds < 0) seconds = 0;
    if (seconds < 99.5) { pk_format(out, size, "%d s", (int)(seconds + 0.5)); return; }
    long min = (long)(seconds / 60 + 0.5);
    if (min < 60) pk_format(out, size, "%ld min", min);
    else pk_format(out, size, "%ld h %02ld min", min / 60, min % 60);
}

uint32_t pk_crc(const void *data, size_t n)
{
    uint32_t c = 0xFFFFFFFFu;
    for (const uint8_t *p = data; n--; p++) {
        c ^= *p;
        for (int i = 0; i < 8; i++) c = c >> 1 ^ (c & 1 ? 0xEDB88320u : 0);
    }
    return ~c;
}
