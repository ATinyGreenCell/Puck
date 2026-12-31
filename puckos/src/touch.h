// A finger, out of what a touch panel says. A panel under a film, as most instruments have, jitters; its first and last
// readings of a touch are wild; and it doesn't know where the screen is: somebody shows it, by touching five crosses.
#pragma once

#include "pk.h"

#define PK_CROSSES 5

typedef struct {
    double x[3], y[3];           // on the screen: x[0] * X + x[1] * Y + x[2], and y the same
    int w, h;
    int near_x, near_y;          // two readings this close to each other are the same finger
    int rx[64], ry[64], n;       // the readings of this touch: the latest, and how many there have been
    bool down;                   // a finger, for sure
    bool until_gone;             // the one that is there now doesn't count any more
    double lifts;                // since when there has been none, perhaps; 0: there is one
    int at_x, at_y;              // on the screen
    int cross;                   // the one that is to be touched now, 1 to PK_CROSSES. 0: none (pk_touch_crosses)
    bool failed;                 // the crosses, once: they didn't fit together
    double seen_x[PK_CROSSES], seen_y[PK_CROSSES];
} pk_touch;

// What the panel says goes from low to high, and that is the whole screen: until somebody has touched the crosses
void pk_touch_begin(pk_touch *t, int x_low, int x_high, int y_low, int y_high, int w, int h);
bool pk_touch_read(pk_touch *t, const char *text);         // as pk_touch_write wrote it
int pk_touch_write(const pk_touch *t, char *out, size_t size);
// /etc/pointercal: what many a Linux has it in. The screen there is `wide` x `high`, and the picture begins at left, top.
bool pk_touch_pointercal(pk_touch *t, const char *text, int left, int top, int wide, int high);

// A reading, or (not pressed) that there is none. t: seconds, of any clock that never goes back
void pk_touch_raw(pk_touch *t, bool pressed, int x, int y, double now);
bool pk_touch_tick(pk_touch *t, double now);               // now and then, too: true when `down` or the place has changed

void pk_touch_cross(const pk_touch *t, int which, int *x, int *y);             // where it is on the screen, 1 to PK_CROSSES
void pk_touch_crosses(pk_touch *t, bool on);
typedef enum { PK_CROSS_NONE, PK_CROSS_NEXT, PK_CROSS_AGAIN, PK_CROSS_DONE } pk_crossed;
pk_crossed pk_touch_learn(pk_touch *t);                    // while `cross` isn't 0, instead of using the finger
