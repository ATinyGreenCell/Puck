#include "guard.h"

#include <math.h>
#include <string.h>

#define SILENT_S 3.0             // without a reading
#define BLOCK_OVER 6.0f          // °C above what the block is ever told: a ramp shoots over by one or two
#define LID_OVER 10.0f
#define LEAP 25.0f               // °C from one reading to the next: nothing in there can do that
#define STUCK_S 25.0             // told to go up, at least by STUCK_GAP, without having gone up by STUCK_BY
#define STUCK_GAP 4.0f
#define STUCK_BY 0.8f
#define LID_STUCK_S 90.0         // the lid is slow
#define RISE_BY 4.0f             // getting warmer by so much, well above what is wanted...
#define RISE_ABOVE 5.0f
#define RISE_S 120.0             // ...within this time while it is told to be cooler,
#define RISE_OFF_S 10.0          // or within this one while it is off: a hot lid warms a block that is off, though not as
                                 //   fast as this, and a room gets warmer by the afternoon
#define OFF_LONG_S 1500.0        // off for so long, and nothing in there can be warm any more
#define OFF_WARM 60.0f
#define APART_S 5.0

void pk_guard_begin(pk_guard *g, const pk_profile *its)
{
    memset(g, 0, sizeof *g);
    g->its = its;
}

void pk_guard_clear(pk_guard *g) { pk_guard_begin(g, g->its); }

static pk_fault caught(pk_guard *g, pk_fault what, int where, float felt)
{
    g->fault = what;
    g->where = where;
    g->felt = felt;
    return what;
}

pk_fault pk_guard_tick(pk_guard *g, float dt, const pk_feel *feel, const pk_want *want)
{
    if (g->fault) return g->fault;
    if (!feel->fresh) {
        g->silent += dt;
        return g->silent > SILENT_S ? caught(g, PK_SILENT, 0, 0) : PK_SAFE;
    }
    dt += (float)g->silent;              // (since the last reading: what is told between two of them counts too)
    g->silent = 0;
    float more = dt > 0.5f ? g->its->heats * dt : 0;     // (after a pause in the readings it may have come so much further)
    int zones = g->its->zones;
    float low = 1000, high = -1000, want_low = 1000, want_high = -1000;
    for (int i = 0; i <= zones; i++) {
        bool lid = i == zones;
        if (lid && !(g->its->lid_high > 0)) break;         // (it has none)
        int at = lid ? PK_ZONES : i, where = lid ? 0 : i + 1;
        float t = lid ? feel->lid : feel->zone[i];
        bool on = lid ? want->lid_on : want->on;
        float to = !on ? -100 : lid ? want->lid : want->zone[i];
        if (!isfinite(t) || t < -25 || t > 160) return caught(g, PK_NONSENSE, where, t);
        if (g->known && pk_abs(t - g->last[at]) > LEAP + more) return caught(g, PK_NONSENSE, where, t);
        if (t > (lid ? g->its->lid_high + LID_OVER : g->its->hottest + BLOCK_OVER)) return caught(g, PK_TOO_HOT, where, t);
        if (!lid) {
            if (t < low) low = t;
            if (t > high) high = t;
            if (want->zone[i] < want_low) want_low = want->zone[i];
            if (want->zone[i] > want_high) want_high = want->zone[i];
        }
        if (!g->known) g->from[at] = g->rose_from[at] = t;

        if (!g->known || to != g->told[at]) {              // (what it did until now, it did as it was told)
            g->told[at] = to;
            g->from[at] = g->rose_from[at] = g->fell_from[at] = t;
            g->since[at] = g->rises[at] = g->still[at] = 0;
        }

        // told to go up, and it doesn't. (A slow ramp is told to be slow: it is given as much longer)
        double patience = lid ? LID_STUCK_S : STUCK_S / (double)pk_clamp(want->speed, 0.02f, g->its->heats);
        if (to - t > STUCK_GAP && t - g->from[at] < STUCK_BY) {
            if ((g->since[at] += dt) > patience) return caught(g, PK_NOT_HEATING, where, t);
        } else { g->since[at] = 0; g->from[at] = t; }

        // well above what is wanted, and getting warmer all the same
        if (g->known && t - (on ? to : g->its->coldest) > RISE_ABOVE && t > g->rose_from[at] - 0.5f) {
            g->rises[at] += dt;
            if (t - g->rose_from[at] > RISE_BY) return caught(g, PK_WONT_STOP, where, t);
            if (g->rises[at] > (on ? RISE_S : RISE_OFF_S)) { g->rises[at] = 0; g->rose_from[at] = t; }
        } else { g->rises[at] = 0; g->rose_from[at] = t; }
        // told to be much cooler, well above any room, and it stays as it is: its sensor has stopped, or a heater hasn't
        if (!lid && on && t - to > STUCK_GAP && t > 45 && g->fell_from[at] - t < STUCK_BY) {
            if ((g->still[at] += dt) > STUCK_S / (double)pk_clamp(want->speed, 0.02f, 1)) return caught(g, PK_WONT_STOP, where, t);
        } else { g->still[at] = 0; g->fell_from[at] = t; }
        g->off[at] = on ? 0 : g->off[at] + dt;
        if (g->off[at] > OFF_LONG_S && t > OFF_WARM) return caught(g, PK_WONT_STOP, where, t);
        g->last[at] = t;
    }
    g->known = true;
    // on their way they may be apart by more than they are told to be, though not by much, nor for long
    bool apart = want->on && high - low > g->its->spread_most + (want_high - want_low) / 2 + 5;
    g->apart = apart ? g->apart + dt : 0;
    return g->apart > APART_S ? caught(g, PK_APART, 0, high - low) : PK_SAFE;
}

void pk_guard_words(const pk_guard *g, char *out, size_t size)
{
    char what[24];
    if (g->where) pk_format(what, sizeof what, "Zone %d", g->where);
    else pk_copy(what, sizeof what, "The lid");
    switch (g->fault) {
    case PK_SAFE: pk_copy(out, size, ""); break;
    case PK_SILENT: pk_copy(out, size, "The sensors don't answer any more."); break;
    case PK_NONSENSE: pk_format(out, size, "%s: its sensor says something that can't be. It may be loose.", what); break;
    case PK_TOO_HOT: pk_format(out, size, "%s got too hot: %.0f °C.", what, (double)g->felt); break;
    case PK_NOT_HEATING: pk_format(out, size, "%s doesn't get any warmer. It stays at %.0f °C.", what, (double)g->felt); break;
    case PK_WONT_STOP: pk_format(out, size, "%s gets warmer though it shouldn't: %.0f °C.", what, (double)g->felt); break;
    case PK_APART: pk_format(out, size, "The zones of the block are %.0f °C apart.", (double)g->felt); break;
    }
}
