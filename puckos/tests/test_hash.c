#include "../src/hash.h"
#include "check.h"

static const char *hex(pk_hash h) { static char out[65]; pk_hex(out, sizeof out, h.b, (size_t)h.n); return out; }

static void known_ones(void)                               // RFC 6234, 1321, 4231 and 2202
{
    SAME(hex(pk_sha256("", 0)), "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855");
    SAME(hex(pk_sha256("abc", 3)), "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad");
    SAME(hex(pk_md5("", 0)), "d41d8cd98f00b204e9800998ecf8427e");
    SAME(hex(pk_md5("abc", 3)), "900150983cd24fb0d6963f7d28e17f72");
    const char *data = "what do ya want for nothing?";
    SAME(hex(pk_hmac_sha256("Jefe", 4, data, 28, "", 0)), "5bdcc146bf60754e6a042426089575c75a003f089d2739839dec58b964ec3843");
    SAME(hex(pk_hmac_sha256("Jefe", 4, data, 9, data + 9, 19)), "5bdcc146bf60754e6a042426089575c75a003f089d2739839dec58b964ec3843");
    SAME(hex(pk_hmac_md5("Jefe", 4, data, 28)), "750c783e6ab0b503eaa86e310a5db738");
    char key[131]; memset(key, 0xaa, sizeof key);
    data = "Test Using Larger Than Block-Size Key - Hash Key First";
    SAME(hex(pk_hmac_sha256(key, 131, data, 54, "", 0)), "60e431591ee0b67f0d8a26aacbf5b77f8e0bc6213728c5140546040f0ee37f54");
}

static void every_length(void)                             // each over the one before it: what Python's hashlib makes of the same
{
    uint8_t buf[700], key[300];
    pk_hash s = { .n = 0 }, m = { .n = 0 };
    for (int i = 0; i < 300; i++) {
        memcpy(buf, s.b, (size_t)s.n); for (int k = 0; k < i; k++) buf[s.n + k] = (uint8_t)(i * 7 + k);
        s = pk_sha256(buf, (size_t)(s.n + i));
        memcpy(buf, m.b, (size_t)m.n); for (int k = 0; k < i; k++) buf[m.n + k] = (uint8_t)(i * 7 + k);
        m = pk_md5(buf, (size_t)(m.n + i));
    }
    SAME(hex(s), "ed9efa88fc094a107fb17ff92aa75a221290b767882be10ce2d9f2861dc21863");
    SAME(hex(m), "aa0eca77c8274db852d0d3d0ffd85006");
    s.n = m.n = 0;
    for (int i = 0; i < 150; i++) {
        for (int k = 0; k < i; k++) key[k] = (uint8_t)(k * 3 + i);
        memset(buf, 'x', sizeof buf); s = pk_hmac_sha256(key, (size_t)i, s.b, (size_t)s.n, buf, (size_t)i);
        memcpy(buf, m.b, (size_t)m.n); memset(buf + m.n, 'y', (size_t)i); m = pk_hmac_md5(key, (size_t)i, buf, (size_t)(m.n + i));
    }
    SAME(hex(s), "709fadfe77bdaf61079c440f27e5a30e99f64f21f89cb35585db6569a5b2dde7");
    SAME(hex(m), "a0163fb8fce97d93b594a0262c4c4956");
}

static void as_letters(void)
{
    char out[8];
    pk_hex(out, sizeof out, "\x01\xff\x10", 3); SAME(out, "01ff10");
    pk_hex(out, 6, "\x01\xff\x10", 3); SAME(out, "01ff");
    CHECK(pk_same_secret("abcd", "abcd", 4) && !pk_same_secret("abcd", "abce", 4) && !pk_same_secret("bbcd", "abcd", 4) && pk_same_secret("x", "y", 0));
}

int main(void) { TEST(known_ones); TEST(every_length); TEST(as_letters); DONE(); }
