// PuckOS's own: the engine and the guard, on a block that is told temperatures and says how warm it is.
#pragma once

#include "doer.h"
#include "guard.h"
#include "thermal.h"

typedef struct pk_block pk_block;
struct pk_block {                // the hardware. Does for dt seconds as it is told, and says how it is
    void (*tick)(pk_block *b, float dt, const pk_want *want, pk_feel *feel);
};

typedef struct { pk_block b; pk_thermal t; } pk_sim_block;                     // one that isn't there
void pk_sim_block_begin(pk_sim_block *b, const pk_profile *its, float room);

typedef struct {
    pk_doer d;
    const pk_profile *its;
    pk_block *block;
    pk_engine e;
    pk_guard g;
    pk_want want;
    pk_feel feel;                // the last one there was
    double silent, owed;
    double left, left_at;        // the time left, and when (e.ran) that was reckoned: it goes through all of the protocol
    pk_place left_from;
    pk_phase left_phase;
} pk_own;
void pk_own_begin(pk_own *o, const pk_profile *its, pk_block *block);
