#include "engine.h"

#include <math.h>
#include <string.h>

#define LID_THERE 3.0f           // and the lid is warm enough to begin
#define SLOW_S 60.0              // on top of twice what a ramp over the whole range takes
#define LID_LONGEST_S 600.0      // it isn't waited for any longer than this. (guard.h finds out if it doesn't heat at all)

static const pk_step *step_at(const pk_engine *e)
{
    if (e->at.stage < 0 || e->at.stage >= e->p.n) return NULL;
    const pk_stage *g = &e->p.stage[e->at.stage];
    return e->at.step >= 0 && e->at.step < g->n ? &g->step[e->at.step] : NULL;
}

static void phase(pk_engine *e, pk_phase to)
{
    e->phase = to;
    e->in_phase = 0;
}

void pk_engine_start(pk_engine *e, const pk_profile *its, const pk_protocol *p)
{
    pk_engine_go_on_from(e, its, p, (pk_place){ 0 });
}

void pk_engine_go_on_from(pk_engine *e, const pk_profile *its, const pk_protocol *p, pk_place at)
{
    memset(e, 0, sizeof *e);
    e->its = its;
    e->p = *p;
    e->at = at;
    e->held = at.held;
    e->round_stage = -1;
    const pk_step *s = step_at(e);
    if (!s || at.cycle < 0 || at.cycle >= e->p.stage[at.stage].repeat || !(at.held >= 0)) {
        e->held = 0;
        e->at = (pk_place){ 0 };         // (a place that isn't in it: from the start, rather than from nowhere)
        s = step_at(e);
    }
    phase(e, s ? PK_LID : PK_OVER);
}

static void onward(pk_engine *e)
{
    const pk_stage *g = &e->p.stage[e->at.stage];
    e->at.held = 0;
    e->held = 0;
    float ran = (float)(e->ran - e->waited);           // (a cycle that somebody paused isn't a longer one)
    if (++e->at.step >= g->n) {
        e->at.step = 0;
        if (e->round_stage == e->at.stage) e->round_took = ran - e->round_began;
        e->round_stage = e->at.stage;
        e->round_began = ran;
        if (++e->at.cycle >= g->repeat) {
            e->at.cycle = 0;
            e->at.stage++;
            e->round_stage = -1;
            e->round_took = 0;
        }
    }
    phase(e, step_at(e) ? PK_RAMP : PK_OVER);
}

void pk_engine_next(pk_engine *e)
{
    if (!pk_engine_on(e)) return;
    e->paused = false;
    e->round_stage = -1;                 // (a cycle with a step skipped says nothing about how long the others take)
    e->round_took = 0;
    if (e->phase == PK_LID) phase(e, PK_RAMP);
    else onward(e);
}

void pk_engine_pause(pk_engine *e, bool paused)
{
    if (!pk_engine_on(e)) return;
    e->paused = paused;
    // taken up paused, after a power cut: it stands at its temperature, as it did, and not with the block off
    if (paused && e->phase == PK_LID && e->ran == 0 && (e->at.stage || e->at.cycle || e->at.step || e->at.held > 0 || step_at(e)->hold == PK_FOREVER)) phase(e, PK_RAMP);
}

void pk_engine_end(pk_engine *e) { phase(e, PK_NOTHING); e->paused = false; }

bool pk_engine_on(const pk_engine *e) { return e->phase != PK_NOTHING && e->phase != PK_OVER; }

bool pk_engine_slow(const pk_engine *e)
{
    const pk_step *s = pk_engine_step(e);
    if (!s || e->phase != PK_RAMP || e->paused) return false;
    return e->in_phase > SLOW_S + 2 * pk_ramp_seconds(e->its, e->its->coldest, e->its->hottest, s->rate, e->p.volume);
}

bool pk_engine_keeping(const pk_engine *e)
{
    return (e->phase == PK_WAIT || pk_engine_slow(e)) && pk_ends_holding(&e->p) && e->at.stage == e->p.n - 1 &&
           e->at.step == e->p.stage[e->at.stage].n - 1;
}

const pk_step *pk_engine_step(const pk_engine *e) { return pk_engine_on(e) ? step_at(e) : NULL; }

void pk_engine_tick(pk_engine *e, float dt, const pk_feel *feel, pk_want *want)
{
    memset(want, 0, sizeof *want);
    if (!pk_engine_on(e)) return;
    int zones = e->its->zones;
    e->unread += dt;
    if (feel->fresh) {
        float follow = 1.0f - expf(-e->unread / pk_sample_lag(e->p.volume));
        e->unread = 0;
        for (int z = 0; z < zones; z++)
            e->sample[z] = e->samples_known ? e->sample[z] + (feel->zone[z] - e->sample[z]) * follow : feel->zone[z];
        e->samples_known = true;
    }
    e->ran += dt;
    e->in_phase += dt;
    if (e->paused || e->phase == PK_WAIT) e->waited += dt;

    if (!e->paused && e->phase == PK_LID &&
        (!e->p.lid || (feel->fresh && feel->lid >= e->p.lid - LID_THERE) || e->in_phase > LID_LONGEST_S))
        phase(e, PK_RAMP);
    const pk_step *s = step_at(e);
    if (!e->paused && e->phase == PK_RAMP && feel->fresh) {
        bool there = true;
        for (int z = 0; z < zones; z++) there = there && pk_abs(e->sample[z] - pk_temp_at(s, z, e->at.cycle)) <= PK_THERE;
        if (there) phase(e, s->hold == PK_FOREVER ? PK_WAIT : PK_HOLD);
    } else if (!e->paused && e->phase == PK_HOLD) {
        e->held += dt;
        e->at.held = (float)e->held;
    }
    if (!e->paused && e->phase == PK_HOLD && e->held >= pk_hold_at(s, e->at.cycle)) {
        onward(e);
        if (!(s = step_at(e))) return;   // (over: nothing is wanted any more)
    }

    want->lid_on = e->p.lid > 0;
    want->lid = e->p.lid;
    want->on = e->phase != PK_LID;       // (the block isn't warmed while the lid still is: the samples would sit there half warm)
    want->speed = (e->its->heats > e->its->cools ? e->its->heats : e->its->cools) * (float)s->rate / 100.0f;
    for (int z = 0; z < zones; z++) want->zone[z] = pk_temp_at(s, z, e->at.cycle);
}

double pk_engine_step_left(const pk_engine *e)
{
    const pk_step *s = pk_engine_step(e);
    if (!s || s->hold == PK_FOREVER) return 0;
    double left = pk_hold_at(s, e->at.cycle) - e->at.held;
    return left > 0 ? left : 0;
}

double pk_engine_left(const pk_engine *e)
{
    if (!pk_engine_on(e) || e->phase == PK_WAIT) return 0;
    double left = 0;
    pk_place at = e->at;
    float t = e->samples_known ? e->sample[e->its->zones / 2] : 25.0f;
    if (e->phase == PK_LID && e->p.lid) left += 60;
    bool first = true;
    while (at.stage < e->p.n) {
        const pk_stage *g = &e->p.stage[at.stage];
        if (!first && at.step == 0 && at.cycle > 0 && e->round_took > 0 && e->round_stage == at.stage && g->repeat > at.cycle) {
            bool same = true;            // each cycle is as long as the last: the clock knows better than any reckoning
            for (int j = 0; j < g->n; j++) same = same && !g->step[j].more_hold && g->step[j].hold != PK_FOREVER;
            if (same) {
                left += (double)e->round_took * (g->repeat - at.cycle);
                t = pk_temp_at(&g->step[g->n - 1], e->its->zones / 2, g->repeat - 1);
                at = (pk_place){ .stage = (int16_t)(at.stage + 1) };
                continue;
            }
        }
        const pk_step *s = &g->step[at.step];
        float to = pk_temp_at(s, e->its->zones / 2, at.cycle);
        if (!first || e->phase != PK_HOLD) left += pk_ramp_seconds(e->its, t, to, s->rate, e->p.volume);
        t = to;
        int32_t hold = pk_hold_at(s, at.cycle);
        if (hold == PK_FOREVER) return left;
        left += first ? (hold > e->at.held ? hold - (double)e->at.held : 0) : hold;
        first = false;
        if (++at.step >= g->n) {
            at.step = 0;
            if (++at.cycle >= g->repeat) { at.cycle = 0; at.stage++; }
        }
    }
    return left;
}
