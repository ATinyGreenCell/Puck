// What a stick is told once, over USB, by tools/puck-stick setup: kept in NVS, namespace "stick". Which devices it
// serves can be changed later, by Puck (config_allow), and so can its Ethernet (config_ethernet).
#pragma once
#include <stdbool.h>
#include <stdint.h>

#define MAX_ALLOW 8
#define ALLOW_ROOM (MAX_ALLOW * 10)                 // "2457:1002,..." and its zero

typedef struct {
    char name[32];                                  // [a-z][a-z0-9_-]{0,30}
    uint8_t key[32];                                // shared with Puck (stick-keys.json there)
    char host[64];                                  // the machine Puck runs on, on the home network
    uint16_t port;
    char ssid[33];
    char psk[65];                                   // "" for an open network
    struct { uint16_t vid, pid; } allow[MAX_ALLOW]; // the only USB devices it serves
    int allowed;
    char ethernet[20];                              // "off", "on", or its own address there: "192.168.0.1/24" (cable.h)
} stick_config_t;

// False when it can't join Puck yet (the log says what is missing). allow[] is filled either way: the NanoDrop
// (2457:1002) unless it was told otherwise.
bool config_load(stick_config_t *c);

void config_allowed(const stick_config_t *c, char out[ALLOW_ROOM]);   // "2457:1002,..."
bool config_allow(const char *list);        // these instead, from the next start. False: not a list, or not written
bool config_ethernet(const char *to);       // and this
