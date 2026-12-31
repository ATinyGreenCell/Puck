// The controller an instrument came with, asked over the line it has for that: a language of its own, close to SCPI. It
// goes through the steps and heats the block; PuckOS shows how it goes, and passes on what somebody asks for. Nothing on
// the instrument is changed for that, and a run it has begun goes on when PuckOS doesn't.
//
// How it is spoken to is what Puck's driver has learned on a real one (server/src/puck_server/machines/simpliamp.py):
// somebody who looks is an Observer, and stays; whoever wants something is a Controller for that one thing and leaves at
// once, since one that hangs there keeps everybody else out. Only what stands in scpi.c is ever sent.
//
// No real run has exercised these yet: more than one temperature at a time, a little more each cycle (touchdown), and
// pausing. But the words are the controller's own: by its own account a ramp and a hold each take an increment and the
// cycle that begins with, and it can pause and resume. What scpi.c writes agrees with that (checked 2026-12-30).
#pragma once

#include "doer.h"
#include "wire.h"

#define PK_SCPI_TEXT 26000       // the longest protocol, in its language
#define PK_SCPI_PARTS (PK_STAGES + 2)

typedef struct { int16_t stage, cycle, step; } pk_part;    // where in the protocol one of its stages begins

typedef struct {                 // one connection
    pk_wire *w;
    const char *level;
    int at;
    double since, rest;          // seconds: that it has been waited for, and until it is called again
    double quiet;                // and that nothing has come
    int index;                   // of the last thing that was asked
    char in[4096];
    int in_n;
    const char *more;            // what goes out after `out`: a protocol
    char out[400];
    int out_n, out_at, more_at;
    char no[PK_WORDS];           // why it doesn't let PuckOS in
} pk_talk;

typedef struct {                 // what was seen the last time all was looked at
    float zone[PK_ZONES], sample[PK_ZONES], lid, to, lid_to;
    bool on, lid_on, busy, paused, warm;     // warm: there were temperatures in it
    int stage, cycle, step;      // from 1, as it counts. stage 0: not in any
    char where[20], title[64], protocol[64];
    double left;                 // less than 0: it doesn't say
} pk_look_at_it;

typedef struct {
    pk_doer d;
    const pk_profile *its;
    char secret[80];             // "": it isn't asked for one
    pk_talk eyes, hand;
    int question;                // which one the eyes are at
    double look_in;              // seconds until they begin again
    pk_look_at_it next, seen;
    unsigned looks;              // how many there have been
    double seen_ago;

    double on_for;               // seconds since PuckOS began with it

    int act, then;               // what the hand is at, and what it does after that
    int act_step, tries;
    double act_for;
    unsigned act_looks;          // `looks` when the last one was done
    bool said;                   // it has asked for the thing that is not to be asked for twice
    bool maybe;                  // ...and no answer came: the run may have begun
    char text[PK_SCPI_TEXT];
    char name[64], title[64];    // of the run, on the instrument
    char ends[64];               // the title of the one that was on last, and is to be over
    int still, again;            // so many looks in a row have seen it going on, and so often it was told again

    int run;                     // whether one of PuckOS's is on
    pk_protocol p;
    pk_place from;
    pk_part part[PK_SCPI_PARTS];
    int parts, unseen, gone;     // how many looks haven't seen it yet, since it began; and haven't any more, in a row
    bool any;                    // END: whatever is on, by whoever began it
    double run_for, at_it, late;
    double left_was;             // how long the instrument said that it still takes, when the run was seen last. -1: it didn't say
    pk_place place;
    bool paused, last_there;
    bool tells_pause;            // it has said "paused" at least once: so it is one that says so
    pk_phase over;               // how the last one ended: PK_OVER, or PK_NOTHING
    double fate_from;            // on_for, when it was first looked at for what became of a run
    pk_say fault, note;
    bool not_off;                // see pk_how
    double note_for;
} pk_scpi;

// secret: what lets PuckOS in, "" for an instrument that asks its own programs for nothing. Whoever knows since when the
// instrument is on says so in d.up, before anything else
void pk_scpi_begin(pk_scpi *s, const pk_profile *its, pk_wire *eyes, pk_wire *hand, const char *secret);

// For the tests: a protocol in its language, from this place on. Bytes, 0: no room. part: PK_SCPI_PARTS of them
int pk_scpi_text(const pk_protocol *p, pk_place from, char *out, size_t size, pk_part *part, int *parts);
