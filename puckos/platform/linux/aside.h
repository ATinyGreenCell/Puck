// To try PuckOS on an instrument without changing anything on it: what runs there now is stopped for as long, PuckOS has the
// screen, and then all of it is as it was. Whatever ends PuckOS does that: somebody who has seen enough, a mistake that
// breaks it, one that makes it hang, the time that was said, or the instrument being switched off.
#pragma once

#include "screen.h"

typedef struct {
    const char *names;           // of the programs that are to be stopped: "orig,other"
    double minutes;              // and then it is over
    const char *screen;          // what is on it is put back
} aside;

// Runs puckos(with, beat) in a process of its own, and gives what that gave, or 1. It has to write a byte to beat every
// second or so: 15 s without one, and it hangs. False in *stopped: there is no such program, and nothing was done.
int aside_run(const aside *a, int (*puckos)(void *with, int beat), void *with, bool *stopped);
