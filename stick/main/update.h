// A new program for this stick, over Wi-Fi. Puck sends it in parts (link.c); they go into the app slot beside the one
// that runs, and the stick restarts into it, on trial. It stays once Puck says so, over the connection that program made
// itself. One that crashes, hangs, or doesn't get that far makes way, at the next restart, for the one before it.
// Called from one task, link.c's worker, but for the first three.
#pragma once
#include <stddef.h>
#include <stdint.h>

void update_boot(void);                     // before anything else: on trial, its time runs from here
void update_watch(void);                    // every second: is it over?
void update_about(char *out, size_t room);  // what runs here, for Puck: the inside of a JSON object

// NULL when it is done; why not, otherwise
const char *update_begin(size_t size, const uint8_t sha256[32]);
const char *update_part(size_t at, const uint8_t *b, size_t n);
const char *update_install(void);           // it runs from the next restart, on trial
const char *update_keep(void);
const char *update_back(void);              // the one before runs from the next restart
void update_drop(void);                     // the rest isn't coming
