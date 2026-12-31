// A block that isn't there: Peltier elements under so many zones, a lid, a room. It is what PuckOS is tried on, and it
// can break in the ways that a real one can.
#pragma once

#include "engine.h"

// PK_STUCK_ON: what drives a heater is shorted, and no program can switch it off. What stops that is in the hardware of every
// such instrument, and is here too: a fuse that goes when it gets too hot. Nobody may ever take that out of a real one.
typedef enum { PK_WHOLE, PK_DEAF, PK_LOOSE, PK_DEAD_HEATER, PK_STUCK_ON } pk_breakage;

typedef struct {
    const pk_profile *its;
    float room, zone[PK_ZONES], going[PK_ZONES], lid;      // going: °C a second, now
    pk_breakage broken;
    int where;                   // the zone, from 0
    bool fuse_gone;
    unsigned dice;
} pk_thermal;

void pk_thermal_begin(pk_thermal *t, const pk_profile *its, float room);
void pk_thermal_tick(pk_thermal *t, float dt, const pk_want *want, pk_feel *feel);
