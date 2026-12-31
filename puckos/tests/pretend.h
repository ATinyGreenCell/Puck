// The controller an instrument came with, pretended: it speaks the language scpi.c writes, by what the real one's own help
// says of it, warms a block, and goes through the steps it is given. It knows nothing of PuckOS. And it can be made to
// stutter, to hang up, to say no, and to be switched off at any moment.
#pragma once

#include "../src/hash.h"
#include "../src/machine.h"
#include "../src/scpi.h"
#include "check.h"

typedef struct { float temp[PK_ZONES]; int temps; double inc, hold, more; int inc_from, more_from; float rate; } pre_step;
typedef struct { int repeat, n; pre_step step[8]; } pre_stage;

typedef struct {
    unsigned seed;
    // what it has and does
    float block[3], sample[3], to[3], lid, lid_to;
    bool on, lid_on;
    char name[64], title[64], body[30000];                 // the protocol it was given last, and the run
    pre_stage stage[24];
    int stages;
    enum { PRE_IDLE, PRE_LID, PRE_STEPS, PRE_AFTER } phase;
    bool paused;
    int at_stage, at_cycle, at_step;
    double held, after, up;                                // up: since it was switched on
    int runs_begun, aborts, strange;                       // strange: something it was never to be told
    char last_strange[200];
    // how it behaves
    const char *secret;
    int chop;                                              // so many bytes at a time, at the most. 0: all
    int drops;                                             // of 100000 looks at a connection, so many find it gone
    bool gone, deaf, says_no, wont_stop, bad_words;
    bool err_doing;                                        // it answers ERRor to "what are you doing" (OPeration?/RunProgress?), as a timeout would
} pretend;

typedef struct { pk_wire w; pretend *it; pk_wire_state is; char in[32000]; int in_n; char out[4096]; int out_n; char level[16], challenge[40]; } pre_wire;

static inline double pre_inc(const pre_step *s, int cycle) { return cycle >= s->inc_from ? s->inc * (cycle - s->inc_from + 1) : 0; }        // cycle: from 1
static inline double pre_hold(const pre_step *s, int cycle) { return s->hold < 0 ? -1 : s->hold + (cycle >= s->more_from ? s->more * (cycle - s->more_from + 1) : 0); }

static inline bool pre_read(pretend *p, const char *text)         // a protocol, as its help says one is written
{
    int stage = 0, step = 0;
    p->stages = 0;
    for (const char *s = text; *s;) {
        char line[300], label[40], tag[40];
        size_t n = strcspn(s, "\n");
        if (n >= sizeof line) return false;
        memcpy(line, s, n); line[n] = 0;
        s += n + (s[n] == '\n');
        const char *w = line + strspn(line, " ");
        int repeat, index;
        if (sscanf(w, "STAGe -repeat=%d %d %39s <%39[^>]>", &repeat, &index, label, tag) == 4) {
            if (index != ++stage || stage > 24 || repeat < 1) return false;
            p->stage[stage - 1] = (pre_stage){ .repeat = repeat };
            p->stages = stage;
            step = 0;
        } else if (sscanf(w, "STEP %d <%39[^>]>", &index, tag) == 2) {
            if (index != ++step || step > 8 || !stage) return false;
            p->stage[stage - 1].step[step - 1] = (pre_step){ .hold = -2, .inc_from = 1, .more_from = 1, .rate = 100 };
            p->stage[stage - 1].n = step;
        } else if (!strncmp(w, "RAMP", 4)) {
            if (!step) return false;
            pre_step *to = &p->stage[stage - 1].step[step - 1];
            for (char *word = strtok(line + (w - line) + 4, " "); word; word = strtok(NULL, " ")) {
                if (sscanf(word, "-Rate=%f", &to->rate) == 1 || sscanf(word, "-Increment=%lf", &to->inc) == 1 || sscanf(word, "-IncrementCycle=%d", &to->inc_from) == 1) continue;
                if (word[0] == '-' || to->temps == 3 || sscanf(word, "%f", &to->temp[to->temps++]) != 1) return false;
            }
            if (to->temps != 1 && to->temps != 3) return false;
            for (int z = to->temps; z < 3; z++) to->temp[z] = to->temp[0];
        } else if (!strncmp(w, "HOLD", 4)) {
            if (!step) return false;
            pre_step *to = &p->stage[stage - 1].step[step - 1];
            to->hold = -1;
            sscanf(w + 4, "%lf %lf %d", &to->hold, &to->more, &to->more_from);
        } else if (*w && strncmp(w, "</multiline.", 12)) return false;
    }
    for (int i = 0; i < p->stages; i++) for (int j = 0; j < p->stage[i].n; j++) if (p->stage[i].step[j].hold == -2 || !p->stage[i].step[j].temps) return false;
    return p->stages > 0;
}

static inline void pre_off(pretend *p)                            // the end of a run, or its power switch
{
    p->phase = PRE_IDLE; p->on = p->lid_on = p->paused = false; p->title[0] = 0;
    for (int z = 0; z < 3; z++) p->to[z] = 25;
}

static inline void pre_power_cut(pretend *p) { pre_off(p); p->up = 20; }      // (20 s until it answers again)

static inline void pre_start(pretend *p, unsigned seed)
{
    memset(p, 0, sizeof *p);
    p->seed = seed; p->secret = ""; p->lid = 23; p->lid_to = 105;
    for (int z = 0; z < 3; z++) p->block[z] = p->sample[z] = 23;
    pre_off(p);
}

static inline void pre_enter(pretend *p)                          // a step begins
{
    const pre_step *s = &p->stage[p->at_stage].step[p->at_step];
    for (int z = 0; z < 3; z++) p->to[z] = s->temp[z] + (float)pre_inc(s, p->at_cycle + 1);
    p->on = true;
    p->held = 0;
}

static inline void pre_next(pretend *p)
{
    if (++p->at_step < p->stage[p->at_stage].n) { pre_enter(p); return; }
    p->at_step = 0;
    if (++p->at_cycle < p->stage[p->at_stage].repeat) { pre_enter(p); return; }
    p->at_cycle = 0;
    if (++p->at_stage < p->stages) { pre_enter(p); return; }
    p->phase = PRE_AFTER; p->after = 0; p->on = p->lid_on = false;
}

static inline void pre_tick(pretend *p, double dt)
{
    p->up += dt;
    for (int z = 0; z < 3; z++) {
        float to = p->on ? p->to[z] : 23, most = (p->on ? 4 : 0.3f) * (float)dt;
        p->block[z] += pk_clamp(to - p->block[z], -most, most);
        p->sample[z] += (p->block[z] - p->sample[z]) * (float)fmin(dt / 3, 1);
    }
    p->lid += pk_clamp((p->lid_on ? p->lid_to : 23) - p->lid, -(float)dt, 3 * (float)dt);
    if (p->paused) return;
    if (p->phase == PRE_LID && (!p->lid_on || p->lid > p->lid_to - 2)) { p->phase = PRE_STEPS; p->at_stage = p->at_cycle = p->at_step = 0; pre_enter(p); }
    if (p->phase == PRE_AFTER && (p->after += dt) > 12) pre_off(p);
    if (p->phase != PRE_STEPS) return;
    const pre_step *s = &p->stage[p->at_stage].step[p->at_step];
    for (int z = 0; z < 3; z++) if (fabsf(p->sample[z] - p->to[z]) > 1) return;
    p->held += dt;
    double hold = pre_hold(s, p->at_cycle + 1);
    if (hold >= 0 && p->held >= hold) pre_next(p);
}

static inline double pre_left(const pretend *p)
{
    double all = 0;
    if (p->phase != PRE_STEPS) return 0;
    for (int i = p->at_stage; i < p->stages; i++)
        for (int c = i == p->at_stage ? p->at_cycle : 0; c < p->stage[i].repeat; c++)
            for (int j = i == p->at_stage && c == p->at_cycle ? p->at_step : 0; j < p->stage[i].n; j++) {
                double h = pre_hold(&p->stage[i].step[j], c + 1);
                if (h < 0) return all > p->held ? all - p->held : 0;
                all += h + 8;
            }
    return all > p->held ? all - p->held : 0;
}

static inline void pre_say(pre_wire *w, const char *how, ...) __attribute__((format(printf, 2, 3)));
static inline void pre_say(pre_wire *w, const char *how, ...)
{
    va_list more;
    va_start(more, how);
    w->out_n += pk_vformat(w->out + w->out_n, sizeof w->out - (size_t)w->out_n, how, more);
    va_end(more);
}

static inline void pre_hears(pre_wire *w, char *line)
{
    pretend *p = w->it;
    char *cmd, head[60] = "";
    long n = strtol(line, &cmd, 10);
    char *end = cmd + strlen(cmd);
    while (end > cmd && (end[-1] == '\r' || end[-1] == '\n')) *--end = 0;
    cmd += *cmd == ' ';
    sscanf(cmd, "%59s", head);
    const char *arg = cmd + strlen(head) + (cmd[strlen(head)] == ' ');
    bool guest = !w->level[0], boss = !strcmp(w->level, "Controller");
#define IS(name) (!strcmp(head, name))
    if (p->deaf) return;
    if (p->bad_words && rnd(&p->seed) % 5 == 0) { pre_say(w, "MESSage Run %u Step - <b.x>\nmore\n</b.x> OK 3 4\nOK %ld 9 9 9\nhm\n\nERRor\nOK\n <a> \nNEXT %ld\n", rnd(&p->seed), n - 1, n + 1000); }
    if (IS("CHALlenge?")) { pk_format(w->challenge, sizeof w->challenge, "%08x%08x%08x%08x", rnd(&p->seed), rnd(&p->seed), rnd(&p->seed), rnd(&p->seed)); pre_say(w, "OK %ld %s\n", n, w->challenge); }
    else if (IS("AUTHentication")) {
        char want[33];
        pk_hash h = pk_hmac_md5(p->secret, strlen(p->secret), w->challenge, 32);
        pk_hex(want, sizeof want, h.b, 16);
        if (*p->secret && !strcmp(want, arg)) { pre_say(w, "OK %ld\n", n); w->challenge[0] = 'k'; }
        else pre_say(w, "ERRor %ld [AuthError] --> Authentication failed\n", n);
    } else if (IS("ACCess")) {
        if (*p->secret && w->challenge[0] != 'k') { pre_say(w, "ERRor %ld [AccessLevelExceeded] --> This level exceeds your access limit (Guest)\n", n); return; }
        sscanf(arg, "-stealth %15s", w->level);
        pre_say(w, "OK %ld\n", n);
    } else if (IS("QUIT")) { pre_say(w, "OK %ld\n", n); }
    else if (guest) pre_say(w, "ERRor %ld [InsufficientAccess] --> This operation requires Observer access or higher\n", n);
    else if (IS("TBC1:TBC:BlockTemperatures?")) pre_say(w, "OK %ld %.4f %.4f %.4f\n", n, p->block[0], p->block[1], p->block[2]);
    else if (IS("TBC1:TBC:SampleTemperatures?")) pre_say(w, "OK %ld %.4f %.4f %.4f\n", n, p->sample[0], p->sample[1], p->sample[2]);
    else if (IS("TBC1:TBC:CoverTemperatures?")) pre_say(w, "OK %ld %.4f\n", n, p->lid);
    else if (IS("TBC1:BLOCK?")) pre_say(w, "OK %ld %s %.1f\n", n, p->on ? "On" : "Off", p->to[0]);
    else if (IS("TBC1:COVER?")) pre_say(w, "OK %ld %s %.1f\n", n, p->lid_on ? "On" : "Off", p->lid_to);
    else if (IS("TBC1:OPeration?")) { if (p->err_doing) pre_say(w, "ERRor %ld [Timeout]\n", n); else pre_say(w, "OK %ld %s\n", n, p->paused ? "Paused" : p->phase ? "Running" : "idle"); }
    else if (IS("TBC1:RunProgress?")) {
        if (p->err_doing) pre_say(w, "ERRor %ld [Timeout]\n", n);
        else if (!p->phase) pre_say(w, "OK %ld -RunMode=- -Step=1 -RunTitle=- -Cycle=- -Stage=-\n", n);
        else if (p->phase == PRE_STEPS) pre_say(w, "OK %ld -RunMode=Standard -Step=%d -RunTitle=%s -Cycle=%d -Stage=%d\n", n, p->at_step + 1, p->title, p->at_cycle + 1, p->at_stage + 1);
        else pre_say(w, "OK %ld -RunMode=Standard -Step=1 -RunTitle=%s -Cycle=- -Stage=%s\n", n, p->title, p->phase == PRE_LID ? "PRERUN" : "POSTRUN");
    } else if (IS("TBC1:PROTocol?")) pre_say(w, "OK %ld \"%s\"\n", n, p->phase ? p->name : "");
    else if (IS("TBC1:REMainingTime?")) pre_say(w, "OK %ld %.0f\n", n, pre_left(p));
    else if (!boss) pre_say(w, "ERRor %ld [InsufficientAccess] --> This operation requires Controller access or higher\n", n);
    else if (IS("TBC1:PROTocol")) {
        char name[64];
        int volume;
        const char *body = strstr(arg, "<multiline.outer>\n"), *over = strstr(arg, "</multiline.outer>");
        if (p->phase) { pre_say(w, "ERRor %ld [Busy] --> a run is in progress\n", n); return; }
        if (!body || !over || sscanf(arg, "-Volume=%d -RunMode=Standard %63s", &volume, name) != 2 || volume < 1) { p->strange++; pre_say(w, "ERRor %ld [InvocationError]\n", n); return; }
        body += 18;
        memcpy(p->body, body, (size_t)(over - body)); p->body[over - body] = 0;
        pk_copy(p->name, sizeof p->name, name);
        if (!pre_read(p, p->body)) { p->strange++; pk_copy(p->last_strange, sizeof p->last_strange, p->body); pre_say(w, "ERRor %ld [ProtocolError]\n", n); return; }
        pre_say(w, "OK %ld\n", n);
    } else if (IS("RUNS:NEW")) pre_say(w, rnd(&p->seed) % 2 ? "OK %ld\n" : "ERRor %ld [ExperimentExists] --> it exists\n", n);
    else if (IS("TBC1:RunProtocol")) {
        char name[64] = "", lid[60] = "", on[30] = "";
        int volume = 0, cover = 0;
        if (sscanf(arg, "-SampleVolume=%d -CoverTemperature=%d -CoverEnabled=%29s %63s %63s PuckOS", &volume, &cover, on, name, p->title) != 5) {
            cover = 0;
            if (sscanf(arg, "-SampleVolume=%d %59s %63s %63s PuckOS", &volume, lid, name, p->title) != 4 || strcmp(lid, "-CoverEnabled=Off")) { p->strange++; return; }
        }
        if (p->says_no) { p->title[0] = 0; pre_say(w, "ERRor %ld [LidOpen] --> The cover is <open>, and that\twon't do\n", n); return; }
        if (p->phase || strcmp(name, p->name) || !p->stages) { p->strange++; pre_say(w, "ERRor %ld [NoSuchProtocol]\n", n); return; }
        p->runs_begun++;
        p->phase = PRE_LID;
        p->lid_on = cover > 0; if (cover) p->lid_to = (float)cover;
        pre_say(w, "NEXT %ld\n", n);
    } else if (IS("TBC1:AbortRun")) {
        if (p->wont_stop) { pre_say(w, "ERRor %ld [Stuck] --> can't\n", n); return; }
        if (!p->phase) { pre_say(w, "ERRor %ld [NoRunInProgress] --> No run is in progress\n", n); return; }
        p->aborts++;
        if (p->phase != PRE_AFTER) { p->phase = PRE_AFTER; p->after = 0; p->on = p->lid_on = p->paused = false; }
        pre_say(w, "OK %ld\n", n);
    } else if (IS("TBC1:PAUSe")) { p->paused = p->phase == PRE_STEPS || p->phase == PRE_LID; pre_say(w, "NEXT %ld\nOK %ld\n", n, n); }
    else if (IS("TBC1:RESume")) { p->paused = false; pre_say(w, "OK %ld\n", n); }
    else if (IS("TBC1:CONTinue")) { if (p->phase == PRE_STEPS) { pre_next(p); pre_say(w, "NEXT %ld\n", n); } else pre_say(w, "ERRor %ld [NotHolding] --> no HOLD\n", n); }
    else if (IS("TBC1:COVER")) { p->lid_on = arg[0] == '1'; pre_say(w, "OK %ld\n", n); }
    else if (IS("TBC1:BLOCK")) { p->on = arg[0] == '1'; pre_say(w, "OK %ld\n", n); }
    else { p->strange++; pk_copy(p->last_strange, sizeof p->last_strange, cmd); pre_say(w, "ERRor %ld [UnknownCommand]\n", n); }
#undef IS
}

static inline bool pre_dropped(pre_wire *w) { return w->it->gone || (w->it->drops && (int)(rnd(&w->it->seed) % 100000) < w->it->drops); }
static inline int pre_chop(pre_wire *w, int n) { return w->it->chop && n > w->it->chop ? 1 + (int)(rnd(&w->it->seed) % (unsigned)w->it->chop) : n; }

static inline bool pre_call(pk_wire *k)
{
    pre_wire *w = (pre_wire *)k;
    w->is = w->it->gone ? PK_GONE : PK_CALLING;
    w->in_n = w->out_n = 0;
    w->level[0] = w->challenge[0] = 0;
    if (!w->it->deaf) pre_say(w, "READy -session=4000001 -product=SimpliAmp -version=1.6.2.RC2 -build=001 -capabilities=Index\n");
    return true;
}
static inline pk_wire_state pre_state(pk_wire *k)
{
    pre_wire *w = (pre_wire *)k;
    if (w->is != PK_GONE && pre_dropped(w)) w->is = PK_GONE;
    else if (w->is == PK_CALLING && (!w->it->chop || rnd(&w->it->seed) % 3 == 0)) w->is = PK_LINKED;
    return w->is;
}
static inline int pre_send(pk_wire *k, const char *data, int n)
{
    pre_wire *w = (pre_wire *)k;
    if (w->is != PK_LINKED) return -1;
    n = pre_chop(w, n);
    if (w->in_n + n >= (int)sizeof w->in) return -1;
    memcpy(w->in + w->in_n, data, (size_t)n);
    w->in_n += n;
    w->in[w->in_n] = 0;
    for (;;) {                                             // each whole command: up to a line's end outside of <multiline.outer>
        char *from = w->in, *over = strstr(w->in, "\n"), *open = strstr(w->in, "<multiline.outer>");
        if (over && open && open < over) { over = strstr(from, "</multiline.outer>"); if (over) over = strstr(over, "\n"); }
        if (!over) return n;
        *over = 0;
        static char line[32000];
        memcpy(line, from, (size_t)(over - from) + 1);
        w->in_n -= (int)(over - from) + 1;
        memmove(w->in, over + 1, (size_t)w->in_n + 1);
        pre_hears(w, line);
    }
}
static inline int pre_recv(pk_wire *k, char *to, int size)
{
    pre_wire *w = (pre_wire *)k;
    if (w->is != PK_LINKED) return -1;
    int n = pre_chop(w, w->out_n < size ? w->out_n : size);
    memcpy(to, w->out, (size_t)n);
    w->out_n -= n;
    memmove(w->out, w->out + n, (size_t)w->out_n);
    return n;
}
static inline void pre_hang_up(pk_wire *k) { ((pre_wire *)k)->is = PK_GONE; }

static inline pre_wire pre_wire_of(pretend *p) { return (pre_wire){ .w = { pre_call, pre_state, pre_send, pre_recv, pre_hang_up }, .it = p }; }

static inline bool at_the_same(const pretend *it, const pk_machine *m, const pk_scpi *s)       // PuckOS says what the instrument does
{
    bool works = it->phase == PRE_STEPS || it->phase == PRE_LID;
    if (m->state == PK_BROKEN) return !works || m->how.not_off;
    if (!pk_machine_on(m)) return !works || m->how.other;
    if (it->phase == PRE_LID) return m->how.phase == PK_LID && m->how.paused == it->paused;
    if (!works) return false;
    pk_part at = s->part[it->at_stage];
    return m->how.at.stage == at.stage && m->how.at.cycle == at.cycle + it->at_cycle && m->how.at.step == at.step + it->at_step && m->how.paused == it->paused;
}
