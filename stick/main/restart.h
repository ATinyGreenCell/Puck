// Starting again, whatever state the rest is in.
#pragma once
#include <stdbool.h>
#include <stdint.h>

// why: what is wrong, for the next start to tell Puck. NULL when it was asked for.
void restart(const char *why) __attribute__((noreturn));
// The same, for something this program may have brought on itself: it counts as a hang does (update.c).
void restart_as_hung(const char *why) __attribute__((noreturn));

// The chip's own watchdog does it after this long, with no task's help, unless it is called again by then (0: it won't).
void restart_in(uint32_t ms);

// What a crash or a restart leaves as it was. After the power was off, or another program had it, it may be anything.
typedef struct {
    uint32_t row;                // update.c's: how many times in a row this start has gone wrong
    uint32_t hung;               // HUNG, when it was restart_as_hung()
    char why[96];
    char ran[17];                // the build of the program that had this memory last, or was started to. (Since 1.5.0. What is
                                 // new goes at the end: the program before this one reads the rest of it, and this one what
                                 // that one left)
} restart_memory_t;
#define HUNG 0x68756e67u
volatile restart_memory_t *restart_memory(void);
void restart_note(const char *why, bool hung);
