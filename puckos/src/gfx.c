#include "gfx.h"

#include <math.h>
#include <string.h>

#include "font.h"

// ---- the list of what is on the screen ----

typedef enum { FILL, BOX, DOT, LINE, TEXT } kind_t;

typedef struct { uint16_t kind, size; pk_rect at; } said_t;         // at: all that it touches, clipped
typedef struct { said_t s; uint32_t colour; int32_t alpha; } fill_t;
typedef struct { said_t s; pk_rect box; pk_look look; } box_t;
typedef struct { said_t s; int32_t x, y, r; uint32_t colour; int16_t bright, halo; } dot_t;                // x, y, r: 1/16 pixel
typedef struct { said_t s; int32_t x0, y0, x1, y1, w; uint32_t colour; int32_t alpha; } line_t;
typedef struct { said_t s; int16_t x, y; uint16_t font, n; uint32_t colour; char words[]; } text_t;

#define HALO 3.2f                // the light around a dot goes this many times as far as the dot

static uint8_t halo_of[257];     // how bright it is, by the square of how far out (256: its end)
static uint8_t *drawn[PK_FONTS];                           // each font's letters, unpacked: 0 to 255
static uint8_t room[420 * 1024];
static uint32_t *where[PK_FONTS];
static uint32_t where_room[1400];
static bool made;

static void make(void)
{
    if (made) return;
    for (int i = 0; i <= 256; i++) {
        float d = sqrtf((float)i / 256.0f), k = (d - 1 / HALO) / (1 - 1 / HALO);
        float v = k <= 0 ? 1 : (1 - k) * (1 - k) * (1 - k);
        halo_of[i] = (uint8_t)(v * 96 + 0.5f);
    }
    size_t at = 0, w = 0;
    for (int f = 0; f < PK_FONTS; f++) {
        const pk_face *face = &PK_FACES[f];
        drawn[f] = room + at;
        where[f] = where_room + w;
        for (int i = 0; i < face->glyphs; i++) {
            const pk_glyph *l = &face->glyph[i];
            size_t need = (size_t)l->w * l->h, got = 0;
            where[f][i] = (uint32_t)(room + at - drawn[f]);
            if (at + need > sizeof room || w + (size_t)face->glyphs > sizeof where_room / sizeof *where_room) return;
            for (const uint8_t *p = face->packed + l->at; got < need; p++)
                for (int k = (*p & 15) + 1; k-- && got < need;) room[at + got++] = (uint8_t)((*p >> 4) * 17);
            at += need;
        }
        w += (size_t)face->glyphs;
    }
    made = true;
}

pk_rect pk_rect_of(int x, int y, int w, int h) { return (pk_rect){ (int16_t)x, (int16_t)y, (int16_t)w, (int16_t)h }; }
pk_rect pk_inset(pk_rect r, int by) { return pk_rect_of(r.x + by, r.y + by, r.w - 2 * by, r.h - 2 * by); }
bool pk_in(pk_rect r, int x, int y) { return x >= r.x && y >= r.y && x < r.x + r.w && y < r.y + r.h; }

static pk_rect both(pk_rect a, pk_rect b)
{
    int x0 = a.x > b.x ? a.x : b.x, y0 = a.y > b.y ? a.y : b.y;
    int x1 = a.x + a.w < b.x + b.w ? a.x + a.w : b.x + b.w, y1 = a.y + a.h < b.y + b.h ? a.y + a.h : b.y + b.h;
    return x1 > x0 && y1 > y0 ? pk_rect_of(x0, y0, x1 - x0, y1 - y0) : (pk_rect){ 0 };
}

uint32_t pk_mix(uint32_t a, uint32_t b, float t)
{
    int k = (int)(pk_clamp(t, 0, 1) * 256);
    uint32_t out = 0;
    for (int s = 0; s <= 16; s += 8) {
        int x = (int)(a >> s & 255), y = (int)(b >> s & 255);
        out |= (uint32_t)(x + (((y - x) * k) >> 8)) << s;
    }
    return out;
}

bool pk_gfx_begin(pk_gfx *g, uint32_t *px, int w, int h, uint8_t *said)
{
    make();
    memset(g, 0, sizeof *g);
    if (!made || w < 1 || h < 1 || w > PK_CELL * PK_CELLS_X || h > PK_CELL * PK_CELLS_Y) return false;
    g->px = px; g->w = w; g->h = h; g->said = said;
    g->all = true;
    pk_gfx_frame(g);
    return true;
}

void pk_gfx_frame(pk_gfx *g)
{
    g->said_n = 0;
    g->clip = pk_rect_of(0, 0, g->w, g->h);
}

static void *say(pk_gfx *g, kind_t kind, size_t size, pk_rect at)
{
    at = both(at, g->clip);
    size = (size + 7) & ~(size_t)7;
    if (!at.w || size > 60000) return NULL;
    if (g->said_n + size > PK_SAID_MOST) { g->too_much = true; return NULL; }
    said_t *s = (said_t *)(void *)(g->said + g->said_n);
    memset(s, 0, size);                                    // (the gaps between fields count in the sums too)
    s->kind = (uint16_t)kind; s->size = (uint16_t)size; s->at = at;
    g->said_n += size;
    return s;
}

pk_rect pk_clip(pk_gfx *g, pk_rect r)
{
    pk_rect was = g->clip;
    g->clip = both(r, pk_rect_of(0, 0, g->w, g->h));
    return was;
}

void pk_fill(pk_gfx *g, pk_rect r, uint32_t colour, int alpha)
{
    fill_t *f = say(g, FILL, sizeof *f, r);
    if (f) { f->colour = colour; f->alpha = pk_clampi(alpha, 0, 255); }
}

void pk_box(pk_gfx *g, pk_rect r, const pk_look *look)
{
    int out = look->glow_a > 0 ? look->glow_w : 0;
    if (r.w < 1 || r.h < 1) return;
    box_t *b = say(g, BOX, sizeof *b, pk_inset(r, -out));
    if (b) { b->box = r; b->look = *look; }
}

void pk_dot(pk_gfx *g, float x, float y, float r, uint32_t colour, float bright, float halo)
{
    if (bright <= 0.004f || r <= 0) return;
    float out = (halo > 0 ? r * HALO : r) + 1;
    int x0 = (int)floorf(x - out), y0 = (int)floorf(y - out);
    dot_t *d = say(g, DOT, sizeof *d, pk_rect_of(x0, y0, (int)ceilf(x + out) - x0 + 1, (int)ceilf(y + out) - y0 + 1));
    if (!d) return;
    d->x = (int32_t)lroundf(x * 16); d->y = (int32_t)lroundf(y * 16); d->r = (int32_t)lroundf(r * 16);
    if (d->r < 4) d->r = 4;
    d->colour = colour;
    d->bright = (int16_t)(pk_clamp(bright, 0, 1) * 256);
    d->halo = (int16_t)(pk_clamp(halo, 0, 2) * 256);
}

void pk_line(pk_gfx *g, float x0, float y0, float x1, float y1, float w, uint32_t colour, int alpha)
{
    float out = w / 2 + 1, left = fminf(x0, x1) - out, top = fminf(y0, y1) - out;
    line_t *l = say(g, LINE, sizeof *l, pk_rect_of((int)floorf(left), (int)floorf(top), (int)ceilf(pk_abs(x1 - x0) + 2 * out) + 2,
                                                  (int)ceilf(pk_abs(y1 - y0) + 2 * out) + 2));
    if (!l) return;
    l->x0 = (int32_t)lroundf(x0 * 16); l->y0 = (int32_t)lroundf(y0 * 16);
    l->x1 = (int32_t)lroundf(x1 * 16); l->y1 = (int32_t)lroundf(y1 * 16);
    l->w = (int32_t)lroundf(w * 16); l->colour = colour; l->alpha = pk_clampi(alpha, 0, 255);
}

// ---- words ----

static uint32_t next_letter(const char **at)               // UTF-8. What isn't, is a "?"
{
    const unsigned char *s = (const unsigned char *)*at;
    int n = s[0] < 0x80 ? 0 : (s[0] & 0xE0) == 0xC0 ? 1 : (s[0] & 0xF0) == 0xE0 ? 2 : (s[0] & 0xF8) == 0xF0 ? 3 : -1;
    uint32_t c = n <= 0 ? s[0] : s[0] & (0x3Fu >> n);
    (*at)++;
    if (n < 0) return '?';
    for (int i = 1; i <= n; i++) {
        if ((s[i] & 0xC0) != 0x80) return '?';
        c = c << 6 | (s[i] & 0x3F);
        (*at)++;
    }
    return c;
}

static int find_letter(const pk_face *f, uint32_t c)
{
    int low = 0, high = f->glyphs - 1;
    while (low <= high) {
        int mid = (low + high) / 2;
        if (f->glyph[mid].letter == c) return mid;
        if (f->glyph[mid].letter < c) low = mid + 1;
        else high = mid - 1;
    }
    return -1;
}

static int letter(const pk_face *f, uint32_t c, int *on)   // which, and how far it takes (1/64 pixel)
{
    int i = find_letter(f, c);
    if (i < 0) i = find_letter(f, '?');
    if (i < 0) i = find_letter(f, ' ');
    if (i < 0) { *on = 0; return -1; }
    *on = f->big && c >= '0' && c <= '9' ? f->digit : f->glyph[i].on;
    return i;
}

int pk_text_wide(pk_font f, const char *words)
{
    int all = 0, on;
    while (*words) { letter(&PK_FACES[f], next_letter(&words), &on); all += on; }
    return (all + 63) / 64;
}

int pk_text_high(pk_font f) { return PK_FACES[f].capital; }

int pk_text(pk_gfx *g, pk_font f, int x, int y, pk_side side, uint32_t colour, const char *words)
{
    int wide = pk_text_wide(f, words), size = PK_FACES[f].size;
    size_t n = strlen(words);
    if (side == PK_CENTRE) x -= wide / 2;
    if (side == PK_RIGHT) x -= wide;
    if (n > 4000) return wide;
    text_t *t = say(g, TEXT, sizeof *t + n + 1, pk_rect_of(x - 3, y - size - 2, wide + 6, size + size / 2 + 4));
    if (t) {
        t->x = (int16_t)x; t->y = (int16_t)y; t->font = (uint16_t)f; t->n = (uint16_t)n; t->colour = colour;
        memcpy(t->words, words, n + 1);
    }
    return wide;
}

void pk_text_fit(pk_font f, char *out, size_t size, const char *words, int wide)
{
    pk_copy(out, size, words);
    if (pk_text_wide(f, out) <= wide) return;
    int dots = pk_text_wide(f, "\xE2\x80\xA6"), all = 0, on;
    const char *s = words, *good = words;
    while (*s) {
        letter(&PK_FACES[f], next_letter(&s), &on);
        all += on;
        if ((all + 63) / 64 + dots > wide) break;
        good = s;
    }
    size_t n = (size_t)(good - words);
    while (n && words[n - 1] == ' ') n--;
    if (n + 4 > size) n = size > 4 ? size - 4 : 0;
    memcpy(out, words, n);
    pk_copy(out + n, size - n, "\xE2\x80\xA6");
}

int pk_text_lines(pk_gfx *g, pk_font f, pk_rect in, int apart, pk_side side, uint32_t colour, const char *words)
{
    int lines = 0, y = in.y + pk_text_high(f);
    while (*words) {
        const char *s = words, *end = NULL, *next = NULL;
        int all = 0, on;
        while (*s) {
            const char *before = s;
            uint32_t c = next_letter(&s);
            if (c == '\n') { end = before; next = s; break; }
            if (c == ' ') { end = before; next = s; }
            letter(&PK_FACES[f], c, &on);
            all += on;
            if ((all + 63) / 64 > in.w && c != ' ') {
                if (!end) { end = before > words ? before : s; next = end; }      // (one word wider than all of it)
                break;
            }
            if (!*s) { end = s; next = s; }
        }
        char line[256];
        size_t n = (size_t)(end - words) < sizeof line - 1 ? (size_t)(end - words) : sizeof line - 1;
        memcpy(line, words, n);
        line[n] = 0;
        pk_text(g, f, side == PK_LEFT ? in.x : side == PK_CENTRE ? in.x + in.w / 2 : in.x + in.w, y, side, colour, line);
        lines++;
        y += apart;
        words = next;
    }
    return lines;
}

// ---- drawing it ----

static inline void blend(uint32_t *px, uint32_t c, int a)  // a: 0 to 256
{
    uint32_t d = *px, rb = d & 0xFF00FF, gg = d & 0x00FF00;
    rb += (((c & 0xFF00FF) - rb) * (uint32_t)a) >> 8;
    gg += (((c & 0x00FF00) - gg) * (uint32_t)a) >> 8;
    *px = (rb & 0xFF00FF) | (gg & 0x00FF00);
}

static inline uint32_t dimmed(uint32_t c, uint32_t a)      // a: 0 to 256
{
    return ((c & 0xFF00FF) * a >> 8 & 0xFF00FF) | ((c >> 8 & 0xFF) * a & 0x00FF00);
}

static inline void shine(uint32_t *px, uint32_t c)         // light on top of light: each colour ends at 255
{
    uint32_t d = *px, low = (d & 0x7F7F7F) + (c & 0x7F7F7F), other = d ^ c;
    uint32_t over = ((d & c) | (other & low)) & 0x808080;
    *px = (low ^ (other & 0x808080)) | ((over << 1) - (over >> 7));
}

static void draw_fill(pk_gfx *g, const fill_t *f, pk_rect in)
{
    int a = f->alpha + (f->alpha >> 7);
    for (int y = in.y; y < in.y + in.h; y++) {
        uint32_t *row = g->px + (size_t)y * (size_t)g->w;
        if (a >= 256) for (int x = in.x; x < in.x + in.w; x++) row[x] = f->colour;
        else for (int x = in.x; x < in.x + in.w; x++) blend(&row[x], f->colour, a);
    }
}

static void draw_box(pk_gfx *g, const box_t *b, pk_rect in)
{
    const pk_look *l = &b->look;
    float hw = b->box.w / 2.0f, hh = b->box.h / 2.0f, cx = b->box.x + hw, cy = b->box.y + hh;
    float round = pk_clamp((float)l->round, 0, fminf(hw, hh)), edge = (float)l->edge_w / 10.0f;
    float glow_w = l->glow_a > 0 ? (float)l->glow_w : 0;
    int fill_a = l->fill_a + (l->fill_a >> 7), edge_a = l->edge_a + (l->edge_a >> 7), glow_a = l->glow_a + (l->glow_a >> 7);
    // everything this far in from the sides is the filling and nothing else
    float skin = round > edge + 1 ? round : edge + 1;
    for (int y = in.y; y < in.y + in.h; y++) {
        uint32_t *row = g->px + (size_t)y * (size_t)g->w;
        float py = y + 0.5f - cy, qy = pk_abs(py) - (hh - round);
        bool middle = pk_abs(py) < hh - edge - 1;
        int from = (int)ceilf(b->box.x + skin), to = (int)floorf(b->box.x + b->box.w - skin);      // (of the plain part)
        for (int x = in.x; x < in.x + in.w; x++) {
            if (middle && x >= from && x < to) {
                int end = to < in.x + in.w ? to : in.x + in.w;
                if (fill_a) for (; x < end; x++) blend(&row[x], l->fill, fill_a);
                x = end - 1;
                continue;
            }
            float px = x + 0.5f - cx, qx = pk_abs(px) - (hw - round), d;       // d: how far outside of it, less than 0 inside
            if (qx > 0 && qy > 0) d = sqrtf(qx * qx + qy * qy) - round;
            else d = (qx > qy ? qx : qy) - round;
            if (d >= 0.5f) {
                if (glow_w > 0 && d < glow_w) { float k = 1 - d / glow_w; blend(&row[x], l->glow, (int)((float)glow_a * k * k)); }
                continue;
            }
            float cover = d <= -0.5f ? 1 : 0.5f - d;
            if (glow_w > 0 && cover < 1) blend(&row[x], l->glow, (int)((float)glow_a * (1 - cover)));
            if (fill_a) blend(&row[x], l->fill, (int)((float)fill_a * cover));
            if (edge_a && edge > 0) {
                float in_edge = pk_clamp(d + edge + 0.5f, 0, 1) * cover;
                if (in_edge > 0) blend(&row[x], l->edge, (int)((float)edge_a * in_edge));
            }
        }
    }
}

// A round light: how bright it is so far from its middle. In 1/16 pixel, and without a division for each pixel, which
// small processors have to do by hand
typedef struct { int32_t in2, out2, reach; uint32_t edge, scale, halo; } round_t;

static round_t round_of(int32_t r, int halo)
{
    float far = halo ? (float)r * HALO : (float)r;
    int32_t r2 = r * r, half = r * 16;                     // the edge is one pixel wide: (r² - d²) / 2r, near enough
    return (round_t){ .in2 = r2 - half, .out2 = r2 + half, .reach = (int32_t)((far + 16) * (far + 16)),
                      .edge = (256u << 16) / (uint32_t)(2 * half), .scale = (uint32_t)(256.0f * 16777216.0f / (far * far)), .halo = (uint32_t)halo };
}

static inline uint32_t light_at(const round_t *o, int32_t d2)                  // 0 to 256
{
    uint32_t core = d2 <= o->in2 ? 256 : d2 >= o->out2 ? 0 : (uint32_t)(o->out2 - d2) * o->edge >> 16;
    if (core == 256 || !o->halo) return core;
    uint32_t at = (uint32_t)((uint64_t)(uint32_t)d2 * o->scale >> 24), light = at < 256 ? halo_of[at] * o->halo >> 8 : 0;
    return core > light ? core : light;
}

// The shapes of the larger dots, each worked out once: a plate's 96 wells are the same but for their light
#define STAMP 80
#define STAMPS 16
typedef struct { int32_t r; int16_t halo; uint8_t fx, fy; uint32_t used; uint8_t a[STAMP * STAMP]; } stamp_t;
static stamp_t stamps[STAMPS];
static uint32_t stamped;

static const uint8_t *stamp(const dot_t *d)                // its middle is in the middle of it
{
    uint8_t fx = (uint8_t)(d->x & 15), fy = (uint8_t)(d->y & 15);
    stamp_t *oldest = stamps;
    for (stamp_t *s = stamps; s < stamps + STAMPS; s++) {
        if (s->r == d->r && s->halo == d->halo && s->fx == fx && s->fy == fy) { s->used = ++stamped; return s->a; }
        if (stamped - s->used > stamped - oldest->used) oldest = s;
    }
    round_t o = round_of(d->r, d->halo);
    oldest->r = d->r; oldest->halo = d->halo; oldest->fx = fx; oldest->fy = fy;
    oldest->used = ++stamped;
    uint8_t *to = oldest->a;
    for (int y = 0; y < STAMP; y++)
        for (int x = 0; x < STAMP; x++) {
            int32_t dx = (x - STAMP / 2) * 16 + 8 - fx, dy = (y - STAMP / 2) * 16 + 8 - fy, d2 = dx * dx + dy * dy;
            uint32_t a = d2 > o.reach ? 0 : light_at(&o, d2);
            *to++ = (uint8_t)(a > 255 ? 255 : a);
        }
    return oldest->a;
}

static void draw_dot(pk_gfx *g, const dot_t *d, pk_rect in)
{
    uint32_t c = dimmed(d->colour, (uint32_t)d->bright);
    int far = d->halo ? (int)((float)d->r * HALO) : d->r;
    if (far > 6 * 16 && far < (STAMP / 2 - 2) * 16) {
        const uint8_t *a = stamp(d);
        int left = (d->x >> 4) - STAMP / 2, top = (d->y >> 4) - STAMP / 2;
        in = both(in, pk_rect_of(left, top, STAMP, STAMP));
        for (int y = in.y; y < in.y + in.h; y++) {
            uint32_t *to = g->px + (size_t)y * (size_t)g->w + in.x, *end = to + in.w;
            for (const uint8_t *m = a + (y - top) * STAMP + (in.x - left); to < end; to++, m++)
                if (*m) shine(to, dimmed(c, *m + (*m >> 7)));
        }
        return;
    }
    round_t o = round_of(d->r, d->halo);
    for (int y = in.y; y < in.y + in.h; y++) {
        uint32_t *row = g->px + (size_t)y * (size_t)g->w;
        int32_t dy = y * 16 + 8 - d->y, dy2 = dy * dy;
        if (dy2 > o.reach) continue;
        for (int x = in.x; x < in.x + in.w; x++) {
            int32_t dx = x * 16 + 8 - d->x, d2 = dx * dx + dy2;
            if (d2 > o.reach) continue;
            uint32_t a = light_at(&o, d2);
            if (a) shine(&row[x], dimmed(c, a));
        }
    }
}

static void draw_line(pk_gfx *g, const line_t *l, pk_rect in)
{
    float x0 = l->x0 / 16.0f, y0 = l->y0 / 16.0f, dx = l->x1 / 16.0f - x0, dy = l->y1 / 16.0f - y0, half = l->w / 32.0f;
    float long2 = dx * dx + dy * dy;
    for (int y = in.y; y < in.y + in.h; y++) {
        uint32_t *row = g->px + (size_t)y * (size_t)g->w;
        for (int x = in.x; x < in.x + in.w; x++) {
            float px = x + 0.5f - x0, py = y + 0.5f - y0;
            float t = long2 > 0 ? pk_clamp((px * dx + py * dy) / long2, 0, 1) : 0;
            float ex = px - t * dx, ey = py - t * dy, d = sqrtf(ex * ex + ey * ey);
            float cover = pk_clamp(half + 0.5f - d, 0, 1);
            if (cover > 0) blend(&row[x], l->colour, (int)((float)(l->alpha + (l->alpha >> 7)) * cover));
        }
    }
}

static void draw_text(pk_gfx *g, const text_t *t, pk_rect in)
{
    const pk_face *f = &PK_FACES[t->font];
    const char *s = t->words;
    int at = t->x * 64;
    while (*s) {
        uint32_t c = next_letter(&s);
        int on, i = letter(f, c, &on);
        if (i >= 0) {
            const pk_glyph *l = &f->glyph[i];
            int pad = f->big && c >= '0' && c <= '9' ? (f->digit - l->on) / 2 : 0;
            int gx = ((at + pad + 32) >> 6) + l->x, gy = t->y + l->y;
            const uint8_t *bits = drawn[t->font] + where[t->font][i];
            pk_rect r = both(pk_rect_of(gx, gy, l->w, l->h), in);
            for (int y = r.y; y < r.y + r.h; y++) {
                uint32_t *row = g->px + (size_t)y * (size_t)g->w;
                const uint8_t *from = bits + (size_t)(y - gy) * l->w;
                for (int x = r.x; x < r.x + r.w; x++) {
                    int a = from[x - gx];
                    if (a) blend(&row[x], t->colour, a + (a >> 7));
                }
            }
        }
        at += on;
    }
}

#define GRID 22                  // what is behind everything: a faint dot at every so many pixels

static void draw(pk_gfx *g, pk_rect in)
{
    static const uint32_t SPECK[3][3] = { { 0x030706, 0x07110F, 0x030706 }, { 0x07110F, 0x0B1A17, 0x07110F }, { 0x030706, 0x07110F, 0x030706 } };
    for (int y = in.y; y < in.y + in.h; y++) {
        uint32_t *row = g->px + (size_t)y * (size_t)g->w;
        memset(row + in.x, 0, (size_t)in.w * 4);
        int dy = y % GRID - GRID / 2;
        if (dy < 0 || dy > 2) continue;
        for (int x = in.x / GRID * GRID + GRID / 2; x < in.x + in.w; x += GRID)
            for (int dx = 0; dx < 3; dx++) if (x + dx >= in.x && x + dx < in.x + in.w) row[x + dx] = SPECK[dy][dx];
    }
    for (size_t at = 0; at < g->said_n;) {
        const said_t *s = (const said_t *)(const void *)(g->said + at);
        at += s->size;
        pk_rect r = both(s->at, in);
        if (!r.w) continue;
        switch ((kind_t)s->kind) {
        case FILL: draw_fill(g, (const fill_t *)(const void *)s, r); break;
        case BOX: draw_box(g, (const box_t *)(const void *)s, r); break;
        case DOT: draw_dot(g, (const dot_t *)(const void *)s, r); break;
        case LINE: draw_line(g, (const line_t *)(const void *)s, r); break;
        case TEXT: draw_text(g, (const text_t *)(const void *)s, r); break;
        }
    }
}

int pk_gfx_show(pk_gfx *g)
{
    int nx = (g->w + PK_CELL - 1) / PK_CELL, ny = (g->h + PK_CELL - 1) / PK_CELL;
    uint32_t *sums = g->sums[g->now], *was = g->sums[!g->now];
    for (int i = 0; i < nx * ny; i++) sums[i] = 2166136261u;
    for (size_t at = 0; at < g->said_n;) {
        const said_t *s = (const said_t *)(const void *)(g->said + at);
        const uint32_t *w = (const uint32_t *)(const void *)s;
        uint32_t sum = 2166136261u;
        for (size_t i = 0; i < s->size / 4u; i++) { sum = (sum ^ w[i]) * 16777619u; sum ^= sum >> 15; }    // (mix high bits down, or an upper-half change can miss the low bits the cell keeps)
        for (int y = s->at.y / PK_CELL; y <= (s->at.y + s->at.h - 1) / PK_CELL; y++)
            for (int x = s->at.x / PK_CELL; x <= (s->at.x + s->at.w - 1) / PK_CELL; x++)
                sums[y * nx + x] = (sums[y * nx + x] ^ sum) * 16777619u;
        at += s->size;
    }
    g->changed_n = 0;
    int most = (int)(sizeof g->changed / sizeof *g->changed);
    for (int y = 0; y < ny; y++)
        for (int x = 0; x < nx; x++) {
            if (!g->all && sums[y * nx + x] == was[y * nx + x]) continue;
            int from = x;
            while (x + 1 < nx && (g->all || sums[y * nx + x + 1] != was[y * nx + x + 1])) x++;
            pk_rect r = both(pk_rect_of(from * PK_CELL, y * PK_CELL, (x - from + 1) * PK_CELL, PK_CELL), pk_rect_of(0, 0, g->w, g->h));
            bool joined = false;
            for (int i = g->changed_n - 1; i >= 0 && !joined; i--) {           // onto one of the same width right above
                pk_rect *a = &g->changed[i];
                if (a->x == r.x && a->w == r.w && a->y + a->h == r.y) { a->h = (int16_t)(a->h + r.h); joined = true; }
            }
            if (joined) continue;
            if (g->changed_n == most) { g->changed[0] = pk_rect_of(0, 0, g->w, g->h); g->changed_n = 1; y = ny; break; }
            g->changed[g->changed_n++] = r;
        }
    for (int i = 0; i < g->changed_n && !g->dry; i++) draw(g, g->changed[i]);
    g->now = !g->now;
    g->all = false;
    return g->changed_n;
}
