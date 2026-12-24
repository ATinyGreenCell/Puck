// The stick's Ethernet socket (main/wire.c) on this computer. What is on the cable is this computer itself: a machine at
// each of the addresses in STICK_REACH, and the stick at another. What it makes of that is main/cable.c, as on the stick.
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include "esp_timer.h"
#include "wire.h"

#define ITSELF 0x7F0000FA            // 127.0.0.250/8

static cable_t cable;
static bool on;

void wire_start(const stick_config_t *c)
{
    static const uint8_t MAC[6] = {2, 0, 0, 0, 0, 1};
    char all[256];
    on = strcmp(c->ethernet, "off") != 0;
    snprintf(all, sizeof(all), "%s", getenv("STICK_REACH") ? getenv("STICK_REACH") : "");
    cable_begin(&cable, true, MAC, 0);
    cable_is(&cable, CABLE_FIXED, ITSELF, 8, 0);
    cable_link(&cable, all[0], 100, 0);
    uint8_t from = 1;
    for (char *each = strtok(all, ","); each; each = strtok(NULL, ",")) {
        unsigned a, b, c4, d;
        uint8_t arp[60] = {[6] = 2, [11] = ++from, [12] = 8, [13] = 6};
        if (sscanf(each, "%u.%u.%u.%u", &a, &b, &c4, &d) != 4) continue;
        arp[28] = a, arp[29] = b, arp[30] = c4, arp[31] = d;
        cable_heard(&cable, arp, sizeof(arp));
    }
}

bool wire_say(char out[CABLE_SAID])
{
    if (on) cable_say(&cable, esp_timer_get_time() / 1000, out);
    return on;
}

bool wire_find(const char *to, char at[16], char why[CABLE_WHY], bool *gone)
{
    uint32_t ip;
    *gone = false;
    if (!on) snprintf(why, CABLE_WHY, "its Ethernet is off: tools/puck-stick ethernet NAME on");
    if (!on || !cable_find(&cable, to, &ip, why, gone)) return false;
    cable_dotted(ip, at);
    return true;
}

// (Nothing to tie it to. STICK_REACH_FAILS: as when the interface has just been taken away)
bool wire_bind(int fd) { return !getenv("STICK_REACH_FAILS"); }

void wire_names(void) { }
