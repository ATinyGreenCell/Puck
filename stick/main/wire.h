// The stick's Ethernet socket, for a machine that is driven over that. Off until Puck has the stick use it
// (config_ethernet). What it is on the cable -- a guest there, or the one that gives out the address -- cable.c works out.
#pragma once
#include <stdbool.h>

#include "cable.h"
#include "config.h"

void wire_start(const stick_config_t *c);                  // from here on in a task of its own. Nothing, when it is off
bool wire_say(char out[CABLE_SAID]);                       // for Puck: the inside of a JSON object. False: it is off

// The address of the machine Puck means, as cable_find(); and what a socket sends goes out there from now on, or nowhere
bool wire_find(const char *to, char at[16], char why[CABLE_WHY], bool *gone);
bool wire_bind(int fd);

void wire_remember(void);        // what the cable leads to, for the next start. It writes in the flash, and all else waits for
                                 // that: from a task that has nothing timed going on on the USB (link.c's worker)
void wire_names(void);           // before Puck is looked for by name: that is asked on the Wi-Fi, whatever is on the cable
