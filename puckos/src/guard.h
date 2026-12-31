// The guard: looks at what the block feels like and at what is wanted of it, and knows nothing of runs. When the two
// don't go together, everything is switched off, and stays off until somebody has looked at the instrument.
//
// It comes on top of what the instrument has in its hardware against getting too hot, and in place of none of it.
#pragma once

#include "engine.h"

typedef enum {
    PK_SAFE,
    PK_SILENT,                   // nothing has been heard from the sensors
    PK_NONSENSE,                 // a reading that can't be: a sensor is loose, or broken
    PK_TOO_HOT,                  // the block, or the lid
    PK_NOT_HEATING,              // told to get warmer, and it doesn't
    PK_WONT_STOP,                // told to be cool or off, and it gets warmer
    PK_APART,                    // the zones are further from each other than they may be
} pk_fault;

typedef struct {
    const pk_profile *its;
    pk_fault fault;              // the first one there was. It stays until pk_guard_clear
    int where;                   // the zone from 1; 0: the lid, or all of it
    float felt;                  // what it read there
    double silent;               // seconds
    bool known;
    float last[PK_ZONES + 1];    // (the lid is the last)
    float from[PK_ZONES + 1];    // where each was when it began to be watched for getting nowhere...
    double since[PK_ZONES + 1];  // ...and for how long that is
    double rises[PK_ZONES + 1];  // getting warmer since, though it shouldn't, and from where
    float rose_from[PK_ZONES + 1];
    float fell_from[PK_ZONES + 1];       // told to be cooler, and where it was when it began not to
    double still[PK_ZONES + 1];
    float told[PK_ZONES + 1];    // what each was told last: a new order is watched anew
    double off[PK_ZONES + 1];
    double apart;
} pk_guard;

void pk_guard_begin(pk_guard *g, const pk_profile *its);
pk_fault pk_guard_tick(pk_guard *g, float dt, const pk_feel *feel, const pk_want *want);
void pk_guard_clear(pk_guard *g);
void pk_guard_words(const pk_guard *g, char *out, size_t size);                // what is wrong, for whoever stands there
