// The stick's connection to Puck: a websocket it opens, on the home network, to /puck/stick/v1. Both ends prove they
// hold the stick's key and sign every message after that (the protocol: server/src/puck_server/machines/sticks.py).
#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "config.h"

void link_start(const stick_config_t *c);
int link_alone_s(void);         // since Puck was last there; 0 while it is

// For what tells Puck something from a task of its own (net.c). link_begin gives where its JSON goes, n characters in
// already, for a connection that is still the one meant: NULL when it isn't. Then link_finish, at once: all n of it,
// signed and sent.
#define LINK_PART 16384          // bytes to a machine, or from it, in one message
#define LINK_ROOM (LINK_PART * 4 / 3 + 1024)
char *link_begin(uint32_t session, int *n);
bool link_finish(size_t n);
uint32_t link_session(void);    // the connection there is now. 0: none
