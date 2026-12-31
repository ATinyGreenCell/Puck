#include "profile.h"

// From Applied Biosystems' quick reference, Pub. No. A24827 Rev. E, table 1. The zones: "supported 10 °C (5 °C
// zone-to-zone)", and "settable 20 °C (10 °C zone-to-zone)", where the block is good to ±0.5 °C instead of ±0.25.
// The lid's limits are those of Puck's driver (server/src/puck_server/machines/simpliamp.py).
const pk_profile PK_SIMPLIAMP = {
    .id = "simpliamp", .name = "SimpliAmp", .kind = "thermal cycler",
    .zones = 3, .columns = 12, .rows = 8,
    .coldest = 0, .hottest = 100,
    .lid_low = 30, .lid_high = 110, .lid_usual = 105,
    .heats = 4.0f, .cools = 4.0f,
    .apart_good = 5, .apart_most = 10, .spread_good = 10, .spread_most = 20,
    .volume_low = 1, .volume_good = 10, .volume_high = 100,
    .cycles_most = 99,
};
