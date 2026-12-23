// The stick's connection to Puck: a websocket it opens, on the home network, to /puck/stick/v1. Both ends prove they
// hold the stick's key and sign every message after that (the protocol: server/src/puck_server/machines/sticks.py).
#pragma once
#include "config.h"

void link_start(const stick_config_t *c);
int link_alone_s(void);         // since Puck was last there; 0 while it is
