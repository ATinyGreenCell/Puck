#include "ui.h"

#include <math.h>
#include <string.h>

#include "clock.h"
#include "look.h"

#define W PK_SCREEN_W
#define H PK_SCREEN_H
#define DIM_AFTER_S 600.0
#define BACK_TO_LIVE_S 90.0      // nobody touches it, and something runs: it shows that again

enum {                           // what a pad is for
    V_VOLUME = 1, V_LID, V_CALLED, V_NAME, V_NAME_AND_KEEP, V_FOLDER, V_TEMP, V_TIME, V_SPEED, V_CYCLES, V_MORE_TEMP, V_MORE_TIME, V_FROM,
    V_HOLD_TEMP, V_HOLD_TIME, V_HOLD_LID, V_DEVICE, V_NEW_VOLUME, V_ZONE = 40, Q_CHANGED = 60,
};

// ---- small things that all pages use ----

static void go(pk_ui *u, pk_page page)
{
    if (page == u->page) return;
    if (page == PK_HOME) u->backs = 0;
    else if (u->backs < (int)(sizeof u->back / sizeof *u->back)) u->back[u->backs++] = u->page;
    u->page = page;
    u->list_y = u->list_v = u->graph_x = 0;
    u->sheet = PK_NO_SHEET;
    u->pad.kind = PK_NO_PAD;
}

static void back(pk_ui *u)
{
    u->page = u->backs ? u->back[--u->backs] : PK_HOME;
    u->list_v = u->graph_x = 0;
    u->sheet = PK_NO_SHEET;
}

void pk_ui_say(pk_ui *u, const char *words)
{
    pk_copy(u->toast, sizeof u->toast, words);
    u->toast_t = u->t;
}

const pk_spot *pk_ui_find(const pk_ui *u, const char *words)
{
    for (int i = u->spots - 1; i >= 0; i--)
        if (!strcmp(u->spot[i].words, words)) return &u->spot[i];
    return NULL;
}

static bool has_lid(const pk_ui *u) { return u->its->lid_high > 0; }

// A touch that lands right after must not act on what only just came up. Two kinds of change are worth settling for:
static uint32_t ui_hard_sig(const pk_ui *u)                // the machine's doing — nobody meant to touch the new page at all
{
    const pk_how *h = &u->m->how;
    uint32_t s = (uint32_t)u->m->state;
    s = s * 131 + (uint32_t)(h->phase == PK_WAIT);
    s = s * 131 + (uint32_t)h->paused;
    return s * 131 + u->m->news_n;
}
static uint32_t ui_soft_sig(const pk_ui *u)                // a tap of one's own navigated — only a second tap on the same spot misfires
{
    uint32_t s = (uint32_t)u->page;
    s = s * 131 + (uint32_t)u->pad.kind;
    return s * 131 + (uint32_t)u->sheet;
}

static int text(pk_ui *u, pk_font f, int x, int y, uint32_t colour, const char *words) { return pk_text(&u->g, f, x, y, PK_LEFT, colour, words); }

static void fit(pk_ui *u, pk_font f, int x, int y, int wide, uint32_t colour, const char *words)
{
    char s[PK_WORDS];
    pk_text_fit(f, s, sizeof s, words, wide);
    pk_text(&u->g, f, x, y, PK_LEFT, colour, s);
}

static void ready_at(const pk_ui *u, char *out, size_t size, double left)
{
    char when[40];
    if (!pk_clock_set(u->m->now)) { out[0] = 0; return; }
    pk_at_words(when, sizeof when, u->m->now + left, u->m->now);
    pk_format(out, size, "ready %s", when);
}

static bool bar(pk_ui *u, const char *title)               // true: "Back" was tapped
{
    char hour[16];
    bool pressed, tapped = pk_tap(u, pk_rect_of(8, 4, 64, 54), "Back", false, &pressed);
    if (pressed) pk_dot(&u->g, 40, 31, 13, PK_TEAL, 0.5f, 1);
    pk_arrow(&u->g, 38, 31, 22, 0, PK_TEAL);
    if (pk_clock_set(u->m->now)) {
        pk_hour_words(hour, sizeof hour, u->m->now);
        pk_text(&u->g, PK_BODY, W - 20, 39, PK_RIGHT, PK_DIM, hour);
    }
    int right = W - 96;
    if (u->page != PK_LIVE && u->m->state != PK_IDLE) {    // something is on: a way back to it
        char words[48], place[40];
        const pk_stage *g = pk_machine_stage(u->m);
        if (u->m->state == PK_BROKEN) pk_copy(words, sizeof words, "a fault");
        else if (u->m->state == PK_CUT) pk_copy(words, sizeof words, "power cut");
        else if (u->m->state == PK_DONE && u->m->early) pk_copy(words, sizeof words, "it stopped");
        else if (u->m->state == PK_KEEPS || u->m->state == PK_DONE) pk_copy(words, sizeof words, "ready");
        else if (u->m->state == PK_HOLDS) pk_format(words, sizeof words, "holds %.0f \xC2\xB0""C", (double)u->m->how.zone_to[0]);
        else {
            pk_span(place, sizeof place, u->m->how.left);
            if (g && g->repeat > 1) pk_format(words, sizeof words, "%d of %d, %s", u->m->how.at.cycle + 1, g->repeat, place);
            else pk_copy(words, sizeof words, place);
        }
        int w = pk_text_wide(PK_SMALL, words) + 48;
        pk_rect r = pk_rect_of(right - w, 10, w, 42);
        uint32_t c = u->m->state == PK_BROKEN ? PK_RED : u->m->state == PK_CUT ? PK_AMBER : PK_TEAL;
        bool at_it = pk_tap(u, r, "What runs", false, &pressed);
        pk_box(&u->g, r, &(pk_look){ .round = 21, .fill = c, .fill_a = pressed ? 80 : 24, .edge = c, .edge_a = 110, .edge_w = 12 });
        pk_dot(&u->g, (float)r.x + 20, 31, 4.5f, c, 1, 1);
        text(u, PK_SMALL, r.x + 34, 37, PK_TEXT, words);
        if (at_it) { go(u, PK_LIVE); return false; }
        right -= w + 12;
    }
    fit(u, PK_TITLE, 78, 42, right - 78, PK_TEXT, title);
    return tapped;
}

static int notice(pk_ui *u, int x, int y, int wide, const char *words)         // on one line at y, or on two around it. How many
{
    char first[PK_WORDS];
    size_t at = 0;
    if (pk_text_wide(PK_SMALL, words) <= wide) { text(u, PK_SMALL, x, y, PK_AMBER, words); return 1; }
    for (size_t i = 0; words[i] && i + 1 < sizeof first; i++) {
        if (words[i] != ' ') continue;
        pk_copy(first, i + 1, words);
        if (pk_text_wide(PK_SMALL, first) > wide) break;
        at = i;
    }
    if (!at) { fit(u, PK_SMALL, x, y, wide, PK_AMBER, words); return 1; }
    pk_copy(first, at + 1, words);
    text(u, PK_SMALL, x, y - 10, PK_AMBER, first);
    fit(u, PK_SMALL, x, y + 10, wide, PK_AMBER, words + at + 1);
    return 2;
}

static bool tile(pk_ui *u, pk_rect r, const char *title, const char *words, bool off)
{
    bool pressed, tapped = pk_tap(u, r, title, off, &pressed);
    pk_box(&u->g, r, &(pk_look){ .round = 22, .fill = PK_TEAL, .fill_a = pressed ? 66 : 14, .edge = PK_TEAL, .edge_a = off ? 30 : pressed ? 210 : 80,
                                 .edge_w = 12, .glow = PK_TEAL, .glow_a = pressed ? 110 : 0, .glow_w = 16 });
    int y = r.y + r.h / 2 + (words[0] ? -4 : 8);
    fit(u, PK_BOLD, r.x + 22, y, r.w - 40, off ? PK_FAINT : PK_TEXT, title);
    fit(u, PK_SMALL, r.x + 22, y + 26, r.w - 40, off ? PK_FAINT : PK_DIM, words);
    return tapped;
}

static void plate(pk_ui *u, pk_rect r, bool letters)
{
    const pk_how *h = &u->m->how;
    bool on = pk_machine_on(u->m);
    pk_plate_look look = { .bright = !h->heard ? 0.10f : on ? 1 : 0.42f, .letters = letters };
    for (int z = 0; z < u->its->zones; z++) look.temp[z] = h->sample[z];
    if (on && !h->paused && h->phase == PK_RAMP) look.going = h->zone_to[u->its->zones / 2] > h->zone[u->its->zones / 2] ? 1 : -1;
    pk_plate(&u->g, r, u->its, &look, u->t);
}

static void open_protocol(pk_ui *u, const char *name)
{
    pk_say why;
    if (!pk_library_open(u->lib, name, &u->p, &why)) { pk_ui_say(u, why.words); return; }
    pk_copy(u->was, sizeof u->was, u->p.name);
    pk_copy(u->called, sizeof u->called, u->p.name);
    u->before = u->p;
    go(u, PK_SHOW);
}

static void about_protocol(const pk_kept *k, char *out, size_t size)
{
    char span[24];
    pk_span(span, sizeof span, k->seconds);
    if (k->bad) pk_copy(out, size, k->why.words);
    else if (k->cycles) pk_format(out, size, "%d cycles \xC2\xB7 %s", k->cycles, span);
    else pk_copy(out, size, span);
}

// ---- home ----

static void home(pk_ui *u)
{
    pk_machine *m = u->m;
    char words[PK_WORDS], a[24], b[40];
    pk_say why;
    pk_puck_small(&u->g, 40, 30, 46, PK_TEAL, u->t);
    fit(u, PK_TITLE, 78, 42, 300, PK_TEXT, u->set->name);
    if (pk_button(u, pk_rect_of(W - 330, 8, 100, 48), "Runs", PK_QUIET, false)) { u->first_record = 0; u->records = -1; go(u, PK_HISTORY); return; }
    if (pk_button(u, pk_rect_of(W - 224, 8, 128, 48), "Settings", PK_QUIET, false)) { go(u, PK_SETTINGS); return; }
    if (pk_clock_set(m->now)) { pk_hour_words(a, sizeof a, m->now); pk_text(&u->g, PK_BODY, W - 20, 39, PK_RIGHT, PK_DIM, a); }

    pk_rect card = pk_rect_of(16, 68, 492, 372);
    pk_card(&u->g, card, PK_TEAL, 44);
    plate(u, pk_rect_of(card.x + 14, card.y + 14, card.w - 34, card.h - 64), true);
    int room = card.w - 60 - (u->link.on ? 90 : 0);
    if (m->how.note.words[0] && !m->how.other) notice(u, card.x + 36, card.y + card.h - 20, room, m->how.note.words);
    else if (m->how.heard) {
        pk_format(words, sizeof words, "Block %.0f \xC2\xB0""C", (double)m->how.zone[u->its->zones / 2]);
        text(u, PK_BODY, card.x + 36, card.y + card.h - 18, PK_DIM, words);
        pk_format(words, sizeof words, "Lid %.0f \xC2\xB0""C", (double)m->how.lid);
        if (has_lid(u)) text(u, PK_BODY, card.x + 190, card.y + card.h - 18, PK_DIM, words);
    } else fit(u, PK_BODY, card.x + 36, card.y + card.h - 18, room, PK_AMBER, "The block can't be heard.");
    if (u->link.on) {
        pk_dot(&u->g, (float)(card.x + card.w - 88), (float)(card.y + card.h - 25), 4.5f, u->link.met ? PK_TEAL : PK_FAINT, 1, u->link.met ? 1 : 0);
        text(u, PK_BODY, card.x + card.w - 74, card.y + card.h - 18, u->link.met ? PK_TEXT : PK_FAINT, "Puck");
    }

    bool busy = (m->state != PK_IDLE && m->state != PK_DONE) || m->how.other;
    pk_format(words, sizeof words, "%d on this instrument", u->lib->n);
    if (tile(u, pk_rect_of(524, 68, 260, 114), "Protocols", words, false)) { u->folder[0] = 0; go(u, PK_LIST); return; }
    if (tile(u, pk_rect_of(524, 197, 260, 114), "Hold a temperature", busy ? "when this is through" : "37 \xC2\xB0""C, 4 \xC2\xB0""C, any", busy)) { go(u, PK_HOLD_PAGE); return; }
    if (tile(u, pk_rect_of(524, 326, 260, 114), "New protocol", "a PCR to begin with", false)) {
        pk_library_free_name(u->lib, b, sizeof b, "New protocol");
        u->p = pk_protocol_new(u->its, b);
        u->p.volume = (int16_t)pk_clampi(u->set->volume, u->its->volume_low, u->its->volume_high);
        u->before = u->p;
        u->was[0] = 0;
        u->named = false;
        u->stage = u->p.n > 1 ? 1 : 0;
        u->step = u->p.stage[u->stage].n > 1 ? 1 : 0;
        go(u, PK_EDIT);
        return;
    }

    pk_rect low = pk_rect_of(16, 456, W - 32, 128);
    if (m->state != PK_IDLE) {
        bool pressed, tapped = pk_tap(u, low, "What runs", false, &pressed);
        uint32_t c = m->state == PK_BROKEN ? PK_RED : m->state == PK_CUT ? PK_AMBER : PK_MINT;
        pk_box(&u->g, low, &(pk_look){ .round = 22, .fill = c, .fill_a = pressed ? 60 : 18, .edge = c, .edge_a = 150, .edge_w = 14, .glow = c, .glow_a = 46, .glow_w = 14 });
        const char *head = m->state == PK_BROKEN ? "Something is wrong" : m->state == PK_CUT ? (m->cut_looks ? "PuckOS was off" : "The power was out") : m->state == PK_HOLDS ? "Holding" : m->called;
        fit(u, PK_TITLE, low.x + 26, low.y + 52, 400, PK_TEXT, head);
        if (m->state == PK_BROKEN || m->state == PK_CUT) pk_copy(words, sizeof words, m->trouble.words);
        else if (m->state == PK_DONE && m->early) pk_copy(words, sizeof words, m->end);
        else if (!pk_clock_set(m->ended) && (m->state == PK_KEEPS || m->state == PK_DONE)) pk_copy(words, sizeof words, "ready");
        else if (m->state == PK_KEEPS || m->state == PK_DONE) { pk_when_words(a, sizeof a, m->ended, m->now); pk_format(words, sizeof words, "ready since %s", a); }
        else if (m->state == PK_HOLDS) pk_format(words, sizeof words, "%.0f \xC2\xB0""C", (double)m->how.zone_to[0]);
        else pk_machine_where(m, words, sizeof words);
        fit(u, PK_BODY, low.x + 26, low.y + 92, m->state == PK_RUNS ? 420 : 700, PK_DIM, words);
        if (m->state == PK_RUNS) {
            pk_span(a, sizeof a, m->how.left);
            pk_format(words, sizeof words, "%s left", a);
            pk_text(&u->g, PK_TITLE, low.x + low.w - 56, low.y + 52, PK_RIGHT, PK_TEXT, words);
            ready_at(u, words, sizeof words, m->how.left);
            pk_text(&u->g, PK_BODY, low.x + low.w - 56, low.y + 92, PK_RIGHT, PK_DIM, words);
        }
        pk_arrow(&u->g, (float)(low.x + low.w - 26), (float)(low.y + 64), 20, 1, c);
        if (tapped) go(u, PK_LIVE);
        return;
    }
    if (m->how.other) {
        pk_box(&u->g, low, &(pk_look){ .round = 22, .fill = PK_AMBER, .fill_a = 18, .edge = PK_AMBER, .edge_a = 150, .edge_w = 14, .glow = PK_AMBER, .glow_a = 46, .glow_w = 14 });
        text(u, PK_TITLE, low.x + 26, low.y + 52, PK_TEXT, "It is at something else");
        fit(u, PK_BODY, low.x + 26, low.y + 92, 480, PK_DIM, "It wasn't begun here. PuckOS only looks on.");
        if (pk_hold_button(u, pk_rect_of(low.x + low.w - 222, low.y + 26, 196, 76), "Stop it", PK_STOP_STYLE) && !pk_machine_stop(m, "here", &why)) pk_ui_say(u, why.words);
        return;
    }
    int latest[3], n = pk_library_latest(u->lib, latest, 3);
    if (!n) {
        pk_card(&u->g, low, PK_TEAL, 30);
        text(u, PK_BODY, low.x + 26, low.y + 54, PK_DIM, "Nothing has run on it yet.");
        text(u, PK_SMALL, low.x + 26, low.y + 84, PK_FAINT, "The protocols you run most lately will wait here.");
        return;
    }
    for (int i = 0; i < n; i++) {
        const pk_kept *k = &u->lib->kept[latest[i]];
        pk_rect r = pk_rect_of(16 + i * 259, 456, 250, 128);
        bool pressed;
        pk_format(words, sizeof words, "Again: %s", k->name);
        bool tapped = pk_tap(u, r, words, false, &pressed);
        pk_box(&u->g, r, &(pk_look){ .round = 22, .fill = PK_TEAL, .fill_a = pressed ? 66 : 10, .edge = PK_TEAL, .edge_a = pressed ? 210 : 56, .edge_w = 12 });
        fit(u, PK_BOLD, r.x + 20, r.y + 36, r.w - 36, PK_TEXT, k->name);
        about_protocol(k, words, sizeof words);
        fit(u, PK_SMALL, r.x + 20, r.y + 62, r.w - 36, PK_DIM, words);
        pk_when_words(a, sizeof a, k->used, m->now);
        text(u, PK_SMALL, r.x + 20, r.y + 108, PK_FAINT, a);
        pk_shape(&u->g, pk_rect_of(r.x + r.w - 100, r.y + 74, 82, 38), k->shape, k->shape_n, k->shape_cuts);
        if (tapped) { open_protocol(u, k->name); return; }
    }
}

// ---- the list of protocols ----

static void list(pk_ui *u)
{
    char words[PK_WORDS];
    if (bar(u, "Protocols")) { back(u); return; }
    int x = 16, chips = 0;
    const char *seen[12];
    for (int i = -1; i < u->lib->n && chips < 12; i++) {   // the folders that there are
        const char *f = i < 0 ? "" : u->lib->kept[i].folder;
        bool known = i >= 0 && !*f;
        for (int k = 0; k < chips; k++) known = known || !strcmp(seen[k], f);
        if (known) continue;
        seen[chips++] = f;
        const char *name = *f ? f : "All";
        int w = pk_text_wide(PK_SMALL, name) + 40;
        if (x + w > W - 16) break;
        bool on = !strcmp(u->folder, f), pressed;
        pk_rect r = pk_rect_of(x, 66, w, 46);
        if (pk_tap(u, r, name, false, &pressed)) { pk_copy(u->folder, sizeof u->folder, f); u->list_y = 0; }
        pk_box(&u->g, r, &(pk_look){ .round = 23, .fill = PK_TEAL, .fill_a = on || pressed ? 66 : 10, .edge = PK_TEAL, .edge_a = on ? 200 : 60, .edge_w = 12 });
        pk_text(&u->g, PK_SMALL, r.x + w / 2, r.y + 29, PK_CENTRE, on ? PK_TEXT : PK_DIM, name);
        x += w + 8;
    }
    pk_rect in = pk_rect_of(16, 124, W - 44, 460);
    int shown = 0, cw = (in.w - 12) / 2, ch = 104;
    for (int i = 0; i < u->lib->n; i++) shown += !u->folder[0] || !strcmp(u->folder, u->lib->kept[i].folder);
    float all = (float)((shown + 1) / 2 * (ch + 10));
    pk_scroll(u, in, all, &u->list_y, &u->list_v, false);
    pk_rect was = pk_clip(&u->g, in);
    int nth = 0;
    for (int i = 0; i < u->lib->n; i++) {
        const pk_kept *k = &u->lib->kept[i];
        if (u->folder[0] && strcmp(u->folder, k->folder)) continue;
        pk_rect r = pk_rect_of(in.x + nth % 2 * (cw + 12), in.y + nth / 2 * (ch + 10) - (int)u->list_y, cw, ch);
        nth++;
        if (r.y > in.y + in.h || r.y + r.h < in.y) continue;
        bool pressed, tapped = pk_tap(u, r, k->name, false, &pressed);
        pk_box(&u->g, r, &(pk_look){ .round = 20, .fill = PK_TEAL, .fill_a = pressed ? 66 : 11, .edge = k->bad ? PK_AMBER : PK_TEAL, .edge_a = pressed ? 210 : 62, .edge_w = 12 });
        fit(u, PK_BOLD, r.x + 20, r.y + 38, r.w - 130, PK_TEXT, k->name);
        about_protocol(k, words, sizeof words);
        fit(u, PK_SMALL, r.x + 20, r.y + 66, r.w - 130, k->bad ? PK_AMBER : PK_DIM, words);
        if (k->folder[0] && !u->folder[0]) fit(u, PK_TINY, r.x + 20, r.y + 89, r.w - 130, PK_FAINT, k->folder);
        if (!k->bad) pk_shape(&u->g, pk_rect_of(r.x + r.w - 104, r.y + 26, 86, 52), k->shape, k->shape_n, k->shape_cuts);
        if (tapped && !k->bad) { u->g.clip = was; open_protocol(u, k->name); return; }
        if (tapped) pk_ui_say(u, k->why.words);
    }
    u->g.clip = was;
}

// ---- one protocol ----

static void values_of_this_run(pk_ui *u, int y)
{
    char words[40];
    if (pk_field(u, pk_rect_of(16, y, 392, 66), "This run is called", u->called, false)) pk_pad_words(u, V_CALLED, "What is this run called?", u->called);
    pk_format(words, sizeof words, "%d \xC2\xB5L", u->p.volume);
    if (pk_field(u, pk_rect_of(420, y, 176, 66), "Volume", words, false))
        pk_pad_number(u, V_VOLUME, "Volume in each well", u->p.volume, u->its->volume_low, u->its->volume_high, 0, "\xC2\xB5L");
    if (u->p.lid) pk_format(words, sizeof words, "%d \xC2\xB0""C", u->p.lid);
    else pk_copy(words, sizeof words, "off");
    if (pk_field(u, pk_rect_of(608, y, 176, 66), "Lid", has_lid(u) ? words : "it has none", !has_lid(u)))
        pk_pad_number(u, V_LID, "The lid. 0 is off", u->p.lid, 0, (double)u->its->lid_high, 0, "\xC2\xB0""C");
}

static void graph(pk_ui *u, const pk_protocol *p, pk_rect r, pk_graph_look *how, bool moves)
{
    pk_graph gr = pk_graph_of(p, r, how->least_w);
    static float speed;
    if (moves) pk_scroll(u, r, gr.wide, &u->graph_x, &speed, true);
    how->move = moves ? u->graph_x : 0;
    pk_rect was = pk_clip(&u->g, r);
    pk_graph_draw(&u->g, p, r, how);
    u->g.clip = was;
}

static void show(pk_ui *u)
{
    char words[PK_WORDS], span[24], when[60];
    pk_say why;
    if (bar(u, u->p.name)) { back(u); return; }
    pk_graph_look look = { .least_w = 62, .stage = -1, .step = -1, .along = -1, .words = true };
    graph(u, &u->p, pk_rect_of(16, 68, W - 32, 262), &look, true);
    pk_verdict v = pk_protocol_check(&u->p, u->its, &why);
    double s = pk_protocol_seconds(&u->p, u->its, u->m->how.heard ? u->m->how.zone[0] : 25) + (u->p.lid ? 60 : 0);
    pk_span(span, sizeof span, s);
    ready_at(u, when, sizeof when, s);
    pk_format(words, sizeof words, "%s%s%s", span, when[0] ? ", " : "", when);
    if (when[0] && !pk_machine_on(u->m)) pk_format(words + strlen(words), sizeof words - strlen(words), " if it starts now");
    text(u, PK_BODY, 24, 372, PK_TEXT, words);
    if (v != PK_FINE) fit(u, PK_SMALL, 24, 402, W - 48, v == PK_NOT ? PK_RED : PK_AMBER, why.words);
    values_of_this_run(u, 420);
    bool free = u->m->state == PK_IDLE || u->m->state == PK_DONE;
    if (pk_button(u, pk_rect_of(16, 508, 330, 76), free ? "Start" : "It is at work", PK_STRONG, !free || v == PK_NOT)) {
        if (pk_machine_run(u->m, &u->p, u->called, "here", &why)) {
            pk_library_used(u->lib, u->was, u->m->now);
            go(u, PK_HOME);
            go(u, PK_LIVE);
        } else pk_ui_say(u, why.words);
        return;
    }
    if (pk_button(u, pk_rect_of(362, 508, 130, 76), "Change", PK_PLAIN, false)) {
        pk_library_open(u->lib, u->was, &u->p, &why);      // (what was set for this run only isn't part of it)
        u->before = u->p;
        u->named = true;
        u->stage = u->p.n > 1 ? 1 : 0;
        u->step = 0;
        go(u, PK_EDIT);
        return;
    }
    if (pk_button(u, pk_rect_of(508, 508, 118, 76), "Copy", PK_PLAIN, false)) {
        char name[PK_NAME];
        pk_library_free_name(u->lib, name, sizeof name, u->p.name);
        pk_copy(u->p.name, sizeof u->p.name, name);
        if (pk_library_keep(u->lib, &u->p, NULL, &why)) {
            pk_format(words, sizeof words, "Kept as %s.", name);
            pk_copy(u->was, sizeof u->was, name);
            pk_copy(u->called, sizeof u->called, name);
            pk_ui_say(u, words);
        } else { pk_copy(u->p.name, sizeof u->p.name, u->was); pk_ui_say(u, why.words); }   // the copy wasn't kept: this page is the original again, not the phantom name
        return;
    }
    if (pk_hold_button(u, pk_rect_of(642, 508, 142, 76), "Delete", PK_STOP_STYLE)) {
        if (pk_library_forget(u->lib, u->was)) {           // (only say it is gone if it really went)
            pk_format(words, sizeof words, "%s is gone.", u->was);
            back(u);
            pk_ui_say(u, words);
        } else { pk_format(words, sizeof words, "%s couldn't be deleted.", u->was); pk_ui_say(u, words); }
    }
}

// ---- writing one ----

static bool keep(pk_ui *u)
{
    pk_say why;
    if (!pk_library_keep(u->lib, &u->p, u->was[0] ? u->was : NULL, &why)) { pk_ui_say(u, why.words); return false; }
    pk_copy(u->was, sizeof u->was, u->p.name);
    pk_copy(u->called, sizeof u->called, u->p.name);
    u->before = u->p;
    if (u->backs && u->back[u->backs - 1] == PK_SHOW) back(u);
    else { back(u); go(u, PK_SHOW); }
    pk_ui_say(u, "Kept.");
    return true;
}

static void add_step(pk_ui *u)
{
    pk_stage *g = &u->p.stage[u->stage];
    if (g->n >= PK_STEPS) { pk_ui_say(u, "8 steps are the most a stage can have."); return; }
    memmove(&g->step[u->step + 2], &g->step[u->step + 1], sizeof *g->step * (size_t)(g->n - u->step - 1));
    g->step[u->step + 1] = g->step[u->step];
    if (g->step[u->step + 1].hold == PK_FOREVER) g->step[u->step + 1].hold = 30;
    g->n++;
    u->step++;
}

static void add_stage(pk_ui *u)
{
    pk_protocol *p = &u->p;
    if (p->n >= PK_STAGES) { pk_ui_say(u, "16 stages are the most a protocol can have."); return; }
    pk_step s = p->stage[u->stage].step[u->step];
    if (s.hold == PK_FOREVER) s.hold = 30;
    s.more_temp = s.more_hold = 0;
    memmove(&p->stage[u->stage + 2], &p->stage[u->stage + 1], sizeof *p->stage * (size_t)(p->n - u->stage - 1));
    p->stage[u->stage + 1] = (pk_stage){ 1, 1, { s } };
    p->n++;
    u->stage++;
    u->step = 0;
}

static void drop_step(pk_ui *u)
{
    pk_protocol *p = &u->p;
    pk_stage *g = &p->stage[u->stage];
    if (g->n > 1) {
        memmove(&g->step[u->step], &g->step[u->step + 1], sizeof *g->step * (size_t)(g->n - u->step - 1));
        g->n--;
        if (u->step >= g->n) u->step = g->n - 1;
    } else if (p->n > 1) {
        memmove(g, g + 1, sizeof *g * (size_t)(p->n - u->stage - 1));
        p->n--;
        if (u->stage >= p->n) u->stage = p->n - 1;
        u->step = 0;
    } else pk_ui_say(u, "It needs one step at least.");
}

static void more_words(const pk_step *s, char *out, size_t size)
{
    size_t n = 0;
    out[0] = 0;
    if (s->more_temp) n = (size_t)pk_format(out, size, "%+.2g \xC2\xB0""C", s->more_temp / 100.0);
    if (s->more_hold) n += (size_t)pk_format(out + n, size - n, "%s%+d s", n ? ", " : "", s->more_hold);
    if (!n) pk_copy(out, size, "the same");
    else if (s->from > 2) pk_format(out + n, size - n, ", from %d", s->from);
}

static void zone_words(const pk_step *s, int zones, char *out, size_t size)
{
    char t[12];
    size_t n = 0;
    bool same = true;
    for (int z = 1; z < zones; z++) same = same && s->temp[z] == s->temp[0];
    if (same) { pk_copy(out, size, "the same"); return; }
    for (int z = 0; z < zones; z++) { pk_temp_words(t, sizeof t, (float)s->temp[z] / 10); n += (size_t)pk_format(out + n, size - n, "%s%s", z ? " / " : "", t); }
}

static bool changed(const pk_ui *u) { return memcmp(&u->p, &u->before, sizeof u->p) != 0; }

static void edit(pk_ui *u)
{
    char words[PK_WORDS];
    pk_say why;
    pk_format(words, sizeof words, "%s", u->p.name);
    if (bar(u, words)) {
        if (changed(u)) pk_pad_ask(u, Q_CHANGED, "Keep the changes?", "The protocol isn't as it was.", "Keep them", "Throw away");
        else back(u);
        return;
    }
    u->stage = pk_clampi(u->stage, 0, u->p.n - 1);
    u->step = pk_clampi(u->step, 0, u->p.stage[u->stage].n - 1);
    pk_step *s = &u->p.stage[u->stage].step[u->step];
    pk_rect in = pk_rect_of(16, 66, W - 32, 222);
    pk_graph gr = pk_graph_of(&u->p, in, 78);
    pk_graph_look look = { .least_w = 78, .stage = u->stage, .step = u->step, .along = -1, .words = true };
    graph(u, &u->p, in, &look, true);
    pk_rect was = pk_clip(&u->g, in);
    for (int i = 0; i < u->p.n; i++)
        for (int j = 0; j < u->p.stage[i].n; j++) {
            pk_format(words, sizeof words, "Step %d.%d", i + 1, j + 1);
            if (!pk_tap(u, pk_graph_step(&gr, &u->p, i, j, u->graph_x), words, false, NULL)) continue;
            if (i == u->stage && j == u->step) pk_pad_number(u, V_TEMP, "Temperature", s->temp[u->its->zones / 2] / 10.0, (double)u->its->coldest, (double)u->its->hottest, 1, "\xC2\xB0""C");
            u->stage = i;
            u->step = j;
        }
    u->g.clip = was;

    char t[24];
    pk_temp_words(t, sizeof t, (float)s->temp[u->its->zones / 2] / 10);
    pk_format(words, sizeof words, "%s \xC2\xB0""C", t);
    int y = 304, w = 249;
    if (pk_field(u, pk_rect_of(16, y, w, 62), "Temperature", words, false))
        pk_pad_number(u, V_TEMP, "Temperature", s->temp[u->its->zones / 2] / 10.0, (double)u->its->coldest, (double)u->its->hottest, 1, "\xC2\xB0""C");
    if (s->hold == PK_FOREVER) pk_copy(words, sizeof words, "until you stop it");
    else pk_count_words(words, sizeof words, s->hold);
    if (pk_field(u, pk_rect_of(16 + w + 10, y, w, 62), "Time", words, false)) pk_pad_time(u, V_TIME, "How long", s->hold, true);
    pk_format(words, sizeof words, "%d", u->p.stage[u->stage].repeat);
    if (pk_field(u, pk_rect_of(16 + 2 * (w + 10), y, w, 62), "Cycles of this stage", words, false))
        pk_pad_number(u, V_CYCLES, "How many times this stage", u->p.stage[u->stage].repeat, 1, u->its->cycles_most, 0, "");
    y += 70;
    more_words(s, words, sizeof words);
    if (pk_field(u, pk_rect_of(16, y, w, 62), "From cycle to cycle", words, u->p.stage[u->stage].repeat < 2)) u->sheet = PK_MORE_SHEET;
    zone_words(s, u->its->zones, words, sizeof words);
    if (pk_field(u, pk_rect_of(16 + w + 10, y, w, 62), "Zones", words, u->its->zones < 2)) u->sheet = PK_ZONES_SHEET;
    pk_format(words, sizeof words, s->rate == 100 ? "as fast as it can" : "%d %%", s->rate);
    if (pk_field(u, pk_rect_of(16 + 2 * (w + 10), y, w, 62), "Speed", words, false)) pk_pad_number(u, V_SPEED, "Speed on the way there", s->rate, 1, 100, 0, "%");
    y += 70;
    if (pk_field(u, pk_rect_of(16, y, 282, 62), "Name", u->p.name, false)) pk_pad_words(u, V_NAME, "What is it called?", u->named ? u->p.name : "");
    if (pk_field(u, pk_rect_of(308, y, 208, 62), "Folder", u->p.folder[0] ? u->p.folder : "\xE2\x80\x93", false)) pk_pad_words(u, V_FOLDER, "Which folder?", u->p.folder);
    pk_format(words, sizeof words, "%d \xC2\xB5L", u->p.volume);
    if (pk_field(u, pk_rect_of(526, y, 124, 62), "Volume", words, false)) pk_pad_number(u, V_VOLUME, "Volume in each well", u->p.volume, u->its->volume_low, u->its->volume_high, 0, "\xC2\xB5L");
    if (u->p.lid) pk_format(words, sizeof words, "%d \xC2\xB0""C", u->p.lid);
    else pk_copy(words, sizeof words, "off");
    if (pk_field(u, pk_rect_of(660, y, 124, 62), "Lid", has_lid(u) ? words : "none", !has_lid(u))) pk_pad_number(u, V_LID, "The lid. 0 is off", u->p.lid, 0, (double)u->its->lid_high, 0, "\xC2\xB0""C");

    pk_verdict v = pk_protocol_check(&u->p, u->its, &why);
    if (v != PK_FINE) fit(u, PK_TINY, 24, 526, W - 48, v == PK_NOT ? PK_RED : PK_AMBER, why.words);
    else { pk_span(t, sizeof t, pk_protocol_seconds(&u->p, u->its, 25)); pk_format(words, sizeof words, "It takes about %s.", t); text(u, PK_TINY, 24, 526, PK_FAINT, words); }
    if (pk_button(u, pk_rect_of(16, 536, 140, 56), "+ Step", PK_PLAIN, false)) add_step(u);
    if (pk_button(u, pk_rect_of(166, 536, 140, 56), "+ Stage", PK_PLAIN, false)) add_stage(u);
    if (pk_button(u, pk_rect_of(316, 536, 170, 56), "Delete step", PK_PLAIN, u->p.n == 1 && u->p.stage[0].n == 1)) drop_step(u);
    if (pk_button(u, pk_rect_of(596, 536, 188, 56), "Keep", PK_STRONG, v == PK_NOT)) {
        if (u->named) keep(u);
        else pk_pad_words(u, V_NAME_AND_KEEP, "What is it called?", "");
    }
}

static void sheet(pk_ui *u)
{
    char words[PK_WORDS], name[24], t[12];
    pk_step *s = &u->p.stage[u->stage].step[u->step];
    pk_rect box = pk_rect_of(90, 120, 620, 360);
    pk_card(&u->g, box, PK_TEAL, 130);
    if (u->sheet == PK_MORE_SHEET) {
        text(u, PK_TITLE, box.x + 28, box.y + 52, PK_TEXT, "From cycle to cycle");
        pk_text_lines(&u->g, PK_BODY, pk_rect_of(box.x + 28, box.y + 72, box.w - 56, 70), 28, PK_LEFT, PK_DIM,
                      "Each time around, this step gets a little warmer or cooler, or longer. For a touchdown: \xE2\x80\x93" "1 \xC2\xB0""C.");
        pk_format(words, sizeof words, "%+.2f \xC2\xB0""C", s->more_temp / 100.0);
        if (pk_field(u, pk_rect_of(box.x + 24, box.y + 156, 184, 68), "Temperature, each time", s->more_temp ? words : "the same", false)) pk_pad_number(u, V_MORE_TEMP, "Warmer (or cooler) each cycle", s->more_temp / 100.0, -20, 20, 2, "\xC2\xB0""C");
        pk_format(words, sizeof words, "%+d s", s->more_hold);
        if (pk_field(u, pk_rect_of(box.x + 218, box.y + 156, 184, 68), "Time, each time", s->more_hold ? words : "the same", false)) pk_pad_number(u, V_MORE_TIME, "Longer (or shorter) each cycle", s->more_hold, -600, 600, 0, "s");
        pk_format(words, sizeof words, "cycle %d", s->from);
        if (pk_field(u, pk_rect_of(box.x + 412, box.y + 156, 184, 68), "The first time in", words, false)) pk_pad_number(u, V_FROM, "The first cycle that is different", s->from, 2, u->its->cycles_most, 0, "");
        if (pk_button(u, pk_rect_of(box.x + 24, box.y + 268, 260, 68), "The same each time", PK_PLAIN, false)) { s->more_temp = s->more_hold = 0; s->from = 2; u->sheet = PK_NO_SHEET; }
    } else {
        text(u, PK_TITLE, box.x + 28, box.y + 52, PK_TEXT, "Zones of the block");
        pk_format(words, sizeof words, "Two side by side may be %.0f \xC2\xB0""C apart.", (double)u->its->apart_most);
        text(u, PK_BODY, box.x + 28, box.y + 92, PK_DIM, words);
        int n = u->its->zones, w = (box.w - 48 - (n - 1) * 10) / n;
        for (int z = 0; z < n; z++) {
            int a = z * u->its->columns / n + 1, b = (z + 1) * u->its->columns / n;
            pk_format(name, sizeof name, "Columns %d to %d", a, b);
            pk_temp_words(t, sizeof t, (float)s->temp[z] / 10);
            pk_format(words, sizeof words, "%s \xC2\xB0""C", t);
            pk_rect r = pk_rect_of(box.x + 24 + z * (w + 10), box.y + 150, w, 74);
            if (pk_field(u, r, name, words, false)) pk_pad_number(u, V_ZONE + z, name, s->temp[z] / 10.0, (double)u->its->coldest, (double)u->its->hottest, 1, "\xC2\xB0""C");
            pk_line(&u->g, (float)r.x + 14, (float)r.y - 12, (float)(r.x + r.w - 14), (float)r.y - 12, 5, pk_warmth((float)s->temp[z] / 10), 255);
        }
        if (pk_button(u, pk_rect_of(box.x + 24, box.y + 268, 260, 68), "The same everywhere", PK_PLAIN, false)) {
            for (int z = 0; z < n; z++) s->temp[z] = s->temp[n / 2];
            u->sheet = PK_NO_SHEET;
        }
    }
    if (pk_button(u, pk_rect_of(box.x + box.w - 204, box.y + 268, 180, 68), "OK", PK_STRONG, false)) u->sheet = PK_NO_SHEET;
}

// ---- what runs ----

static void cycle_dots(pk_ui *u, int x, int y, int wide, int n, int done)
{
    int rows = n > 66 ? 3 : n > 33 ? 2 : 1, each = (n + rows - 1) / rows;
    float pitch = pk_clamp((float)wide / (float)each, 4, 20), r = pk_clamp(pitch * 0.26f, 1.6f, 4.2f);
    for (int i = 0; i < n; i++) {
        float px = (float)x + pitch * ((float)(i % each) + 0.5f), py = (float)y + (float)(i / each) * (pitch + 3);
        if (i < done) pk_dot(&u->g, px, py, r, PK_MINT, 0.95f, 0.8f);
        else if (i == done) pk_dot(&u->g, px, py, r + 0.8f, PK_AMBER, 0.65f + 0.35f * roundf(sinf((float)fmod(u->t, 100) * 4) * 2) / 2, 1.1f);
        else pk_dot(&u->g, px, py, r, PK_FAINT, 0.65f, 0);
    }
}

static void big_temp(pk_ui *u, int x, int y, bool lid)
{
    const pk_how *h = &u->m->how;
    char words[24];
    int zones = u->its->zones;
    bool differ = false;
    for (int z = 1; z < zones; z++) differ = differ || pk_abs((h->on ? h->zone_to[z] - h->zone_to[0] : 0)) > 0.4f;
    if (!h->heard) { text(u, PK_HUGE, x, y, PK_FAINT, "\xE2\x80\x93"); return; }
    if (differ && !lid) {
        for (int z = 0; z < zones; z++) {
            pk_format(words, sizeof words, "%.1f", (double)h->zone[z]);
            text(u, PK_BIG, x + z * 108, y - 14, pk_mix(pk_warmth(h->zone[z]), PK_TEXT, 0.35f), words);
        }
        return;
    }
    float t = lid ? h->lid : h->zone[zones / 2];
    pk_format(words, sizeof words, lid ? "%.0f" : "%.1f", (double)(t < 0 ? 0 : t));
    int w = pk_text(&u->g, PK_HUGE, x - 5, y, PK_LEFT, pk_mix(pk_warmth(t), PK_TEXT, 0.35f), words);
    text(u, PK_TITLE, x + w + 4, y - 48, PK_DIM, "\xC2\xB0""C");
}

static void message(pk_ui *u, uint32_t c, const char *title, const char *words, const char *under)
{
    pk_rect r = pk_rect_of(16, 72, W - 32, 400);
    pk_box(&u->g, r, &(pk_look){ .round = 26, .fill = pk_mix(0, c, 0.09f), .fill_a = 240, .edge = c, .edge_a = 170, .edge_w = 16, .glow = c, .glow_a = 80, .glow_w = 18 });
    pk_dot(&u->g, (float)r.x + 54, (float)r.y + 62, 12, c, 0.75f + 0.25f * roundf(sinf((float)fmod(u->t, 100) * 3) * 3) / 3, 1.2f);
    text(u, PK_TITLE, r.x + 88, r.y + 73, PK_TEXT, title);
    int n = pk_text_lines(&u->g, PK_BODY, pk_rect_of(r.x + 42, r.y + 120, r.w - 84, 120), 32, PK_LEFT, PK_TEXT, words);
    pk_text_lines(&u->g, PK_BODY, pk_rect_of(r.x + 42, r.y + 140 + n * 32, r.w - 84, 120), 30, PK_LEFT, PK_DIM, under);
}

static void live(pk_ui *u)
{
    pk_machine *m = u->m;
    const pk_how *h = &m->how;
    char words[PK_WORDS], a[48], b[48];
    pk_say why;
    if (bar(u, m->state == PK_IDLE ? "" : m->state == PK_HOLDS ? "Holding a temperature" : m->state == PK_BROKEN ? u->set->name : m->called)) { go(u, PK_HOME); return; }
    if (m->state == PK_IDLE) { go(u, PK_HOME); return; }
    if (m->state == PK_BROKEN) {
        pk_format(words, sizeof words, "Everything is off. The block is at %.0f \xC2\xB0""C. If it comes again, don't use it before somebody has looked inside.",
                  (double)h->zone[0]);
        message(u, PK_RED, "Something is wrong", m->trouble.words, h->not_off ? "It may still be at work, and hot." : h->heard ? words : "Everything is off.");
        if (pk_hold_button(u, pk_rect_of(236, 496, 328, 80), "I have seen it", PK_STOP_STYLE) && pk_machine_seen(m, &why)) go(u, PK_HOME);
        return;
    }
    if (m->state == PK_CUT && m->cut_looks) {
        pk_format(words, sizeof words, "%s", h->note.words[0] ? h->note.words : "The instrument is being asked whether the run went on without it.");
        message(u, PK_AMBER, "One moment", m->trouble.words, words);
        if (pk_hold_button(u, pk_rect_of(280, 496, 240, 80), "End it", PK_STOP_STYLE) && pk_machine_answer(m, false, "here", &why)) go(u, PK_HOME);
        return;
    }
    if (m->state == PK_CUT) {
        pk_format(words, sizeof words, "The block is at %.0f \xC2\xB0""C now. Whether what is in there is still good, only you can say.", (double)h->zone[0]);
        message(u, PK_AMBER, "It waits for you", m->trouble.words, words);
        if (pk_button(u, pk_rect_of(120, 496, 300, 80), "Go on from there", PK_STRONG, false) && !pk_machine_answer(m, true, "here", &why)) pk_ui_say(u, why.words);
        if (pk_hold_button(u, pk_rect_of(440, 496, 240, 80), "End it", PK_STOP_STYLE) && pk_machine_answer(m, false, "here", &why)) go(u, PK_HOME);
        return;
    }

    const pk_stage *g = pk_machine_stage(m);
    const pk_step *s = g && h->at.step < g->n ? &g->step[h->at.step] : NULL;
    pk_card(&u->g, pk_rect_of(16, 68, 436, 292), PK_TEAL, 44);
    plate(u, pk_rect_of(28, 76, 412, 276), false);

    int x = 472;
    const char *what = s ? pk_step_called(&m->p, h->at.stage, h->at.step) : "";
    uint32_t c = PK_MINT;
    pk_temp_words(b, sizeof b, h->zone_to[u->its->zones / 2]);
    if (m->state == PK_DONE && m->early) { pk_copy(a, sizeof a, "It stopped early"); c = PK_AMBER; }
    else if (m->state == PK_KEEPS || m->state == PK_DONE) pk_copy(a, sizeof a, "Ready");
    else if (h->paused) { pk_copy(a, sizeof a, "Paused"); c = PK_AMBER; }
    else if (h->phase == PK_LID) { pk_copy(a, sizeof a, "The lid warms up"); c = PK_AMBER; }
    else if (h->phase == PK_WAIT && m->state == PK_RUNS) { pk_copy(a, sizeof a, "It waits for you"); c = PK_AMBER; }
    else if (*what) pk_copy(a, sizeof a, what);
    else if (m->state == PK_HOLDS) pk_format(a, sizeof a, h->phase == PK_RAMP ? "To %s \xC2\xB0""C" : "Hold", b);
    else pk_format(a, sizeof a, "Step %d", h->at.step + 1);
    text(u, PK_TITLE, x, 100, c, a);
    bool lid = m->state != PK_DONE && h->phase == PK_LID && !h->paused;
    big_temp(u, x, 204, lid);

    words[0] = 0;
    float part = -1;
    if (m->state == PK_KEEPS) pk_format(words, sizeof words, "kept at %s \xC2\xB0""C", b);
    else if (m->state == PK_DONE) pk_copy(words, sizeof words, h->other ? "It is at something else now." : "Everything is off.");
    else if (lid) pk_format(words, sizeof words, "on the way to %d \xC2\xB0""C", m->p.lid);
    else if (h->paused) pk_format(words, sizeof words, "It stays at %s \xC2\xB0""C.", b);
    else if (h->phase == PK_RAMP) pk_format(words, sizeof words, "on the way to %s \xC2\xB0""C", b);
    else if (h->phase == PK_HOLD && s) {
        pk_count_words(a, sizeof a, h->step_left);
        pk_format(words, sizeof words, "%s left here", a);
        int32_t all = pk_hold_at(s, h->at.cycle);
        part = all > 0 ? 1 - (float)h->step_left / (float)all : 1;
    } else if (m->state == PK_HOLDS) { pk_span(a, sizeof a, h->ran); pk_format(words, sizeof words, "for %s now", a); }
    text(u, PK_BODY, x, 240, PK_TEXT, words);
    if (part >= 0) {
        pk_line(&u->g, (float)x + 3, 258, (float)x + 300, 258, 5, PK_FAINT, 110);
        pk_line(&u->g, (float)x + 3, 258, (float)x + 3 + 297 * roundf(pk_clamp(part, 0, 1) * 297) / 297, 258, 5, PK_MINT, 255);
    }
    if (g && g->repeat > 1 && m->state == PK_RUNS) {
        pk_format(words, sizeof words, "Cycle %d of %d", h->at.cycle + 1, g->repeat);
        text(u, PK_BOLD, x, 298, PK_TEXT, words);
        cycle_dots(u, x, 320, 308, g->repeat, h->at.cycle);
    } else if (h->lid_on || lid) {
        if (lid) pk_format(words, sizeof words, "The block waits at %.0f \xC2\xB0""C.", (double)h->zone[0]);
        else pk_format(words, sizeof words, "Lid %.0f \xC2\xB0""C", (double)h->lid);
        text(u, PK_BODY, x, 298, PK_DIM, words);
    }

    pk_rect low = pk_rect_of(16, 374, W - 32, 114);
    words[0] = 0;
    if (h->slow && m->state != PK_KEEPS) pk_copy(words, sizeof words, "It takes long to get there. Are its air vents free?");
    else if (h->slow) pk_format(words, sizeof words, "It can't get to %s \xC2\xB0""C. Are its air vents free?", b);
    else if (m->cannot_keep) pk_copy(words, sizeof words, "The disk is full or broken: a power cut would end this run.");
    else if (m->state == PK_DONE && m->early) { pk_format(words, sizeof words, "%s.", m->end); if (words[0] >= 'a' && words[0] <= 'z') words[0] = (char)(words[0] - 32); }
    else if (h->note.words[0]) pk_copy(words, sizeof words, h->note.words);
    else pk_copy(words, sizeof words, m->since_cut.words);
    if (m->state == PK_HOLDS) {
        if (words[0]) fit(u, PK_BODY, 32, 466, W - 64, PK_AMBER, words);
        pk_card(&u->g, pk_rect_of(16, 374, W - 32, 56), PK_TEAL, 30);
        pk_at_words(b, sizeof b, m->began, m->now);
        if (pk_clock_set(m->began)) { pk_format(words, sizeof words, "It began %s, and goes on until %s.", b, s && s->hold != PK_FOREVER ? "its time is up" : "you stop it"); fit(u, PK_BODY, 36, 410, W - 72, PK_DIM, words); }
        if (s && s->hold != PK_FOREVER) { pk_span(a, sizeof a, h->left); pk_format(words, sizeof words, "%s left", a); text(u, PK_TITLE, 24, 552, PK_TEXT, words); }
        // Puck can pause a hold; let the screen take it off pause too
        if (h->paused && pk_button(u, pk_rect_of(236, 508, 130, 76), "Go on", PK_STRONG, false) && !pk_machine_pause(m, false, "here", &why)) pk_ui_say(u, why.words);
        if (pk_button(u, pk_rect_of(376, 508, 190, 76), "Change", PK_PLAIN, false)) { u->hold_temp = h->zone_to[0]; u->hold_lid = m->p.lid; u->hold_for = s ? s->hold : PK_FOREVER; go(u, PK_HOLD_PAGE); return; }   // carry the hold's own duration, not a stale one
        if (pk_hold_button(u, pk_rect_of(582, 508, 202, 76), "Stop", PK_STOP_STYLE)) { if (pk_machine_stop(m, "here", &why)) go(u, PK_HOME); else pk_ui_say(u, why.words); }
        return;
    }
    float along = -1;
    if (s && m->state == PK_RUNS) along = h->phase == PK_RAMP || h->phase == PK_LID ? 0.25f : part >= 0 ? 0.5f + roundf(part * 60) / 120 : 0.75f;
    pk_graph_look look = { .least_w = 20, .stage = m->state == PK_RUNS ? h->at.stage : -1, .step = h->at.step, .along = along, .done_before = 1, .words = false };
    graph(u, &m->p, low, &look, false);

    int lines = words[0] ? notice(u, 24, 516, m->state == PK_RUNS ? 330 : 440, words) : 0;
    if (m->state == PK_KEEPS || m->state == PK_DONE) {
        pk_when_words(b, sizeof b, m->ended, m->now);
        pk_format(words, sizeof words, "since %s", b);
        if (pk_clock_set(m->ended)) text(u, PK_TITLE, 24, lines > 1 ? 564 : 556, PK_TEXT, words);
        if (m->state == PK_DONE) { if (pk_button(u, pk_rect_of(520, 508, 264, 76), "OK", PK_STRONG, false) && pk_machine_seen(m, &why)) go(u, PK_HOME); }
        else if (pk_hold_button(u, pk_rect_of(480, 508, 304, 76), "Take them out", PK_STRONG)) { if (pk_machine_stop(m, "here", &why)) go(u, PK_HOME); else pk_ui_say(u, why.words); }
        return;
    }
    pk_span(a, sizeof a, h->left);
    pk_format(words, sizeof words, "%s left", a);
    int ty = lines > 1 ? 557 : lines ? 550 : 538;
    if (h->phase == PK_WAIT) pk_copy(words, sizeof words, "Until you say so");
    text(u, PK_TITLE, 24, ty, PK_TEXT, words);
    if (h->phase != PK_WAIT) { ready_at(u, words, sizeof words, h->left); text(u, PK_BODY, 24, ty + (lines > 1 ? 29 : 32), PK_DIM, words); }
    if (h->phase == PK_WAIT) {
        if (pk_button(u, pk_rect_of(362, 508, 204, 76), "Go on", PK_STRONG, false) && !pk_machine_next(m, "here", &why)) pk_ui_say(u, why.words);
    } else {
        if (pk_button(u, pk_rect_of(362, 508, 124, 76), h->paused ? "Go on" : "Pause", h->paused ? PK_STRONG : PK_PLAIN, false) && !pk_machine_pause(m, !h->paused, "here", &why)) pk_ui_say(u, why.words);
        if (pk_hold_button(u, pk_rect_of(498, 508, 124, 76), "Skip", PK_PLAIN) && !pk_machine_next(m, "here", &why)) pk_ui_say(u, why.words);   // held, not a short touch: it can't be undone
    }
    if (pk_hold_button(u, pk_rect_of(634, 508, 150, 76), "Stop", PK_STOP_STYLE)) { if (pk_machine_stop(m, "here", &why)) go(u, PK_HOME); else pk_ui_say(u, why.words); }
}

// ---- one temperature ----

static void hold_page(pk_ui *u)
{
    static const int QUICK[] = { 4, 16, 37, 42, 65, 95 };
    char words[60], t[12];
    pk_say why;
    bool on = u->m->state == PK_HOLDS;
    if (bar(u, "Hold a temperature")) { back(u); return; }
    pk_rect r = pk_rect_of(16, 72, W - 32, 190);
    pk_card(&u->g, r, PK_TEAL, 50);
    pk_temp_words(t, sizeof t, u->hold_temp);
    int w = pk_text(&u->g, PK_HUGE, r.x + 34, r.y + 132, PK_LEFT, pk_mix(pk_warmth(u->hold_temp), PK_TEXT, 0.35f), t);
    text(u, PK_TITLE, r.x + 46 + w, r.y + 82, PK_DIM, "\xC2\xB0""C");
    if (pk_button(u, pk_rect_of(r.x + r.w - 340, r.y + 60, 72, 72), "\xE2\x80\x93", PK_PLAIN, u->hold_temp <= u->its->coldest)) u->hold_temp = fmaxf(u->its->coldest, u->hold_temp - 1);
    if (pk_button(u, pk_rect_of(r.x + r.w - 258, r.y + 60, 72, 72), "+", PK_PLAIN, u->hold_temp >= u->its->hottest)) u->hold_temp = fminf(u->its->hottest, u->hold_temp + 1);
    if (pk_button(u, pk_rect_of(r.x + r.w - 176, r.y + 60, 150, 72), "Type it", PK_PLAIN, false)) pk_pad_number(u, V_HOLD_TEMP, "Hold at", (double)u->hold_temp, (double)u->its->coldest, (double)u->its->hottest, 1, "\xC2\xB0""C");
    int n = sizeof QUICK / sizeof *QUICK, qw = (W - 32 - (n - 1) * 10) / n;
    for (int i = 0; i < n; i++) {
        pk_format(words, sizeof words, "%d \xC2\xB0""C", QUICK[i]);
        pk_rect q = pk_rect_of(16 + i * (qw + 10), 278, qw, 72);
        if (pk_button(u, q, words, PK_PLAIN, (float)QUICK[i] < u->its->coldest || (float)QUICK[i] > u->its->hottest)) u->hold_temp = (float)QUICK[i];
        pk_line(&u->g, (float)(q.x + 34), (float)(q.y + q.h - 12), (float)(q.x + q.w - 34), (float)(q.y + q.h - 12), 3, pk_warmth((float)QUICK[i]), 255);
    }
    if (u->hold_for == PK_FOREVER) pk_copy(words, sizeof words, "until you stop it");
    else pk_count_words(words, sizeof words, u->hold_for);
    if (pk_field(u, pk_rect_of(16, 372, 379, 74), "How long", words, false)) pk_pad_time(u, V_HOLD_TIME, "How long", u->hold_for, true);
    if (u->hold_lid) pk_format(words, sizeof words, "%d \xC2\xB0""C", u->hold_lid);
    else pk_copy(words, sizeof words, "off");
    if (pk_field(u, pk_rect_of(405, 372, 379, 74), "Lid", has_lid(u) ? words : "it has none", !has_lid(u))) pk_pad_number(u, V_HOLD_LID, "The lid. 0 is off", u->hold_lid, 0, (double)u->its->lid_high, 0, "\xC2\xB0""C");
    if (pk_button(u, pk_rect_of(236, 490, 328, 84), on ? "Change it" : "Start", PK_STRONG, false)) {
        if (pk_machine_hold(u->m, u->hold_temp, u->hold_lid, u->hold_for, "here", &why)) { go(u, PK_HOME); go(u, PK_LIVE); }
        else pk_ui_say(u, why.words);
    }
}

// ---- what has run ----

static void history(pk_ui *u)
{
    char words[PK_WORDS], when[40], span[24];
    if (u->records < 0) u->records = pk_records(u->files, u->record, 6, u->first_record, &u->records_all);
    if (bar(u, "Runs")) { back(u); return; }
    if (!u->records) text(u, PK_BODY, 40, 130, PK_DIM, "Nothing has run on it yet.");
    for (int i = 0; i < u->records; i++) {
        const pk_record *k = &u->record[i];
        pk_rect r = pk_rect_of(16, 70 + i * 74, W - 32, 66);
        pk_format(words, sizeof words, "Run %d", u->first_record + i + 1);
        bool pressed, tapped = pk_tap(u, r, words, false, &pressed), good = !strcmp(k->end, "finished");
        pk_box(&u->g, r, &(pk_look){ .round = 18, .fill = PK_TEAL, .fill_a = pressed ? 60 : 9, .edge = PK_TEAL, .edge_a = pressed ? 200 : 46, .edge_w = 11 });
        pk_dot(&u->g, (float)r.x + 24, (float)r.y + 33, 5, good ? PK_TEAL : PK_AMBER, 1, 1);
        fit(u, PK_BOLD, r.x + 46, r.y + 29, 430, PK_TEXT, k->called);
        fit(u, PK_SMALL, r.x + 46, r.y + 54, 430, PK_DIM, good && strcmp(k->called, k->protocol) ? k->protocol : k->end);
        pk_when_words(when, sizeof when, k->began, u->m->now);
        pk_text(&u->g, PK_BODY, r.x + r.w - 24, r.y + 29, PK_RIGHT, PK_DIM, pk_clock_set(k->began) ? when : "");
        pk_span(span, sizeof span, k->ended - k->began);
        pk_text(&u->g, PK_SMALL, r.x + r.w - 24, r.y + 54, PK_RIGHT, PK_FAINT, k->ended > k->began ? span : "");
        if (tapped && u->files->read(u->files, k->file, u->record_text, sizeof u->record_text) >= 0) { u->open_record = i; go(u, PK_ONE_RUN); return; }
    }
    int most = u->records_all < 60 ? u->records_all : 60;
    if (pk_button(u, pk_rect_of(16, 522, 180, 62), "Newer", PK_PLAIN, u->first_record == 0)) { u->first_record -= 6; u->records = -1; }
    if (pk_button(u, pk_rect_of(210, 522, 180, 62), "Older", PK_PLAIN, u->first_record + 6 >= most)) { u->first_record += 6; u->records = -1; }
    pk_format(words, sizeof words, "%d in all", u->records_all);
    pk_text(&u->g, PK_SMALL, W - 28, 560, PK_RIGHT, PK_FAINT, u->records_all ? words : "");
}

static void one_run(pk_ui *u)
{
    const pk_record *k = &u->record[u->open_record];
    char words[PK_WORDS], a[40], b[40];
    if (bar(u, k->called)) { back(u); return; }
    pk_card(&u->g, pk_rect_of(16, 72, W - 32, 512), PK_TEAL, 50);
    pk_when_words(a, sizeof a, k->began, u->m->now);
    pk_when_words(b, sizeof b, k->ended, u->m->now);
    text(u, PK_SMALL, 44, 112, PK_DIM, "Protocol"); fit(u, PK_BODY, 170, 112, 580, PK_TEXT, k->protocol);
    pk_format(words, sizeof words, "%s to %s", a, b);
    text(u, PK_SMALL, 44, 146, PK_DIM, "When"); text(u, PK_BODY, 170, 146, PK_TEXT, pk_clock_set(k->began) ? words : "not known: the clock wasn't set");
    text(u, PK_SMALL, 44, 180, PK_DIM, "How it ended");
    int y = 180 + pk_text_lines(&u->g, PK_BODY, pk_rect_of(170, 164, 580, 80), 28, PK_LEFT, PK_TEXT, k->end) * 28 + 20;
    pk_rect in = pk_rect_of(40, y, W - 90, 568 - y);
    float all = 0;
    const char *t = u->record_text, *notes = strstr(t, "\n- ");
    char line[200];
    for (const char *s = notes ? notes + 1 : ""; pk_next_line(&s, line, sizeof line);) all += 30;
    pk_scroll(u, in, all, &u->list_y, &u->list_v, false);
    pk_rect was = pk_clip(&u->g, in);
    int at = in.y + 20 - (int)u->list_y;
    for (const char *s = notes ? notes + 1 : ""; pk_next_line(&s, line, sizeof line); at += 30) fit(u, PK_SMALL, in.x + 4, at, in.w - 10, PK_DIM, line);
    u->g.clip = was;
}

// ---- how it is set ----

static void settings(pk_ui *u)
{
    static const char *SOUND[] = { "none", "quiet", "medium", "loud" }, *CUT[] = { "ask me first", "go on if it was short", "go on" };
    char words[60];
    pk_settings *s = u->set, was = *s;
    if (bar(u, "Settings")) { back(u); return; }
    int w = 379, h = 74, gap = 12, y = 76;
    if (pk_field(u, pk_rect_of(16, y, w, h), "This instrument is called", s->name, false)) pk_pad_words(u, V_DEVICE, "What is this instrument called?", s->name);
    pk_format(words, sizeof words, "%d \xC2\xB5L", s->volume);
    if (pk_field(u, pk_rect_of(405, y, w, h), "A new protocol begins with", words, false)) pk_pad_number(u, V_NEW_VOLUME, "Volume of a new protocol", s->volume, u->its->volume_low, u->its->volume_high, 0, "\xC2\xB5L");
    y += h + gap;
    if (pk_field(u, pk_rect_of(16, y, w, h), "After a power cut, a run is to", CUT[pk_clampi(s->cut, 0, 2)], false)) s->cut = (int16_t)((s->cut + 1) % 3);
    if (pk_field(u, pk_rect_of(405, y, w, h), "Sound", SOUND[pk_clampi(s->sound, 0, 3)], false)) s->sound = (int16_t)((s->sound + 1) % 4);
    y += h + gap;
    pk_format(words, sizeof words, "%d %%", s->bright);
    pk_field(u, pk_rect_of(16, y, w, h), "Brightness", words, true);
    if (pk_button(u, pk_rect_of(16 + w - 150, y + 8, 66, h - 16), "\xE2\x80\x93", PK_PLAIN, s->bright <= 10)) s->bright = (int16_t)(s->bright - 10);
    if (pk_button(u, pk_rect_of(16 + w - 76, y + 8, 66, h - 16), "+", PK_PLAIN, s->bright >= 100)) s->bright = (int16_t)(s->bright + 10);
    if (pk_field(u, pk_rect_of(405, y, w, h), "Touch screen", "set where a finger lands", false)) u->wants_calibration = true;
    y += h + gap;
    if (pk_field(u, pk_rect_of(16, y, w, h), "Puck", s->puck ? (u->link.met ? "is here" : "may use this instrument") : "off", false)) { go(u, PK_PUCK_PAGE); return; }
    if (pk_field(u, pk_rect_of(405, y, w, h), "About", "PuckOS " PK_VERSION, false)) { go(u, PK_ABOUT); return; }
    if (memcmp(&was, s, sizeof was) && !pk_settings_write(s, u->files)) pk_ui_say(u, "It couldn't be kept: the disk doesn't take it.");
}

static void puck_page(pk_ui *u)
{
    pk_settings *s = u->set;
    if (bar(u, "Puck")) { back(u); return; }
    pk_card(&u->g, pk_rect_of(16, 72, W - 32, 512), PK_TEAL, 50);
    pk_puck(&u->g, 170, 250, 270, s->puck ? PK_TEAL : PK_FAINT, u->t, 620);
    pk_rect in = pk_rect_of(330, 110, 420, 160);
    pk_text_lines(&u->g, PK_BODY, in, 31, PK_LEFT, PK_TEXT, s->puck ? "Puck may look at this instrument, and may start, pause and stop runs when you ask it to."
                                                                    : "Puck is the voice in the lab. It can say how long a run still takes, call you when it is ready, and start one for you.");
    if (s->puck && u->link.on) {
        text(u, PK_SMALL, 330, 262, PK_DIM, "Tell Puck this, once:");
        text(u, PK_SMALL, 330, 300, PK_DIM, "Address"); text(u, PK_BOLD, 430, 300, PK_TEXT, u->link.address);
        text(u, PK_SMALL, 330, 336, PK_DIM, "Key"); text(u, PK_BOLD, 430, 336, PK_TEXT, u->link.key);
        pk_dot(&u->g, 338, 374, 5, u->link.met ? PK_TEAL : PK_FAINT, 1, u->link.met ? 1 : 0);
        text(u, PK_SMALL, 354, 380, PK_DIM, u->link.met ? "Puck is here." : "Puck hasn't been here yet.");
    } else if (s->puck) text(u, PK_SMALL, 330, 262, PK_AMBER, "There is no network on this instrument.");
    if (s->puck ? pk_hold_button(u, pk_rect_of(330, 480, 300, 76), "Keep Puck out", PK_STOP_STYLE)
                : pk_button(u, pk_rect_of(330, 480, 300, 76), "Let Puck in", PK_STRONG, false)) {
        s->puck = !s->puck;
        pk_settings_write(s, u->files);
    }
}

static void about(pk_ui *u)
{
    char words[PK_WORDS];
    if (bar(u, "About")) { back(u); return; }
    pk_card(&u->g, pk_rect_of(16, 72, W - 32, 512), PK_TEAL, 50);
    pk_puck(&u->g, 170, 270, 290, PK_TEAL, u->t, 700);
    text(u, PK_TITLE, 330, 146, PK_TEXT, "PuckOS " PK_VERSION);
    pk_format(words, sizeof words, "on a %s, a %s", u->its->name, u->its->kind);
    text(u, PK_BODY, 330, 182, PK_DIM, words);
    pk_format(words, sizeof words, "The block is run by %s.", u->m->doer->called);
    pk_text_lines(&u->g, PK_BODY, pk_rect_of(330, 214, 430, 70), 29, PK_LEFT, PK_DIM, words);
    pk_text_lines(&u->g, PK_SMALL, pk_rect_of(330, 300, 430, 220), 27, PK_LEFT, PK_FAINT,
                  "Open source, for instruments that belong to the people who use them. It isn't made, checked or supported by the maker of this one, "
                  "and it isn't for diagnosis.\nLetters: Fredoka, SIL Open Font License 1.1.");
}

// ---- answers of the pads ----

static void answered(pk_ui *u, double v)
{
    pk_step *s = &u->p.stage[pk_clampi(u->stage, 0, PK_STAGES - 1)].step[pk_clampi(u->step, 0, PK_STEPS - 1)];
    char clean[PK_NAME];
    int what = u->pad.what, middle = u->its->zones / 2;
    pk_clean_name(clean, sizeof clean, u->pad.typed);
    u->pad.kind = PK_NO_PAD;
    if (what >= V_ZONE && what < V_ZONE + PK_ZONES) { s->temp[what - V_ZONE] = (int16_t)lround(v * 10); return; }
    switch (what) {
    case V_VOLUME: u->p.volume = (int16_t)v; break;
    case V_LID: u->p.lid = v > 0 ? (int16_t)fmax(v, (double)u->its->lid_low) : 0; break;
    case V_CALLED: if (clean[0]) pk_copy(u->called, sizeof u->called, clean); break;
    case V_NAME: case V_NAME_AND_KEEP:
        if (!clean[0]) break;
        pk_copy(u->p.name, sizeof u->p.name, clean);
        u->named = true;
        if (what == V_NAME_AND_KEEP) keep(u);
        break;
    case V_FOLDER: pk_copy(u->p.folder, sizeof u->p.folder, clean); break;
    case V_TEMP: {                                         // zones that differ go on differing
        int by = (int)lround(v * 10) - s->temp[middle];
        for (int z = 0; z < u->its->zones; z++) s->temp[z] = (int16_t)(s->temp[z] + by);
        break;
    }
    case V_TIME: s->hold = (int32_t)v; break;
    case V_SPEED: s->rate = (int16_t)v; break;
    case V_CYCLES: u->p.stage[u->stage].repeat = (int16_t)v; break;
    case V_MORE_TEMP: s->more_temp = (int16_t)lround(v * 100); break;
    case V_MORE_TIME: s->more_hold = (int16_t)v; break;
    case V_FROM: s->from = (int16_t)v; break;
    case V_HOLD_TEMP: u->hold_temp = (float)v; break;
    case V_HOLD_TIME: u->hold_for = v == 0 ? PK_FOREVER : (int32_t)v; break;
    case V_HOLD_LID: u->hold_lid = v > 0 ? (int)fmax(v, (double)u->its->lid_low) : 0; break;
    case V_DEVICE: if (clean[0]) { pk_copy(u->set->name, sizeof u->set->name, clean); pk_settings_write(u->set, u->files); } break;
    case V_NEW_VOLUME: u->set->volume = (int16_t)v; pk_settings_write(u->set, u->files); break;
    case Q_CHANGED:
        if (v > 0) { if (u->named) keep(u); else pk_pad_words(u, V_NAME_AND_KEEP, "What is it called?", ""); }
        else { u->p = u->before; back(u); }
        break;
    default: break;
    }
}

// ---- a frame ----

void pk_ui_begin(pk_ui *u, const pk_profile *its, pk_machine *m, pk_library *lib, pk_settings *set, pk_files *files, uint32_t *px, uint8_t *said)
{
    memset(u, 0, sizeof *u);
    u->its = its; u->m = m; u->lib = lib; u->set = set; u->files = files;
    u->hold_temp = 37; u->hold_lid = (int)its->lid_usual; u->hold_for = PK_FOREVER;
    pk_gfx_begin(&u->g, px, W, H, said);
    u->news_seen = 0;
    if (m->state != PK_IDLE) { u->page = PK_LIVE; u->back[u->backs++] = PK_HOME; }
    u->hard_t = u->soft_t = -1;    // nothing has changed yet: a first touch isn't held off
    u->was_hard = ui_hard_sig(u);
    u->was_soft = ui_soft_sig(u);
}

void pk_ui_touch(pk_ui *u, bool down, int x, int y)
{
    int n = u->queued, most = (int)(sizeof u->queue / sizeof *u->queue);
    bool moves = down && n && u->queue[n - 1].down && (n > 1 ? u->queue[n - 2].down : u->down);
    if (moves || n == most) n--;                           // (only the last place of a finger that moves counts; and no lifting is lost)
    u->queue[n].down = down;
    u->queue[n].key = u->keying;
    u->queue[n].x = (int16_t)pk_clampi(x, 0, W - 1);
    u->queue[n].y = (int16_t)pk_clampi(y, 0, H - 1);
    u->queued = n + 1;
}

static void finger(pk_ui *u)
{
    u->landed = u->lifted = false;
    int used = 0;
    while (used < u->queued && !u->landed && !u->lifted) { // (one landing or lifting to a frame, so that none is lost)
        bool down = u->queue[used].down, keyed = u->queue[used].key;
        if (down) { u->x = u->queue[used].x; u->y = u->queue[used].y; }
        used++;
        if (down && !u->down) {
            u->down = u->landed = true;
            u->landed_key = keyed;
            u->x0 = u->x; u->y0 = u->y;
            u->dragging = false;
            u->held = 0;
        } else if (!down && u->down) { u->down = false; u->lifted = true; }
        u->touched = u->t;
    }
    memmove(u->queue, u->queue + used, sizeof *u->queue * (size_t)(u->queued - used));
    u->queued -= used;
}

static void page(pk_ui *u)
{
    switch (u->page) {
    case PK_HOME: home(u); break;
    case PK_LIST: list(u); break;
    case PK_SHOW: show(u); break;
    case PK_EDIT: edit(u); break;
    case PK_LIVE: live(u); break;
    case PK_HOLD_PAGE: hold_page(u); break;
    case PK_HISTORY: history(u); break;
    case PK_ONE_RUN: one_run(u); break;
    case PK_SETTINGS: settings(u); break;
    case PK_PUCK_PAGE: puck_page(u); break;
    case PK_ABOUT: about(u); break;
    case PK_PAGES: break;
    }
}

static void the_cross(pk_ui *u)
{
    const pk_cross_look *c = &u->cross;
    char words[24];
    pk_rect in = pk_rect_of(150, c->which == c->of ? 60 : 190, W - 300, 90);
    float beat = c->down ? 1 : 0.55f + 0.35f * (float)sin(u->t * 5);
    pk_text_lines(&u->g, PK_BODY, in, 32, PK_CENTRE, PK_TEXT, c->again ? "That didn't fit together. Once more, please: touch the middle of each cross, and stay there for a moment."
                                                                      : "Touch the middle of the cross, and stay there for a moment.");
    pk_format(words, sizeof words, "%d of %d", c->which, c->of);
    pk_text(&u->g, PK_SMALL, W / 2, c->which == c->of ? 440 : 400, PK_CENTRE, PK_DIM, words);
    for (int k = -1; k <= 1; k += 2) {
        pk_line(&u->g, (float)c->x + (float)k * 7, (float)c->y, (float)c->x + (float)k * 30, (float)c->y, 2, PK_TEAL, 230);
        pk_line(&u->g, (float)c->x, (float)c->y + (float)k * 7, (float)c->x, (float)c->y + (float)k * 30, 2, PK_TEAL, 230);
    }
    pk_dot(&u->g, (float)c->x, (float)c->y, 3, c->down ? PK_AMBER : PK_TEAL, beat, 1.5f);
}

int pk_ui_draw(pk_ui *u, float dt)
{
    u->t += dt;
    pk_gfx_frame(&u->g);
    u->spots = 0;
    if (u->cross.which) {
        u->queued = 0;
        u->down = u->dim = false;
        u->held = 0;
        u->touched = u->t;
        the_cross(u);
        return pk_gfx_show(&u->g);
    }
    // Before the finger: catch changes since last frame. A navigation remembers where the tap that caused it landed (x0,y0,
    // still the finger's last landing until it lands anew), so a double-tap on the same spot can be told from a fresh move.
    uint32_t hard = ui_hard_sig(u), soft = ui_soft_sig(u);
    if (hard != u->was_hard) { u->hard_t = u->t; u->was_hard = hard; }
    if (soft != u->was_soft) { u->soft_t = u->t; u->was_soft = soft; u->soft_x = u->x0; u->soft_y = u->y0; }
    bool asleep = u->dim;
    finger(u);
    // The first touch on a dark screen only wakes it. Leave `down` alone: were it cleared, the finger's next
    // reading would read as a fresh landing and act; x0,y0 off-screen so it can't scroll either.
    if (u->landed && asleep) { u->dim = false; u->held = 0; u->landed = false; u->x0 = u->y0 = -1; }
    // Don't press what has only just come up, until the finger lifts. Keys are exempt. A machine change holds off any
    // landing; a navigation of one's own holds off only a landing back near the spot that caused it (a double-tap).
    else if (u->landed && !u->landed_key) {
        int dx = u->x - u->soft_x, dy = u->y - u->soft_y;
        if (u->t - u->hard_t < 0.35 || (u->t - u->soft_t < 0.35 && dx * dx + dy * dy <= 44 * 44)) u->landed = false;
    }
    if (u->t - u->touched > DIM_AFTER_S && u->m->state != PK_BROKEN && u->m->state != PK_CUT) u->dim = true;
    if (u->news_seen != u->m->news_n) {                    // something happened: it shows it, unless somebody is writing
        u->news_seen = u->m->news_n;
        if (u->page != PK_EDIT || u->m->news == PK_ALARM) { if (u->page != PK_LIVE && u->m->state != PK_IDLE) { go(u, PK_HOME); go(u, PK_LIVE); } }
        else pk_ui_say(u, u->m->news == PK_FINISHED ? "The run is ready." : "The run waits for you.");
        u->dim = false;
        u->touched = u->t;
        if (u->m->state == PK_IDLE && u->m->trouble.words[0]) pk_ui_say(u, u->m->trouble.words);
    }
    if (pk_machine_on(u->m) && u->page != PK_LIVE && u->page != PK_EDIT && u->t - u->touched > BACK_TO_LIVE_S) { go(u, PK_HOME); go(u, PK_LIVE); }

    bool pad = u->pad.kind != PK_NO_PAD, sheets = u->sheet != PK_NO_SHEET;
    pk_page at = u->page;
    u->deaf = pad || sheets;
    page(u);
    if (sheets && u->page == at) { pk_fill(&u->g, pk_rect_of(0, 0, W, H), 0, 165); u->deaf = pad; sheet(u); }
    if (pad) {
        double v;
        pk_fill(&u->g, pk_rect_of(0, 0, W, H), 0, 165);
        u->deaf = false;
        pk_pad_end end = pk_pad_draw(u, &v);
        if (end == PK_LEFT_IT) u->pad.kind = PK_NO_PAD;
        if (end == PK_ANSWER) answered(u, v);
    }
    u->deaf = false;
    if (u->toast[0] && u->t - u->toast_t < 4.5) {
        int w = pk_text_wide(PK_SMALL, u->toast) + 56;
        if (w > W - 40) w = W - 40;
        pk_rect r = pk_rect_of((W - w) / 2, H - 156, w, 48);
        pk_box(&u->g, r, &(pk_look){ .round = 24, .fill = 0x1B1406, .fill_a = 250, .edge = PK_AMBER, .edge_a = 190, .edge_w = 13, .glow = PK_AMBER, .glow_a = 60, .glow_w = 12 });
        char fits[PK_WORDS];
        pk_text_fit(PK_SMALL, fits, sizeof fits, u->toast, w - 40);
        pk_text(&u->g, PK_SMALL, W / 2, r.y + 30, PK_CENTRE, PK_TEXT, fits);
    } else u->toast[0] = 0;
    int kept = 0;
    for (int i = 0; i < u->sparks; i++) {
        pk_spark *s = &u->spark[i];
        s->t += dt;
        if (s->t > 0.42f) continue;
        float k = s->t / 0.42f;
        pk_dot(&u->g, s->x + s->dx * k * (1.6f - 0.6f * k) * 0.5f, s->y + s->dy * k * (1.6f - 0.6f * k) * 0.5f, 3.4f * (1 - k * 0.8f), s->colour, 1 - k, 1);
        u->spark[kept++] = *s;
    }
    u->sparks = kept;
    if (u->lifted) { u->held = 0; u->dragging = false; }
    return pk_gfx_show(&u->g);
}

double pk_ui_wants(const pk_ui *u)
{
    if (u->queued || u->down || u->sparks || u->list_v != 0) return 0.02;
    if (u->dim) return 1;
    return u->pad.kind == PK_NO_PAD ? 0.1 : 0.25;
}
