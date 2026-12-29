// What is played around the stick's own code: the chip and the cable (chip.c), the machines at the other end (machines.c),
// and Puck (puck.c). ../../test_stick_wire.py says what happens, a line at a time, and is told what comes of it.
#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

int64_t ms(void);
void tell(const char *form, ...) __attribute__((format(printf, 1, 2)));    // the test: one line of JSON

extern uint8_t own_mac[6];       // the stick's
extern volatile int link_takes;  // ms, before it is up
extern volatile bool sick;       // the chip doesn't do as it is told any more
void chip_start(int fails);      // so many times it doesn't start, before it does
void plug(bool in);
void to_stick(const uint8_t *frame, size_t n);

void machines_start(void);
void machines_hear(const uint8_t *frame, size_t n);
void machines_see_the_link_go(int64_t back_at);
bool machine_does(const char *what, char *with);
