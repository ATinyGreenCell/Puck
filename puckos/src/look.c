#include "look.h"

#include <math.h>
#include <string.h>

#define TAU 6.2831853f

uint32_t pk_warmth(float temp)
{
    static const struct { float t; uint32_t c; } STOP[] = { { 4, PK_VIOLET }, { 37, PK_TEAL }, { 58, PK_MINT }, { 74, PK_AMBER }, { 95, PK_CORAL } };
    enum { N = sizeof STOP / sizeof *STOP };
    if (!(temp > STOP[0].t)) return STOP[0].c;
    for (int i = 1; i < N; i++)
        if (temp < STOP[i].t) return pk_mix(STOP[i - 1].c, STOP[i].c, (temp - STOP[i - 1].t) / (STOP[i].t - STOP[i - 1].t));
    return STOP[N - 1].c;
}

void pk_count_words(char *out, size_t size, double seconds)
{
    int s = seconds > 0 ? (int)(seconds + 0.5) : 0;
    if (s >= 3600) pk_format(out, size, "%d:%02d:%02d", s / 3600, s / 60 % 60, s % 60);
    else pk_format(out, size, "%d:%02d", s / 60, s % 60);
}

void pk_temp_words(char *out, size_t size, float temp)
{
    int t = (int)lroundf(temp * 10);
    const char *minus = t < 0 ? "-" : "";
    if (t < 0) t = -t;
    if (t % 10) pk_format(out, size, "%s%d.%d", minus, t / 10, t % 10);
    else pk_format(out, size, "%s%d", minus, t / 10);
}

void pk_card(pk_gfx *g, pk_rect r, uint32_t edge, int edge_a)
{
    pk_box(g, r, &(pk_look){ .round = 22, .fill = 0x060E0D, .fill_a = 255, .edge = edge, .edge_a = edge_a, .edge_w = 12 });
}

void pk_arrow(pk_gfx *g, float x, float y, float size, int way, uint32_t colour)
{
    float h = size / 2, k = size * 0.28f;
    float ax = way == 0 ? k : way == 1 ? -k : -h, ay = way == 2 ? k : way == 3 ? -k : -h;
    float bx = way == 0 ? -k : way == 1 ? k : 0, by = way == 2 ? -k : way == 3 ? k : 0;
    float cx = way < 2 ? ax : h, cy = way < 2 ? h : ay;
    pk_line(g, x + ax, y + ay, x + bx, y + by, 3, colour, 255);
    pk_line(g, x + bx, y + by, x + cx, y + cy, 3, colour, 255);
}

// ---- the plate ----

void pk_plate(pk_gfx *g, pk_rect r, const pk_profile *its, const pk_plate_look *how, double t)
{
    int edge = how->letters ? 18 : 0;
    float pitch = fminf((float)(r.w - edge) / (float)its->columns, (float)(r.h - edge) / (float)its->rows);
    if (pitch > 16) pitch = floorf(pitch);                 // (in whole pixels they all have the same shape: gfx.c draws that far faster)
    float x0 = floorf(r.x + edge + ((float)(r.w - edge) - pitch * (float)its->columns) / 2 + pitch / 2);
    float y0 = floorf(r.y + edge + ((float)(r.h - edge) - pitch * (float)its->rows) / 2 + pitch / 2);
    float cx = (float)(its->columns - 1) / 2, cy = (float)(its->rows - 1) / 2;
    if (how->letters) {
        char c[4];
        for (int i = 0; i < its->columns; i++) {
            pk_format(c, sizeof c, "%d", i + 1);
            pk_text(g, PK_TINY, (int)(x0 + pitch * (float)i), (int)(y0 - pitch / 2 - 5), PK_CENTRE, PK_FAINT, c);
        }
        for (int i = 0; i < its->rows; i++) {
            pk_format(c, sizeof c, "%c", 'A' + i % 26);
            pk_text(g, PK_TINY, (int)(x0 - pitch / 2 - 8), (int)(y0 + pitch * (float)i + 5), PK_CENTRE, PK_FAINT, c);
        }
    }
    bool differ = false;
    for (int z = 1; z < its->zones; z++) differ = differ || pk_abs(how->temp[z] - how->temp[0]) > 1.5f;
    for (int c = 0; c < its->columns; c++) {
        int z = c * its->zones / its->columns;
        uint32_t colour = pk_warmth(how->temp[z]);
        for (int i = 0; i < its->rows; i++) {
            float dx = (float)c - cx, dy = (float)i - cy, far = sqrtf(dx * dx + dy * dy);
            // a slow swell when it rests, and waves that run outwards while it heats and inwards while it cools. In few
            // steps, so that a dot which hardly changes isn't drawn again (gfx.h)
            float wave = how->going ? sinf((float)fmod(t * 3.2, 6.2831853) - (float)how->going * far * 0.85f)
                                    : sinf((float)fmod(t * 0.7, 6.2831853) - (dx + dy * 0.6f) * 0.32f);
            float swing = how->going ? 0.30f : 0.16f;
            float bright = how->bright * (1 - swing + swing * roundf(wave * 3) / 3);
            pk_dot(g, x0 + pitch * (float)c, y0 + pitch * (float)i, pitch * 0.27f, colour, bright, 0.75f);
            pk_dot(g, x0 + pitch * (float)c, y0 + pitch * (float)i, pitch * 0.13f, 0x404040, bright, 0);        // (a well has a bottom)
        }
    }
    if (differ)
        for (int z = 1; z < its->zones; z++) {
            float x = x0 + pitch * ((float)(z * its->columns / its->zones) - 0.5f);
            pk_line(g, x, y0 - pitch * 0.4f, x, y0 + pitch * ((float)its->rows - 0.6f), 1.2f, PK_TEAL, 70);
        }
}

// ---- a protocol's shape ----

static int all_steps(const pk_protocol *p)
{
    int n = 0;
    for (int i = 0; i < p->n; i++) n += p->stage[i].n;
    return n;
}

pk_graph pk_graph_of(const pk_protocol *p, pk_rect r, float least_w)
{
    int n = all_steps(p);
    pk_graph gr = { .in = r, .step_w = (float)r.w / (float)(n > 0 ? n : 1) };
    if (gr.step_w > 190) gr.step_w = 190;
    if (gr.step_w < least_w) gr.step_w = least_w;
    gr.wide = gr.step_w * (float)n;
    return gr;
}

static float graph_x(const pk_graph *gr, int nth, float move)
{
    float spare = gr->wide < gr->in.w ? ((float)gr->in.w - gr->wide) / 2 : 0;
    return (float)gr->in.x + spare + gr->step_w * (float)nth - move;
}

pk_rect pk_graph_step(const pk_graph *gr, const pk_protocol *p, int stage, int step, float move)
{
    int nth = step;
    for (int i = 0; i < stage; i++) nth += p->stage[i].n;
    return pk_rect_of((int)graph_x(gr, nth, move), gr->in.y, (int)gr->step_w, gr->in.h);
}

static float height_of(pk_rect in, float temp) { return (float)(in.y + in.h) - (float)in.h * pk_clamp(temp, 0, 100) / 100; }

static void slope(pk_gfx *g, float x0, float t0, float x1, float t1, pk_rect in, float w, float bright)
{
    int parts = 1 + (int)(pk_abs(t1 - t0) / 14);           // (so that the colour changes on the way)
    for (int i = 0; i < parts; i++) {
        float a = (float)i / (float)parts, b = (float)(i + 1) / (float)parts, ta = t0 + (t1 - t0) * a, tb = t0 + (t1 - t0) * b;
        pk_line(g, x0 + (x1 - x0) * a, height_of(in, ta), x0 + (x1 - x0) * b, height_of(in, tb), w,
                pk_mix(0, pk_warmth((ta + tb) / 2), bright), 255);
    }
}

void pk_graph_draw(pk_gfx *g, const pk_protocol *p, pk_rect r, const pk_graph_look *how)
{
    pk_graph gr = pk_graph_of(p, r, how->least_w);
    pk_rect line = pk_rect_of(r.x, r.y + (how->words ? 54 : 32), r.w, r.h - (how->words ? 92 : 44));
    int zones = pk_zones_differ(p) ? p->zones : 1, nth = 0, lit = -1;
    for (int i = 0, k = 0; i < p->n; i++)
        for (int j = 0; j < p->stage[i].n; j++, k++)
            if (i == how->stage && j == how->step) lit = k;
    float before[PK_ZONES], before_x = 0;
    char words[24];
    for (int i = 0; i < p->n; i++) {
        const pk_stage *s = &p->stage[i];
        float x0 = graph_x(&gr, nth, how->move), x1 = x0 + gr.step_w * (float)s->n;
        bool here = i == how->stage;
        pk_box(g, pk_rect_of((int)x0 + 3, r.y, (int)(x1 - x0) - 6, r.h),
               &(pk_look){ .round = 14, .fill = PK_TEAL, .fill_a = here ? 14 : 6, .edge = PK_TEAL, .edge_a = here ? 90 : 34, .edge_w = 10 });
        if (s->repeat > 1) {
            pk_format(words, sizeof words, "\xC3\x97%d", s->repeat);
            pk_text(g, how->words ? PK_BOLD : PK_SMALL, (int)((x0 + x1) / 2), r.y + (how->words ? 24 : 19), PK_CENTRE, here ? PK_TEXT : PK_DIM, words);
        }
        for (int j = 0; j < s->n; j++, nth++) {
            const pk_step *st = &s->step[j];
            float x = graph_x(&gr, nth, how->move), from = x + gr.step_w * 0.26f, to = x + gr.step_w * 0.80f, top = 1000;
            float bright = lit < 0 || nth >= lit || how->done_before == 0 ? 1 : 0.42f;
            if (nth == lit)
                pk_box(g, pk_rect_of((int)x + 6, r.y + (how->words ? 32 : 24), (int)gr.step_w - 12, r.h - (how->words ? 38 : 28)),
                       &(pk_look){ .round = 12, .fill = PK_TEAL, .fill_a = 26, .edge = PK_TEAL, .edge_a = 110, .edge_w = 12 });
            for (int z = 0; z < zones; z++) {
                float t = (float)st->temp[z] / 10;
                if (nth) slope(g, before_x, before[z], from, t, line, 2.4f, bright * 0.75f);
                pk_line(g, from, height_of(line, t), to, height_of(line, t), nth == lit ? 5 : 4, pk_mix(0, pk_warmth(t), bright), 255);
                before[z] = t;
                if (height_of(line, t) < top) top = height_of(line, t);
            }
            if (nth == lit && how->along >= 0) {           // where it is
                float a = how->along, t = before[zones / 2], px, py;
                if (a < 0.5f && nth) { px = x + (from - x) * a * 2; py = height_of(line, t); }
                else { px = from + (to - from) * pk_clamp((a - 0.5f) * 2, 0, 1); py = height_of(line, t); }
                pk_dot(g, px, py, 5.5f, pk_warmth(t), 1, 1.2f);
                pk_dot(g, px, py, 3, 0x808080, 1, 0);
            }
            before_x = to;
            if (how->words) {
                uint32_t ink = nth == lit ? PK_TEXT : pk_mix(0, PK_TEXT, bright * 0.86f);
                float mid = (from + to) / 2;
                int16_t lo = st->temp[0], hi = st->temp[0];   // the real spread, not just first vs last (55/60/55 was "55–55°")
                for (int z = 1; z < zones; z++) { if (st->temp[z] < lo) lo = st->temp[z]; if (st->temp[z] > hi) hi = st->temp[z]; }
                if (zones > 1 && lo != hi) {
                    char a[10], b[10];
                    pk_temp_words(a, sizeof a, (float)lo / 10);
                    pk_temp_words(b, sizeof b, (float)hi / 10);
                    pk_format(words, sizeof words, "%s\xE2\x80\x93%s\xC2\xB0", a, b);
                } else {
                    char a[10];
                    pk_temp_words(a, sizeof a, (float)st->temp[0] / 10);
                    pk_format(words, sizeof words, "%s\xC2\xB0", a);
                }
                pk_font f = pk_text_wide(PK_BOLD, words) < gr.step_w - 8 ? PK_BOLD : pk_text_wide(PK_SMALL, words) < gr.step_w - 4 ? PK_SMALL : PK_TINY;
                pk_text(g, f, (int)mid, (int)top - 9, PK_CENTRE, ink, words);
                int base = r.y + r.h - 12;
                if (st->hold == PK_FOREVER) pk_text(g, PK_BOLD, (int)mid, base + 2, PK_CENTRE, ink, "\xE2\x88\x9E");
                else {
                    if (st->hold >= 3600 && st->hold % 3600 == 0) pk_format(words, sizeof words, "%d h", (int)(st->hold / 3600));
                    else if (st->hold >= 60 && st->hold < 3600 && st->hold % 60 == 0) pk_format(words, sizeof words, "%d min", (int)(st->hold / 60));
                    else if (st->hold < 60) pk_format(words, sizeof words, "%d s", (int)st->hold);
                    else pk_count_words(words, sizeof words, st->hold);
                    pk_text(g, pk_text_wide(PK_SMALL, words) < gr.step_w - 4 ? PK_SMALL : PK_TINY, (int)mid, base, PK_CENTRE, nth == lit ? PK_TEXT : pk_mix(0, PK_DIM, bright), words);
                }
                if (st->more_temp || st->more_hold) {      // it changes from cycle to cycle
                    int way = (st->more_temp ? st->more_temp : st->more_hold) < 0 ? 3 : 2;
                    pk_arrow(g, x + gr.step_w - 16, (float)r.y + 44, 10, way, PK_AMBER);
                }
            }
        }
    }
}

void pk_shape(pk_gfx *g, pk_rect r, const uint8_t *temps, int n, uint32_t cuts)
{
    if (n < 1) return;
    float w = (float)r.w / (float)n;
    for (int i = 0; i < n; i++) {
        float x = (float)r.x + w * (float)i, t = temps[i];
        if (i) slope(g, x - w * 0.22f, temps[i - 1], x + w * 0.22f, t, r, 1.6f, 0.55f);
        pk_line(g, x + w * 0.22f, height_of(r, t), x + w * 0.78f, height_of(r, t), 3, pk_warmth(t), 255);
        if (i && (cuts >> i & 1)) pk_line(g, x, (float)r.y, x, (float)(r.y + r.h), 1, PK_TEAL, 36);
    }
}

// ---- Puck ----

// The same figure as on the watch and on the dashboard (watch/app/src/main/java/net/puck/watch/Cloud.kt, phage()): eyes, a
// head with twenty faces, a collar, a tail, a base plate, and six legs.
static float corner[12][3];
static int edge[30][2], edges;

static void build(void)
{
    corner[0][1] = 1;
    corner[11][1] = -1;
    for (int k = 0; k < 5; k++) {
        float a = (float)k * TAU / 5 + TAU / 4, b = ((float)k + 0.5f) * TAU / 5 + TAU / 4;
        corner[1 + k][0] = 0.894f * cosf(a); corner[1 + k][1] = 0.447f; corner[1 + k][2] = 0.894f * sinf(a);
        corner[6 + k][0] = 0.894f * cosf(b); corner[6 + k][1] = -0.447f; corner[6 + k][2] = 0.894f * sinf(b);
    }
    for (int i = 0; i < 12; i++)
        for (int j = i + 1; j < 12; j++) {
            float d = 0;
            for (int c = 0; c < 3; c++) d += (corner[i][c] - corner[j][c]) * (corner[i][c] - corner[j][c]);
            if (d < 1.3f && edges < 30) { edge[edges][0] = i; edge[edges++][1] = j; }
        }
}

static float chance(unsigned i, unsigned k)                // the same for the same dot, each time
{
    unsigned h = i * 2654435761u ^ k * 2246822519u;
    h ^= h >> 15; h *= 2246822519u; h ^= h >> 13;
    return (float)(h % 10007) / 10007;
}

void pk_puck_small(pk_gfx *g, float x, float y, float size, uint32_t colour, double t)
{
    static const float HEAD[7][2] = { { 0, 1 }, { 0.80f, 0.60f }, { 0.80f, -0.10f }, { 0, -0.48f }, { -0.80f, -0.10f }, { -0.80f, 0.60f }, { 0, 1 } };
    static const float LEG[2][3][2] = { { { 0.12f, -1.02f }, { 0.62f, -0.70f }, { 0.86f, -1.32f } }, { { 0.10f, -1.02f }, { 0.30f, -0.80f }, { 0.42f, -1.32f } } };
    float s = size * 0.42f, up = y - size * 0.06f, w = size / 24;
    bool shut = fmod(t / 4.3, 1) > 0.965;
    for (int i = 0; i < 6; i++) pk_line(g, x + HEAD[i][0] * s * 0.72f, up - HEAD[i][1] * s * 0.9f, x + HEAD[i + 1][0] * s * 0.72f, up - HEAD[i + 1][1] * s * 0.9f, w, colour, 255);
    pk_line(g, x, up + 0.48f * s * 0.9f, x, up + 1.02f * s, w * 1.5f, colour, 255);
    pk_line(g, x - 0.2f * s, up + 1.02f * s, x + 0.2f * s, up + 1.02f * s, w, colour, 255);
    for (int side = -1; side <= 1; side += 2)
        for (int l = 0; l < 2; l++)
            for (int i = 0; i < 2; i++)
                pk_line(g, x + (float)side * LEG[l][i][0] * s, up - LEG[l][i][1] * s, x + (float)side * LEG[l][i + 1][0] * s, up - LEG[l][i + 1][1] * s, w * (l ? 0.7f : 0.9f), colour, l ? 150 : 255);
    for (int side = -1; side <= 1; side += 2) {
        if (shut) pk_line(g, x + (float)side * 0.24f * s - 2, up - 0.26f * s, x + (float)side * 0.24f * s + 2, up - 0.26f * s, w, PK_TEXT, 255);
        else pk_dot(g, x + (float)side * 0.24f * s, up - 0.26f * s, size / 17, PK_TEXT, 1, 0.8f);
    }
}

void pk_puck(pk_gfx *g, float x, float y, float size, uint32_t colour, double time, int dots)
{
    if (!edges) build();
    float t = (float)fmod(time, 3600), yaw = 0.75f * sinf(t * 0.4f), breath = 1 + 0.02f * sinf(t * 1.9f);
    float scale = size / 1.32f, cy = cosf(yaw), sy = sinf(yaw), ct = cosf(0.16f), st = sinf(0.16f);
    bool shut = fmodf(t / 4.3f, 1) > 0.965f;
    for (int i = 0; i < dots; i++) {
        unsigned u = (unsigned)i;
        float f = ((float)i + 0.5f) / (float)dots, a = chance(u, 1), b = chance(u, 2), c = chance(u, 3);
        float px, py, pz, tint = 0, light = 1;
        if (f < 0.11f) {
            float r = 0.05f * sqrtf(a);
            px = (c < 0.5f ? -0.1f : 0.1f) + r * cosf(b * TAU); py = 0.26f + r * 1.35f * (shut ? 0.12f : 1) * sinf(b * TAU); pz = 0.21f;
            tint = 1; light = 1.3f;
        } else if (f < 0.50f) {
            const int *e = edge[(int)((f - 0.11f) / 0.39f * (float)edges) % edges];
            float m[3];
            for (int k = 0; k < 3; k++) m[k] = corner[e[0]][k] + (corner[e[1]][k] - corner[e[0]][k]) * a;
            px = m[0] * 0.31f * breath + (b - 0.5f) * 0.016f; py = 0.27f + m[1] * 0.37f * breath + (c - 0.5f) * 0.016f; pz = m[2] * 0.31f * breath;
        } else if (f < 0.55f) { px = 0.105f * cosf(a * TAU); py = -0.125f + (b - 0.5f) * 0.015f; pz = 0.105f * sinf(a * TAU); tint = 0.5f; }
        else if (f < 0.73f) { px = 0.055f * cosf(a * TAU); py = -0.14f - 0.27f * floorf(b * 9) / 8; pz = 0.055f * sinf(a * TAU); light = 0.85f; }
        else if (f < 0.78f) { px = 0.125f * cosf(a * TAU); py = -0.42f; pz = 0.125f * sinf(a * TAU); tint = 0.5f; }
        else {
            float leg = floorf(c * 6), th = (leg + 0.5f) / 6 * TAU, lift = 0.05f * powf(fmaxf(0, sinf(t * 1.3f + leg * 2.1f)), 4), r, h;
            if (a < 0.45f) { float k = a / 0.45f; r = 0.11f + 0.25f * k; h = -0.42f + 0.2f * k; }
            else { float k = (a - 0.45f) / 0.55f; r = 0.36f + 0.13f * k; h = -0.22f - 0.37f * k; }
            px = r * cosf(th) + (b - 0.5f) * 0.012f; py = h + lift * a; pz = r * sinf(th); light = 0.85f;
        }
        float rx = px * cy + pz * sy, rz = pz * cy - px * sy, ry = py * ct - rz * st, deep = rz * ct + py * st;
        float near = pk_clamp(0.62f + deep * 0.9f, 0.18f, 1);
        pk_dot(g, x + rx * scale, y - ry * scale, fmaxf(0.7f, size / 95) * (0.8f + 0.4f * near), pk_mix(colour, PK_TEXT, tint), near * light * 0.95f,
               size > 90 ? 0.5f : 0.35f);
    }
}
