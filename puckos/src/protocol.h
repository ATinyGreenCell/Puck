// A protocol: stages of steps, each stage repeated so many times. And the text it is kept as.
#pragma once

#include "pk.h"
#include "profile.h"

#define PK_STAGES 16
#define PK_STEPS 8               // of a stage
#define PK_FOREVER (-1)
#define PK_HOLD_MOST (99 * 3600)
#define PK_PROTOCOL_TEXT 16384   // bytes: no protocol's text is longer (tests/test_protocol.c measures the longest)

typedef struct {
    int16_t temp[PK_ZONES];      // tenths of a degree, for each zone
    int32_t hold;                // seconds, or PK_FOREVER: until somebody says "go on"
    int16_t rate;                // percent of the fastest the block can do
    int16_t more_temp;           // hundredths of a degree more, each cycle (touchdown: less than 0)
    int16_t more_hold;           // seconds more, each cycle
    int16_t from;                // the first cycle that has more of it: 2 or later
} pk_step;

typedef struct { int16_t repeat; uint8_t n; pk_step step[PK_STEPS]; } pk_stage;

typedef struct {
    char name[PK_NAME], folder[PK_NAME];
    int16_t volume;              // µL
    int16_t lid;                 // °C, 0: off
    uint8_t zones, n;
    pk_stage stage[PK_STAGES];
} pk_protocol;

typedef enum { PK_FINE, PK_MIND, PK_NOT } pk_verdict;     // it can run; it can, but; it can't

pk_step pk_step_of(const pk_profile *its, float temp, int32_t hold);
pk_protocol pk_protocol_new(const pk_profile *its, const char *name);           // a plain three-step PCR
float pk_temp_at(const pk_step *s, int zone, int cycle);  // °C, cycle from 0
int32_t pk_hold_at(const pk_step *s, int cycle);
bool pk_zones_differ(const pk_protocol *p);
bool pk_ends_holding(const pk_protocol *p);               // its last step is for ever: "keep it at 4 °C"
int pk_cycles(const pk_protocol *p);                      // of all its repeated stages; 0: it has none

// Whether this instrument can run it, and what is wrong with it, for whoever wrote it.
pk_verdict pk_protocol_check(const pk_protocol *p, const pk_profile *its, pk_say *why);

// The samples follow the block, the slower the more there is in a well. A step's time counts from when they are there.
#define PK_THERE 1.0f            // °C: this close to it
float pk_sample_lag(int volume);         // seconds they are behind, about
double pk_ramp_seconds(const pk_profile *its, float from, float to, int rate, int volume);      // until they are there
// How long it takes from a block at `from` °C, up to the end or to a hold without one.
double pk_protocol_seconds(const pk_protocol *p, const pk_profile *its, float from);

// What a step is for, where that can be told from where it stands: "Anneal". "" where it can't.
const char *pk_step_called(const pk_protocol *p, int stage, int step);

int pk_protocol_write(const pk_protocol *p, char *out, size_t size);            // bytes written, 0: no room
bool pk_protocol_read(const char *text, const pk_profile *its, pk_protocol *out, pk_say *why);
void pk_hold_words(char *out, size_t size, int32_t seconds);                    // "1m30s", "forever"
bool pk_hold_read(const char *words, int32_t *out);
