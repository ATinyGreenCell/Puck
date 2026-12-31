// All of PuckOS put together, for whatever it runs on (platform/): that gives it a disk, a block, a clock, a finger and a
// piece of memory to draw in.
#pragma once

#include "link.h"
#include "touch.h"
#include "ui.h"

typedef struct {
    const pk_profile *its;
    pk_files *files;
    pk_doer *doer;
    pk_settings set;
    pk_library lib;
    pk_kept kept[PK_KEPT_MOST];
    pk_machine m;
    pk_ui ui;
    uint8_t said[PK_SAID_MOST];
    pk_link link;                // to Puck
    pk_dice dice;
    bool key_gone;
    double now;                  // the clock on the wall
    double clock_off;            // ...ahead of the platform's: that one had lost the time, and Puck knew it
    pk_touch touch;              // for a platform that has a panel
    bool panel;
    double touch_t, still_t;     // the time by the panel's clock; and since when a finger hasn't moved
    int still_x, still_y;
    unsigned taps_heard, news_heard;
} pk_os;

void pk_os_begin(pk_os *o, const pk_profile *its, pk_files *files, pk_doer *doer, uint32_t *px, double now);       // px: 800 x 600
void pk_os_tick(pk_os *o, float dt, double now);           // ten times a second or so

// For a platform that has a network. address: where the instrument is on it, for the page about Puck; "": it isn't, just now
void pk_os_net(pk_os *o, pk_dice dice, const char *address);
bool pk_os_take(pk_os *o, pk_wire *w);                     // somebody calls. False: hang up
void pk_os_puck(pk_os *o, float dt);                       // as often as anything may have come

// For a platform with a touch panel: what that is like, and whether somebody has said where the screen is on it; then each of
// its readings. (Any other platform tells the screens where on them the finger is: pk_ui_touch)
void pk_os_panel(pk_os *o, const pk_touch *as_it_came, bool known);
void pk_os_finger(pk_os *o, bool pressed, int x, int y, double t);
void pk_os_no_finger(pk_os *o, double t);                  // nothing was said: now and then, by the same clock

// What there is to hear since it was last asked
typedef enum { PK_NO_SOUND, PK_TICK, PK_CHIME, PK_CALL, PK_SIREN } pk_sound;
pk_sound pk_os_sound(pk_os *o);
