// The instrument, for whoever uses it: the screen, and Puck. It says how it is, and takes orders.
//
// It keeps each run's record, and where a run is, so that it can go on after the power was out.
#pragma once

#include "doer.h"
#include "files.h"
#include "settings.h"

typedef enum {
    PK_IDLE,                     // nothing is on
    PK_RUNS,                     // a protocol
    PK_KEEPS,                    // it is through, and keeps what is in there at the temperature of its last step
    PK_DONE,                     // it is through (or it stopped: `early`), and everything is off. Until somebody has seen it
    PK_HOLDS,                    // a temperature, without a protocol
    PK_CUT,                      // the power went during a run: somebody has to say what now
    PK_BROKEN,                   // a fault. Everything is off until somebody has seen it
} pk_state;

typedef enum { PK_HUSH, PK_FINISHED, PK_WAITS, PK_ALARM } pk_news;             // what is worth a sound, and a word to Puck

typedef struct {
    const pk_profile *its;
    pk_files *files;
    pk_doer *doer;
    const pk_settings *set;

    pk_state state;
    pk_how how;
    double now;                  // the clock on the wall
    pk_protocol p;               // the run's
    char called[PK_NAME];
    double began, ended;         // on that clock. 0: it isn't set
    char end[PK_WORDS];          // how it ended: "finished", "stopped here, in cycle 12 of 30"
    bool early;                  // PK_DONE: it didn't come to its end
    char notes[1600];            // what else there was to it, a line each
    pk_say trouble;              // PK_BROKEN: what it is. PK_CUT, and after it: what happened

    double out_for;              // PK_CUT: seconds without power; less than 0: nobody knows
    pk_place cut_at;
    bool cut_holds, cut_keeps, cut_paused;   // it was PK_HOLDS, or PK_KEEPS; somebody had paused it
    bool cut_looks;              // its doer goes on without PuckOS, and is being asked what became of the run
    char mark[100];              // what its doer knows the run by
    pk_say since_cut;            // "The power was out for 3 min.": for the run that goes on after it
    pk_news news;                // the latest, and how many there have been: whoever cares looks at the number
    unsigned news_n;
    double kept_at;              // when the place was last kept (since the start)
    double up;                   // seconds since the start
    pk_place kept_place;
    pk_phase was;
    double paused_since;
    bool was_slow, cut_waits;    // it has been told that it gets nowhere; a fault came while somebody was asked about a cut
    pk_say cut_words;
    char file[PK_FILE];          // its record
    bool cannot_keep;            // the disk doesn't take it: a power cut would end the run
} pk_machine;

void pk_machine_begin(pk_machine *m, const pk_profile *its, pk_files *files, pk_doer *doer, const pk_settings *set, double now);
void pk_machine_tick(pk_machine *m, float dt, double now);

// Orders. False: it won't, and why. `who`: "here" at the screen, or "by Puck": it goes in the record.
bool pk_machine_run(pk_machine *m, const pk_protocol *p, const char *called, const char *who, pk_say *why);
bool pk_machine_hold(pk_machine *m, float temp, int lid, int32_t seconds, const char *who, pk_say *why);               // seconds: or PK_FOREVER
bool pk_machine_pause(pk_machine *m, bool paused, const char *who, pk_say *why);
bool pk_machine_next(pk_machine *m, const char *who, pk_say *why);
bool pk_machine_stop(pk_machine *m, const char *who, pk_say *why);             // everything off, whatever is on, and whoever began it
bool pk_machine_seen(pk_machine *m, pk_say *why);                              // PK_DONE, PK_BROKEN: back to PK_IDLE
bool pk_machine_answer(pk_machine *m, bool go_on, const char *who, pk_say *why);               // PK_CUT

bool pk_machine_on(const pk_machine *m);     // it is at work: PK_RUNS, PK_KEEPS or PK_HOLDS
const pk_stage *pk_machine_stage(const pk_machine *m);     // the one that is on, or NULL
void pk_machine_place_words(const pk_machine *m, pk_place at, char *out, size_t size);         // "cycle 12 of 30"
void pk_machine_where(const pk_machine *m, char *out, size_t size);            // "Anneal, cycle 12 of 30", now

// The records: runs/YYYYMMDD-HHMMSS, the latest first
#define PK_RECORD_TEXT 2600
typedef struct { char file[PK_FILE], called[PK_NAME], protocol[PK_NAME], end[PK_WORDS]; double began, ended; } pk_record;
int pk_records(pk_files *files, pk_record *out, int most, int skip, int *all);
bool pk_record_read(const char *text, pk_record *out);
