#include "thermal.h"

#include <math.h>
#include <string.h>

void pk_thermal_begin(pk_thermal *t, const pk_profile *its, float room)
{
    memset(t, 0, sizeof *t);
    t->its = its;
    t->room = t->lid = room;
    t->dice = 2463534242u;
    for (int z = 0; z < its->zones; z++) t->zone[z] = room;
}

static float jitter(pk_thermal *t)       // a sensor's last digit is never still
{
    t->dice ^= t->dice << 13; t->dice ^= t->dice >> 17; t->dice ^= t->dice << 5;
    return ((float)(t->dice % 1000) / 1000.0f - 0.5f) * 0.03f;
}

static void small_tick(pk_thermal *t, float dt, const pk_want *want)
{
    const pk_profile *p = t->its;
    float before[PK_ZONES];
    memcpy(before, t->zone, sizeof before);
    for (int z = 0; z < p->zones; z++) {
        float now = before[z];
        float leak = (t->room - now) / 240.0f;
        float pump = 0;
        if (want->on) {
            // As fast as it is told to, and gently at the end. A Peltier cools the worse, the colder it is already.
            float up = want->speed < p->heats ? want->speed : p->heats;
            float down = p->cools * pk_clamp((now + 12) / 60, 0.12f, 1);
            if (want->speed < down) down = want->speed;
            pump = pk_clamp((want->zone[z] - now) * 1.6f, -down, up) - leak;
        }
        if (t->broken == PK_DEAD_HEATER && t->where == z) pump = 0;
        if (t->broken == PK_STUCK_ON && t->where == z) pump = p->heats * 0.6f;
        if (now > p->hottest + 10) t->fuse_gone = true;
        if (t->fuse_gone && pump > 0) pump = 0;
        for (int o = z - 1; o <= z + 1; o += 2)
            if (o >= 0 && o < p->zones) leak += (before[o] - now) / 400.0f;
        t->going[z] += (pump + leak - t->going[z]) * (1 - expf(-dt / 0.35f));     // (it has some inertia)
        t->zone[z] += t->going[z] * dt;
    }
    float lid = (t->room - t->lid) / 900.0f;
    if (want->lid_on) lid += pk_clamp((want->lid - t->lid) * 0.12f, 0, 1.6f);
    t->lid += lid * dt;
}

void pk_thermal_tick(pk_thermal *t, float dt, const pk_want *want, pk_feel *feel)
{
    for (float left = dt; left > 1e-6f; left -= 0.05f) small_tick(t, left < 0.05f ? left : 0.05f, want);
    memset(feel, 0, sizeof *feel);
    feel->fresh = t->broken != PK_DEAF;
    for (int z = 0; z < t->its->zones; z++) {
        feel->zone[z] = t->zone[z] + jitter(t);
        if (t->broken == PK_LOOSE && t->where == z) feel->zone[z] = -40;
    }
    feel->lid = t->lid + jitter(t);
}
