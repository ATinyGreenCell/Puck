#include <math.h>
#include <stdlib.h>
#include <string.h>

#include "look.h"
#include "ui.h"

#define HOLD_S 0.7f              // how long a button that does harm has to be held
#define SLOP 12                  // pixels a finger may slip and still mean the button

static uint32_t colour_of(pk_style s)
{
    return s == PK_STRONG ? PK_MINT : s == PK_WAIT_STYLE ? PK_AMBER : s == PK_STOP_STYLE ? PK_RED : PK_TEAL;
}

static void sparks(pk_ui *u, uint32_t colour)
{
    for (int i = 0; i < 9 && u->sparks < (int)(sizeof u->spark / sizeof *u->spark); i++) {
        float a = (float)i * 0.698f + (float)(u->taps % 7), v = 90 + (float)(i * 37 % 60);
        u->spark[u->sparks++] = (pk_spark){ (float)u->x, (float)u->y, v * cosf(a), v * sinf(a), 0, colour };
    }
}

bool pk_tap(pk_ui *u, pk_rect r, const char *words, bool off, bool *pressed)
{
    uint32_t id = pk_crc(words, strlen(words)) | 1;
    pk_rect c = u->g.clip;
    if (pressed) *pressed = false;
    if (u->deaf || r.x >= c.x + c.w || r.y >= c.y + c.h || r.x + r.w <= c.x || r.y + r.h <= c.y) return false;
    if (u->spots < (int)(sizeof u->spot / sizeof *u->spot)) {
        pk_spot *s = &u->spot[u->spots++];
        *s = (pk_spot){ .at = r, .off = off };
        pk_copy(s->words, sizeof s->words, words);
    }
    if (off) return false;
    if (u->landed && pk_in(r, u->x, u->y) && pk_in(c, u->x, u->y)) { u->held = id; u->held_t = u->t; }
    if (u->held != id) return false;
    bool on = !u->dragging && pk_in(pk_inset(r, -SLOP), u->x, u->y);
    if (pressed) *pressed = u->down && on;
    if (!u->lifted) return false;
    if (on) u->held = 0;           // (only if the finger is on it: else another control of the same name, drawn after, still gets the tap)
    if (on) u->taps++;
    return on;
}

static void pill(pk_ui *u, pk_rect r, const char *words, pk_style style, bool off, bool pressed, float filled)
{
    uint32_t c = colour_of(style);
    bool strong = style == PK_STRONG && !off;
    if (pressed) r = pk_inset(r, 2);
    if (off) c = PK_FAINT;
    pk_look l = { .round = 28, .fill = c, .fill_a = strong ? (pressed ? 255 : 226) : pressed ? 76 : style == PK_QUIET ? 0 : 20,
                  .edge = c, .edge_a = style == PK_QUIET ? (pressed ? 120 : 0) : off ? 60 : 130, .edge_w = 13,
                  .glow = c, .glow_a = off ? 0 : pressed ? 130 : strong ? 60 : 0, .glow_w = 14 };
    pk_box(&u->g, r, &l);
    if (filled > 0) {
        pk_rect was = pk_clip(&u->g, pk_rect_of(r.x, r.y, (int)((float)r.w * pk_clamp(filled, 0, 1)), r.h));
        pk_box(&u->g, r, &(pk_look){ .round = 28, .fill = c, .fill_a = 170 });
        u->g.clip = was;
    }
    uint32_t ink = strong ? 0x04110E : off ? PK_FAINT : style == PK_PLAIN || style == PK_QUIET ? PK_TEXT : c;
    if (style == PK_STOP_STYLE && (pressed || filled > 0)) ink = PK_TEXT;
    pk_font f = pk_text_wide(PK_BOLD, words) <= r.w - 24 ? PK_BOLD : PK_SMALL;
    char fits[80];
    pk_text_fit(f, fits, sizeof fits, words, r.w - 16);
    pk_text(&u->g, f, r.x + r.w / 2, r.y + (r.h + pk_text_high(f)) / 2, PK_CENTRE, ink, fits);
}

bool pk_button(pk_ui *u, pk_rect r, const char *words, pk_style style, bool off)
{
    bool pressed, tapped = pk_tap(u, r, words, off, &pressed);
    pill(u, r, words, style, off, pressed, 0);
    if (tapped) sparks(u, colour_of(style));
    return tapped;
}

bool pk_hold_button(pk_ui *u, pk_rect r, const char *words, pk_style style)
{
    bool pressed, early = pk_tap(u, r, words, false, &pressed), done = false;
    if (u->spots) u->spot[u->spots - 1].held = true;
    float filled = pressed ? (float)(u->t - u->held_t) / HOLD_S : 0;
    if (filled >= 1) { u->held = 0; done = true; u->taps++; sparks(u, colour_of(style)); }
    pill(u, r, words, style, false, pressed, filled);
    if (early) pk_ui_say(u, "Hold it for a moment, until it is full.");
    return done;
}

bool pk_field(pk_ui *u, pk_rect r, const char *name, const char *value, bool off)
{
    bool pressed, tapped = pk_tap(u, r, name, off, &pressed);
    char fits[80];
    pk_box(&u->g, r, &(pk_look){ .round = 16, .fill = PK_TEAL, .fill_a = pressed ? 60 : 12, .edge = PK_TEAL, .edge_a = off ? 26 : pressed ? 190 : 66,
                                 .edge_w = 11, .glow = PK_TEAL, .glow_a = pressed ? 80 : 0, .glow_w = 12 });
    pk_text(&u->g, PK_TINY, r.x + 14, r.y + 20, PK_LEFT, PK_DIM, name);
    pk_text_fit(PK_BOLD, fits, sizeof fits, value, r.w - 26);
    pk_text(&u->g, PK_BOLD, r.x + 14, r.y + r.h - 12, PK_LEFT, off ? PK_DIM : PK_TEXT, fits);
    if (tapped) sparks(u, PK_TEAL);
    return tapped;
}

// A list, or a wide thing, that a finger moves. `at`: how far; what is in it is drawn that much higher (or further left).
bool pk_scroll(pk_ui *u, pk_rect r, float all, float *at, float *speed, bool sideways)
{
    float most = fmaxf(0, all - (float)(sideways ? r.w : r.h));
    static int last;                                       // (one finger)
    int now = sideways ? u->x : u->y, from = sideways ? u->x0 : u->y0;
    if (!u->deaf && most > 0 && pk_in(r, u->x0, u->y0)) {
        if (u->landed) { last = now; *speed = 0; }
        if (u->down) {
            if (!u->dragging && abs(now - from) > SLOP) { u->dragging = true; last = now; }
            if (u->dragging) { *at -= (float)(now - last); *speed = *speed * 0.6f - (float)(now - last) * 0.4f; last = now; }
        }
    }
    if (!u->down) { *at += *speed; *speed *= 0.93f; if (pk_abs(*speed) < 0.3f) *speed = 0; }
    float stays = pk_clamp(*at, 0, most);
    if (stays != *at) { *at = stays; if (!u->down) *speed = 0; }
    if (most > 0) {                                        // where in it this is
        float part = (float)(sideways ? r.w : r.h) / all, len = fmaxf(30, (float)(sideways ? r.w : r.h) * part);
        float along = *at / most * ((float)(sideways ? r.w : r.h) - len);
        if (sideways) pk_line(&u->g, (float)r.x + along + 4, (float)(r.y + r.h) + 6, (float)r.x + along + len - 4, (float)(r.y + r.h) + 6, 4, PK_TEAL, 90);
        else pk_line(&u->g, (float)(r.x + r.w) + 7, (float)r.y + along + 4, (float)(r.x + r.w) + 7, (float)r.y + along + len - 4, 4, PK_TEAL, 90);
    }
    return most > 0;
}

// ---- the pads ----

static pk_pad *open_pad(pk_ui *u, pk_pad_kind kind, int what, const char *title)
{
    u->pad = (pk_pad){ .kind = kind, .what = what, .fresh = true };
    pk_copy(u->pad.title, sizeof u->pad.title, title);
    return &u->pad;
}

void pk_pad_number(pk_ui *u, int what, const char *title, double value, double low, double high, int places, const char *unit)
{
    pk_pad *p = open_pad(u, PK_NUMBER_PAD, what, title);
    p->low = low; p->high = high; p->places = places; p->minus = low < 0;
    pk_copy(p->unit, sizeof p->unit, unit);
    pk_format(p->typed, sizeof p->typed, "%.*f", places, value);
    if (places) {                                          // ("60.0" is "60")
        size_t n = strlen(p->typed);
        while (n && p->typed[n - 1] == '0') p->typed[--n] = 0;
        if (n && p->typed[n - 1] == '.') p->typed[n - 1] = 0;
    }
}

void pk_pad_time(pk_ui *u, int what, const char *title, int32_t value, bool forever)
{
    pk_pad *p = open_pad(u, PK_TIME_PAD, what, title);
    p->forever = forever;
    p->high = PK_HOLD_MOST;
    if (value > 0) {
        int h = (int)(value / 3600), m = (int)(value / 60 % 60), s = (int)(value % 60);
        if (h) pk_format(p->typed, sizeof p->typed, "%d%02d%02d", h, m, s);
        else if (m) pk_format(p->typed, sizeof p->typed, "%d%02d", m, s);
        else pk_format(p->typed, sizeof p->typed, "%d", s);
    }
}

void pk_pad_words(pk_ui *u, int what, const char *title, const char *value)
{
    pk_pad *p = open_pad(u, PK_WORDS_PAD, what, title);
    pk_copy(p->typed, PK_NAME, value);
    p->shift = value[0] ? 0 : 1;
}

void pk_pad_ask(pk_ui *u, int what, const char *title, const char *words, const char *yes, const char *no)
{
    pk_pad *p = open_pad(u, PK_ASK_PAD, what, title);
    pk_copy(p->words, sizeof p->words, words);
    pk_copy(p->yes, sizeof p->yes, yes);
    pk_copy(p->no, sizeof p->no, no);
}

static void rub_out(pk_pad *p)                             // the last letter, all of its bytes
{
    size_t n = strlen(p->typed);
    while (n && ((unsigned char)p->typed[n - 1] & 0xC0) == 0x80) n--;
    if (n) n--;
    p->typed[n] = 0;
}

static void type(pk_pad *p, const char *c, size_t most)
{
    if (p->fresh && p->kind != PK_WORDS_PAD) p->typed[0] = 0;
    p->fresh = false;
    if (strlen(p->typed) + strlen(c) < most) strcat(p->typed, c);
}

static void press(pk_ui *u, const char *words)
{
    const pk_spot *s = pk_ui_find(u, words);
    if (!s || s->off || (u->queued ? u->queue[u->queued - 1].down : u->down)) return;              // (not while a finger is on it)
    pk_ui_touch(u, true, s->at.x + s->at.w / 2, s->at.y + s->at.h / 2);
    pk_ui_touch(u, false, 0, 0);
}

void pk_ui_key(pk_ui *u, const char *key)
{
    pk_pad *p = &u->pad;
    char clean[8];
    u->touched = u->t;
    if (u->dim) { u->dim = false; return; }
    u->keying = true;              // a key's synthesized touch is exempt from the "ignore a touch just after a change" rule
    if (!strcmp(key, "Enter")) press(u, p->kind == PK_ASK_PAD ? p->yes : "OK");
    else if (!strcmp(key, "Escape")) {
        if (p->kind == PK_ASK_PAD) p->kind = PK_NO_PAD;        // Escape closes the question; it doesn't answer it (not "Throw away")
        else press(u, p->kind != PK_NO_PAD ? "Cancel" : u->sheet != PK_NO_SHEET ? "OK" : "Back");
    } else if (!strcmp(key, "Backspace") && p->kind != PK_WORDS_PAD) press(u, "\xE2\x8C\xAB");
    else if (p->kind == PK_WORDS_PAD) {
        if (!strcmp(key, "Backspace")) rub_out(p);
        else if (!strcmp(key, " ")) { if (p->typed[0]) type(p, " ", PK_NAME); }
        else if (strlen(key) < sizeof clean && pk_clean_name(clean, sizeof clean, key)) type(p, clean, PK_NAME);
        if (p->shift == 1) p->shift = 0;
    } else if (p->kind != PK_NO_PAD) press(u, !strcmp(key, "-") ? "\xE2\x80\x93" : !strcmp(key, ",") ? "." : key);
    u->keying = false;
}

static int32_t typed_seconds(const char *t)                // "130" is 1:30, as on a microwave oven
{
    long v = atol(t);
    return (int32_t)(v / 10000 * 3600 + v / 100 % 100 * 60 + v % 100);
}

static pk_pad_end figures(pk_ui *u, double *value)
{
    pk_pad *p = &u->pad;
    bool time = p->kind == PK_TIME_PAD;
    pk_rect box = pk_rect_of(130, 34, 540, 532);
    char words[48], why[PK_WORDS] = "";
    pk_card(&u->g, box, PK_TEAL, 120);
    pk_text(&u->g, PK_BODY, box.x + 28, box.y + 44, PK_LEFT, PK_DIM, p->title);
    if (time) {
        *value = typed_seconds(p->typed);
        pk_count_words(words, sizeof words, *value);
        if (*value > p->high) pk_copy(why, sizeof why, "99 hours is the most.");
    } else {
        *value = atof(p->typed);
        pk_format(words, sizeof words, "%s%s%s", p->typed[0] ? p->typed : "\xE2\x80\x93", p->unit[0] ? " " : "", p->unit);
        if (!p->typed[0] || (p->typed[0] == '-' && !p->typed[1])) pk_format(why, sizeof why, "%.0f to %.0f", p->low, p->high);
        else if (*value < p->low - 1e-9 || *value > p->high + 1e-9) pk_format(why, sizeof why, "It goes from %.0f to %.0f.", p->low, p->high);
    }
    pk_text(&u->g, PK_BIG, box.x + 28, box.y + 104, PK_LEFT, p->fresh ? PK_MINT : PK_TEXT, words);
    if (why[0]) pk_text(&u->g, PK_SMALL, box.x + 28, box.y + 134, PK_LEFT, PK_AMBER, why);
    else if (time) pk_text(&u->g, PK_SMALL, box.x + 28, box.y + 134, PK_LEFT, PK_FAINT, "130 is one minute and a half");
    else pk_format(words, sizeof words, "%.0f to %.0f", p->low, p->high), pk_text(&u->g, PK_SMALL, box.x + 28, box.y + 134, PK_LEFT, PK_FAINT, words);
    static const char *KEY[12] = { "1", "2", "3", "4", "5", "6", "7", "8", "9", "", "0", "\xE2\x8C\xAB" };
    int kw = 112, kh = 78;
    for (int i = 0; i < 12; i++) {
        pk_rect r = pk_rect_of(box.x + 28 + i % 3 * (kw + 10), box.y + 156 + i / 3 * (kh + 10), kw, kh);
        const char *k = KEY[i];
        if (i == 9) k = time ? "00" : p->places ? "." : p->minus ? "\xE2\x80\x93" : "";
        if (!*k) continue;
        bool off = i == 9 && !time && p->places && strchr(p->typed, '.') && !p->fresh;
        if (!pk_button(u, r, k, PK_PLAIN, off)) continue;
        if (i == 11) { p->fresh = false; rub_out(p); }
        else if (time) { if (p->fresh || strlen(p->typed) + strlen(k) <= 6) type(p, k, 8); while (p->typed[0] == '0') memmove(p->typed, p->typed + 1, strlen(p->typed)); }
        else if (i == 9 && !p->places) { p->fresh = false; if (p->typed[0] == '-') memmove(p->typed, p->typed + 1, strlen(p->typed)); else { memmove(p->typed + 1, p->typed, strlen(p->typed) + 1); p->typed[0] = '-'; } }
        else {
            const char *dot = strchr(p->typed, '.');
            if (p->fresh || !dot || (int)strlen(dot + 1) < p->places) type(p, i == 9 ? "." : k, 8);
            if (p->typed[0] == '.') pk_copy(p->typed, sizeof p->typed, "0.");
        }
    }
    int x = box.x + 28 + 3 * (kw + 10) + 8, w = box.x + box.w - x - 24;
    if (pk_button(u, pk_rect_of(x, box.y + 156, w, kh), "OK", PK_STRONG, why[0] != 0)) {
        if (time && p->forever && !p->typed[0]) *value = PK_FOREVER;            // nothing typed, and it may run on: keep it on, don't turn it off (0 s)
        return PK_ANSWER;
    }
    if (time && p->forever && pk_button(u, pk_rect_of(x, box.y + 156 + kh + 10, w, kh), "No end", PK_PLAIN, false)) { *value = PK_FOREVER; return PK_ANSWER; }
    if (!time && p->places && p->minus && pk_button(u, pk_rect_of(x, box.y + 156 + kh + 10, w, kh), "+ / \xE2\x80\x93", PK_PLAIN, false)) {
        p->fresh = false;
        if (p->typed[0] == '-') memmove(p->typed, p->typed + 1, strlen(p->typed));
        else { memmove(p->typed + 1, p->typed, strlen(p->typed) + 1); p->typed[0] = '-'; }
    }
    if (pk_button(u, pk_rect_of(x, box.y + 156 + 3 * (kh + 10), w, kh), "Cancel", PK_QUIET, false)) return PK_LEFT_IT;
    return PK_OPEN;
}

static pk_pad_end letters(pk_ui *u)
{
    static const char *ROW[2][4] = { { "1234567890", "qwertyuiop", "asdfghjkl", "zxcvbnm" }, { "1234567890", "-_+=/()[]#", "\xC2\xB5\xC2\xB0%&*:;,.", "!?'\"<>~" } };
    pk_pad *p = &u->pad;
    pk_rect box = pk_rect_of(8, 60, 784, 532);
    char words[PK_NAME + 4];
    pk_card(&u->g, box, PK_TEAL, 120);
    pk_text(&u->g, PK_BODY, box.x + 24, box.y + 38, PK_LEFT, PK_DIM, p->title);
    pk_rect line = pk_rect_of(box.x + 20, box.y + 56, box.w - 40, 62);
    pk_box(&u->g, line, &(pk_look){ .round = 16, .fill = PK_TEAL, .fill_a = 14, .edge = PK_TEAL, .edge_a = 110, .edge_w = 12 });
    pk_text_fit(PK_TITLE, words, sizeof words, p->typed, line.w - 40);
    int wide = pk_text(&u->g, PK_TITLE, line.x + 18, line.y + 42, PK_LEFT, PK_TEXT, words);
    if (fmod(u->t, 1.0) < 0.55) pk_line(&u->g, (float)(line.x + 22 + wide), (float)(line.y + 14), (float)(line.x + 22 + wide), (float)(line.y + 48), 2.5f, PK_TEAL, 255);
    int kw = 68, kh = 66, gap = 7, y = line.y + line.h + 16, signs = p->shift == 2;
    for (int i = 0; i < 4; i++) {
        const char *s = ROW[signs][i];
        int n = 0;
        for (const char *c = s; *c; c++) n += ((unsigned char)*c & 0xC0) != 0x80;
        int x = box.x + (box.w - n * (kw + gap) + gap) / 2;
        for (int k = 0; k < n; k++, x += kw + gap) {
            char key[4] = { *s++ };
            while (((unsigned char)*s & 0xC0) == 0x80) { key[1] = *s; s++; }
            if (p->shift == 1 && key[0] >= 'a' && key[0] <= 'z') key[0] = (char)(key[0] - 32);
            if (pk_button(u, pk_rect_of(x, y, kw, kh), key, PK_PLAIN, false)) { type(p, key, PK_NAME); if (p->shift == 1) p->shift = 0; }
        }
        if (i == 3) {
            if (!signs && pk_button(u, pk_rect_of(box.x + 18, y, 104, kh), p->shift == 1 ? "abc" : "Abc", PK_PLAIN, false)) p->shift = p->shift == 1 ? 0 : 1;
            if (pk_button(u, pk_rect_of(box.x + box.w - 122, y, 104, kh), "\xE2\x8C\xAB", PK_PLAIN, false)) rub_out(p);
        }
        y += kh + gap;
    }
    if (pk_button(u, pk_rect_of(box.x + 18, y, 104, kh), signs ? "letters" : "-_+/", PK_PLAIN, false)) p->shift = signs ? 0 : 2;
    if (pk_button(u, pk_rect_of(box.x + 130, y, 300, kh), "space", PK_PLAIN, false)) { type(p, " ", PK_NAME); if (!p->typed[1]) p->typed[0] = 0; }
    bool left = pk_button(u, pk_rect_of(box.x + 438, y, 150, kh), "Cancel", PK_QUIET, false);
    if (pk_button(u, pk_rect_of(box.x + 596, y, 170, kh), "OK", PK_STRONG, !pk_clean_name(words, sizeof words, p->typed))) return PK_ANSWER;
    return left ? PK_LEFT_IT : PK_OPEN;
}

pk_pad_end pk_pad_draw(pk_ui *u, double *value)
{
    *value = 0;
    if (u->pad.kind == PK_NUMBER_PAD || u->pad.kind == PK_TIME_PAD) return figures(u, value);
    if (u->pad.kind == PK_WORDS_PAD) return letters(u);
    pk_rect box = pk_rect_of(130, 160, 540, 280);
    pk_card(&u->g, box, PK_AMBER, 130);
    pk_text(&u->g, PK_TITLE, box.x + 30, box.y + 54, PK_LEFT, PK_TEXT, u->pad.title);
    pk_text_lines(&u->g, PK_BODY, pk_rect_of(box.x + 30, box.y + 78, box.w - 60, 100), 29, PK_LEFT, PK_DIM, u->pad.words);
    if (pk_button(u, pk_rect_of(box.x + 28, box.y + 192, 234, 66), u->pad.yes, PK_STRONG, false)) { *value = 1; return PK_ANSWER; }
    if (u->pad.no[0] && pk_button(u, pk_rect_of(box.x + 278, box.y + 192, 234, 66), u->pad.no, PK_PLAIN, false)) return PK_ANSWER;
    return PK_OPEN;
}
