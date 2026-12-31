// The other end of the line to Puck (link.h), for its tests: somebody who calls, proves that they hold the key, and asks.
#pragma once

#include "../src/hash.h"
#include "../src/link.h"
#include "check.h"

typedef struct {
    pk_wire w;
    char to[60000], from[60000];                           // on its way to the instrument, and from it
    int to_n, from_n, chop;                                // chop: so many bytes at a time. 0: all of them
    bool gone, stuck, hung;                                // the line is cut; it takes nothing more; PuckOS hung up
    uint8_t s[32];
    double seq, heard;
    char line[60000];                                      // the last one that came
} caller;

static pk_wire_state call_state(pk_wire *w) { return ((caller *)w)->gone ? PK_GONE : PK_LINKED; }
static int call_send(pk_wire *w, const char *data, int n)
{
    caller *c = (caller *)w;
    if (c->gone) return -1;
    if (c->stuck) return 0;
    if (c->chop && n > c->chop) n = c->chop;
    if (n > (int)sizeof c->from - c->from_n) n = (int)sizeof c->from - c->from_n;
    memcpy(c->from + c->from_n, data, (size_t)n);
    c->from_n += n;
    return n;
}
static int call_recv(pk_wire *w, char *to, int size)
{
    caller *c = (caller *)w;
    int n = c->to_n;
    if (!n) return c->gone ? -1 : 0;                       // (what came before the line was cut is still there)
    if (c->chop && n > c->chop) n = c->chop;
    if (n > size) n = size;
    memcpy(to, c->to, (size_t)n);
    c->to_n -= n;
    memmove(c->to, c->to + n, (size_t)c->to_n);
    return n;
}
static void call_over(pk_wire *w) { ((caller *)w)->hung = true; }

static inline caller *caller_new(int chop)
{
    caller *c = calloc(1, sizeof *c);
    c->w = (pk_wire){ NULL, call_state, call_send, call_recv, call_over };
    c->chop = chop;
    return c;
}

static inline void caller_say(caller *c, const char *line)
{
    size_t n = strlen(line);
    memcpy(c->to + c->to_n, line, n);
    c->to_n += (int)n;
}

static inline bool caller_line(caller *c, pk_link *l)      // until there is a whole one, or PuckOS has hung up
{
    for (int i = 0; i < 100000; i++) {
        char *end = memchr(c->from, '\n', (size_t)c->from_n);
        if (end) {
            int n = (int)(end - c->from);
            memcpy(c->line, c->from, (size_t)n);
            c->line[n] = 0;
            c->from_n -= n + 1;
            memmove(c->from, end + 1, (size_t)c->from_n);
            return true;
        }
        if (c->hung) return false;
        pk_link_tick(l, 0.0001f);
    }
    return false;
}

static inline void caller_mac(char out[65], const char *key, const char *words)
{
    char plain[PK_KEY];
    size_t n = 0;
    for (; *key; key++) if (*key != '-') plain[n++] = *key;
    pk_hash h = pk_hmac_sha256(plain, n, words, strlen(words), "", 0);
    pk_hex(out, 65, h.b, 32);
}

static inline bool caller_greets(caller *c, pk_link *l, const char *key)       // true: both know now who the other is
{
    static unsigned seed = 77;
    char nonce[40], mine[33], words[120], mac[65], theirs[80], line[300];
    if (!caller_line(c, l) || !pk_json_get_text(c->line, "nonce", nonce, sizeof nonce)) return false;
    for (int i = 0; i < 32; i++) mine[i] = "0123456789abcdef"[rnd(&seed) & 15];
    mine[32] = 0;
    pk_format(words, sizeof words, "puckos v1 hello|%s|%s", nonce, mine);
    caller_mac(mac, key, words);
    pk_format(line, sizeof line, "{\"type\":\"hello\",\"v\":1,\"cnonce\":\"%s\",\"mac\":\"%s\"}\n", mine, mac);
    caller_say(c, line);
    if (!caller_line(c, l) || !pk_json_get_text(c->line, "mac", theirs, sizeof theirs)) return false;
    pk_format(words, sizeof words, "puckos v1 welcome|%s|%s", mine, nonce);
    caller_mac(mac, key, words);
    if (strcmp(mac, theirs)) return false;
    char plain[PK_KEY];
    size_t n = 0;
    for (; *key; key++) if (*key != '-') plain[n++] = *key;
    pk_format(words, sizeof words, "puckos v1 session|%s|%s", nonce, mine);
    pk_hash h = pk_hmac_sha256(plain, n, words, strlen(words), "", 0);
    memcpy(c->s, h.b, 32);
    c->seq = c->heard = 0;
    return true;
}

static inline void caller_sealed(caller *c, char *out, size_t size, const char *json)          // as it goes over the line
{
    char mac[65];
    pk_hash h = pk_hmac_sha256(c->s, 32, "P", 1, json, strlen(json));
    pk_hex(mac, sizeof mac, h.b, 32);
    pk_format(out, size, "%s %s\n", mac, json);
}

// what: all of the object but its first brace and its "seq". Gives the answer, or NULL when there was none, or a wrong one
static inline const char *caller_asks(caller *c, pk_link *l, const char *what)
{
    static char json[60000], line[61000];
    char mac[65];
    double seq, re;
    pk_format(json, sizeof json, "{\"seq\":%.0f,%s", ++c->seq, what);
    caller_sealed(c, line, sizeof line, json);
    caller_say(c, line);
    if (!caller_line(c, l) || strlen(c->line) < 66 || c->line[64] != ' ') return NULL;
    const char *answer = c->line + 65;
    pk_hash h = pk_hmac_sha256(c->s, 32, "I", 1, answer, strlen(answer));
    pk_hex(mac, sizeof mac, h.b, 32);
    if (memcmp(mac, c->line, 64) || !pk_json_good(answer) || !pk_json_get_number(answer, "seq", &seq) || !pk_json_get_number(answer, "re", &re)) return NULL;
    if (seq != c->heard + 1 || re != c->seq) return NULL;
    c->heard = seq;
    return answer;
}
