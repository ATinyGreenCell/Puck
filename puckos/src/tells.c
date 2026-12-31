#include "tells.h"

#include <math.h>
#include <stdlib.h>
#include <string.h>

#include "clock.h"

#define A_FEW 40                 // protocols, or runs, in one answer

static bool cant(pk_json *out, const char *why) { pk_json_yes(out, "ok", false); pk_json_text(out, "why", why); return false; }

static const char *many(int n) { return n == 1 ? "" : "s"; }

static void spoken(char *out, size_t size, double seconds)                     // "1 hour 5 minutes"
{
    int m = (int)(seconds / 60 + 0.5), h = m / 60;
    m %= 60;
    if (!h && !m) pk_copy(out, size, "less than a minute");
    else if (!h) pk_format(out, size, "%d minute%s", m, many(m));
    else if (!m) pk_format(out, size, "%d hour%s", h, many(h));
    else pk_format(out, size, "%d hour%s %d minute%s", h, many(h), m, many(m));
}

// ---- what can be asked of it ----

typedef enum { RUN, HOLD, PAUSE, RESUME, PROCEED, SKIP, STOP, SEEN, CARRY_ON, END, CONTROLS } control_t;
// sure: on its button, the second time. asks: aloud, before it is done, where a yes to anything less would be none
static const struct { const char *id, *label, *about, *sure; bool main; const char *asks; } CONTROL[CONTROLS] = {
    [RUN] = { "run", "Run a protocol", "One of those that are kept on the instrument. It goes on by itself, also without Puck.",
              "Start it? The plate has to be in, and the lid closed", true, "Is the plate in, and the lid closed?" },
    [HOLD] = { "hold", "Hold a temperature", "Without a protocol, for as long as you say. While it holds one, this changes it.", "", false },
    [PAUSE] = { "pause", "Pause", "It stays at the temperature it is at.", "", false },
    [RESUME] = { "resume", "Go on", "It is paused.", "", false },
    [PROCEED] = { "proceed", "Go on", "The run waits in the middle until somebody says so.", "", false },
    [SKIP] = { "skip", "Skip this step", "It goes to the next one now.", "Skip it? This can't be undone", false },
    [STOP] = { "stop", "Stop", "Everything goes off, and the run is over.", "Stop it? It can't go on after that", false },
    [SEEN] = { "seen", "I have seen it", "It is ready for the next one.", "", false },
    [CARRY_ON] = { "carry_on", "Go on from there", "The run broke off. Whether what is in there is still good, only you can say.", "Go on from there?", true },
    [END] = { "end", "End it", "The run broke off, and doesn't go on.", "End it for good?", false },
};

// Whether it is worth a button just now. why: it can't be done all the same
static bool offered(const pk_os *o, control_t c, pk_say *why)
{
    const pk_machine *m = &o->m;
    const pk_how *h = &m->how;
    bool runs = m->state == PK_RUNS, holds = m->state == PK_HOLDS, waits = runs && h->phase == PK_WAIT && !h->paused;
    const pk_stage *last = &m->p.stage[m->p.n ? m->p.n - 1 : 0];
    const char *no = NULL;
    why->words[0] = 0;
    switch (c) {
    case RUN: case HOLD:
        if (m->state == PK_BROKEN) no = "There is a fault. Somebody has to look at it first.";
        else if (m->state == PK_CUT) no = "A run waits for an answer, since the power was out.";
        else if (pk_machine_on(m) && !(c == HOLD && holds)) no = "It is at work already.";
        else if (h->other) no = "It is at something that wasn't begun here.";
        else if (!h->heard) no = h->note.words[0] ? h->note.words : "The block can't be heard.";
        if (no) pk_copy(why->words, sizeof why->words, no);
        return true;
    case PAUSE: return (runs || holds) && !h->paused && !waits;
    case RESUME: return (runs || holds) && h->paused;
    case PROCEED: return waits;
    case SKIP: return runs && !h->paused && !waits &&
                      !(h->at.stage == m->p.n - 1 && h->at.cycle == last->repeat - 1 && h->at.step == last->n - 1);
    case STOP: return pk_machine_on(m) || h->other;
    case SEEN: return m->state == PK_DONE;
    case CARRY_ON: return m->state == PK_CUT && !m->cut_looks;
    case END: return m->state == PK_CUT;
    default: return false;
    }
}

static void field(pk_json *j, const char *id, const char *label, const char *type)
{
    pk_json_open(j, "", '{');
    pk_json_text(j, "id", id);
    pk_json_text(j, "label", label);
    pk_json_text(j, "type", type);
}

static void number(pk_json *j, const char *id, const char *label, double value, double low, double high, const char *unit)
{
    field(j, id, label, "number");
    pk_json_number(j, "value", value, 0);
    pk_json_number(j, "low", low, 0);
    pk_json_number(j, "high", high, 0);
    pk_json_text(j, "unit", unit);
    pk_json_close(j, '}');
}

static void about(const pk_os *o, pk_json *j)
{
    const pk_profile *its = o->its;
    pk_json_yes(j, "ok", true);
    pk_json_text(j, "puckos", PK_VERSION);
    pk_json_text(j, "kind", its->kind);
    pk_json_text(j, "model", its->name);
    pk_json_text(j, "name", o->set.name);
    pk_json_text(j, "runs_by", o->doer->called);
    pk_json_open(j, "controls", '[');
    for (int c = 0; c < CONTROLS; c++) {
        pk_json_open(j, "", '{');
        pk_json_text(j, "id", CONTROL[c].id);
        pk_json_text(j, "label", CONTROL[c].label);
        pk_json_text(j, "about", CONTROL[c].about);
        if (CONTROL[c].main) pk_json_yes(j, "main", true);
        if (CONTROL[c].sure[0]) pk_json_text(j, "sure", CONTROL[c].sure);
        if (CONTROL[c].asks) pk_json_text(j, "asks", CONTROL[c].asks);
        pk_json_open(j, "fields", '[');
        if (c == RUN) {
            field(j, "protocol", "Protocol", "choice");
            pk_json_text(j, "of", "protocols");            // (what there is to choose from, that is asked for)
            pk_json_close(j, '}');
            field(j, "called", "This run is called", "text");
            pk_json_text(j, "hint", "plate 3");
            pk_json_number(j, "most", PK_NAME - 1, 0);
            pk_json_yes(j, "counts_up", true);
            pk_json_close(j, '}');
            char range[40];
            pk_format(range, sizeof range, "Volume, %d to %d \xC2\xB5L", its->volume_low, its->volume_high);
            field(j, "volume", range, "text");
            pk_json_text(j, "hint", "as in the protocol");
            pk_json_number(j, "most", 6, 0);
            pk_json_close(j, '}');
        } else if (c == HOLD) {
            number(j, "temp", "Block", 37, (double)its->coldest, (double)its->hottest, "\xC2\xB0""C");
            if (its->lid_high > 0) number(j, "lid", "Lid (0 is off)", (double)its->lid_usual, 0, (double)its->lid_high, "\xC2\xB0""C");
            number(j, "minutes", "For (0 is until you stop it)", 0, 0, PK_HOLD_MOST / 60, "min");
        }
        pk_json_close(j, ']');
        pk_json_close(j, '}');
    }
    pk_json_close(j, ']');
}

// ---- how it is ----

static const pk_step *first_step(const pk_machine *m) { return &m->p.stage[0].step[0]; }
static bool by_hand(const pk_machine *m) { return m->p.n == 1 && !strcmp(m->called, "Hold") && !strcmp(m->p.name, "Hold"); }       // no protocol
static bool ends_itself(const pk_machine *m) { return pk_hold_at(first_step(m), 0) != PK_FOREVER; }

static const char *its_name(const pk_machine *m, char *room, size_t size)     // what is on, as one speaks of it
{
    if (!by_hand(m)) return m->called;
    pk_format(room, size, "the hold at %.4g degrees", (double)pk_temp_at(first_step(m), m->its->zones / 2, 0));
    return room;
}

static const char *state_of(const pk_machine *m)
{
    const pk_how *h = &m->how;
    switch (m->state) {
    case PK_RUNS: return h->paused ? "paused" : h->phase == PK_WAIT ? "waits" : "runs";
    case PK_KEEPS: return "ready";
    case PK_DONE: return m->early ? "stopped" : "ready";
    case PK_HOLDS: return "holds";
    case PK_CUT: return m->cut_looks ? "looks" : "cut";
    case PK_BROKEN: return "fault";
    default: return h->other ? "busy" : "idle";
    }
}

static void says(const pk_os *o, char *out, size_t size)   // what stands behind its name, said aloud
{
    const pk_machine *m = &o->m;
    const pk_how *h = &m->how;
    char left[48], place[48], room[48];
    const char *it = its_name(m, room, sizeof room);
    spoken(left, sizeof left, h->left);
    pk_machine_place_words(m, m->state == PK_CUT ? m->cut_at : h->at, place, sizeof place);
    switch (m->state) {
    case PK_RUNS:
        if (h->paused) pk_format(out, size, "has %s paused, at %s", m->called, place);
        else if (h->phase == PK_WAIT) pk_format(out, size, "waits for you in the middle of %s, at %s", m->called, place);
        else if (h->phase == PK_LID) pk_format(out, size, "warms up its lid for %s, and has about %s to go", m->called, left);
        else pk_format(out, size, "is running %s, at %s, and has %s%s to go", m->called, place, h->left >= 30 ? "about " : "", left);
        break;
    case PK_KEEPS: pk_format(out, size, "has finished %s, and keeps it at %.4g degrees", m->called, (double)h->zone_to[o->its->zones / 2]); break;
    case PK_DONE: pk_format(out, size, m->early ? "stopped before %s was through" : "has finished %s", it); break;
    case PK_HOLDS:
        pk_format(out, size, "holds %.4g degrees%s", (double)h->zone_to[o->its->zones / 2], h->paused ? ", paused" : ends_itself(m) ? ", with " : "");
        if (!h->paused && ends_itself(m)) pk_format(out + strlen(out), size - strlen(out), "%s to go", left);
        break;
    case PK_CUT:
        if (m->cut_looks) pk_format(out, size, "has just come back, and looks whether %s went on", it);
        else if (by_hand(m)) pk_format(out, size, "waits for you: the power was out during %s", it);
        else pk_format(out, size, "waits for you: the power was out during %s, at %s", m->called, place);
        break;
    case PK_BROKEN: pk_format(out, size, "has a fault. %s", m->trouble.words); break;
    default:
        if (h->other) pk_copy(out, size, "is at something that wasn't begun on its screen");
        else if (!h->heard) pk_format(out, size, "can't say how its block is. %s", h->note.words);
        else pk_format(out, size, "is idle, with the block at %.0f degrees", (double)h->zone[o->its->zones / 2]);
    }
}

static void chip(pk_json *j, const char *how, const char *words, ...) __attribute__((format(printf, 3, 4)));
static void chip(pk_json *j, const char *how, const char *words, ...)          // how: "", "warn", "bad" or "off"
{
    char text[PK_WORDS];
    va_list more;
    va_start(more, words);
    pk_vformat(text, sizeof text, words, more);
    va_end(more);
    pk_json_open(j, "", '[');
    pk_json_text(j, "", text);
    pk_json_text(j, "", how);
    pk_json_close(j, ']');
}

static void row(pk_json *j, const char *what, const char *words, ...) __attribute__((format(printf, 3, 4)));
static void row(pk_json *j, const char *what, const char *words, ...)
{
    char text[PK_WORDS];
    va_list more;
    va_start(more, words);
    pk_vformat(text, sizeof text, words, more);
    va_end(more);
    pk_json_open(j, "", '[');
    pk_json_text(j, "", what);
    pk_json_text(j, "", text);
    pk_json_close(j, ']');
}

static void open_card(pk_json *j, const char *title) { pk_json_open(j, "", '{'); pk_json_text(j, "title", title); pk_json_open(j, "rows", '['); }
static void close_card(pk_json *j) { pk_json_close(j, ']'); pk_json_close(j, '}'); }

static void chips(const pk_os *o, pk_json *j)
{
    const pk_machine *m = &o->m;
    const pk_how *h = &m->how;
    char span[24], room[48];
    const char *it = its_name(m, room, sizeof room);
    pk_json_open(j, "chips", '[');
    switch (m->state) {
    case PK_RUNS:
        chip(j, h->paused || h->phase == PK_WAIT ? "warn" : "", h->paused ? "%s, paused" : h->phase == PK_WAIT ? "%s waits for you" : "runs %s", m->called);
        pk_span(span, sizeof span, h->left);
        if (h->phase != PK_WAIT) chip(j, "", "%s left", span);
        break;
    case PK_KEEPS: chip(j, "", "%s is ready, and kept cold", m->called); break;
    case PK_DONE: chip(j, m->early ? "warn" : "", m->early ? "%s stopped early" : by_hand(m) ? "%s is over" : "%s is ready", it); break;
    case PK_HOLDS: chip(j, "warn", "holds %.4g \xC2\xB0""C", (double)h->zone_to[o->its->zones / 2]); break;
    case PK_CUT: chip(j, "warn", m->cut_looks ? "looks what became of %s" : "%s broke off", it); break;
    case PK_BROKEN: chip(j, "bad", "a fault"); break;
    default: chip(j, h->other ? "warn" : "off", h->other ? "at something else" : "idle");
    }
    if (h->heard) chip(j, "", "block %.0f \xC2\xB0""C", (double)h->zone[o->its->zones / 2]);
    else chip(j, "bad", "the block can't be heard");
    if (h->heard && o->its->lid_high > 0) chip(j, h->lid > 60 ? "warn" : "", "lid %.0f \xC2\xB0""C", (double)h->lid);
    if (h->slow) chip(j, "warn", "slow to get there");
    pk_json_close(j, ']');
}

static void facts(const pk_os *o, pk_json *j)
{
    const pk_machine *m = &o->m;
    const pk_how *h = &m->how;
    char a[60];
    pk_json_open(j, "facts", '[');
    if (m->state != PK_IDLE && m->state != PK_HOLDS) {
        open_card(j, m->called);
        row(j, "protocol", "%s", m->p.name);
        row(j, "volume", "%d \xC2\xB5L", m->p.volume);
        if (m->state == PK_RUNS) {
            pk_machine_where(m, a, sizeof a);
            row(j, "it is at", "%s", a);
            if (h->phase != PK_WAIT && pk_clock_set(m->now)) { pk_when_words(a, sizeof a, m->now + h->left, m->now); row(j, "ready", "%s", a); }
        }
        if (pk_clock_set(m->began)) { pk_when_words(a, sizeof a, m->began, m->now); row(j, "begun", "%s", a); }
        if (pk_clock_set(m->ended)) { pk_when_words(a, sizeof a, m->ended, m->now); row(j, "ended", "%s", a); }
        if (m->end[0]) row(j, "how", "%s", m->end);
        if (m->since_cut.words[0]) row(j, "but", "%s", m->since_cut.words);
        close_card(j);
    }
    open_card(j, "The instrument");
    row(j, "it is", "%s %s", o->its->name, o->its->kind);
    if (h->heard) {
        int n = 0;
        for (int z = 0; z < o->its->zones; z++) n += pk_format(a + n, sizeof a - (size_t)n, "%s%.1f", z ? " / " : "", (double)h->zone[z]);
        row(j, "block", "%s \xC2\xB0""C", a);
        if (h->on) row(j, "on its way to", "%.1f \xC2\xB0""C", (double)h->zone_to[o->its->zones / 2]);
    }
    row(j, "run by", "%s", o->doer->called);
    row(j, "PuckOS", "%s", PK_VERSION);
    close_card(j);
    pk_json_close(j, ']');
}

static void how(const pk_os *o, pk_json *j)
{
    const pk_machine *m = &o->m;
    const pk_how *h = &m->how;
    char words[2 * PK_WORDS], room[48];
    const char *it = its_name(m, room, sizeof room);
    bool timed = m->state == PK_HOLDS && ends_itself(m);
    pk_say why;
    pk_json_yes(j, "ok", true);
    pk_json_text(j, "state", state_of(m));
    says(o, words, sizeof words);
    pk_json_text(j, "says", words);
    pk_json_open(j, "also", '[');                          // (whole sentences, said after it)
    if (h->note.words[0] && !h->other && m->state != PK_IDLE) pk_json_text(j, "", h->note.words);
    if (h->slow) pk_json_text(j, "", "It takes long to get to its temperature. Are its air vents free?");
    if (m->cannot_keep) pk_json_text(j, "", "Its disk is full or broken: a power cut would end this run.");
    pk_json_close(j, ']');
    if (m->state == PK_IDLE && m->end[0]) {                // (stopped by somebody at the screen, it hasn't finished)
        pk_json_open(j, "last", '{');
        pk_json_text(j, "called", it);
        pk_json_yes(j, "well", !strncmp(m->end, "finished", 8));
        pk_json_text(j, "end", m->end);
        pk_json_close(j, '}');
    }
    if (m->state != PK_IDLE && (m->state != PK_HOLDS || timed)) pk_json_text(j, "job", it);
    if (timed && !h->paused) pk_json_number(j, "left_s", h->left, 0);
    if (m->state == PK_RUNS && h->phase != PK_WAIT) {
        double all = pk_protocol_seconds(&m->p, o->its, 25) + (m->p.lid ? 60 : 0);
        pk_json_number(j, "percent", all > 0 ? fmin(99, fmax(0, floor(100 * (1 - h->left / all)))) : 0, 0);
        pk_json_number(j, "left_s", h->left, 0);
    }
    if (m->state == PK_CUT || m->state == PK_BROKEN) pk_json_text(j, "trouble", m->trouble.words);
    if (h->not_off) pk_json_yes(j, "not_off", true);
    pk_json_yes(j, "heard", h->heard);
    pk_json_yes(j, "settling", h->settling);
    char mark[12];
    pk_format(mark, sizeof mark, "%08lx", (unsigned long)pk_library_mark(&o->lib));
    pk_json_text(j, "kept", mark);
    pk_json_open(j, "can", '[');
    for (int c = 0; c < CONTROLS; c++) if (offered(o, (control_t)c, &why) && !why.words[0]) pk_json_text(j, "", CONTROL[c].id);
    pk_json_close(j, ']');
    pk_json_open(j, "cannot", '{');
    for (int c = 0; c < CONTROLS; c++) if (offered(o, (control_t)c, &why) && why.words[0]) pk_json_text(j, CONTROL[c].id, why.words);
    pk_json_close(j, '}');
    chips(o, j);
    facts(o, j);
}

// ---- asking for something ----

#define BY "by Puck"

static void as_it_is(char out[12], uint32_t is) { pk_format(out, 12, "%08lx", (unsigned long)is); }

static bool a_run(pk_os *o, const char *with, char *said, size_t size, pk_say *why)
{
    char name[PK_NAME], called[PK_NAME] = "", spoken_name[PK_WORDS], volume[24] = "", left[48], was[12] = "", is[12];
    pk_protocol p;
    double v = 0;
    if (!pk_json_get_text(with, "protocol", name, sizeof name) || !name[0]) { pk_copy(why->words, sizeof why->words, "Which protocol?"); return false; }
    if (!pk_library_open(&o->lib, name, &p, why)) return false;
    if (pk_json_get_text(with, "is", was, sizeof was)) {
        as_it_is(is, o->lib.kept[pk_library_find(&o->lib, name)].is);
        if (strcmp(was, is)) { pk_format(why->words, sizeof why->words, "%s was changed a moment ago.", p.name); return false; }
    }
    if (pk_json_get_text(with, "called", spoken_name, sizeof spoken_name)) pk_copy(called, sizeof called, spoken_name);   // cut a long spoken name to fit, don't drop it
    pk_json_get_text(with, "volume", volume, sizeof volume);
    if (volume[0] || pk_json_get_number(with, "volume", &v)) {
        char *end = volume;
        if (volume[0]) v = strtod(volume, &end);
        for (const char *c = volume; c < end; c++) if (!strchr("0123456789+-. ", *c)) { end = volume; break; }   // plain decimal only: no 0x10, 1e3, inf or nan
        while (*end == ' ') end++;
        if ((volume[0] && end == volume) || !(v >= o->its->volume_low && v <= o->its->volume_high) || (*end && strcmp(end, "\xC2\xB5L") && strcmp(end, "uL") && strcmp(end, "\xCE\xBCL") && strcmp(end, "ul"))) {
            pk_format(why->words, sizeof why->words, "The volume is from %d to %d \xC2\xB5L.", o->its->volume_low, o->its->volume_high);
            return false;
        }
        p.volume = (int16_t)lround(v);
    }
    if (!pk_machine_run(&o->m, &p, called, BY, why)) return false;
    pk_library_used(&o->lib, name, o->now);
    spoken(left, sizeof left, pk_protocol_seconds(&p, o->its, 25) + (p.lid ? 60 : 0));
    pk_format(said, size, strcmp(o->m.called, p.name) ? "has begun %s, with %s, and takes about %s" : "has begun %s, and%.0s takes about %s", o->m.called, p.name, left);
    return true;
}

static bool a_temperature(pk_os *o, const char *with, char *said, size_t size, pk_say *why)
{
    double temp, lid = 0, minutes = 0;
    char left[48];
    if (!pk_json_get_number(with, "temp", &temp)) { pk_copy(why->words, sizeof why->words, "Which temperature?"); return false; }
    pk_json_get_number(with, "lid", &lid);
    pk_json_get_number(with, "minutes", &minutes);
    if (!(temp >= -50 && temp <= 200) || !(lid >= 0 && lid <= 200) || !(minutes >= 0 && minutes <= PK_HOLD_MOST / 60)) { pk_copy(why->words, sizeof why->words, "It can't do that."); return false; }
    if (!pk_machine_hold(&o->m, (float)temp, (int)lround(lid), minutes > 0 ? (int32_t)lround(minutes * 60) : PK_FOREVER, BY, why)) return false;
    spoken(left, sizeof left, minutes * 60);
    if (minutes > 0) pk_format(said, size, "goes to %.4g degrees, for %s", temp, left);
    else pk_format(said, size, "goes to %.4g degrees, and stays there until you stop it", temp);
    return true;
}

static void act(pk_os *o, const char *asked, pk_json *j)
{
    char what[20], said[PK_WORDS] = "", toast[PK_WORDS];
    pk_machine *m = &o->m;
    pk_say why = { "" };
    int c = 0;
    bool good = false, was_on = pk_machine_on(m);
    const char *with = pk_json_get_object(asked, "with");
    if (!pk_json_get_text(asked, "what", what, sizeof what)) { cant(j, "It has nothing like that."); return; }
    while (c < CONTROLS && strcmp(what, CONTROL[c].id)) c++;
    if (c == CONTROLS) { cant(j, "It has nothing like that."); return; }
    if (!offered(o, (control_t)c, &why)) {
        cant(j, c == SEEN && m->state == PK_BROKEN ? "There is a fault. Somebody has to look at it first." : pk_machine_on(m) ? "Not at this moment." : "Nothing is running.");
        return;
    }
    if (why.words[0]) { cant(j, why.words); return; }
    switch (c) {
    case RUN: good = a_run(o, with ? with : "{}", said, sizeof said, &why); break;
    case HOLD: good = a_temperature(o, with ? with : "{}", said, sizeof said, &why); break;
    case PAUSE: good = pk_machine_pause(m, true, BY, &why); pk_copy(said, sizeof said, "is paused, and stays at the temperature it is at"); break;
    case RESUME: good = pk_machine_pause(m, false, BY, &why); pk_copy(said, sizeof said, "goes on"); break;
    case PROCEED: good = pk_machine_next(m, BY, &why); pk_copy(said, sizeof said, "goes on"); break;
    case SKIP: good = pk_machine_next(m, BY, &why); pk_copy(said, sizeof said, "goes to its next step"); break;
    case STOP: good = pk_machine_stop(m, BY, &why); pk_copy(said, sizeof said, was_on ? "has stopped, and everything goes off" : "was told to stop what it is at"); break;
    case SEEN: good = pk_machine_seen(m, &why); pk_copy(said, sizeof said, "is ready for the next one"); break;
    case CARRY_ON: good = pk_machine_answer(m, true, BY, &why); pk_format(said, sizeof said, "goes on with %s", m->called); break;
    case END: good = pk_machine_answer(m, false, BY, &why); pk_copy(said, sizeof said, "has ended the run"); break;
    }
    if (!good) { cant(j, why.words[0] ? why.words : "It wouldn't."); return; }
    pk_format(toast, sizeof toast, "Puck: %s", CONTROL[c].label);              // (whoever stands there should know who did it)
    pk_ui_say(&o->ui, toast);
    pk_json_yes(j, "ok", true);
    pk_json_text(j, "said", said);
}

// ---- what is kept ----

static bool room_for_one(const pk_json *j) { return j->size - j->n > 1400; }   // (none of them is longer, with any name)

static int from_where(const char *asked)
{
    double v;
    return pk_json_get_number(asked, "from", &v) && v >= 0 && v < 1e6 ? (int)v : 0;
}

static void protocols(const pk_os *o, const char *asked, pk_json *j)
{
    int i = from_where(asked), last = i + A_FEW, n = o->lib.n;
    char is[12];
    pk_json_yes(j, "ok", true);
    pk_json_open(j, "protocols", '[');
    for (; i < n && i < last && room_for_one(j); i++) {
        const pk_kept *k = &o->lib.kept[i];
        pk_json_open(j, "", '{');
        pk_json_text(j, "name", k->name);
        if (k->folder[0]) pk_json_text(j, "folder", k->folder);
        if (k->bad) pk_json_text(j, "bad", k->why.words);
        else {
            pk_json_number(j, "cycles", k->cycles, 0);
            pk_json_number(j, "seconds", k->seconds, 0);
            pk_json_number(j, "volume", k->volume, 0);
            as_it_is(is, k->is);
            pk_json_text(j, "is", is);
        }
        if (k->used > 0) pk_json_number(j, "used", k->used, 0);
        pk_json_close(j, '}');
    }
    pk_json_close(j, ']');
    if (i < n) pk_json_number(j, "next", i, 0);
}

static void runs(const pk_os *o, const char *asked, pk_json *j)
{
    static pk_record r[A_FEW];
    char time[40];
    int from = from_where(asked), all, n = pk_records(o->files, r, A_FEW, from, &all), i = 0;
    pk_json_yes(j, "ok", true);
    pk_json_open(j, "runs", '[');
    for (; i < n && room_for_one(j); i++) {
        pk_json_open(j, "", '{');
        pk_json_text(j, "file", r[i].file);
        pk_json_text(j, "called", r[i].called);
        pk_json_text(j, "protocol", r[i].protocol);
        pk_json_text(j, "end", r[i].end);
        for (int e = 0; e < 2; e++) {
            double t = e ? r[i].ended : r[i].began;
            pk_date d = pk_date_of(t);
            pk_format(time, sizeof time, "%04d-%02d-%02dT%02d:%02d:%02d", d.year, d.month, d.day, d.hour, d.minute, d.second);
            if (pk_clock_set(t)) pk_json_text(j, e ? "ended" : "began", time);
        }
        pk_json_close(j, '}');
    }
    pk_json_close(j, ']');
    if (n && from + i < all) pk_json_number(j, "next", from + i, 0);
}

static char room[PK_PROTOCOL_TEXT + PK_RECORD_TEXT];

static void a_text(pk_os *o, const char *file, pk_json *j)
{
    if (!pk_file_fine(file) || o->files->read(o->files, file, room, sizeof room) < 0) { cant(j, "There is nothing by that name."); return; }
    pk_json_yes(j, "ok", true);
    pk_json_text(j, "text", room);
}

static void one_protocol(pk_os *o, const char *asked, pk_json *j)
{
    char name[PK_NAME];
    int i = pk_json_get_text(asked, "name", name, sizeof name) ? pk_library_find(&o->lib, name) : -1;
    if (i < 0) cant(j, "There is no protocol by that name.");
    else a_text(o, o->lib.kept[i].file, j);
}

static void keep(pk_os *o, const char *asked, pk_json *j)
{
    pk_protocol p;
    pk_say why = { "" };
    bool instead = false;
    pk_json_get_yes(asked, "instead", &instead);           // of the one that has this name
    if (!pk_json_get_text(asked, "text", room, sizeof room)) { cant(j, "It needs the protocol's text."); return; }
    if (!pk_protocol_read(room, o->its, &p, &why) || !pk_library_keep(&o->lib, &p, instead && pk_library_find(&o->lib, p.name) >= 0 ? p.name : NULL, &why)) {
        cant(j, why.words[0] ? why.words : "It isn't a protocol.");
        return;
    }
    pk_json_yes(j, "ok", true);
    pk_json_text(j, "name", p.name);
    if (pk_protocol_check(&p, o->its, &why) == PK_MIND) pk_json_text(j, "mind", why.words);
}

void pk_tell(pk_os *o, const char *asked, pk_json *j)
{
    char ask[16], file[PK_FILE];
    double clock;
    if (pk_json_get_number(asked, "clock", &clock) && pk_clock_set(clock) && !pk_clock_set(o->now)) {
        o->clock_off += clock - o->now;
        o->m.now = o->now = clock;
    }
    if (!pk_json_get_text(asked, "ask", ask, sizeof ask)) { cant(j, "It wasn't asked anything."); return; }
    if (!strcmp(ask, "about")) about(o, j);
    else if (!strcmp(ask, "how")) how(o, j);
    else if (!strcmp(ask, "do")) act(o, asked, j);
    else if (!strcmp(ask, "protocols")) protocols(o, asked, j);
    else if (!strcmp(ask, "protocol")) one_protocol(o, asked, j);
    else if (!strcmp(ask, "keep")) keep(o, asked, j);
    else if (!strcmp(ask, "runs")) runs(o, asked, j);
    else if (!strcmp(ask, "run") && pk_json_get_text(asked, "file", file, sizeof file) && !strncmp(file, "runs/", 5)) a_text(o, file, j);
    else cant(j, "This PuckOS doesn't know that yet.");
}
