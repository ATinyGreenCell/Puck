// The home Wi-Fi: joined, and joined again for as long as the stick runs. On it the stick is NAME.local.
#pragma once
#include <stdbool.h>

#include "config.h"

void wifi_start(const stick_config_t *c);
void wifi_look(void);               // not set up yet: the networks it can hear, in the log
bool wifi_up(void);                 // it has an address now
bool wifi_wait(int timeout_ms);     // until it has one
void wifi_name(char out[]);         // as sockets know it, once it is up ("st1"; IFNAMSIZ)
bool wifi_find(const char *name, char ip[16]);      // where on it NAME.local is now. False: nobody says that this is them
