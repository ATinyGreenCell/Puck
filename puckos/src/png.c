#include "png.h"

#include <string.h>

// Deflate with the code words that are in the standard, and only matches with the pixel before and the one above: the
// screen is mostly black, so that is enough.

typedef struct { uint8_t *out; size_t n; uint32_t bits; int have; } to_t;

static void put(to_t *t, uint32_t v, int n)
{
    t->bits |= v << t->have;
    t->have += n;
    while (t->have >= 8) { t->out[t->n++] = (uint8_t)t->bits; t->bits >>= 8; t->have -= 8; }
}

static void put_code(to_t *t, uint32_t v, int n)           // (code words come with their first bit first)
{
    uint32_t r = 0;
    for (int i = 0; i < n; i++) r |= (v >> i & 1) << (n - 1 - i);
    put(t, r, n);
}

static void literal(to_t *t, int v) { if (v < 144) put_code(t, (uint32_t)(0x30 + v), 8); else put_code(t, (uint32_t)(0x190 + v - 144), 9); }

static void match(to_t *t, int len, int back)              // len 3 to 258; back: 3, or up to 32768
{
    static const uint16_t LEN[29] = { 3, 4, 5, 6, 7, 8, 9, 10, 11, 13, 15, 17, 19, 23, 27, 31, 35, 43, 51, 59, 67, 83, 99, 115, 131, 163, 195, 227, 258 };
    static const uint8_t LEN_X[29] = { 0, 0, 0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 2, 2, 2, 2, 3, 3, 3, 3, 4, 4, 4, 4, 5, 5, 5, 5, 0 };
    int i = 28;
    while (LEN[i] > len) i--;
    if (i < 23) put_code(t, (uint32_t)(i + 1), 7);
    else put_code(t, (uint32_t)(0xC0 + i - 23), 8);
    put(t, (uint32_t)(len - LEN[i]), LEN_X[i]);
    int code = 0, base = 1, extra = 0;
    while (code < 29) {
        int e = code + 1 < 4 ? 0 : (code + 1) / 2 - 1, next = base + (1 << extra);
        if (back < next) break;
        base = next; code++; extra = e;
    }
    put_code(t, (uint32_t)code, 5);
    put(t, (uint32_t)(back - base), extra);
}

static uint32_t be(uint8_t *at, uint32_t v) { at[0] = (uint8_t)(v >> 24); at[1] = (uint8_t)(v >> 16); at[2] = (uint8_t)(v >> 8); at[3] = (uint8_t)v; return v; }

static size_t chunk(uint8_t *out, const char *kind, const void *data, size_t n)
{
    be(out, (uint32_t)n);
    memcpy(out + 4, kind, 4);
    if (data) memcpy(out + 8, data, n);
    be(out + 8 + n, pk_crc(out + 4, n + 4));
    return n + 12;
}

size_t pk_png_size(int w, int h) { return (size_t)(w * 3 + 1) * (size_t)h * 9 / 8 + 200; }

size_t pk_png(const uint32_t *px, int w, int h, uint8_t *out)
{
    static const uint8_t HEAD[8] = { 137, 80, 78, 71, 13, 10, 26, 10 };
    uint8_t what[13] = { 0, 0, 0, 0, 0, 0, 0, 0, 8, 2, 0, 0, 0 };
    memcpy(out, HEAD, 8);
    be(what, (uint32_t)w); be(what + 4, (uint32_t)h);
    size_t n = 8 + chunk(out + 8, "IHDR", what, 13), stride = (size_t)w * 3 + 1;
    to_t t = { .out = out + n + 8 };
    t.out[t.n++] = 0x78; t.out[t.n++] = 0x01;
    put(&t, 3, 3);                                         // one block, the last, with the fixed code
    uint32_t a = 1, b = 0;
    for (int y = 0; y < h; y++) {
        const uint32_t *row = px + (size_t)y * (size_t)w, *up = y ? row - w : NULL;
        literal(&t, 0);
        b = (b + a) % 65521;
        for (int x = 0; x < w;) {
            int same = 0, above = 0;
            if (x) while (x + same < w && same < 86 && row[x + same] == row[x - 1]) same++;
            if (up && stride <= 32768) while (x + above < w && above < 86 && row[x + above] == up[x + above]) above++;
            int run = same >= above ? same : above;
            if (run) match(&t, run * 3, same >= above ? 3 : (int)stride);
            else { literal(&t, row[x] >> 16 & 255); literal(&t, row[x] >> 8 & 255); literal(&t, row[x] & 255); run = 1; }
            for (int k = 0; k < run; k++, x++)
                for (int s = 16; s >= 0; s -= 8) { a = (a + (row[x] >> s & 255)) % 65521; b = (b + a) % 65521; }
        }
    }
    put_code(&t, 0, 7);
    if (t.have) put(&t, 0, 8 - t.have);
    be(t.out + t.n, b << 16 | a);
    t.n += 4;
    n += chunk(out + n, "IDAT", NULL, t.n);
    return n + chunk(out + n, "IEND", NULL, 0);
}
