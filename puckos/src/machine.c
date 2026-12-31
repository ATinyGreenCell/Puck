#include "machine.h"

#include <math.h>
#include <stdlib.h>
#include <string.h>

#include "clock.h"

#define KEEP_EVERY_S 15.0        // how much of a step's time a power cut can cost, at the most
#define RECORDS_MOST 1000

static char room[PK_PROTOCOL_TEXT + PK_RECORD_TEXT];

static bool cant(pk_say *why, const char *words)
{
    pk_copy(why->words, sizeof why->words, words);
    return false;
}

static void tell(pk_machine *m, pk_news news)
{
    m->news = news;
    m->news_n++;
}

const pk_stage *pk_machine_stage(const pk_machine *m)
{
    return pk_machine_on(m) && m->how.at.stage >= 0 && m->how.at.stage < m->p.n ? &m->p.stage[m->how.at.stage] : NULL;
}

bool pk_machine_on(const pk_machine *m) { return m->state == PK_RUNS || m->state == PK_KEEPS || m->state == PK_HOLDS; }

void pk_machine_place_words(const pk_machine *m, pk_place at, char *out, size_t size)
{
    if (at.stage < 0 || at.stage >= m->p.n) { pk_copy(out, size, "the end"); return; }
    const pk_stage *g = &m->p.stage[at.stage];
    const char *what = pk_step_called(&m->p, at.stage, at.step);
    if (g->repeat > 1) pk_format(out, size, "cycle %d of %d", at.cycle + 1, g->repeat);
    else if (*what) pk_format(out, size, "\"%s\"", what);
    else pk_format(out, size, "stage %d", at.stage + 1);
}

// ---- what is kept of a run ----

static void note(pk_machine *m, const char *how, ...) __attribute__((format(printf, 2, 3)));
static void note(pk_machine *m, const char *how, ...)
{
    char words[PK_WORDS], hour[16];
    va_list more;
    va_start(more, how);
    pk_vformat(words, sizeof words, how, more);
    va_end(more);
    size_t n = strlen(m->notes);
    if (n + strlen(words) + 60 > sizeof m->notes) {        // (somebody who pauses it a hundred times)
        if (!strstr(m->notes, "- and more\n") && n + 12 < sizeof m->notes) pk_copy(m->notes + n, sizeof m->notes - n, "- and more\n");
        return;
    }
    if (pk_clock_set(m->now)) pk_hour_words(hour, sizeof hour, m->now);
    else pk_format(hour, sizeof hour, "after %.0f min", m->how.ran / 60);
    pk_format(m->notes + n, sizeof m->notes - n, "- %s %s\n", hour, words);
}

static void time_line(char *out, size_t size, double t)
{
    pk_date d = pk_date_of(t);
    if (pk_clock_set(t)) pk_format(out, size, "%04d-%02d-%02d %02d:%02d:%02d", d.year, d.month, d.day, d.hour, d.minute, d.second);
    else pk_copy(out, size, "not known");
}

static double time_read(const char *words)
{
    long v[6];
    static const char BETWEEN[] = "-- ::";
    const char *s = words;
    for (int i = 0; i < 6; i++) {
        char *end;
        v[i] = strtol(s, &end, 10);
        if (end == s || v[i] < 0 || v[i] > 9999 || (i < 5 && *end != BETWEEN[i])) return 0;
        s = end + 1;
    }
    pk_date d = { .year = (int)v[0], .month = (int)v[1], .day = (int)v[2], .hour = (int)v[3], .minute = (int)v[4], .second = (int)v[5] };
    if (d.month < 1 || d.month > 12 || d.day < 1 || d.day > 31 || d.hour > 23 || d.minute > 59 || d.second > 60) return 0;
    return pk_time_of(&d);
}

static void record_file(const pk_machine *m, char *out, size_t size) { pk_copy(out, size, m->file); }

static void name_record(pk_machine *m)       // one that no other run has: a clock that isn't set says the same at each start
{
    pk_date d = pk_date_of(m->began);
    for (int k = 1; k < 1000; k++) {
        int n = pk_format(m->file, sizeof m->file, "runs/%04d%02d%02d-%02d%02d%02d", d.year, d.month, d.day, d.hour, d.minute, d.second);
        if (k > 1) pk_format(m->file + n, sizeof m->file - (size_t)n, "-%d", k);
        if (m->files->read(m->files, m->file, room, sizeof room) < 0) return;
    }
}

static void oldest(void *with, const char *name)
{
    char *low = with;
    if (!*low || strcmp(name, low) < 0) pk_copy(low, PK_FILE, name);
}

static void count_only(void *with, const char *name) { (void)with; (void)name; }

static void record(pk_machine *m)            // writes it, or writes it again
{
    char file[PK_FILE], began[32], ended[32];
    record_file(m, file, sizeof file);
    time_line(began, sizeof began, m->began);
    time_line(ended, sizeof ended, m->ended);
    if (m->files->list(m->files, "runs", count_only, NULL) >= RECORDS_MOST) {
        char low[PK_FILE] = "";
        m->files->list(m->files, "runs", oldest, low);
        if (*low && strcmp(low, file) < 0) m->files->forget(m->files, low);
    }
    int n = pk_format(room, PK_RECORD_TEXT, "PuckOS run 1\ncalled: %s\nprotocol: %s\nvolume: %d\nlid: %d\nbegan: %s\nended: %s\nend: %s\n%s",
                      m->called, m->p.name, m->p.volume, m->p.lid, began, ended, m->end, m->notes);
    m->files->write(m->files, file, room, (size_t)n);
}

static const char *KINDS[] = { "", "runs", "keeps", "", "holds", "", "" };

static void keep_place(pk_machine *m)        // where the run is, for after a power cut
{
    char began[32], now[32];
    time_line(began, sizeof began, m->began);
    time_line(now, sizeof now, m->now);
    int n = pk_format(room, sizeof room, "PuckOS now 1\nkind: %s\ncalled: %s\nrecord: %s\nbegan: %s\nat: %d %d %d %.0f\npaused: %s\nclock: %s\nmark: %s\n%s---\n",
                      KINDS[m->state], m->called, m->file, began, m->how.at.stage, m->how.at.cycle, m->how.at.step, (double)m->how.at.held,
                      m->how.paused ? "yes" : "no", now, m->doer->mark, m->notes);
    int k = pk_protocol_write(&m->p, room + n, sizeof room - (size_t)n);
    if (k > 0) k += pk_format(room + n + k, sizeof room - (size_t)(n + k), "\nwhole\n");
    bool good = k > 0 && m->files->write(m->files, "now", room, (size_t)(n + k));
    if (!good && !m->cannot_keep) note(m, "its place couldn't be kept: a power cut would end it");
    if (!good && !m->files->write(m->files, "now", "", 0)) m->files->forget(m->files, "now");   // (and so it does: an old place would repeat what is done. A full disk takes that much)
    m->cannot_keep = !good;
    m->kept_at = m->up;
    m->kept_place = m->how.at;
}

static bool read_place(pk_machine *m, char *kind, size_t size, double *clock)
{
    char line[200];
    pk_say why;
    if (m->files->read(m->files, "now", room, sizeof room) < 0) return false;
    const char *text = room, *protocol = strstr(room, "\n---\n");
    m->notes[0] = kind[0] = m->mark[0] = 0;
    m->cut_at = (pk_place){ 0 };
    m->cut_paused = false;
    if (!protocol || strncmp(room, "PuckOS now 1\n", 13)) return false;
    while (text < protocol && pk_next_line(&text, line, sizeof line)) {
        const char *v;
        if ((v = pk_value(line, "kind"))) pk_copy(kind, size, v);
        else if ((v = pk_value(line, "called"))) pk_clean_name(m->called, sizeof m->called, v);
        else if ((v = pk_value(line, "record"))) { if (!strncmp(v, "runs/", 5) && pk_file_fine(v)) pk_copy(m->file, sizeof m->file, v); }
        else if ((v = pk_value(line, "began"))) m->began = time_read(v);
        else if ((v = pk_value(line, "clock"))) *clock = time_read(v);
        else if ((v = pk_value(line, "mark"))) pk_copy(m->mark, sizeof m->mark, v);
        else if ((v = pk_value(line, "paused"))) m->cut_paused = !strcmp(v, "yes");
        else if ((v = pk_value(line, "at"))) {
            long n[4];
            const char *s = v;
            for (int i = 0; i < 4; i++) { char *end; n[i] = strtol(s, &end, 10); if (end == s || n[i] < 0 || n[i] > PK_HOLD_MOST) return false; s = end; }
            if (n[0] >= PK_STAGES || n[1] > 30000 || n[2] >= PK_STEPS) return false;
            m->cut_at = (pk_place){ (int16_t)n[0], (int16_t)n[1], (int16_t)n[2], (float)n[3] };
        } else if (line[0] == '-' && line[1] == ' ') {
            size_t at = strlen(m->notes);
            if (at + strlen(line) + 2 < sizeof m->notes) pk_format(m->notes + at, sizeof m->notes - at, "%s\n", line);
        }
    }
    char *end = strstr(room, "\nwhole\n");
    if (!end) return false;                                // (cut off somewhere: what is left would be another protocol)
    *end = 0;
    if (!m->file[0]) name_record(m);
    return pk_protocol_read(protocol + 5, m->its, &m->p, &why);
}

// ---- how it goes from one to the next ----

static void finish(pk_machine *m, const char *how)
{
    pk_copy(m->end, sizeof m->end, how);
    m->ended = m->now;
}

static double takes(const pk_machine *m, pk_place from)      // seconds from there to its end, reckoned
{
    pk_engine e;
    pk_engine_go_on_from(&e, m->its, &m->p, from);
    return pk_engine_left(&e);
}

static bool set_off(pk_machine *m, pk_state as, pk_place from, pk_say *why)
{
    m->doer->now = m->now;
    if (!m->doer->begin(m->doer, &m->p, m->called, from, why)) return false;
    m->state = as;
    m->how.at = from;
    m->how.phase = PK_LID;
    m->how.left = takes(m, from);          // (until its doer says so. It was what an idle one has: "99 percent, 0 seconds to go")
    m->how.paused = m->how.keeping = false;
    m->was = PK_LID;
    m->end[0] = 0;
    m->ended = 0;
    m->early = m->cannot_keep = false;
    keep_place(m);
    return true;
}

static void as_it_was_kept(pk_machine *m)                  // it was through already, before the cut: when, its record knows
{
    char file[PK_FILE];
    pk_record r;
    record_file(m, file, sizeof file);
    if (m->files->read(m->files, file, room, PK_RECORD_TEXT) < 0 || !pk_record_read(room, &r)) { finish(m, "finished"); return; }
    pk_copy(m->end, sizeof m->end, r.end);
    m->ended = r.ended;
}

static bool go_on_from_cut(pk_machine *m, pk_say *why)
{
    bool paused = m->cut_paused;             // (somebody had stopped it there: it goes back to there, and stands)
    if (!set_off(m, m->cut_holds ? PK_HOLDS : m->cut_keeps ? PK_KEEPS : PK_RUNS, m->cut_at, why)) return false;
    if (m->cut_keeps) { as_it_was_kept(m); keep_place(m); }
    if (paused && m->doer->pause(m->doer, true, why)) { m->how.paused = true; m->paused_since = m->up; keep_place(m); }
    return true;
}

static void settle_cut(pk_machine *m, bool sure)           // it goes on, or somebody is asked. sure: that it isn't through
{
    pk_say why;
    bool shortly = m->out_for >= 0 && m->out_for <= PK_CUT_SHORT_S;
    const pk_stage *g = &m->p.stage[m->p.n - 1];
    bool cold = m->cut_keeps && pk_temp_at(&g->step[g->n - 1], m->p.zones / 2, 0) <= 15;
    bool through = m->doer->fate && !m->cut_keeps && !m->cut_holds && takes(m, m->cut_at) * 0.8 - 30 <= m->out_for;   // (it may have been, before the power went)
    if (sure && !through && !m->cannot_keep && (cold || m->set->cut == PK_CUT_GO_ON || (m->set->cut == PK_CUT_SHORT && shortly))) {
        if (go_on_from_cut(m, &why)) return;
        m->trouble = why;
    }
    size_t n = strlen(m->trouble.words);
    if (!sure) pk_format(m->trouble.words + n, sizeof m->trouble.words - n, " Whether it came to its end since, nobody knows.");
    m->state = PK_CUT;
    m->was = PK_NOTHING;
    tell(m, PK_WAITS);
}

static void over(pk_machine *m, const char *how, bool early, double when)
{
    if (m->state != PK_KEEPS) {
        pk_copy(m->end, sizeof m->end, how);
        m->ended = when;
        m->early = early;
        if (m->state == PK_RUNS) record(m);
    }
    m->files->forget(m->files, "now");
    m->state = PK_DONE;
    m->how.phase = PK_NOTHING;
    tell(m, early ? PK_WAITS : PK_FINISHED);
}

static void ended_meanwhile(pk_machine *m, double last_sign)                   // its controller had power all the time, and is through with it
{
    const pk_stage *g = &m->p.stage[m->p.n - 1];
    double left = takes(m, m->cut_at);
    bool through = pk_hold_at(&g->step[g->n - 1], g->repeat - 1) != PK_FOREVER && m->out_for + m->up >= left * 0.8 - 30;
    m->trouble.words[0] = m->since_cut.words[0] = 0;
    m->how.at = m->cut_at;
    if (m->state == PK_KEEPS) as_it_was_kept(m);
    over(m, through ? "finished, while PuckOS was off" : "it stopped, while PuckOS was off", !through, through && pk_clock_set(last_sign) ? last_sign + left : 0);
}

static void what_became_of_it(pk_machine *m)
{
    pk_fate fate = m->doer->fate(m->doer, &m->p, m->mark, m->out_for);
    if (fate == PK_LOOKING) return;
    m->cut_looks = false;
    if (fate == PK_CUT_OFF || fate == PK_WHO_KNOWS) { settle_cut(m, fate == PK_CUT_OFF); return; }
    m->state = m->cut_holds ? PK_HOLDS : m->cut_keeps ? PK_KEEPS : PK_RUNS;
    if (fate == PK_ENDED) { ended_meanwhile(m, m->out_for >= 0 ? m->now - m->up - m->out_for : 0); return; }
    m->was = PK_LID;
    m->end[0] = 0;
    m->ended = 0;
    if (m->cut_keeps) as_it_was_kept(m);
    m->how.at = m->cut_at;
    m->trouble.words[0] = 0;
    pk_copy(m->since_cut.words, sizeof m->since_cut.words, "It went on while PuckOS was off.");
    note(m, "it went on by itself");
    keep_place(m);
}

static void after_a_cut(pk_machine *m)
{
    char kind[12], span[24], place[48];
    double clock = 0;
    if (!read_place(m, kind, sizeof kind, &clock)) {
        if (m->files->forget(m->files, "now")) {           // (there was something, and it can't be read)
            pk_copy(m->trouble.words, sizeof m->trouble.words, "The power was out during a run, and its place is lost. It can't go on.");
            tell(m, PK_WAITS);
        }
        return;
    }
    char file[PK_FILE];
    pk_record r;
    record_file(m, file, sizeof file);
    if (strcmp(kind, "keeps") && pk_clock_set(m->began) && m->files->read(m->files, file, room, PK_RECORD_TEXT) >= 0 && pk_record_read(room, &r) && r.end[0]) {
        if (strcmp(r.end, "finished") || !pk_ends_holding(&m->p)) { m->files->forget(m->files, "now"); return; }     // it was over
        pk_copy(kind, sizeof kind, "keeps");
    }
    m->cannot_keep = !m->files->write(m->files, "canary", "", 0);
    m->files->forget(m->files, "canary");
    m->out_for = pk_clock_set(clock) && pk_clock_set(m->now) && m->now >= clock ? m->now - clock : -1;
    if (m->out_for >= 0) pk_span(span, sizeof span, m->out_for);
    else pk_copy(span, sizeof span, "some time");
    pk_machine_place_words(m, m->cut_at, place, sizeof place);
    m->cut_keeps = !strcmp(kind, "keeps");
    m->cut_holds = !strcmp(kind, "holds");
    m->cut_looks = m->doer->fate != NULL;
    const char *what = m->cut_looks ? "PuckOS was off" : "The power was out";
    pk_format(m->trouble.words, sizeof m->trouble.words, "%s for %s, at %s.", what, span, place);
    pk_format(m->since_cut.words, sizeof m->since_cut.words, "%s for %s.", what, span);
    note(m, m->cut_looks ? "PuckOS was off for %s, at %s" : "the power was out for %s, at %s", span, place);
    if (!m->cut_looks) { settle_cut(m, true); return; }
    m->state = PK_CUT;
    m->doer->fate(m->doer, &m->p, m->mark, m->out_for);    // (so that it knows which one it is, should somebody end it at once)
}

void pk_machine_begin(pk_machine *m, const pk_profile *its, pk_files *files, pk_doer *doer, const pk_settings *set, double now)
{
    memset(m, 0, sizeof *m);
    m->its = its;
    m->files = files;
    m->doer = doer;
    m->set = set;
    m->now = now;
    after_a_cut(m);
}

static void broken(pk_machine *m)
{
    char place[48], how[PK_WORDS];
    if (pk_machine_on(m)) {
        pk_machine_place_words(m, m->kept_place, place, sizeof place);
        pk_format(how, sizeof how, "broken off at %s. %s", place, m->how.fault.words);
        if (m->state == PK_KEEPS) note(m, "kept until then: %s", m->how.fault.words);
        else finish(m, how);
        record(m);
        m->files->forget(m->files, "now");
    }
    m->cut_waits = m->state == PK_CUT;
    if (m->cut_waits) m->cut_words = m->trouble;
    m->trouble = m->how.fault;
    m->state = PK_BROKEN;
    tell(m, PK_ALARM);
}

static bool same_place(pk_place a, pk_place b) { return a.stage == b.stage && a.cycle == b.cycle && a.step == b.step; }

void pk_machine_tick(pk_machine *m, float dt, double now)
{
    m->now = m->doer->now = now;
    m->up += dt;
    m->doer->tick(m->doer, dt, &m->how);
    const pk_how *h = &m->how;
    if (m->cut_looks) {
        what_became_of_it(m);
        return;
    }
    if (h->fault.words[0]) {
        if (m->state != PK_BROKEN) broken(m);
        return;
    }
    if (!pk_machine_on(m)) return;
    if (m->state == PK_RUNS && h->keeping) {
        m->state = PK_KEEPS;
        finish(m, "finished");
        record(m);
        keep_place(m);
        tell(m, PK_FINISHED);
    } else if (h->phase == PK_OVER || h->phase == PK_NOTHING) {
        over(m, h->phase == PK_OVER ? "finished" : "it stopped by itself", h->phase == PK_NOTHING, m->now);
        return;
    } else if (h->phase == PK_WAIT && m->was != PK_WAIT && m->state == PK_RUNS) {
        tell(m, PK_WAITS);                                 // it stands in the middle until somebody says "go on"
    }
    if (h->slow && !m->was_slow && m->state == PK_RUNS) tell(m, PK_WAITS);     // it gets nowhere: somebody has to look
    m->was_slow = h->slow;
    m->was = h->phase;
    double ago = m->up - m->kept_at;                       // (now and then also when nothing changes: it says since when there was no power)
    if (!same_place(h->at, m->kept_place) || (ago >= KEEP_EVERY_S && h->at.held != m->kept_place.held) || ago >= 300) keep_place(m);
}

void pk_machine_where(const pk_machine *m, char *out, size_t size)
{
    const pk_stage *g = pk_machine_stage(m);
    const char *what = g ? pk_step_called(&m->p, m->how.at.stage, m->how.at.step) : "";
    if (!g) out[0] = 0;
    else if (g->repeat > 1) pk_format(out, size, "%s%scycle %d of %d", what, *what ? ", " : "", m->how.at.cycle + 1, g->repeat);
    else if (*what) pk_copy(out, size, what);
    else pk_format(out, size, "stage %d of %d", m->how.at.stage + 1, m->p.n);
}

// ---- orders ----

bool pk_machine_run(pk_machine *m, const pk_protocol *p, const char *called, const char *who, pk_say *why)
{
    why->words[0] = 0;
    if (m->state == PK_BROKEN) return cant(why, "Not before the fault has been seen to.");
    if (m->state == PK_CUT) return cant(why, "A run waits for an answer, since the power was out.");
    if (pk_machine_on(m)) return cant(why, "It is at work already.");
    if (pk_protocol_check(p, m->its, why) == PK_NOT) return false;
    pk_machine was = *m;                                   // (a refused start must leave what is on untouched)
    m->p = *p;
    if (!called || !pk_clean_name(m->called, sizeof m->called, called)) pk_copy(m->called, sizeof m->called, p->name);
    m->began = m->now;
    name_record(m);
    m->notes[0] = m->trouble.words[0] = m->since_cut.words[0] = 0;
    if (strcmp(who, "here")) note(m, "begun %s", who);
    if (set_off(m, PK_RUNS, (pk_place){ 0 }, why)) return true;
    *m = was;
    return false;
}

bool pk_machine_hold(pk_machine *m, float temp, int lid, int32_t seconds, const char *who, pk_say *why)
{
    why->words[0] = 0;
    if (m->state == PK_BROKEN) return cant(why, "Not before the fault has been seen to.");
    if (m->state == PK_CUT) return cant(why, "A run waits for an answer, since the power was out.");
    if (m->state == PK_RUNS || m->state == PK_KEEPS) return cant(why, "It is at work already.");
    pk_protocol p = { .name = "Hold", .volume = m->set->volume, .lid = (int16_t)lid, .zones = (uint8_t)m->its->zones, .n = 1 };
    p.volume = (int16_t)pk_clampi(p.volume, m->its->volume_low, m->its->volume_high);
    p.stage[0] = (pk_stage){ 1, 1, { pk_step_of(m->its, temp, seconds) } };
    if (pk_protocol_check(&p, m->its, why) == PK_NOT) return false;
    bool on = m->state == PK_HOLDS;
    double began = m->began;
    pk_machine was = *m;                                   // (a refused hold must leave what is on untouched)
    m->p = p;
    pk_copy(m->called, sizeof m->called, "Hold");
    m->began = on ? began : m->now;
    if (!on) name_record(m);             // (it has none, unless it breaks off)
    m->notes[0] = m->trouble.words[0] = m->since_cut.words[0] = 0;
    if (strcmp(who, "here")) note(m, "begun %s", who);
    if (set_off(m, PK_HOLDS, (pk_place){ 0 }, why)) return true;
    *m = was;
    return false;
}

bool pk_machine_pause(pk_machine *m, bool paused, const char *who, pk_say *why)
{
    char span[24], place[48];
    if (m->state != PK_RUNS && m->state != PK_HOLDS) return cant(why, "Nothing is running.");
    if (m->how.paused == paused) return true;
    if (!m->doer->pause(m->doer, paused, why)) return false;
    m->how.paused = paused;
    if (paused) {
        m->paused_since = m->up;
        pk_machine_place_words(m, m->how.at, place, sizeof place);
        note(m, "paused %s, at %s", who, place);
    } else {
        pk_span(span, sizeof span, m->up - m->paused_since);
        note(m, "on again %s, after %s", who, span);
    }
    keep_place(m);
    return true;
}

bool pk_machine_next(pk_machine *m, const char *who, pk_say *why)
{
    char place[48];
    if (m->state != PK_RUNS) return cant(why, "Nothing is running.");
    pk_machine_place_words(m, m->how.at, place, sizeof place);
    bool waits = m->how.phase == PK_WAIT, last = m->how.at.stage == m->p.n - 1 && m->how.at.cycle == m->p.stage[m->p.n - 1].repeat - 1 &&
                                                 m->how.at.step == m->p.stage[m->p.n - 1].n - 1;
    if (last && !waits) return cant(why, "This is its last step. Stop it to end it.");
    if (!m->doer->next(m->doer, why)) return false;
    note(m, waits ? "sent on %s, at %s" : "a step skipped %s, at %s", who, place);
    m->how.paused = false;
    return true;
}

bool pk_machine_stop(pk_machine *m, const char *who, pk_say *why)
{
    char place[48], words[PK_WORDS], hour[32];
    if (m->state == PK_CUT) return pk_machine_answer(m, false, who, why);
    if (!pk_machine_on(m) && m->how.other) return m->doer->end(m->doer, true, why);
    if (!pk_machine_on(m)) return m->state == PK_IDLE ? cant(why, "Nothing is running.") : pk_machine_seen(m, why);
    if (!m->doer->end(m->doer, false, why)) return false;
    if (m->state == PK_KEEPS) {
        m->files->forget(m->files, "now");                 // (first this: that it finished is in its record already)
        pk_when_words(hour, sizeof hour, m->now, m->now);
        const pk_stage *last = &m->p.stage[m->p.n - 1];
        note(m, "taken out %s: until then it was kept at %.0f °C", who, (double)(m->how.heard ? m->how.zone[m->p.zones / 2] : pk_temp_at(&last->step[last->n - 1], 0, 0)));
        record(m);
    } else if (m->state == PK_RUNS) {
        pk_machine_place_words(m, m->how.at, place, sizeof place);
        pk_format(words, sizeof words, "stopped %s, at %s", who, place);
        finish(m, words);
        record(m);
    } else {
        pk_format(words, sizeof words, "stopped %s", who);  // (a hold has no record. That it didn't come to its end is worth knowing)
        finish(m, words);
    }
    m->files->forget(m->files, "now");                     // (its record says that it is over, should the power go before this)
    m->state = PK_IDLE;
    m->how.phase = PK_NOTHING;
    m->how.on = m->how.lid_on = false;
    return true;
}

bool pk_machine_seen(pk_machine *m, pk_say *why)
{
    if (m->state == PK_BROKEN) m->doer->clear(m->doer);
    else if (m->state != PK_DONE && m->state != PK_IDLE) return cant(why, "There is nothing to be seen to.");
    if (m->state == PK_BROKEN && m->cut_waits) { m->cut_waits = false; m->state = PK_CUT; m->trouble = m->cut_words; return true; }
    m->state = PK_IDLE;
    m->trouble.words[0] = 0;
    return true;
}

bool pk_machine_answer(pk_machine *m, bool go_on, const char *who, pk_say *why)
{
    char words[PK_WORDS], place[48];
    if (m->state != PK_CUT) return cant(why, "Nothing waits for an answer.");
    if (go_on) {
        if (m->cut_looks) return cant(why, "One moment. The instrument is being asked whether the run went on without PuckOS.");
        note(m, "sent on %s", who);
        m->cut_paused = false;
        return go_on_from_cut(m, why);
    }
    if (m->doer->fate && !m->doer->end(m->doer, false, why)) return false;     // (it may be on, or come back by itself)
    m->cut_looks = false;
    m->files->forget(m->files, "now");
    pk_machine_place_words(m, m->cut_at, place, sizeof place);
    pk_format(words, sizeof words, "ended %s after a power cut, at %s", who, place);
    finish(m, words);
    if (!m->cut_holds) record(m);
    m->state = PK_IDLE;
    m->trouble.words[0] = 0;
    return true;
}

// ---- the records, read again ----

bool pk_record_read(const char *text, pk_record *out)
{
    char line[200];
    memset(out, 0, sizeof *out);
    if (strncmp(text, "PuckOS run 1\n", 13)) return false;
    while (pk_next_line(&text, line, sizeof line)) {
        const char *v;
        if ((v = pk_value(line, "called"))) pk_clean_name(out->called, sizeof out->called, v);
        else if ((v = pk_value(line, "protocol"))) pk_clean_name(out->protocol, sizeof out->protocol, v);
        else if ((v = pk_value(line, "began"))) out->began = time_read(v);
        else if ((v = pk_value(line, "ended"))) out->ended = time_read(v);
        else if ((v = pk_value(line, "end"))) pk_copy(out->end, sizeof out->end, v);
    }
    return out->called[0] != 0;
}

typedef struct { char (*name)[PK_FILE]; int n, most; } latest_t;

static void latest(void *with, const char *name)           // keeps the `most` that come last by their name, the last first
{
    latest_t *l = with;
    int at = l->n < l->most ? l->n : l->most;
    while (at > 0 && strcmp(l->name[at - 1], name) < 0) { if (at < l->most) memcpy(l->name[at], l->name[at - 1], PK_FILE); at--; }
    if (at < l->most) { pk_copy(l->name[at], PK_FILE, name); if (l->n < l->most) l->n++; }
}

int pk_records(pk_files *files, pk_record *out, int most, int skip, int *all)
{
    static char names[64][PK_FILE];
    latest_t l = { names, 0, pk_clampi(most + skip, 0, 64) };
    int n = files->list(files, "runs", latest, &l), got = 0;
    if (all) *all = n;
    for (int i = skip; i < l.n && got < most; i++) {
        if (files->read(files, names[i], room, PK_RECORD_TEXT) < 0 || !pk_record_read(room, &out[got])) continue;
        pk_copy(out[got++].file, PK_FILE, names[i]);
    }
    return got;
}
