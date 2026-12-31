// The run: which step is on, what the block and the lid are to be told, and when the next step comes.
//
// It touches nothing. Each tick it is given what the block feels like, and says what it wants of it; whoever has the
// block (a simulated one, or an instrument's boards) does that. So it is the same on the bench, in a test, and in a
// browser, and a test can put it through a run of three hours in a millisecond.
//
// How warm the samples are, nobody can measure in there. As every cycler does, it reckons (pk_sample_lag), and a step's time
// counts from when they have got there, not the block.
#pragma once

#include "profile.h"
#include "protocol.h"

typedef struct {                 // what the block feels like
    bool fresh;                  // read since the last tick. (Old news is no news: guard.h)
    float zone[PK_ZONES], lid;   // °C
} pk_feel;

typedef struct {                 // what is wanted of it
    bool on, lid_on;
    float zone[PK_ZONES], lid;
    float speed;                 // °C a second, at the most
} pk_want;

typedef enum {
    PK_NOTHING,                  // no run
    PK_LID,                      // the lid gets warm first
    PK_RAMP,                     // on the way to the step's temperature
    PK_HOLD,                     // there, for its time
    PK_WAIT,                     // there, until somebody says "go on"
    PK_OVER,                     // it has been through all of it
} pk_phase;

typedef struct {                 // where a run is: enough to go on from after the power was out
    int16_t stage, cycle, step;  // from 0
    float held;                  // seconds of the step's time that are behind it
} pk_place;

typedef struct {
    const pk_profile *its;
    pk_protocol p;
    pk_phase phase;
    bool paused;
    pk_place at;
    float sample[PK_ZONES];      // reckoned
    bool samples_known;
    float unread;                // seconds since the last reading
    double ran, waited;          // seconds since the start, and how many of those it stood paused or waited for somebody
    double in_phase;             // seconds
    double held;                 // the same as at.held, exactly: a float loses up to 6 % of each tenth of a second, past 9 hours
    float round_began;           // when this cycle began (ran), and how long the last whole one took: what is left is
    float round_took;            //   reckoned from that, as soon as there is one
    int round_stage;
} pk_engine;

void pk_engine_start(pk_engine *e, const pk_profile *its, const pk_protocol *p);
void pk_engine_go_on_from(pk_engine *e, const pk_profile *its, const pk_protocol *p, pk_place at);    // after a power cut
void pk_engine_tick(pk_engine *e, float dt, const pk_feel *feel, pk_want *want);
void pk_engine_next(pk_engine *e);           // on to the next step, whatever this one still wanted: "go on", "skip"
void pk_engine_pause(pk_engine *e, bool paused);
void pk_engine_end(pk_engine *e);

bool pk_engine_on(const pk_engine *e);       // a run is on, paused or not
bool pk_engine_keeping(const pk_engine *e);  // all done but for the last step's hold without an end: they can be taken out
// It takes much longer to get to the step's temperature than it should. One that can't get warm, the guard switches off;
// one that can't get cold enough is left on, since 8 °C is better for the samples than none.
bool pk_engine_slow(const pk_engine *e);
double pk_engine_left(const pk_engine *e);   // seconds to the end, or to a hold without one; about
double pk_engine_step_left(const pk_engine *e);            // of this step's own time
const pk_step *pk_engine_step(const pk_engine *e);         // the one that is on, or NULL
