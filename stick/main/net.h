// TCP connections to the machine on the stick's Ethernet cable (wire.h), opened, written and read as Puck asks: "net", in
// server/src/puck_server/machines/sticks.py. In a task of its own, so that a machine that takes its time to answer holds
// up nothing else: not another connection, nor what the stick does on its USB.
#pragma once
#include <stdbool.h>
#include <stdint.h>

#include "cJSON.h"

void net_start(void);
void net_asked(uint32_t session, const cJSON *o);          // called by link.c, for each "net"
void net_lost(void);             // the connection to Puck has ended: each machine is sent its last word, and let go
void net_bye(void);              // the same, as the stick is about to start again: until that is done, or some seconds are over
bool net_in_use(void);           // a connection is open, and Puck did something with it in the last minute
