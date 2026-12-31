#include "link.h"

#include <string.h>

#include "hash.h"

#define TO_BE_KNOWN_S 10.0       // to prove that it has the key
#define QUIET_S 150.0            // nothing heard for so long: it is hung up on. Puck calls again when it wants something

static const char LETTERS[] = "0123456789ABCDEFGHJKMNPQRSTVWXYZ";              // (no I, L, O or U: Crockford's 32)
#define KEY_LETTERS 20

bool pk_key_read(char out[PK_KEY], const char *words)
{
    int n = 0, k = 0;
    for (; *words; words++) {
        char c = *words >= 'a' && *words <= 'z' ? (char)(*words - 32) : *words;
        if (c == ' ' || c == '-') continue;
        if (c == 'O') c = '0';
        if (c == 'I' || c == 'L') c = '1';
        if (n == KEY_LETTERS || !strchr(LETTERS, c)) return false;
        if (n && n % 4 == 0) out[k++] = '-';
        out[k++] = c;
        n++;
    }
    out[k] = 0;
    return n == KEY_LETTERS;
}

bool pk_key_new(char out[PK_KEY], pk_dice dice)
{
    uint8_t b[KEY_LETTERS];
    char plain[KEY_LETTERS + 1];
    out[0] = 0;
    if (!dice || !dice(b, sizeof b)) return false;
    for (int i = 0; i < KEY_LETTERS; i++) plain[i] = LETTERS[b[i] & 31];
    plain[KEY_LETTERS] = 0;
    return pk_key_read(out, plain);
}

static pk_hash with_key(const pk_link *l, const char *what, const char *a, const char *b)
{
    char plain[PK_KEY], words[120];
    size_t n = 0;
    for (const char *s = l->key; *s; s++) if (*s != '-') plain[n++] = *s;
    int k = pk_format(words, sizeof words, "puckos v1 %s|%s|%s", what, a, b);
    return pk_hmac_sha256(plain, n, words, (size_t)k, "", 0);
}

static void hang_up(pk_link_line *p)
{
    if (p->w) p->w->hang_up(p->w);
    p->w = NULL;
    p->known = p->leaves = false;
    p->in_n = p->out_n = p->out_at = 0;
    memset(p->s, 0, sizeof p->s);
}

void pk_link_begin(pk_link *l, pk_dice dice, void (*answer)(void *with, const char *asked, pk_json *out), void *with)
{
    memset(l, 0, sizeof *l);
    l->dice = dice;
    l->answer = answer;
    l->with = with;
    l->met = -1;
}

void pk_link_let(pk_link *l, const char *key)
{
    for (int i = 0; i < PK_LINK_LINES; i++) hang_up(&l->line[i]);
    if (!pk_key_read(l->key, key)) l->key[0] = 0;
    l->met = -1;
}

static void say(pk_link_line *p, const char *how, ...) __attribute__((format(printf, 2, 3)));
static void say(pk_link_line *p, const char *how, ...)
{
    va_list more;
    va_start(more, how);
    p->out_n = pk_vformat(p->out, sizeof p->out, how, more);
    va_end(more);
    p->out_at = 0;
}

bool pk_link_take(pk_link *l, pk_wire *w)
{
    pk_link_line *p = NULL;
    uint8_t b[16];
    if (!l->key[0] || !l->dice) return false;
    for (int i = 0; i < PK_LINK_LINES && !p; i++) if (!l->line[i].w) p = &l->line[i];
    if (!p) {                                              // one that hasn't said who it is makes room: the oldest of them
        for (int i = 0; i < PK_LINK_LINES; i++) if (!l->line[i].known && (!p || l->line[i].since > p->since)) p = &l->line[i];
        for (int i = 0; i < PK_LINK_LINES && !p; i++) if (l->line[i].quiet > 30) p = &l->line[i];      // (or one that is dead, perhaps)
        if (!p) return false;
        hang_up(p);
    }
    if (!l->dice(b, sizeof b)) return false;
    p->w = w;
    p->since = p->quiet = p->heard = p->said = 0;
    pk_hex(p->nonce, sizeof p->nonce, b, sizeof b);
    say(p, "{\"type\":\"challenge\",\"v\":1,\"nonce\":\"%s\",\"puckos\":\"%s\"}\n", p->nonce, PK_VERSION);
    return true;
}

static bool hex(const char *s, size_t n) { return strlen(s) == n && strspn(s, "0123456789abcdef") == n; }

static void who_is_it(pk_link *l, pk_link_line *p, const char *line)
{
    char type[12], c[33], mac[65], want[65];
    double v;
    p->leaves = true;
    if (!pk_json_good(line) || !pk_json_get_text(line, "type", type, sizeof type) || strcmp(type, "hello") || !pk_json_get_number(line, "v", &v)) return;      // (it is something else)
    if (v != 1) { say(p, "{\"type\":\"no\",\"why\":\"this PuckOS speaks version 1\"}\n"); return; }
    if (!pk_json_get_text(line, "cnonce", c, sizeof c) || !hex(c, 32) || !pk_json_get_text(line, "mac", mac, sizeof mac) || !hex(mac, 64)) return;
    pk_hash h = with_key(l, "hello", p->nonce, c);
    pk_hex(want, sizeof want, h.b, 32);
    if (!pk_same_secret(mac, want, 64)) { say(p, "{\"type\":\"no\",\"why\":\"that isn't the key on its screen\"}\n"); return; }
    h = with_key(l, "session", p->nonce, c);
    memcpy(p->s, h.b, 32);
    h = with_key(l, "welcome", c, p->nonce);
    pk_hex(want, sizeof want, h.b, 32);
    say(p, "{\"type\":\"welcome\",\"v\":1,\"mac\":\"%s\"}\n", want);
    p->leaves = false;
    p->known = true;
    l->met = 0;
}

static void answer(pk_link *l, pk_link_line *p, const char *line, size_t n)
{
    char want[65];
    double seq;
    p->leaves = true;                                      // (whatever isn't right ends it: Puck calls again)
    if (n < 66 || line[64] != ' ') return;
    const char *asked = line + 65;
    pk_hash h = pk_hmac_sha256(p->s, 32, "P", 1, asked, n - 65);
    pk_hex(want, sizeof want, h.b, 32);
    if (!pk_same_secret(line, want, 64) || !pk_json_good(asked) || !pk_json_get_number(asked, "seq", &seq) || seq != p->heard + 1) return;
    p->leaves = false;
    p->heard = seq;
    p->said++;
    l->met = 0;
    for (int again = 0; again < 2; again++) {              // (the second time: that it didn't all fit)
        pk_json j;
        pk_json_begin(&j, p->out + 65, sizeof p->out - 67);
        pk_json_open(&j, "", '{');
        pk_json_number(&j, "seq", p->said, 0);
        pk_json_number(&j, "re", seq, 0);
        if (again) { pk_json_yes(&j, "ok", false); pk_json_text(&j, "why", "That is too much to be told at once."); }
        else l->answer(l->with, asked, &j);
        pk_json_close(&j, '}');
        if (j.full) continue;
        h = pk_hmac_sha256(p->s, 32, "I", 1, p->out + 65, j.n);
        pk_hex(want, sizeof want, h.b, 32);
        memcpy(p->out, want, 64);
        p->out[64] = ' ';
        p->out[65 + j.n] = '\n';
        p->out_n = 66 + (int)j.n;
        p->out_at = 0;
        return;
    }
}

static void tick(pk_link *l, pk_link_line *p, float dt)
{
    p->since += dt;
    p->quiet += dt;
    if (p->w->state(p->w) == PK_GONE || (!p->known && p->since > TO_BE_KNOWN_S) || p->quiet > QUIET_S) { hang_up(p); return; }
    for (int turns = 0; turns < 8; turns++) {              // (somebody who asks without end doesn't keep the instrument from its work)
        while (p->out_at < p->out_n) {
            int went = p->w->send(p->w, p->out + p->out_at, p->out_n - p->out_at);
            if (went < 0) { hang_up(p); return; }
            if (!went) return;                             // (the next thing it asks waits until it has taken this)
            p->out_at += went;
        }
        p->out_n = p->out_at = 0;
        if (p->leaves) { hang_up(p); return; }
        char *end = memchr(p->in, '\n', (size_t)p->in_n);
        if (!end) {
            if (p->in_n == (int)sizeof p->in - 1 || (!p->known && p->in_n > 600)) { hang_up(p); return; }
            int came = p->w->recv(p->w, p->in + p->in_n, (int)sizeof p->in - 1 - p->in_n);
            if (came < 0) { hang_up(p); return; }
            if (!came) return;
            p->in_n += came;
            p->quiet = 0;
            continue;
        }
        size_t n = (size_t)(end - p->in);
        *end = 0;
        size_t k = n && p->in[n - 1] == '\r' ? n - 1 : n;
        p->in[k] = 0;
        if (strlen(p->in) != k) { hang_up(p); return; }    // (a 0 in the middle)
        if (p->known) answer(l, p, p->in, k); else who_is_it(l, p, p->in);
        p->in_n -= (int)n + 1;
        memmove(p->in, p->in + n + 1, (size_t)p->in_n);
    }
}

void pk_link_tick(pk_link *l, float dt)
{
    if (l->met >= 0) l->met += dt;
    for (int i = 0; i < PK_LINK_LINES; i++) if (l->line[i].w) tick(l, &l->line[i], dt);
}
