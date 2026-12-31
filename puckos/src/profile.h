// What an instrument is: what it has, and how far it goes. A new instrument begins with one of these.
#pragma once

#include "pk.h"

typedef struct {
    const char *id, *name, *kind;      // "simpliamp", "SimpliAmp", "thermal cycler"
    int zones, columns, rows;          // the wells, and how many parts of the block hold a temperature of their own
    float coldest, hottest;            // of the block, °C
    float lid_low, lid_high, lid_usual;      // lid_high 0: it has none
    float heats, cools;                // °C a second, at the most
    float apart_good, apart_most;      // two zones beside each other: as exact as ever up to the first, not possible past
    float spread_good, spread_most;    //   the second; and the same for the coldest against the warmest
    int volume_low, volume_good, volume_high;   // µL: possible from the first, as exact as promised from the second
    int cycles_most;
} pk_profile;

extern const pk_profile PK_SIMPLIAMP;
