#include "hash.h"

#include <string.h>

// One block of 64 bytes at a time, and the length of it all at the end: the same for both of them
typedef struct { uint32_t h[8]; uint8_t in[64]; size_t in_n; uint64_t all; bool md5; } running_t;

static const uint32_t SHA_K[64] = {
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5, 0xd807aa98, 0x12835b01, 0x243185be,
    0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174, 0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa,
    0x5cb0a9dc, 0x76f988da, 0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967, 0x27b70a85,
    0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85, 0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3,
    0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070, 0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f,
    0x682e6ff3, 0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2 };

static const uint32_t MD5_K[64] = {
    0xd76aa478, 0xe8c7b756, 0x242070db, 0xc1bdceee, 0xf57c0faf, 0x4787c62a, 0xa8304613, 0xfd469501, 0x698098d8, 0x8b44f7af, 0xffff5bb1,
    0x895cd7be, 0x6b901122, 0xfd987193, 0xa679438e, 0x49b40821, 0xf61e2562, 0xc040b340, 0x265e5a51, 0xe9b6c7aa, 0xd62f105d, 0x02441453,
    0xd8a1e681, 0xe7d3fbc8, 0x21e1cde6, 0xc33707d6, 0xf4d50d87, 0x455a14ed, 0xa9e3e905, 0xfcefa3f8, 0x676f02d9, 0x8d2a4c8a, 0xfffa3942,
    0x8771f681, 0x6d9d6122, 0xfde5380c, 0xa4beea44, 0x4bdecfa9, 0xf6bb4b60, 0xbebfbc70, 0x289b7ec6, 0xeaa127fa, 0xd4ef3085, 0x04881d05,
    0xd9d4d039, 0xe6db99e5, 0x1fa27cf8, 0xc4ac5665, 0xf4292244, 0x432aff97, 0xab9423a7, 0xfc93a039, 0x655b59c3, 0x8f0ccc92, 0xffeff47d,
    0x85845dd1, 0x6fa87e4f, 0xfe2ce6e0, 0xa3014314, 0x4e0811a1, 0xf7537e82, 0xbd3af235, 0x2ad7d2bb, 0xeb86d391 };
static const uint8_t MD5_TURN[4][4] = { { 7, 12, 17, 22 }, { 5, 9, 14, 20 }, { 4, 11, 16, 23 }, { 6, 10, 15, 21 } };

static inline uint32_t right(uint32_t v, int n) { return v >> n | v << (32 - n); }

static void sha_block(uint32_t h[8], const uint8_t *b)
{
    uint32_t w[64], v[8];
    for (int i = 0; i < 16; i++) w[i] = (uint32_t)b[i * 4] << 24 | (uint32_t)b[i * 4 + 1] << 16 | (uint32_t)b[i * 4 + 2] << 8 | b[i * 4 + 3];
    for (int i = 16; i < 64; i++) {
        uint32_t a = w[i - 15], c = w[i - 2];
        w[i] = w[i - 16] + (right(a, 7) ^ right(a, 18) ^ a >> 3) + w[i - 7] + (right(c, 17) ^ right(c, 19) ^ c >> 10);
    }
    memcpy(v, h, sizeof v);
    for (int i = 0; i < 64; i++) {
        uint32_t e = v[4], a = v[0];
        uint32_t t1 = v[7] + (right(e, 6) ^ right(e, 11) ^ right(e, 25)) + ((e & v[5]) ^ (~e & v[6])) + SHA_K[i] + w[i];
        uint32_t t2 = (right(a, 2) ^ right(a, 13) ^ right(a, 22)) + ((a & v[1]) ^ (a & v[2]) ^ (v[1] & v[2]));
        memmove(v + 1, v, 7 * sizeof *v);
        v[4] += t1;
        v[0] = t1 + t2;
    }
    for (int i = 0; i < 8; i++) h[i] += v[i];
}

static void md5_block(uint32_t h[8], const uint8_t *b)
{
    uint32_t w[16], a = h[0], x = h[1], c = h[2], d = h[3];
    for (int i = 0; i < 16; i++) w[i] = b[i * 4] | (uint32_t)b[i * 4 + 1] << 8 | (uint32_t)b[i * 4 + 2] << 16 | (uint32_t)b[i * 4 + 3] << 24;
    for (int i = 0; i < 64; i++) {
        uint32_t f = i < 16 ? (x & c) | (~x & d) : i < 32 ? (d & x) | (~d & c) : i < 48 ? x ^ c ^ d : c ^ (x | ~d);
        int g = i < 16 ? i : i < 32 ? (5 * i + 1) & 15 : i < 48 ? (3 * i + 5) & 15 : (7 * i) & 15;
        f += a + MD5_K[i] + w[g];
        a = d; d = c; c = x;
        x += right(f, 32 - MD5_TURN[i / 16][i & 3]);
    }
    h[0] += a; h[1] += x; h[2] += c; h[3] += d;
}

static running_t begin(bool md5)
{
    if (md5) return (running_t){ .h = { 0x67452301, 0xefcdab89, 0x98badcfe, 0x10325476 }, .md5 = true };
    return (running_t){ .h = { 0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19 } };
}

static void more(running_t *r, const void *data, size_t n)
{
    const uint8_t *b = data;
    r->all += n;
    while (n--) {
        r->in[r->in_n++] = *b++;
        if (r->in_n < 64) continue;
        (r->md5 ? md5_block : sha_block)(r->h, r->in);
        r->in_n = 0;
    }
}

static pk_hash done(running_t *r)
{
    uint64_t bits = r->all * 8;
    uint8_t end[8];
    pk_hash out = { .n = r->md5 ? 16 : 32 };
    for (int i = 0; i < 8; i++) end[i] = (uint8_t)(bits >> (r->md5 ? i * 8 : 56 - i * 8));
    more(r, "\x80", 1);
    while (r->in_n != 56) more(r, "", 1);
    more(r, end, 8);
    for (int i = 0; i < out.n; i++) out.b[i] = (uint8_t)(r->h[i / 4] >> (r->md5 ? (i & 3) * 8 : 24 - (i & 3) * 8));
    return out;
}

static pk_hash whole(bool md5, const void *data, size_t n)
{
    running_t r = begin(md5);
    more(&r, data, n);
    return done(&r);
}

static pk_hash hmac(bool md5, const void *key, size_t key_n, const void *a, size_t a_n, const void *b, size_t b_n)
{
    uint8_t in[64] = { 0 }, out[64];
    if (key_n > 64) { pk_hash short_one = whole(md5, key, key_n); memcpy(in, short_one.b, (size_t)short_one.n); }
    else if (key_n) memcpy(in, key, key_n);
    for (int i = 0; i < 64; i++) { out[i] = in[i] ^ 0x5c; in[i] ^= 0x36; }
    running_t r = begin(md5);
    more(&r, in, 64); more(&r, a, a_n); more(&r, b, b_n);
    pk_hash inner = done(&r);
    r = begin(md5);
    more(&r, out, 64); more(&r, inner.b, (size_t)inner.n);
    return done(&r);
}

pk_hash pk_sha256(const void *data, size_t n) { return whole(false, data, n); }
pk_hash pk_md5(const void *data, size_t n) { return whole(true, data, n); }
pk_hash pk_hmac_md5(const void *key, size_t key_n, const void *data, size_t n) { return hmac(true, key, key_n, data, n, "", 0); }
pk_hash pk_hmac_sha256(const void *key, size_t key_n, const void *a, size_t a_n, const void *b, size_t b_n) { return hmac(false, key, key_n, a, a_n, b, b_n); }

void pk_hex(char *out, size_t size, const void *data, size_t n)
{
    const uint8_t *b = data;
    if (!size) return;
    for (size_t i = 0; i < n && i * 2 + 2 < size; i++) { out[i * 2] = "0123456789abcdef"[b[i] >> 4]; out[i * 2 + 1] = "0123456789abcdef"[b[i] & 15]; }
    out[n * 2 < size ? n * 2 : (size - 1) & ~(size_t)1] = 0;
}

bool pk_same_secret(const char *a, const char *b, size_t n)
{
    uint8_t other = 0;
    for (size_t i = 0; i < n; i++) other |= (uint8_t)(a[i] ^ b[i]);
    return !other;
}
