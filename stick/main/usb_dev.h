// The one machine on the stick's USB-A port: opened as it is plugged in if it is on the list, closed as it leaves,
// and transfers on its endpoints in between. Every call blocks, and is made from one task (link.c's worker).
#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "config.h"

typedef enum { USB_DONE, USB_TIMEOUT, USB_GONE, USB_FAILED, USB_REFUSED } usb_result_t;

void usb_dev_start(const stick_config_t *c);

// Is it there, by "2457:1002" and serial number ("" for any)? Waits for one on its way back from a reset. One that left
// by itself is gone, back or not, until it is asked for anew: it may have forgotten what it was told.
usb_result_t usb_dev_open(uint16_t vid, uint16_t pid, const char *serial, bool anew, int timeout_ms);

usb_result_t usb_dev_write(uint8_t ep, const uint8_t *data, size_t len, int timeout_ms, size_t *wrote);

// Until `size` bytes, a short packet, or the time is up; what came before the time was up is given, as libusb does.
usb_result_t usb_dev_read(uint8_t ep, uint8_t *to, size_t size, int timeout_ms, size_t *got);

// Several, one after another, with nothing in between: what has to be timed can't be left to the network. The first that
// fails ends it, and `done` is how many went well before it. What the reads get goes into `to`, one after another.
typedef struct {
    enum { USB_WRITE, USB_READ, USB_WAIT } what;
    uint8_t ep;
    const uint8_t *data;         // a write's
    size_t n;                    // its bytes, or the most to read
    int us;                      // how long to wait, or how long a transfer may take
    size_t got;                  // what a read got
    int at;                      // when it was over, in microseconds from the start of the first
} usb_step_t;
usb_result_t usb_dev_run(usb_step_t *steps, int n, uint8_t *to, size_t room, int *done);

usb_result_t usb_dev_clear_halt(uint8_t ep);
usb_result_t usb_dev_reset(void);          // it comes back by itself, within a second or so

const char *usb_dev_why(void);             // the last result that wasn't USB_DONE, in words

void usb_dev_watch(void);                  // to be called every second, from a task that never waits for the USB

// What is plugged in, as a JSON list: [{"dev":"2457:1002","serial":"","product":"..."}]. One that is being reset is
// still on it, and one that this stick isn't to serve has "served":false as well.
void usb_dev_list(char *out, size_t room);

// A NanoDrop's lamp is next to impossible to replace, and wears out by being lit. So it is lit in a run that puts it out
// again within half a second, or not at all; and the instrument is asked whether it is lit: as it comes, after every such
// run, and every ten seconds while nobody uses it. One that is lit and shouldn't be is put out, whoever is connected.
typedef struct {
    uint32_t n;                  // another one for each answer, and each change of `stuck`
    int lit;                     // what it said last: 1 it is lit, 0 it isn't, -1 it hasn't said since it came
    bool stuck;                  // it is lit, or may be, and there is no putting it out from here
    uint32_t at;                 // when that was, in ms from the start of the stick
    int64_t lit_us;              // for how long it has been lit in all since the stick started, and how many times;
    uint32_t times, found;       // and how many of those it was found lit, by nobody's order: since when, nobody knows
} usb_lamp_t;
bool usb_dev_lamp(usb_lamp_t *now);        // false: there has been nothing to say of one yet
void usb_dev_nobody_uses_it(void);         // Puck went away: its lamp and its arm are seen to now
void usb_dev_hold(void);                   // the stick is about to restart: whatever is lit goes out first
void usb_dev_wait(void);                   // and here it does so by itself, so whatever is going on there goes first: until nobody
                                           // has used it for a minute. From then on nothing is begun on it any more

// For Puck's log: how a device left, and what was done with a lamp. The oldest one not told yet, false for none; it is
// kept until usb_dev_noted().
#define USB_NOTE_ROOM 200
bool usb_dev_note(char note[USB_NOTE_ROOM]);
void usb_dev_noted(void);
