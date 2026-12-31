#include "touch.h"

#include <math.h>
#include <stdlib.h>
#include <string.h>

#include "settings.h"

#define KEPT ((int)(sizeof((pk_touch *)0)->rx / sizeof(int)))
#define SETTLE_S 0.035           // a finger that is gone for less than this was there all the time
#define WILD 2                   // the first and the last few readings of a touch
#define SURE 3                   // so many that agree are a finger
#define OFF_BY 14.0              // pixels that a cross may be off once they are all known

static void map_to(pk_touch *t, int left, int top, double kx, double ky)
{
    for (int i = 0; i < 3; i++) { t->x[i] = (t->x[i] - (i == 2 ? left : 0)) * kx; t->y[i] = (t->y[i] - (i == 2 ? top : 0)) * ky; }
}

void pk_touch_begin(pk_touch *t, int x_low, int x_high, int y_low, int y_high, int w, int h)
{
    memset(t, 0, sizeof *t);
    if (x_high == x_low) x_high = x_low + w;               // (it doesn't say)
    if (y_high == y_low) y_high = y_low + h;
    t->w = w;
    t->h = h;
    t->x[0] = (double)(w - 1) / (x_high - x_low);
    t->x[2] = -x_low * t->x[0];
    t->y[1] = (double)(h - 1) / (y_high - y_low);
    t->y[2] = -y_low * t->y[1];
    t->near_x = abs(x_high - x_low) / 25 + 1;
    t->near_y = abs(y_high - y_low) / 25 + 1;
}

// It is one that a finger can be told from: neither of them is a line, and all is finite
static bool sound(const double x[3], const double y[3])
{
    for (int i = 0; i < 3; i++) if (!isfinite(x[i]) || !isfinite(y[i]) || fabs(x[i]) > 1e7 || fabs(y[i]) > 1e7) return false;
    double turn = x[0] * y[1] - x[1] * y[0], size = hypot(x[0], x[1]) * hypot(y[0], y[1]);
    return size > 1e-9 && fabs(turn) > 0.5 * size;
}

static bool three(const char *v, double out[3])
{
    for (int i = 0; i < 3; i++) {
        char *end;
        out[i] = strtod(v, &end);
        if (end == v) return false;
        v = end;
    }
    return !*v;
}

bool pk_touch_read(pk_touch *t, const char *text)
{
    char line[120];
    const char *v;
    double x[3], y[3];
    bool has_x = false, has_y = false;
    while (pk_next_line(&text, line, sizeof line)) {
        if ((v = pk_value(line, "x"))) has_x = three(v, x);
        else if ((v = pk_value(line, "y"))) has_y = three(v, y);
    }
    if (!has_x || !has_y || !sound(x, y)) return false;
    memcpy(t->x, x, sizeof x);
    memcpy(t->y, y, sizeof y);
    return true;
}

int pk_touch_write(const pk_touch *t, char *out, size_t size)
{
    return pk_format(out, size, "PuckOS touch 1\nx: %.9g %.9g %.9g\ny: %.9g %.9g %.9g\n", t->x[0], t->x[1], t->x[2], t->y[0], t->y[1], t->y[2]);
}

bool pk_touch_pointercal(pk_touch *t, const char *text, int left, int top, int wide, int high)
{
    double v[7];
    for (int i = 0; i < 7; i++) {
        char *end;
        v[i] = strtod(text, &end);
        if (end == text) return false;
        text = end;
    }
    if (v[6] == 0 || wide <= 0 || high <= 0) return false;
    pk_touch was = *t;
    for (int i = 0; i < 3; i++) { t->x[i] = v[i] / v[6]; t->y[i] = v[i + 3] / v[6]; }
    map_to(t, left, top, (double)t->w / wide, (double)t->h / high);
    if (sound(t->x, t->y)) return true;
    *t = was;
    return false;
}

static int up_first(const void *a, const void *b) { return (*(const int *)a > *(const int *)b) - (*(const int *)a < *(const int *)b); }

static int middle_of(const int *all, int from, int many)   // of the readings from..from+many-1, counted from the first
{
    int v[KEPT];
    for (int i = 0; i < many; i++) v[i] = all[(from + i) % KEPT];
    qsort(v, (size_t)many, sizeof *v, up_first);
    return v[many / 2];
}

void pk_touch_raw(pk_touch *t, bool pressed, int x, int y, double now)
{
    if (!pressed) { if (t->lifts == 0) t->lifts = now > 0 ? now : 1e-9; return; }
    if (t->lifts != 0 && now - t->lifts > SETTLE_S && !t->down) t->n = 0;
    t->lifts = 0;
    if (t->until_gone) return;
    int last = (t->n + KEPT - 1) % KEPT;
    if (t->n && t->n < SURE && (abs(x - t->rx[last]) > t->near_x || abs(y - t->ry[last]) > t->near_y)) t->n = 0;                 // (a wild one isn't a finger)
    if (t->n >= 2 * KEPT) t->n -= KEPT;
    t->rx[t->n % KEPT] = x;
    t->ry[t->n % KEPT] = y;
    t->n++;
}

bool pk_touch_tick(pk_touch *t, double now)
{
    bool was = t->down;
    int was_x = t->at_x, was_y = t->at_y;
    if (t->lifts != 0 && now - t->lifts > SETTLE_S) {
        t->down = t->until_gone = false;
        if (!was) t->n = 0;                                // (a finger that was: pk_touch_learn still wants its readings)
        return was;
    }
    if (t->n >= SURE && t->lifts == 0) {
        if (!was) t->down = true;
        int many = t->n < 5 ? t->n : 5;
        double x = middle_of(t->rx, t->n - many, many), y = middle_of(t->ry, t->n - many, many);
        t->at_x = (int)lround(pk_clamp((float)(t->x[0] * x + t->x[1] * y + t->x[2]), 0, (float)(t->w - 1)));
        t->at_y = (int)lround(pk_clamp((float)(t->y[0] * x + t->y[1] * y + t->y[2]), 0, (float)(t->h - 1)));
    }
    return t->down != was || (t->down && (t->at_x != was_x || t->at_y != was_y));
}

// ---- the crosses ----

void pk_touch_crosses(pk_touch *t, bool on)
{
    t->cross = on ? 1 : 0;
    t->failed = t->down = false;
    t->until_gone = t->n && t->lifts == 0;
    t->n = 0;
}

void pk_touch_cross(const pk_touch *t, int which, int *x, int *y)
{
    static const float AT[PK_CROSSES][2] = { { 0.08f, 0.1f }, { 0.92f, 0.1f }, { 0.92f, 0.9f }, { 0.08f, 0.9f }, { 0.5f, 0.5f } };
    which = pk_clampi(which, 1, PK_CROSSES);
    *x = (int)(AT[which - 1][0] * (float)t->w);
    *y = (int)(AT[which - 1][1] * (float)t->h);
}

// Of a, b, c in a * X + b * Y + c = to, for all the crosses: the ones that are off by the least
static bool fits(const pk_touch *t, const double *to, double out[3])
{
    double m[3][4] = { { 0 } };
    double mx = 0, my = 0;
    for (int i = 0; i < PK_CROSSES; i++) { mx += t->seen_x[i] / PK_CROSSES; my += t->seen_y[i] / PK_CROSSES; }
    for (int i = 0; i < PK_CROSSES; i++) {
        double row[4] = { t->seen_x[i] - mx, t->seen_y[i] - my, 1, to[i] };
        for (int r = 0; r < 3; r++) for (int c = 0; c < 4; c++) m[r][c] += row[r] * row[c];
    }
    for (int k = 0; k < 3; k++) {
        int best = k;
        for (int r = k + 1; r < 3; r++) if (fabs(m[r][k]) > fabs(m[best][k])) best = r;
        if (fabs(m[best][k]) < 1e-6) return false;
        for (int c = 0; c < 4; c++) { double v = m[k][c]; m[k][c] = m[best][c]; m[best][c] = v; }
        for (int r = 0; r < 3; r++) if (r != k) {
            double f = m[r][k] / m[k][k];
            for (int c = 0; c < 4; c++) m[r][c] -= f * m[k][c];
        }
    }
    out[0] = m[0][3] / m[0][0];
    out[1] = m[1][3] / m[1][1];
    out[2] = m[2][3] / m[2][2] - out[0] * mx - out[1] * my;
    return true;
}

pk_crossed pk_touch_learn(pk_touch *t)
{
    if (!t->cross || t->down || !t->n || t->lifts == 0) return PK_CROSS_NONE;
    int n = t->n, many = n - 2 * WILD;
    if (many > KEPT - WILD) many = KEPT - WILD;
    t->n = 0;
    if (many < 4) return PK_CROSS_NONE;                    // (only brushed)
    t->seen_x[t->cross - 1] = middle_of(t->rx, n - WILD - many, many);
    t->seen_y[t->cross - 1] = middle_of(t->ry, n - WILD - many, many);
    if (t->cross < PK_CROSSES) { t->cross++; return PK_CROSS_NEXT; }
    double to_x[PK_CROSSES], to_y[PK_CROSSES], x[3], y[3];
    bool good = true;
    for (int i = 0; i < PK_CROSSES; i++) { int a, b; pk_touch_cross(t, i + 1, &a, &b); to_x[i] = a; to_y[i] = b; }
    good = fits(t, to_x, x) && fits(t, to_y, y) && sound(x, y);
    for (int i = 0; good && i < PK_CROSSES; i++)
        good = hypot(x[0] * t->seen_x[i] + x[1] * t->seen_y[i] + x[2] - to_x[i], y[0] * t->seen_x[i] + y[1] * t->seen_y[i] + y[2] - to_y[i]) < OFF_BY;
    t->failed = !good;
    if (!good) { t->cross = 1; return PK_CROSS_AGAIN; }
    memcpy(t->x, x, sizeof x);
    memcpy(t->y, y, sizeof y);
    t->cross = 0;
    return PK_CROSS_DONE;
}
