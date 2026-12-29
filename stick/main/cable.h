// What the stick's Ethernet cable leads to, worked out from what comes in over it, and so what the stick is there:
//
//   a guest    something there gives out addresses, a router or a machine that does so itself, and the stick took one;
//   it serves  nothing there does. It is a machine alone, and the stick gives it an address;
//   fixed      the stick has the address it was told: beside a machine alone that has a fixed one.
//
// What it must never do is give out addresses on somebody's network, where whoever asks would take them. So it gives one to
// one machine, and to another only once it has found out anew that this is alone there; and as long as Puck isn't there,
// which can be told that something is wrong, only to the one it knows from before. No hardware and no clock in here:
// main/wire.c has those, and test/test_stick_cable.py plays them. Addresses are numbers, the first byte the highest; times
// are milliseconds since the start.
#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define CABLE_PEERS 4
#define CABLE_NAME 33            // what a machine calls itself, and a zero
#define CABLE_SAID 640           // room for cable_say()
#define CABLE_WHY 128            // and for cable_find()'s why
#define CABLE_KEPT 24            // and for cable_kept()

typedef enum { CABLE_OFF, CABLE_ON, CABLE_ADDRESS, CABLE_NONSENSE } cable_setting_t;
typedef enum { CABLE_GUEST, CABLE_SERVES, CABLE_FIXED } cable_role_t;
typedef enum { CABLE_UNKNOWN, CABLE_ALONE, CABLE_NETWORK } cable_led_t;    // what it leads to: a machine alone, or others

typedef struct {                 // what it led to when the stick last knew
    cable_led_t to;
    uint8_t machine[6];          // and which one that was, when it was one alone: the address of its network chip
} cable_known_t;

typedef struct {
    uint8_t mac[6];
    uint32_t ip;                 // what it goes by, or 0 while that isn't known
    char name[CABLE_NAME];       // what it called itself as it asked for an address
} cable_peer_t;

typedef struct {
    bool fixed;                  // told an address of its own
    uint8_t mac[6];              // its own
    cable_role_t role;
    uint32_t ip;                 // its address there. 0: it has none yet
    int bits;
    bool link;
    int mbps;
    bool moving;                 // it drops the link itself, to be something else there: who is there stays the same
    bool network;                // there are others there
    bool gives, gave;            // something there gives out addresses; and did, before the link was last down
    bool puck;                   // Puck has been there since the stick started
    uint8_t machine[6];          // the one it knows: it gives an address to that one. All zeros: none yet
    bool other;                  // as it gives out addresses, somebody else is there now
    int64_t link_at, asking;     // when the link last changed; since when it has been asking for an address
    cable_peer_t peer[CABLE_PEERS];
    int peers;
    const char *why;             // what is wrong with it altogether, or NULL
} cable_t;

// "off", "on", or "192.168.0.1/24": one of its own, in a private range
cable_setting_t cable_setting(const char *text, uint32_t *ip, int *bits);

void cable_begin(cable_t *c, bool fixed, const cable_known_t *led, const uint8_t mac[6], int64_t ms);    // led: before this start
void cable_puck(cable_t *c, int64_t ms);                   // Puck is there
bool cable_leads(const cable_t *c, cable_known_t *to);     // to be kept for the next start. False: that isn't known yet
void cable_kept(const cable_known_t *led, char out[CABLE_KEPT]);           // as text, and back. Any other text: unknown
void cable_known(const char *kept, cable_known_t *led);
void cable_link(cable_t *c, bool up, int mbps, int64_t ms);
bool cable_heard(cable_t *c, const uint8_t *frame, size_t n);              // false: it isn't to be let in
void cable_has(cable_t *c, uint32_t ip, int bits, int64_t ms);             // a guest's address, or 0
void cable_leased(cable_t *c, const uint8_t mac[6], uint32_t ip, const char *name);      // one it gave out

cable_role_t cable_next(const cable_t *c, int64_t ms);                     // what it should be there now
void cable_is(cable_t *c, cable_role_t role, uint32_t ip, int bits, int64_t ms);         // and what it is, from now on
uint32_t cable_serves_at(uint32_t wifi, int bits);                         // its address there, of 24 bits, given the Wi-Fi's

// The machine Puck means: an address, a name one called itself, or "" for the only one there. False: why not. gone: it
// isn't there, or can't be reached now (and not: it can't be meant)
bool cable_find(const cable_t *c, const char *to, uint32_t *ip, char why[CABLE_WHY], bool *gone);
void cable_say(const cable_t *c, int64_t ms, char out[CABLE_SAID]);        // for Puck: the inside of a JSON object
void cable_dotted(uint32_t ip, char out[16]);
