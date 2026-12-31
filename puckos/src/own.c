#include "own.h"

#include <string.h>

#define STEP 0.1f                // seconds: ten times a second it is looked at and told again

static bool own_begin(pk_doer *d, const pk_protocol *p, const char *called, pk_place from, pk_say *why)
{
    (void)called;
    pk_own *o = (pk_own *)d;
    if (o->g.fault) { pk_copy(why->words, sizeof why->words, "Not before the fault has been seen to."); return false; }
    if (pk_protocol_check(p, o->its, why) == PK_NOT) return false;
    pk_engine_go_on_from(&o->e, o->its, p, from);
    return true;
}

static bool running(pk_own *o, pk_say *why)
{
    if (pk_engine_on(&o->e)) return true;
    pk_copy(why->words, sizeof why->words, "Nothing is running.");
    return false;
}

static bool own_pause(pk_doer *d, bool paused, pk_say *why)
{
    pk_own *o = (pk_own *)d;
    if (!running(o, why)) return false;
    pk_engine_pause(&o->e, paused);
    return true;
}

static bool own_next(pk_doer *d, pk_say *why)
{
    pk_own *o = (pk_own *)d;
    if (!running(o, why)) return false;
    pk_engine_next(&o->e);
    return true;
}

static bool own_end(pk_doer *d, bool any, pk_say *why)
{
    (void)any;
    (void)why;
    pk_own *o = (pk_own *)d;
    pk_engine_end(&o->e);
    memset(&o->want, 0, sizeof o->want);
    return true;
}

static void own_clear(pk_doer *d) { pk_guard_clear(&((pk_own *)d)->g); }

static void step(pk_own *o, float dt)
{
    pk_feel feel;
    o->block->tick(o->block, dt, &o->want, &feel);
    if (feel.fresh) { o->feel = feel; o->silent = 0; }
    else { o->feel.fresh = false; o->silent += dt; }
    pk_engine_tick(&o->e, dt, &feel, &o->want);
    if (pk_guard_tick(&o->g, dt, &feel, &o->want)) {
        pk_engine_end(&o->e);
        memset(&o->want, 0, sizeof o->want);
    }
}

static double left(pk_own *o)                             // reckoned once a second, and at each new step
{
    const pk_engine *e = &o->e;
    bool same = o->left_from.stage == e->at.stage && o->left_from.cycle == e->at.cycle && o->left_from.step == e->at.step && o->left_phase == e->phase;
    double since = e->ran - o->left_at;
    if (!same || e->paused || since < 0 || since >= 1) {
        o->left = pk_engine_left(e);
        o->left_at = e->ran;
        o->left_from = e->at;
        o->left_phase = e->phase;
        since = 0;
    }
    return o->left > since ? o->left - since : 0;
}

static void own_tick(pk_doer *d, float dt, pk_how *how)
{
    pk_own *o = (pk_own *)d;
    for (o->owed += dt; o->owed >= (double)STEP * 0.999;) {    // (a long stall is caught up in one step, not a flood of small ones)
        float s = o->owed > 1 ? (float)o->owed : STEP;
        step(o, s);
        o->owed -= (double)s;
    }
    memset(how, 0, sizeof *how);
    how->heard = o->silent < 2;
    for (int z = 0; z < o->its->zones; z++) {
        how->zone[z] = o->feel.zone[z];
        how->zone_to[z] = o->want.zone[z];
        how->sample[z] = o->e.samples_known && pk_engine_on(&o->e) ? o->e.sample[z] : o->feel.zone[z];
    }
    how->lid = o->feel.lid;
    how->on = o->want.on;
    how->lid_on = o->want.lid_on;
    how->lid_to = o->want.lid;
    how->phase = o->e.phase;
    how->paused = o->e.paused;
    how->keeping = pk_engine_keeping(&o->e);
    how->slow = pk_engine_slow(&o->e);
    how->at = o->e.at;
    how->left = left(o);
    how->step_left = pk_engine_step_left(&o->e);
    how->ran = o->e.ran;
    how->waited = o->e.waited;
    pk_guard_words(&o->g, how->fault.words, sizeof how->fault.words);
}

void pk_own_begin(pk_own *o, const pk_profile *its, pk_block *block)
{
    memset(o, 0, sizeof *o);
    o->d = (pk_doer){ .called = "PuckOS's own engine", .begin = own_begin, .pause = own_pause, .next = own_next, .end = own_end,
                      .clear = own_clear, .tick = own_tick };
    o->its = its;
    o->block = block;
    o->silent = 1000;                                      // (nothing heard yet)
    pk_guard_begin(&o->g, its);
}

static void sim_tick(pk_block *b, float dt, const pk_want *want, pk_feel *feel) { pk_thermal_tick(&((pk_sim_block *)b)->t, dt, want, feel); }

void pk_sim_block_begin(pk_sim_block *b, const pk_profile *its, float room)
{
    b->b.tick = sim_tick;
    pk_thermal_begin(&b->t, its, room);
}
