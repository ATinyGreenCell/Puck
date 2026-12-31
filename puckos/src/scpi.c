#include "scpi.h"

#include <math.h>
#include <stdlib.h>
#include <string.h>

#include "clock.h"
#include "engine.h"
#include "hash.h"

#define LOGIN_S 15.0             // a small computer takes its time over that
#define ASK_S 8.0
#define LOOK_EVERY_S 1.0
#define CALL_AGAIN_S 3.0
#define SILENT_S 6.0             // without a look for so long, how it is isn't known any more
#define TELL_S 12.0              // and then whoever stands there is told
#define SHOWS_UP 20              // a run that was begun is seen within so many looks, or it wasn't
#define MAYBE_S 6.0              // so long after a begin without an answer, it is looked at whether it did
#define BY_ITSELF_S 45.0         // after a power cut it may go on with its run by itself. It gets so long to do so
#define COOLS_DOWN_S 240.0       // what it does after a run is through by then

// ---- everything that is ever sent ----

enum { BLOCK_T, SAMPLE_T, LID_T, BLOCK_TO, LID_TO, DOING, PROGRESS, WHICH, LEFT, QUESTIONS };
static const char *QUESTION[QUESTIONS] = {
    "TBC1:TBC:BlockTemperatures?", "TBC1:TBC:SampleTemperatures?", "TBC1:TBC:CoverTemperatures?", "TBC1:BLOCK?", "TBC1:COVER?",
    "TBC1:OPeration?", "TBC1:RunProgress?", "TBC1:PROTocol?", "TBC1:REMainingTime?" };
enum { NO_ACT, BEGIN, PAUSE, RESUME, NEXT, END };
// CHALlenge?, AUTHentication, ACCess (go_in), QUIT (act_done)
// TBC1:RunProgress?, TBC1:PROTocol, RUNS:NEW, TBC1:RunProtocol, TBC1:PAUSe, TBC1:RESume, TBC1:CONTinue, TBC1:AbortRun, TBC1:COVER,
// TBC1:BLOCK (say_next)

// ---- one connection ----

enum { AWAY, CALLS, GREETS, CHALLENGES, PROVES, ENTERS, READY, ASKED, LEAVES };
typedef enum { NOTHING_NEW, LET_IN, SAID_OK, SAID_NEXT, SAID_NO, LOST } heard_t;

static void leave(pk_talk *t, double rest)
{
    t->w->hang_up(t->w);
    t->at = AWAY;
    t->rest = rest;
    t->in_n = t->out_n = t->out_at = 0;
    t->more = NULL;
}

static void ask(pk_talk *t, int at, const char *how, ...) __attribute__((format(printf, 3, 4)));
static void ask(pk_talk *t, int at, const char *how, ...)
{
    va_list more;
    va_start(more, how);
    t->out_n = pk_format(t->out, sizeof t->out, "%d ", ++t->index);
    t->out_n += pk_vformat(t->out + t->out_n, sizeof t->out - (size_t)t->out_n - 3, how, more);
    va_end(more);
    if (!t->more) t->out_n += pk_format(t->out + t->out_n, 3, "\r\n");
    t->out_at = t->more_at = 0;
    t->at = at;
    t->since = 0;
}

static bool sent(pk_talk *t)                               // as much of it as goes. False: it is gone
{
    for (;;) {
        const char *from = t->out_at < t->out_n ? t->out + t->out_at : t->more ? t->more + t->more_at : "";
        int n = t->out_at < t->out_n ? t->out_n - t->out_at : (int)strlen(from);
        if (!n) { t->more = NULL; return true; }
        int went = t->w->send(t->w, from, n);
        if (went < 0) return false;
        if (!went) return true;
        if (t->out_at < t->out_n) t->out_at += went; else t->more_at += went;
        t->since = 0;                                      // (a long one over a slow line isn't silence)
    }
}

static bool tag_letter(char c, bool first)
{
    return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (!first && ((c >= '0' && c <= '9') || c == '_' || c == '.'));
}

// The end of the first whole message there is: a line's end that isn't inside <a.tag> ... </a.tag>. -1: there is none.
// Not patient: what opens and hasn't closed by now was no tag.
static int whole(const char *in, int n, bool patient)
{
    int tag = 0, tag_n = 0, first = -1;                    // where the one it is inside of begins, and how long it is
    for (int i = 0; i < n; i++) {
        if (in[i] == '\n' && !tag_n) return i;
        if (in[i] == '\n' && first < 0) first = i;
        if (in[i] != '<') continue;
        bool ends = i + 1 < n && in[i + 1] == '/';
        int from = i + 1 + ends, k = from;
        while (k < n && tag_letter(in[k], k == from)) k++;
        if (k >= n || in[k] != '>' || k == from) continue;
        if (!ends && !tag_n) { tag = from; tag_n = k - from; }
        else if (ends && tag_n == k - from && !memcmp(in + tag, in + from, (size_t)tag_n)) tag_n = 0;
    }
    return patient ? -1 : first;
}

static void its_words(char *out, size_t size, const char *said)                // what it says, for the screen: one line, nothing odd
{
    const char *text = strstr(said, "-->");
    text = text ? text + 3 : said;
    size_t n = 0;
    for (; *text && n + 1 < size; text++) {
        char c = *text > ' ' && *text < 127 ? *text : ' ';
        if (c != ' ' || (n && out[n - 1] != ' ')) out[n++] = c;
    }
    while (n && (out[n - 1] == ' ' || out[n - 1] == '.')) n--;
    out[n] = 0;
}

static heard_t answer(pk_talk *t, char *line, char *value, size_t size)       // to what was asked last, or nothing
{
    size_t end = strlen(line);
    while (end && (line[end - 1] == '\r' || line[end - 1] == ' ')) line[--end] = 0;
    char *word = line, *index = strchr(line, ' ');
    if (!index) return NOTHING_NEW;
    *index++ = 0;
    char *rest = index;
    long n = strtol(index, &rest, 10);
    if (rest == index || n != t->index || (*rest && *rest != ' ')) return NOTHING_NEW;       // (unasked, or too late)
    while (*rest == ' ') rest++;
    pk_copy(value, size, rest);
    return !strcmp(word, "OK") ? SAID_OK : !strcmp(word, "NEXT") ? SAID_NEXT : !strcmp(word, "ERRor") ? SAID_NO : NOTHING_NEW;
}

static heard_t go_in(pk_talk *t, const char *secret, heard_t heard, const char *value)       // up to where it may ask
{
    if (heard == SAID_NEXT) return NOTHING_NEW;            // (it is working on it)
    if (heard == SAID_NO) { its_words(t->no, sizeof t->no, value); leave(t, 3 * CALL_AGAIN_S); return LOST; }
    if (t->at == CHALLENGES) {
        if (strlen(value) != 32 || strspn(value, "0123456789abcdefABCDEF") != 32) { leave(t, CALL_AGAIN_S); return LOST; }
        char proof[33];
        pk_hash h = pk_hmac_md5(secret, strlen(secret), value, 32);
        pk_hex(proof, sizeof proof, h.b, (size_t)h.n);
        ask(t, PROVES, "AUTHentication %s", proof);
    } else if (t->at == PROVES) ask(t, ENTERS, "ACCess -stealth %s", t->level);
    else { t->at = READY; t->no[0] = 0; return LET_IN; }
    return NOTHING_NEW;
}

static heard_t tick_talk(pk_talk *t, float dt, const char *secret, char *value, size_t size)
{
    if (t->at == AWAY) {
        t->rest -= dt;
        return NOTHING_NEW;
    }
    t->since += dt;
    t->quiet += dt;
    pk_wire_state is = t->w->state(t->w);
    if (is == PK_GONE || t->since > (t->at < READY ? LOGIN_S : t->at == LEAVES ? 1 : ASK_S)) { leave(t, CALL_AGAIN_S); return LOST; }
    if (is == PK_CALLING) return NOTHING_NEW;
    if (t->at == CALLS) { t->at = GREETS; t->since = 0; }
    if (!sent(t)) { leave(t, CALL_AGAIN_S); return LOST; }
    for (;;) {
        int end = whole(t->in, t->in_n, t->quiet < 2 && t->in_n < (int)sizeof t->in);
        if (end < 0) {
            if (t->in_n == (int)sizeof t->in) { leave(t, CALL_AGAIN_S); return LOST; }       // (it began something and never ends)
            int n = t->w->recv(t->w, t->in + t->in_n, (int)sizeof t->in - t->in_n);
            if (n < 0) { leave(t, CALL_AGAIN_S); return LOST; }
            if (!n) return NOTHING_NEW;
            t->in_n += n;
            t->quiet = 0;
            continue;
        }
        char line[sizeof t->in];
        memcpy(line, t->in, (size_t)end);
        line[end] = 0;
        t->in_n -= end + 1;
        memmove(t->in, t->in + end + 1, (size_t)t->in_n);
        if (t->at == GREETS) {
            if (*secret) ask(t, CHALLENGES, "CHALlenge?"); else ask(t, ENTERS, "ACCess -stealth %s", t->level);
            if (!sent(t)) { leave(t, CALL_AGAIN_S); return LOST; }
            continue;
        }
        heard_t heard = answer(t, line, value, size);
        if (heard == NOTHING_NEW) continue;
        if (t->at < READY) {
            heard = go_in(t, secret, heard, value);
            if (heard == NOTHING_NEW) { if (t->at != AWAY && !sent(t)) { leave(t, CALL_AGAIN_S); return LOST; } continue; }
        } else if (heard == SAID_NEXT) t->since = 0;
        else t->at = READY;
        return heard;
    }
}

static bool call(pk_talk *t)
{
    t->index = t->in_n = t->out_n = t->out_at = 0;
    t->more = NULL;
    t->since = t->quiet = 0;
    if (!t->w->call(t->w)) { t->rest = CALL_AGAIN_S; return false; }
    t->at = CALLS;
    return true;
}

// ---- a protocol, in its language ----

typedef struct { char *out; size_t size, n; } pen_t;

static void put(pen_t *w, const char *how, ...) __attribute__((format(printf, 2, 3)));
static void put(pen_t *w, const char *how, ...)
{
    if (w->n >= w->size) return;
    va_list more;
    va_start(more, how);
    w->n += (size_t)pk_vformat(w->out + w->n, w->size - w->n, how, more);
    va_end(more);
    if (w->n + 1 >= w->size) w->n = w->size;               // (full: none of it is good)
}

static void put_part(pen_t *w, const pk_protocol *p, int n, pk_part at, int repeat, float held)
{
    const pk_stage *g = &p->stage[at.stage];
    put(w, "STAGe -repeat=%d %d stage_%d <multiline.stage%d>\n", repeat, n, n, n);
    for (int j = at.step; j < g->n; j++) {
        const pk_step *s = &g->step[j];
        // the first cycle with more of it, as this part counts them. When there is more already, the second has it again
        int from = s->from - at.cycle < 2 ? 2 : s->from - at.cycle, k = j - at.step + 1;
        bool differ = false;
        for (int z = 1; z < p->zones; z++) differ = differ || s->temp[z] != s->temp[0];
        put(w, " STEP %d <multiline.step%d_%d>\n  RAMP -Rate=%d", k, n, k, s->rate);
        if (s->more_temp && repeat > 1) put(w, " -Increment=%.2f -IncrementCycle=%d", s->more_temp / 100.0, from);
        for (int z = 0; z < (differ ? p->zones : 1); z++) put(w, " %.2f", (double)pk_temp_at(s, z, at.cycle));
        put(w, "\n  HOLD");                                // (without a time it is one that waits for somebody)
        int32_t hold = pk_hold_at(s, at.cycle);
        if (hold != PK_FOREVER) {
            if (j == at.step && held > 0) hold = held < (float)hold ? hold - (int32_t)held : 0;
            put(w, " %ld", (long)hold);
            if (s->more_hold && repeat > 1) put(w, " %d %d", s->more_hold, from);
        }
        put(w, "\n </multiline.step%d_%d>\n", n, k);
    }
    put(w, "</multiline.stage%d>\n", n);
}

int pk_scpi_text(const pk_protocol *p, pk_place from, char *out, size_t size, pk_part *part, int *parts)
{
    pen_t w = { out, size, 0 };
    int n = 0;
    for (int i = from.stage; i < p->n; i++) {
        const pk_stage *g = &p->stage[i];
        int cycle = i == from.stage ? from.cycle : 0;
        if (i == from.stage && (from.step > 0 || from.held >= 1)) {            // the rest of the cycle it was in
            part[n] = (pk_part){ (int16_t)i, (int16_t)cycle, from.step };
            put_part(&w, p, n + 1, part[n], 1, from.held);
            n++;
            cycle++;
        }
        if (cycle >= g->repeat) continue;
        part[n] = (pk_part){ (int16_t)i, (int16_t)cycle, 0 };
        put_part(&w, p, n + 1, part[n], g->repeat - cycle, 0);
        n++;
    }
    put(&w, "</multiline.outer>\r\n");
    *parts = n;
    return n && w.n < size ? (int)w.n : 0;
}

// ---- what its own things are called ----

static void name_of(pk_scpi *s) { pk_format(s->name, sizeof s->name, "PuckOS_%08lX", (unsigned long)pk_crc(s->text, strlen(s->text))); }

// The mark: its title there, and from which place on the instrument has been told to go
static void put_mark(pk_scpi *s)
{
    pk_format(s->d.mark, sizeof s->d.mark, "%s %d %d %d %d", s->title, s->from.stage, s->from.cycle, s->from.step, (int)s->from.held);
}

static bool is_title(const char *s) { return *s && *s != '-' && !s[strspn(s, "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_.-")]; }

static bool read_mark(const char *mark, const pk_protocol *p, char *title, size_t size, pk_place *from)
{
    const char *s = strchr(mark, ' ');
    long v[4];
    title[0] = 0;
    *from = (pk_place){ 0 };
    if (!s || s == mark || (size_t)(s - mark) >= size) return false;
    pk_copy(title, (size_t)(s - mark) + 1, mark);
    if (!is_title(title)) { title[0] = 0; return false; }
    for (int i = 0; i < 4; i++) {
        char *end;
        v[i] = strtol(s, &end, 10);
        if (end == s || v[i] < 0) return false;
        s = end;
    }
    if (*s || v[0] >= p->n || v[1] >= p->stage[v[0]].repeat || v[2] >= p->stage[v[0]].n || v[3] > PK_HOLD_MOST) return false;
    *from = (pk_place){ (int16_t)v[0], (int16_t)v[1], (int16_t)v[2], (float)v[3] };
    return true;
}

static void title_of(const char *called, double now, char *out, size_t size)   // where the instrument keeps what it notes down of it
{
    size_t n = 0;
    for (const char *s = called; *s && n < 30; s++) {
        bool plain = (*s >= '0' && *s <= '9') || (*s >= 'a' && *s <= 'z') || (*s >= 'A' && *s <= 'Z');
        if (plain) out[n++] = *s;
        else if (n && out[n - 1] != '_') out[n++] = '_';
    }
    while (n && out[n - 1] == '_') n--;
    if (!n) { pk_copy(out, size, "run"); n = 3; }
    pk_date d = pk_date_of(now);
    pk_format(out + n, size - n, "_%04d%02d%02d_%02d%02d%02d", d.year, d.month, d.day, d.hour, d.minute, d.second);
}

// ---- looking ----

static int numbers(const char *s, float *out, int most)    // the first ones in it
{
    int n = 0;
    while (*s && n < most) {
        char *end;
        float v = (*s >= '0' && *s <= '9') || *s == '-' || *s == '.' ? strtof(s, &end) : NAN;
        if (isfinite(v) && end != s) { out[n++] = v; s = end; }
        else s++;
    }
    return n;
}

static bool among(const char *reply, const char *name, char *out, size_t size)  // what stands behind -name=. "" for "-"
{
    size_t k = strlen(name);
    out[0] = 0;
    for (const char *s = reply; (s = strchr(s, '-')); s++) {
        char here[20];
        if (k >= sizeof here || (s != reply && s[-1] != ' ')) continue;
        pk_copy(here, k + 1, s + 1);
        if (!pk_same(here, name) || s[1 + k] != '=') continue;
        s += k + 2;
        char until = *s == '"' ? *s++ : ' ';
        size_t n = 0;
        while (s[n] && s[n] != until && n + 1 < size) { out[n] = s[n]; n++; }
        out[n] = 0;
        if (!strcmp(out, "-")) out[0] = 0;
        return true;
    }
    return false;
}

static bool idle_word(const char *w)                       // anything else, and it is taken to be at work
{
    static const char *IDLE[] = { "idle", "-", "", "ready", "standby", "stopped", "done", "complete", "completed", "finished", "ended", "aborted",
                                  "cancelled", "canceled", "halted" };
    char plain[24];
    size_t n = 0;
    for (; *w && n + 1 < sizeof plain; w++) if (*w != '"') plain[n++] = *w;
    plain[n] = 0;
    for (size_t i = 0; i < sizeof IDLE / sizeof *IDLE; i++) if (pk_same(plain, IDLE[i])) return true;
    return false;
}

static int whole_number(const char *s) { char *end; long v = strtol(s, &end, 10); return end != s && !*end && v > 0 && v < 30000 ? (int)v : 0; }

static void take(pk_scpi *s, const char *v)                // an answer to the question the eyes are at
{
    pk_look_at_it *n = &s->next;
    float f[PK_ZONES + 1];
    int zones = s->its->zones, k;
    char word[24];
    switch (s->question) {
    case BLOCK_T: case SAMPLE_T:
        k = numbers(v, f, zones);
        for (int z = 0; z < zones && k; z++) (s->question == BLOCK_T ? n->zone : n->sample)[z] = f[z < k ? z : k - 1];
        if (s->question == BLOCK_T) n->warm = k > 0;
        else if (!k) memcpy(n->sample, n->zone, sizeof n->sample);
        break;
    case LID_T: if (numbers(v, f, 1)) n->lid = f[0]; break;
    case BLOCK_TO: case LID_TO: {                          // "On 95.0"
        bool on = !strncmp(v, "On", 2) || !strncmp(v, "ON", 2) || (*v == '1' && (v[1] == ' ' || !v[1])) || !strncmp(v, "True", 4);
        const char *to = strchr(v, ' ');
        if (s->question == BLOCK_TO) { n->on = on; if (to && numbers(to, f, 1)) n->to = f[0]; }
        else { n->lid_on = on; if (to && numbers(to, f, 1)) n->lid_to = f[0]; }
        break; }
    case DOING:
        n->busy = !idle_word(v);
        n->paused = strstr(v, "aused") || strstr(v, "AUSED");
        break;
    case PROGRESS:                                         // (not the step: it stands at 1 when nothing is on)
        among(v, "Stage", n->where, sizeof n->where); n->stage = whole_number(n->where);
        among(v, "Cycle", word, sizeof word); n->cycle = whole_number(word);
        if (word[0]) n->busy = true;
        among(v, "Step", word, sizeof word); n->step = whole_number(word);
        among(v, "RunMode", word, sizeof word);
        among(v, "RunTitle", n->title, sizeof n->title);
        if (word[0] || n->where[0] || n->title[0]) n->busy = true;
        break;
    case WHICH: pk_copy(n->protocol, sizeof n->protocol, v); break;
    case LEFT: n->left = numbers(v, f, 1) && f[0] >= 0 ? (double)f[0] : -1; break;
    }
}

static void look(pk_scpi *s, float dt)
{
    char value[600];
    s->look_in -= dt;
    s->seen_ago += dt;
    if (s->eyes.at == AWAY && s->eyes.rest <= 0) call(&s->eyes);
    heard_t heard = tick_talk(&s->eyes, dt, s->secret, value, sizeof value);
    if (heard == LET_IN || heard == LOST) { s->question = -1; s->look_in = 0; }
    for (int i = 0; i < QUESTIONS + 1; i++) {              // (as many as it answers at once)
        if (heard == SAID_OK) take(s, value);
        if ((s->question == DOING || s->question == PROGRESS) && (heard == SAID_NO || (heard == SAID_OK && !value[0]))) s->next.warm = false;     // (it doesn't say what it is at: no look)
        if ((heard == SAID_OK || heard == SAID_NO) && s->eyes.at == READY) {
            s->question++;
            if (!s->next.busy && s->question >= WHICH) s->question = QUESTIONS;
            if (s->question == QUESTIONS) {
                s->question = -1;
                if (s->next.warm) { s->seen = s->next; s->seen_ago = 0; s->looks++; }
            }
        }
        if (s->eyes.at != READY) return;
        if (s->question < 0) {
            if (s->look_in > 0) return;
            s->look_in = LOOK_EVERY_S;
            s->question = 0;
            s->next = (pk_look_at_it){ .left = -1 };
        }
        ask(&s->eyes, ASKED, "%s", QUESTION[s->question]);
        heard = tick_talk(&s->eyes, 0, s->secret, value, sizeof value);
        if (heard == LOST) { s->question = -1; return; }
        if (heard == NOTHING_NEW || heard == SAID_NEXT) return;
    }
}

// ---- doing ----

enum { NO_RUN, STARTS, GOES };

static bool begins_with(const char *s, const char *with) { return !strncmp(s, with, strlen(with)); }
static bool after_it(const char *where) { return begins_with(where, "POST") || begins_with(where, "Post") || begins_with(where, "post"); }
static bool at_work(const pk_look_at_it *n) { return n->busy && !after_it(n->where); }
static bool seen_since(const pk_scpi *s) { return s->looks > s->act_looks + 1; }         // looked at from the start since the last act

static bool ours(const pk_scpi *s)                          // what is on, is it the run that was begun last?
{
    const pk_look_at_it *n = &s->seen;
    if (!n->protocol[0] && !n->title[0]) return true;      // (it doesn't say)
    if (n->title[0] && s->title[0]) return strstr(n->title, s->title) != NULL;                 // (the same protocol may be somebody else's run)
    return strstr(n->protocol, s->name) || (s->title[0] && strstr(n->title, s->title));
}

static bool the_last_one(const pk_scpi *s)                 // ...or the one that is to be over?
{
    const pk_look_at_it *n = &s->seen;
    if (!s->ends[0]) return false;
    if (n->title[0]) return strstr(n->title, s->ends) != NULL;
    return n->protocol[0] && strstr(n->protocol, s->name);
}

static void tell(pk_scpi *s, const char *how, const char *said)
{
    char words[100];
    its_words(words, sizeof words, said);
    pk_format(s->note.words, sizeof s->note.words, how, words);
    s->note_for = 20;
}

static void fail(pk_scpi *s, const char *how, const char *said)
{
    char words[90];
    its_words(words, sizeof words, said);
    pk_format(s->fault.words, sizeof s->fault.words, how, words);
    s->not_off = s->act == END || s->maybe;
    if (s->maybe) pk_copy(s->ends, sizeof s->ends, s->title);                  // (should it turn up yet, it is ended: still_there)
    s->act = s->then = NO_ACT;
    s->maybe = false;
    s->run = NO_RUN;
    s->over = PK_NOTHING;
}

static void start(pk_scpi *s, int act)
{
    s->act = act;
    s->act_step = s->tries = 0;
    s->act_for = 0;
    s->said = s->maybe = false;
    if (s->hand.at == AWAY) s->hand.rest = 0;
}

static void on_to_the_next(pk_scpi *s)
{
    start(s, s->then);
    s->then = NO_ACT;
    s->act_looks = s->looks;
}

static void act_done(pk_scpi *s) { s->hand.more = NULL; ask(&s->hand, LEAVES, "QUIT"); on_to_the_next(s); }

static void again_in(pk_scpi *s, double seconds) { leave(&s->hand, seconds); s->act_step = 0; }

enum { FREE, DEFINES, FOLDER, RUNS, WHOSE = 0, ABORTS, LID_OFF, BLOCK_OFF };    // the steps of BEGIN, and of END

static void say_next(pk_scpi *s)                           // the next thing of what the hand is at
{
    static const char *VERB[] = { "", "", "TBC1:PAUSe", "TBC1:RESume", "TBC1:CONTinue" };
    const pk_protocol *p = &s->p;
    if (s->act == BEGIN) {
        if (s->act_step == FREE) ask(&s->hand, ASKED, "TBC1:RunProgress?");    // (it may have begun something since it was looked at)
        else if (s->act_step == DEFINES) {
            s->hand.more = s->text;
            ask(&s->hand, ASKED, "TBC1:PROTocol -Volume=%d -RunMode=Standard %s <multiline.outer>\n", p->volume, s->name);
        } else if (s->act_step == FOLDER) ask(&s->hand, ASKED, "RUNS:NEW %s", s->title);
        else {
            s->said = true;
            if (p->lid) ask(&s->hand, ASKED, "TBC1:RunProtocol -SampleVolume=%d -CoverTemperature=%d -CoverEnabled=On %s %s PuckOS", p->volume, p->lid, s->name, s->title);
            else ask(&s->hand, ASKED, "TBC1:RunProtocol -SampleVolume=%d -CoverEnabled=Off %s %s PuckOS", p->volume, s->name, s->title);
        }
    } else if (s->act == END) {
        if (s->act_step == WHOSE) ask(&s->hand, ASKED, "TBC1:RunProgress?");
        else if (s->act_step == ABORTS && !s->ends[0]) ask(&s->hand, ASKED, "TBC1:AbortRun");
        else if (s->act_step == ABORTS) ask(&s->hand, ASKED, "TBC1:AbortRun %s", s->ends);
        else if (s->act_step == LID_OFF) ask(&s->hand, ASKED, "TBC1:COVER 0 %d", (int)(s->its->lid_usual > 0 ? s->its->lid_usual : 30));
        else ask(&s->hand, ASKED, "TBC1:BLOCK 0 25");
    } else {
        s->said = true;
        ask(&s->hand, ASKED, "%s", VERB[s->act]);
    }
}

static void lost(pk_scpi *s)                               // in the middle. Whether it heard the last of it, nobody knows
{
    bool said = s->said;
    s->act_step = 0;
    s->said = false;
    if (s->act == NEXT && said) {                          // (said twice, it would skip two)
        tell(s, "The instrument didn't answer to that. Look whether it went on.%s", "");
        on_to_the_next(s);
        return;
    }
    if (s->act == BEGIN && said) { s->maybe = true; s->hand.rest = MAYBE_S; }  // the first thing it asks for is whether it is on
    if (++s->tries < (s->act == END || s->maybe ? 6 : 3)) return;              // all the rest can be said again
    if (s->act == END) fail(s, "It could not be told to stop: its own controller doesn't answer. Switch the instrument off, to be sure. %s", s->hand.no);
    else if (s->act == BEGIN) fail(s, s->maybe ? "Whether it began isn't known: the instrument's own controller doesn't answer. %s"
                                               : "Nothing was begun: the instrument's own controller doesn't answer. %s", s->hand.no);
    else {
        s->paused = s->act == RESUME;
        tell(s, "The instrument's own controller doesn't answer. %s", s->hand.no);
        on_to_the_next(s);
    }
}

static void begins(pk_scpi *s, heard_t heard, const char *value)
{
    int at = s->act_step;
    if (at == FREE && heard == SAID_OK) {
        pk_look_at_it n = { 0 };
        among(value, "Stage", n.where, sizeof n.where); among(value, "RunTitle", n.title, sizeof n.title);
        if (strstr(n.title, s->title)) { act_done(s); return; }                // it has begun: only the answer was lost
        if (n.where[0] || n.title[0]) {
            bool last = after_it(n.where) || (s->ends[0] && strstr(n.title, s->ends));       // it still cools down from the last one
            if (last && s->act_for < COOLS_DOWN_S) { again_in(s, CALL_AGAIN_S); return; }
            fail(s, "The instrument is busy with something that wasn't begun here: %s", n.title);
            act_done(s);
            return;
        }
    }
    if (heard == SAID_NO && (at == DEFINES || at == RUNS)) {
        if (s->maybe && ++s->tries < 6) { again_in(s, MAYBE_S); return; }      // (because it is on, perhaps, and doesn't show it yet)
        fail(s, "The instrument's own controller won't begin it: %s", value);
        act_done(s);
        return;
    }
    if (at == RUNS) { act_done(s); return; }               // (NEXT: it has begun. The OK only comes when it is through)
    if (heard == SAID_NEXT) return;
    s->act_step++;
    say_next(s);
}

static void ends(pk_scpi *s, heard_t heard, const char *value)
{
    if (s->act_step == WHOSE) {                            // (whether it looks at the title that it is told to end, nobody knows)
        char title[64] = "";
        if (heard == SAID_NEXT) return;
        if (!s->ends[0] && !s->any) { act_done(s); return; }                  // (which one that was isn't known: then none)
        if (heard == SAID_OK) among(value, "RunTitle", title, sizeof title);
        if (s->ends[0] && title[0] && !strstr(title, s->ends)) { act_done(s); return; }        // somebody else's: that stays
    } else if (s->act_step == ABORTS) {
        if (heard != SAID_NO) { act_done(s); return; }     // what comes after every run switches all of it off
        if (at_work(&s->seen) && s->seen_ago < SILENT_S) { // it says no, and yet it runs
            if (++s->tries < 6) { again_in(s, 2); return; }
            fail(s, "It would not stop: %s. Switch the instrument off, to be sure.", value);
            act_done(s);
            return;
        }
    } else if (heard == SAID_NEXT) return;
    else if (s->act_step == BLOCK_OFF) { act_done(s); return; }
    s->act_step++;                                         // (there was no run. Whatever is warm goes off by itself)
    say_next(s);
}

static void do_it(pk_scpi *s, float dt)
{
    char value[600];
    s->act_for += dt;
    if (s->hand.at == AWAY) {
        s->hand.rest -= dt;
        if (s->act != NO_ACT && s->hand.rest <= 0) { s->act_step = 0; if (!call(&s->hand)) lost(s); }
        return;
    }
    bool leaves = s->hand.at == LEAVES;
    heard_t heard = tick_talk(&s->hand, dt, s->secret, value, sizeof value);
    if (leaves) {
        if (heard != NOTHING_NEW) leave(&s->hand, 0);
    } else if (heard == LOST) lost(s);
    else if (heard == LET_IN) say_next(s);
    else if (heard == NOTHING_NEW) return;
    else if (s->act == BEGIN) begins(s, heard, value);
    else if (s->act == END) ends(s, heard, value);
    else {
        if (heard == SAID_NO) {
            if (s->act != NEXT) s->paused = s->act == RESUME;
            tell(s, s->act == NEXT ? "The instrument's own controller won't go on: %s" : "The instrument's own controller won't do that: %s", value);
        }
        act_done(s);
    }
}

static bool no(pk_say *why, const char *words) { pk_copy(why->words, sizeof why->words, words); return false; }

static bool scpi_begin(pk_doer *d, const pk_protocol *p, const char *called, pk_place from, pk_say *why)
{
    pk_scpi *s = (pk_scpi *)d;
    if (s->fault.words[0]) return no(why, "Not before the fault has been seen to.");
    if (pk_protocol_check(p, s->its, why) == PK_NOT) return false;
    if (from.stage < 0 || from.stage >= p->n) return no(why, "It is through all of it already.");
    if (!s->looks || s->seen_ago > SILENT_S) return no(why, s->eyes.no[0] ? "The instrument's own controller doesn't let PuckOS in." : "The instrument's own controller doesn't answer.");
    if (s->act != NO_ACT) return no(why, "One moment. The instrument is still busy with what it was told last.");
    bool on = s->run != NO_RUN;
    if (!on && seen_since(s) && at_work(&s->seen) && !the_last_one(s)) return no(why, "The instrument is busy with something that wasn't begun here.");
    if (!pk_scpi_text(p, from, s->text, sizeof s->text, s->part, &s->parts)) return no(why, "It is too long for the instrument.");
    if (on) pk_copy(s->ends, sizeof s->ends, s->title);
    s->p = *p;
    s->from = from;
    name_of(s);
    title_of(called, d->now, s->title, sizeof s->title);
    if (!strcmp(s->title, s->ends)) pk_format(s->title + strlen(s->title), sizeof s->title - strlen(s->title), "_2");        // (two within a second)
    put_mark(s);
    s->run = STARTS;
    s->place = from;
    s->run_for = s->at_it = s->late = 0; s->left_was = -1;
    s->gone = s->still = s->again = s->unseen = 0;
    s->paused = s->last_there = false;
    start(s, on ? END : BEGIN);                            // (another temperature: what is on ends first)
    s->then = on ? BEGIN : NO_ACT;
    return true;
}

static bool can_ask(const pk_scpi *s, pk_say *why)
{
    if (s->run == GOES && s->act == NO_ACT) return true;
    return no(why, s->run == NO_RUN ? "Nothing is running." : "One moment. The instrument is still busy with what it was told last.");
}

static bool scpi_pause(pk_doer *d, bool paused, pk_say *why)
{
    pk_scpi *s = (pk_scpi *)d;
    if (paused && s->run == STARTS && s->act == BEGIN && s->then == NO_ACT) s->then = PAUSE;   // as soon as it has begun
    else if (can_ask(s, why)) start(s, paused ? PAUSE : RESUME);
    else return false;
    s->paused = paused;
    return true;
}

static bool scpi_next(pk_doer *d, pk_say *why)
{
    pk_scpi *s = (pk_scpi *)d;
    if (!can_ask(s, why)) return false;
    start(s, s->paused ? RESUME : NEXT);
    if (s->paused) s->then = NEXT;
    s->paused = false;
    return true;
}

static bool scpi_end(pk_doer *d, bool any, pk_say *why)
{
    (void)why;
    pk_scpi *s = (pk_scpi *)d;
    s->any = any;
    if (any) s->ends[0] = 0;
    else if (s->run != NO_RUN && s->act != END) pk_copy(s->ends, sizeof s->ends, s->title);
    s->run = NO_RUN;
    s->over = PK_NOTHING;
    s->then = NO_ACT;                                      // (whatever else it was to do, it isn't any more)
    s->still = s->again = 0;
    if (s->act == END && !any) return true;
    if (s->act != NO_ACT && s->hand.at != LEAVES) leave(&s->hand, 0);
    start(s, END);
    return true;
}

static void scpi_clear(pk_doer *d) { ((pk_scpi *)d)->fault.words[0] = 0; ((pk_scpi *)d)->not_off = false; }

static void follow(pk_scpi *s);

static pk_fate scpi_fate(pk_doer *d, const pk_protocol *p, const char *mark, double away)
{
    pk_scpi *s = (pk_scpi *)d;
    const pk_look_at_it *n = &s->seen;
    if (!read_mark(mark, p, s->title, sizeof s->title, &s->from)) s->title[0] = 0;
    pk_copy(s->ends, sizeof s->ends, s->title);            // (so that it can be ended before that is clear)
    if (!s->looks || s->seen_ago > SILENT_S) return PK_LOOKING;
    if (!pk_scpi_text(p, s->from, s->text, sizeof s->text, s->part, &s->parts)) return PK_WHO_KNOWS;
    name_of(s);
    bool known = n->title[0] || n->protocol[0];
    if (at_work(n) && known && ours(s)) {
        s->p = *p;
        s->place = s->from;
        if (is_title(n->title)) pk_copy(s->title, sizeof s->title, n->title);
        pk_copy(d->mark, sizeof d->mark, mark);
        s->ends[0] = 0;
        s->run = GOES;
        s->run_for = s->at_it = s->late = 0; s->left_was = -1;
        s->gone = s->still = s->again = 0;
        s->paused = s->last_there = false;
        follow(s);
        return PK_STILL_ON;
    }
    if (n->busy && known) { s->ends[0] = 0; return PK_ENDED; }                 // (it is at something else by now, or cools down after it)
    if (s->fate_from <= 0) s->fate_from = s->on_for;
    double waited = s->on_for - s->fate_from;
    bool cut = d->up >= 0 && (away >= 0 ? d->up < away + s->on_for : d->up < 600);
    if (d->up >= 0 && !cut && waited >= 3 * LOOK_EVERY_S) { s->ends[0] = 0; return PK_ENDED; }
    if (d->up >= 0 && !cut) return PK_LOOKING;
    return waited < BY_ITSELF_S ? PK_LOOKING : cut ? PK_CUT_OFF : PK_WHO_KNOWS;
}

// ---- how it goes ----

static const pk_step *step_on(const pk_scpi *s)
{
    return s->place.stage < s->p.n && s->place.step < s->p.stage[s->place.stage].n ? &s->p.stage[s->place.stage].step[s->place.step] : NULL;
}

static bool was_through(const pk_scpi *s)                  // when it was seen last, it was at the end of its last step
{
    const pk_step *step = step_on(s);
    if (!s->last_there || !step) return false;
    int32_t hold = pk_hold_at(step, s->place.cycle);
    return hold == PK_FOREVER || (s->left_was >= 0 ? s->left_was <= 15 : s->at_it + 15 >= hold);
}

static void still_there(pk_scpi *s)                        // a run that was told to end: did it?
{
    const pk_look_at_it *n = &s->seen;
    if (s->act != NO_ACT) return;
    if (!at_work(n) || n->stage < 1 || !the_last_one(s)) { s->still = s->again = 0; return; }
    if (++s->still < 12) return;
    s->still = 0;
    start(s, END);
    if (++s->again > 3) fail(s, "It would not stop, though its own controller said it did. Switch the instrument off, to be sure.%s", "");
}

static void follow(pk_scpi *s)                             // a new look: where the run is by now
{
    const pk_look_at_it *n = &s->seen;
    if (n->paused) s->tells_pause = true;
    if (s->run == NO_RUN) { still_there(s); return; }
    if (s->run == STARTS) {
        if (s->act != NO_ACT || !seen_since(s)) return;
        if (!n->busy || !ours(s)) {
            if (++s->unseen < SHOWS_UP) return;
            pk_copy(s->ends, sizeof s->ends, s->title);    // (should it turn up yet, it is ended: still_there)
            fail(s, "The instrument's own controller didn't begin it.%s", "");
            return;
        }
        s->run = GOES;
        s->gone = 0;
    }
    if (!at_work(n) || !ours(s)) {
        if (++s->gone < 2 || s->act == END) return;        // (one look alone may have come in between two things)
        s->run = NO_RUN;
        s->over = was_through(s) ? PK_OVER : PK_NOTHING;
        s->then = NO_ACT;
        s->ends[0] = 0;                                    // (nobody told it to end. Should it be there again, it stays)
        return;
    }
    s->gone = 0;
    s->left_was = n->left;
    if (s->act == NO_ACT && s->tells_pause && s->looks > s->act_looks + (n->paused ? 1 : 6)) s->paused = n->paused;  // (that lags behind)
    if (n->stage < 1 || n->stage > s->parts || n->cycle < 1 || n->step < 1) return;
    pk_part at = s->part[n->stage - 1];
    pk_place now = { at.stage, (int16_t)(at.cycle + n->cycle - 1), (int16_t)(at.step + n->step - 1), 0 };
    if (now.cycle >= s->p.stage[now.stage].repeat || now.step >= s->p.stage[now.stage].n) return;
    if (now.stage != s->place.stage || now.cycle != s->place.cycle || now.step != s->place.step) {
        s->place = now;
        s->at_it = s->late = 0;
        if (!n->paused && s->act == NO_ACT) s->paused = false;                 // (it moves: it doesn't stand)
    }
    const pk_stage *last = &s->p.stage[s->p.n - 1];
    s->last_there = now.stage == s->p.n - 1 && now.cycle == last->repeat - 1 && now.step == last->n - 1;
}

static double reckoned_left(const pk_scpi *s, pk_place at) // as PuckOS's own engine reckons
{
    pk_engine e;
    pk_engine_go_on_from(&e, s->its, &s->p, at);
    return pk_engine_left(&e);
}

static void what_to_know(const pk_scpi *s, pk_how *how)
{
    const pk_look_at_it *n = &s->seen;
    const char *say = NULL;
    how->other = s->run == NO_RUN && s->act == NO_ACT && how->heard && seen_since(s) && at_work(n) && !the_last_one(s);
    if (s->seen_ago > TELL_S) say = s->eyes.no[0] ? "The instrument's own controller doesn't let PuckOS in." : "The instrument's own controller doesn't answer. What is on goes on.";
    else if (s->note_for > 0) say = s->note.words;
    else if (s->act == BEGIN && s->act_for > 8) say = s->maybe ? "The instrument is slow to answer." : "The instrument is still ending its last run.";
    else if (how->other) say = "The instrument is at something that wasn't begun here.";
    if (say) pk_copy(how->note.words, sizeof how->note.words, say);
}

static void scpi_tick(pk_doer *d, float dt, pk_how *how)
{
    pk_scpi *s = (pk_scpi *)d;
    unsigned before = s->looks;
    s->on_for += dt;
    if (d->up >= 0) d->up += dt;
    look(s, dt);
    do_it(s, dt);
    if (s->looks != before) follow(s);
    if (s->note_for > 0) s->note_for -= dt;

    memset(how, 0, sizeof *how);
    const pk_look_at_it *n = &s->seen;
    how->heard = s->looks && s->seen_ago < SILENT_S;
    for (int z = 0; z < s->its->zones; z++) { how->zone[z] = n->zone[z]; how->sample[z] = n->sample[z]; how->zone_to[z] = n->to; }
    how->lid = n->lid;
    how->on = n->on; how->lid_on = n->lid_on; how->lid_to = n->lid_to;
    how->fault = s->fault;
    how->not_off = s->not_off;
    how->settling = s->act != NO_ACT || s->run == STARTS || !seen_since(s);
    what_to_know(s, how);
    if (s->run == NO_RUN) { how->phase = s->over; return; }

    s->run_for += dt;
    how->on = true;
    how->lid_on = s->p.lid > 0;
    how->lid_to = s->p.lid;
    how->ran = s->run_for;
    how->paused = s->paused;
    how->at = s->place;
    const pk_step *step = step_on(s);
    if (s->run == STARTS || !step || (n->busy && !n->stage)) { how->phase = PK_LID; how->left = reckoned_left(s, s->place); return; }
    bool there = true;
    float furthest = 0;
    for (int z = 0; z < s->its->zones; z++) {
        how->zone_to[z] = pk_temp_at(step, z, s->place.cycle);
        float off = pk_abs(n->sample[z] - how->zone_to[z]);
        there = there && off <= PK_THERE + 0.3f;           // (it reckons a little differently)
        if (off > furthest) furthest = off;
    }
    if (s->at_it > 0) there = true;                        // (once there, it stays so until the next step)
    if (there && !s->paused) s->at_it += dt;
    if (!there) s->late += dt;
    int32_t hold = pk_hold_at(step, s->place.cycle);
    double held = s->at_it + (s->place.stage == s->from.stage && s->place.cycle == s->from.cycle && s->place.step == s->from.step ? (double)s->from.held : 0);
    how->phase = !there ? PK_RAMP : hold == PK_FOREVER ? PK_WAIT : PK_HOLD;
    how->at.held = hold == PK_FOREVER ? 0 : (float)(held < hold ? held : hold);
    how->step_left = hold == PK_FOREVER ? 0 : hold - (double)how->at.held;
    how->slow = s->late > 60 + 3 * (double)furthest / (double)s->its->cools + 60;
    how->keeping = s->last_there && hold == PK_FOREVER && there;
    how->left = n->left <= 0 ? reckoned_left(s, how->at) : n->left > s->seen_ago ? n->left - s->seen_ago : 0;
}

void pk_scpi_begin(pk_scpi *s, const pk_profile *its, pk_wire *eyes, pk_wire *hand, const char *secret)
{
    memset(s, 0, sizeof *s);
    s->d = (pk_doer){ .called = "its own controller", .begin = scpi_begin, .pause = scpi_pause, .next = scpi_next, .end = scpi_end,
                      .clear = scpi_clear, .tick = scpi_tick, .fate = scpi_fate, .up = -1 };
    s->its = its;
    s->eyes.w = eyes; s->eyes.level = "Observer";
    s->hand.w = hand; s->hand.level = "Controller";
    s->question = -1;
    s->seen_ago = 0;
    pk_copy(s->secret, sizeof s->secret, secret);
}
