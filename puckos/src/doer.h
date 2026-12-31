// Who runs the block. There are two that can: PuckOS's own engine (own.h), and the controller that an instrument came
// with, asked over its own line (scpi.h). machine.h doesn't know which of them it has.
#pragma once

#include "engine.h"

typedef struct {                 // how it goes
    bool heard;                  // of the block, within the last seconds
    float zone[PK_ZONES], lid;   // °C, felt
    float sample[PK_ZONES];      // reckoned
    bool on, lid_on;
    float zone_to[PK_ZONES], lid_to;         // wanted
    pk_phase phase;
    bool paused, keeping, slow;  // see engine.h
    pk_place at;
    double left, step_left, ran, waited;     // seconds
    pk_say fault;                // "": none. While there is one, everything is off, until clear()...
    bool not_off;                // ...but for this one: nobody can say that it is
    pk_say note;                 // "": nothing. Else what whoever looks should know, though it goes on
    bool other;                  // it is at something that PuckOS didn't begin
    bool settling;               // what was asked for last isn't done yet, or isn't known to be
} pk_how;

typedef enum {                   // what became of a run while PuckOS was off
    PK_LOOKING,                  // that isn't clear yet
    PK_STILL_ON,                 // it went on, and is taken up again
    PK_ENDED,                    // it was there all the time, and the run is over: it came to its end, or somebody stopped it
    PK_CUT_OFF,                  // the power was out, for it too: the run broke off
    PK_WHO_KNOWS,
} pk_fate;

typedef struct pk_doer pk_doer;
struct pk_doer {
    const char *called;          // for the page that says what this instrument is
    double now;                  // the clock on the wall, for one that needs it. Whoever asks for something keeps it right
    double up;                   // seconds since whatever goes through the steps was switched on. Less than 0: nobody knows
    char mark[100];              // what it knows its latest run by, for `fate`: one line, kept beside the run's place
    // The asks answer at once: false, and why not. That it is done shows in how it goes.
    bool (*begin)(pk_doer *d, const pk_protocol *p, const char *called, pk_place from, pk_say *why);
    bool (*pause)(pk_doer *d, bool paused, pk_say *why);
    bool (*next)(pk_doer *d, pk_say *why);
    bool (*end)(pk_doer *d, bool any, pk_say *why);        // everything off. any: also what PuckOS didn't begin
    void (*clear)(pk_doer *d);   // somebody has seen the fault
    void (*tick)(pk_doer *d, float dt, pk_how *how);
    // For one whose runs go on when PuckOS doesn't (NULL: none of its do): what became of the one with this mark, now that
    // PuckOS is back? away: seconds from its last sign of life until then, less than 0: nobody knows. Asked while it is
    // PK_LOOKING.
    pk_fate (*fate)(pk_doer *d, const pk_protocol *p, const char *mark, double away);
};
