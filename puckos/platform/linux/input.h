// What somebody does with their hands: a touch panel, a keyboard, a barcode reader; and the instrument's beeper.
#pragma once

#include <poll.h>

#include "../../src/os.h"
#include "screen.h"

#define DEVICES 12

typedef struct {
    int fd, number;              // of /dev/input/eventN. fd -1: none
    bool touch, keys, sound;
    // a panel
    bool has_button, multi, pressed;
    bool dropped;                // the kernel overflowed and lost events: wait for the next whole report, and don't leave a finger down
    int x, y, pressure, points;  // points: of a panel that says every finger anew each time
    double fed;                  // when the screens were last told of the finger
    bool shift, caps;            // a keyboard
} device;

typedef struct {
    device d[DEVICES];
    char folder[200];            // "/dev/input"
    bool panel;                  // the first one that was found is the instrument's
    int beep_at;                 // which sound, and which of its tones is on
    const int *beep;
    double beep_until;
} input;

void input_begin(input *in, const char *folder);
// Whatever has been plugged in since. A panel lies over the whole screen, and PuckOS's picture is a part of that
void input_look(input *in, pk_os *o, const screen *under, const char *pointercal);
int input_wait(const input *in, struct pollfd *fd, int most);                  // what to wait for: how many
void input_read(input *in, pk_os *o, double t);
double input_wants(const input *in);         // to be called again in so many seconds: a finger that keeps still says nothing
void input_sound(input *in, pk_sound s, int loud, double t);                   // loud: 0 to 3. PK_NO_SOUND: go on with the one that is on
void input_close(input *in);
