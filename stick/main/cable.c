#include "cable.h"

#include <stdio.h>
#include <string.h>
#include <strings.h>

#define ASK_MS 12000             // it has asked for an address this long: nothing there gives any out...
#define ASK_AGAIN_MS 120000      // ...but where something did before, that may only be starting again itself
#define FORGET_MS 5000           // the link was down this long: what comes next can be another cable...
#define MOVING_MS 15000          // ...unless the stick took it down itself, and it is slow to come up again
#define LEFT_MS 10000            // and this long, whoever was given an address has gone

#define SERVES_AT 0xC0A84D01     // 192.168.77.1, unless that is where the Wi-Fi is...
#define SERVES_ELSE 0x0A4D4D01   // ...and then 10.77.77.1

static uint32_t mask(int bits)
{
    return bits > 0 ? ~0u << (32 - bits) : 0;
}

// Another machine's address on the network of so many bits that ip is on
static bool beside(uint32_t ip, int bits, uint32_t other)
{
    uint32_t host = ~mask(bits);
    return ip && other != ip && !((ip ^ other) & ~host) && (other & host) && (other & host) != host;
}

void cable_dotted(uint32_t ip, char out[16])
{
    snprintf(out, 16, "%u.%u.%u.%u", (unsigned)(ip >> 24 & 255), (unsigned)(ip >> 16 & 255), (unsigned)(ip >> 8 & 255),
             (unsigned)(ip & 255));
}

// Reads one, as people write them, and says where it ended: NULL when it isn't one
static const char *address(const char *t, uint32_t *ip)
{
    *ip = 0;
    for (int i = 0; i < 4; i++) {
        int n = 0;
        uint32_t v = 0;
        for (; n < 3 && t[n] >= '0' && t[n] <= '9'; n++) v = v * 10 + t[n] - '0';
        if (!n || v > 255 || (n > 1 && t[0] == '0') || (i < 3 && t[n] != '.')) return NULL;
        *ip = *ip << 8 | v;
        t += i < 3 ? n + 1 : n;
    }
    return t;
}

cable_setting_t cable_setting(const char *text, uint32_t *ip, int *bits)
{
    if (!strcmp(text, "off")) return CABLE_OFF;
    if (!strcmp(text, "on")) return CABLE_ON;
    const char *rest = address(text, ip);
    if (!rest || *rest++ != '/' || rest[0] < '1' || rest[0] > '9') return CABLE_NONSENSE;
    *bits = rest[0] - '0';
    if (rest[1] >= '0' && rest[1] <= '9') *bits = *bits * 10 + *++rest - '0';
    if (rest[1] || *bits < 8 || *bits > 30) return CABLE_NONSENSE;
    bool ours = *ip >> 24 == 10 || *ip >> 20 == 0xAC1 || *ip >> 16 == 0xC0A8 || *ip >> 16 == 0xA9FE;
    uint32_t host = ~mask(*bits);
    return ours && *ip & host && (*ip & host) != host ? CABLE_ADDRESS : CABLE_NONSENSE;
}

// A name, as it can go into JSON and in front of people
static void plainly(const char *name, char *out, size_t room)
{
    size_t n = 0;
    for (; n < room - 1 && name[n]; n++) {
        char k = name[n];
        bool plain = (k >= 'a' && k <= 'z') || (k >= 'A' && k <= 'Z') || (k >= '0' && k <= '9') || k == '-' || k == '.' || k == '_';
        out[n] = plain ? k : '?';
    }
    out[n] = '\0';
}

uint32_t cable_serves_at(uint32_t wifi, int bits)
{
    return wifi && !((wifi ^ SERVES_AT) & mask(bits < 24 ? bits : 24)) ? SERVES_ELSE : SERVES_AT;
}

// ---- what happens on it ----

void cable_begin(cable_t *c, bool fixed, const cable_known_t *led, const uint8_t mac[6], int64_t ms)
{
    // (Where it led to a network, that may be starting again as well: the power has gone, say, and a router takes longer)
    *c = (cable_t) {.fixed = fixed, .role = fixed ? CABLE_FIXED : CABLE_GUEST, .link_at = ms, .asking = ms,
                    .gave = led->to == CABLE_NETWORK};
    memcpy(c->mac, mac, sizeof(c->mac));
    if (led->to == CABLE_ALONE) memcpy(c->machine, led->machine, sizeof(c->machine));
}

// Nobody there but the machine it knows
static bool alone(const cable_t *c)
{
    return c->peers == 1 && !memcmp(c->peer[0].mac, c->machine, 6);
}

void cable_puck(cable_t *c, int64_t ms)
{
    // (Puck comes back with its router, which can be the one that this cable leads to: it gives out addresses only now)
    if (!c->puck && !alone(c)) c->asking = ms;
    c->puck = true;
}

bool cable_leads(const cable_t *c, cable_known_t *to)
{
    *to = (cable_known_t) {.to = CABLE_UNKNOWN};
    if (c->fixed) return false;                            // (it has nothing to do with addresses there)
    if (c->network || c->gives) {
        to->to = CABLE_NETWORK;
    } else if (c->role == CABLE_SERVES && c->peers == 1 && beside(c->ip, c->bits, c->peer[0].ip)) {
        to->to = CABLE_ALONE;
        memcpy(to->machine, c->peer[0].mac, sizeof(to->machine));
    }
    return to->to != CABLE_UNKNOWN;
}

static const char ONE[] = "machine ", MANY[] = "network";

void cable_kept(const cable_known_t *led, char out[CABLE_KEPT])
{
    const uint8_t *m = led->machine;
    if (led->to == CABLE_ALONE) snprintf(out, CABLE_KEPT, "%s%02x%02x%02x%02x%02x%02x", ONE, m[0], m[1], m[2], m[3], m[4], m[5]);
    else snprintf(out, CABLE_KEPT, "%s", led->to == CABLE_NETWORK ? MANY : "");
}

void cable_known(const char *kept, cable_known_t *led)
{
    char again[CABLE_KEPT];
    *led = (cable_known_t) {.to = !strcmp(kept, MANY) ? CABLE_NETWORK : !strncmp(kept, ONE, strlen(ONE)) ? CABLE_ALONE : CABLE_UNKNOWN};
    if (led->to != CABLE_ALONE) return;
    for (int i = 0; i < 12 && kept[strlen(ONE) + i]; i++) {
        char k = kept[strlen(ONE) + i];
        led->machine[i / 2] = led->machine[i / 2] << 4 | ((k >= 'a' ? k - 'a' + 10 : k - '0') & 15);
    }
    cable_kept(led, again);
    if (strcmp(again, kept)) *led = (cable_known_t) {.to = CABLE_UNKNOWN};         // (it isn't one, then)
}

void cable_link(cable_t *c, bool up, int mbps, int64_t ms)
{
    if (up != c->link) {
        bool anew = up && ms - c->link_at >= (c->moving ? MOVING_MS : FORGET_MS);
        if (anew) {
            c->gave |= c->gives;
            c->network = c->gives = false;
        }
        if (anew || (!up && !c->moving)) c->peers = 0;
        if (up) c->moving = false;
        c->link_at = c->asking = ms;
    }
    c->link = up;
    c->mbps = up ? mbps : 0;
}

// Whose it is, by the address its network chip sends from. NULL: one more than there is room for
static cable_peer_t *who(cable_t *c, const uint8_t mac[6])
{
    for (int i = 0; i < c->peers; i++)
        if (!memcmp(c->peer[i].mac, mac, 6)) return &c->peer[i];
    if (c->peers == CABLE_PEERS) return NULL;
    cable_peer_t *p = &c->peer[c->peers++];
    *p = (cable_peer_t) {0};
    memcpy(p->mac, mac, 6);
    return p;
}

static uint32_t number(const uint8_t *b)
{
    return (uint32_t)b[0] << 24 | b[1] << 16 | b[2] << 8 | b[3];
}

// The server that somebody takes an address from, in what they say to all of them: 0 when this isn't that
static uint32_t taken_from(const uint8_t *udp, size_t n)
{
    if (n < 248 || udp[2] || udp[3] != 67 || number(udp + 244) != 0x63825363) return 0;
    for (size_t i = 248; i + 6 <= n && udp[i] != 255; i += udp[i] ? 2 + udp[i + 1] : 1)
        if (udp[i] == 54 && udp[i + 1] == 4) return number(udp + i + 2);
    return 0;
}

static const uint8_t NOBODY[6];

bool cable_heard(cable_t *c, const uint8_t *f, size_t n)
{
    static const uint8_t SWITCHES[6] = {0x01, 0x80, 0xC2}, CISCO_S[6] = {0x01, 0x00, 0x0C, 0xCC, 0xCC, 0xCD};
    if (n < 14) return true;
    if (!memcmp(f, SWITCHES, 6) || !memcmp(f, CISCO_S, 6)) c->network = true;            // (what switches tell each other)
    const uint8_t *from = f + 6;
    if (from[0] & 1 || !memcmp(from, NOBODY, 6) || !memcmp(from, c->mac, 6)) return true;
    cable_peer_t *p = who(c, from);
    if (!p || (c->peers > 1 && !c->fixed)) c->network = true;
    uint32_t ip = 0;
    if (f[12] == 0x08 && f[13] == 0x06 && n >= 42) {       // ARP: who has, or I have
        ip = number(f + 28);
    } else if (f[12] == 0x08 && f[13] == 0x00 && n >= 34 && f[14] >> 4 == 4) {
        size_t udp = 14 + (f[14] & 15) * 4;
        if (f[23] == 17 && n >= udp + 2 && f[udp] == 0 && f[udp + 1] == 67) c->gives = true;     // a DHCP server's
        uint32_t from_it = f[23] == 17 && n > udp ? taken_from(f + udp, n - udp) : 0;            // or it is another's client
        if (from_it && from_it != SERVES_AT && from_it != SERVES_ELSE) c->gives = true;
        if (f[0] & 1) ip = number(f + 26);                 // to everybody: from there, and not from beyond a router
    }
    if (p && ip && ip >> 28 < 14) p->ip = ip;
    if (c->role != CABLE_SERVES) return true;
    // (It gives an address to one, and never to a second, though the link was down in between: the cable can have been put in
    // elsewhere; and has no say in it where another does that)
    if (p && !memcmp(c->machine, NOBODY, 6)) memcpy(c->machine, from, 6);
    if (memcmp(c->machine, from, 6)) c->other = true;
    return !c->other && !c->network && !c->gives;
}

void cable_has(cable_t *c, uint32_t ip, int bits, int64_t ms)
{
    if (c->ip && !ip) c->asking = ms;
    if (ip) c->gives = true;
    c->ip = ip;
    c->bits = bits;
}

void cable_leased(cable_t *c, const uint8_t mac[6], uint32_t ip, const char *name)
{
    cable_peer_t *p = who(c, mac);
    if (!p) return;
    p->ip = ip;
    plainly(name, p->name, sizeof(p->name));
}

// ---- and so what it is there ----

cable_role_t cable_next(const cable_t *c, int64_t ms)
{
    if (c->fixed) return CABLE_FIXED;
    bool others = c->network || c->gives;
    if (c->role == CABLE_SERVES)
        return others || c->other || (!c->link && ms - c->link_at >= (c->moving ? MOVING_MS : LEFT_MS)) ? CABLE_GUEST : CABLE_SERVES;
    bool in_vain = c->link && !c->ip && ms - c->asking >= (c->gave ? ASK_AGAIN_MS : ASK_MS);
    return in_vain && !others && (c->puck || alone(c)) ? CABLE_SERVES : CABLE_GUEST;
}

void cable_is(cable_t *c, cable_role_t role, uint32_t ip, int bits, int64_t ms)
{
    bool begins = role == CABLE_SERVES && c->role != CABLE_SERVES;         // (and not only at another address)
    c->role = role;
    c->ip = ip;
    c->bits = bits;
    c->asking = ms;
    c->moving = c->link;
    c->other = false;
    if (!begins) return;
    c->gave = false;
    memcpy(c->machine, c->peers ? c->peer[0].mac : NOBODY, 6);             // (nobody has spoken yet: whoever does first)
}

// ---- for Puck ----

// What is wrong there, if something is
static const char *wrong(const cable_t *c, int64_t ms)
{
    if (c->why) return c->why;
    for (int i = 0; i < c->peers; i++)
        if (c->ip && c->peer[i].ip == c->ip) return "a machine there goes by the stick's own address";
    if (c->link && !c->ip && (c->network || c->gives) && ms - c->asking >= ASK_MS)
        return "the cable leads to a network that gives it no address";
    return "";
}

static bool no(char why[CABLE_WHY], const char *because)
{
    snprintf(why, CABLE_WHY, "%s", because);
    return false;
}

bool cable_find(const cable_t *c, const char *to, uint32_t *ip, char why[CABLE_WHY], bool *gone)
{
    char dotted[16], own[16], name[CABLE_NAME];
    int found = 0;
    *gone = true;
    if (c->why) return no(why, c->why);
    if (!c->link) return no(why, "nothing is plugged into its Ethernet socket");
    if (!c->ip) return no(why, c->network || c->gives ? "its Ethernet cable leads to a network that gives it no address" :
                          "it is still finding out what its Ethernet cable leads to");
    cable_dotted(c->ip, own);
    const char *rest = address(to, ip);
    if (rest && !*rest) {
        if (beside(c->ip, c->bits, *ip)) return true;
        *gone = false;
        snprintf(why, CABLE_WHY, "%s isn't on its Ethernet cable, where it is %s/%u itself", to, own, (unsigned)c->bits % 33);
        return false;
    }
    if (to[0]) {
        for (int i = 0; i < c->peers; i++) {
            if (strcasecmp(c->peer[i].name, to) || !beside(c->ip, c->bits, c->peer[i].ip)) continue;
            *ip = c->peer[i].ip;
            return true;
        }
        plainly(to, name, sizeof(name));
        snprintf(why, CABLE_WHY, "nothing on its Ethernet cable calls itself %s", name);
        return false;
    }
    uint32_t other = 0;
    for (int i = 0; i < c->peers; i++) {
        if (beside(c->ip, c->bits, c->peer[i].ip)) {
            *ip = c->peer[i].ip;
            found++;
        } else if (c->peer[i].ip) {
            other = c->peer[i].ip;
        }
    }
    if (found == 1 && !c->network) return true;
    if (found || c->network) {
        *gone = false;
        return no(why, "which one? There is more than one machine on its Ethernet cable");
    }
    if (!other) return no(why, "no machine has said a word on its Ethernet cable yet");
    cable_dotted(other, dotted);
    snprintf(why, CABLE_WHY, "the machine on its Ethernet cable goes by %s, which can't be reached from %s/%u", dotted, own,
             (unsigned)c->bits % 33);
    return false;
}

void cable_say(const cable_t *c, int64_t ms, char out[CABLE_SAID])
{
    static const char *const ROLES[] = {"guest", "serves", "fixed"};
    char ip[16] = "", bits[4] = "", heard[16] = "";
    if (c->ip) {
        cable_dotted(c->ip, ip);
        snprintf(bits, sizeof(bits), "/%u", (unsigned)c->bits % 33);
    }
    int n = snprintf(out, CABLE_SAID, "\"link\":%s,\"mbps\":%d,\"role\":\"%s\",\"ip\":\"%s%s\",\"peers\":[",
                     c->link ? "true" : "false", c->mbps, c->ip ? ROLES[c->role] : "", ip, bits);
    for (int i = 0, told = 0; i < c->peers && !c->network; i++) {
        const cable_peer_t *p = &c->peer[i];
        if (!p->ip) continue;
        cable_dotted(p->ip, ip);
        if (beside(c->ip, c->bits, p->ip))
            n += snprintf(out + n, CABLE_SAID - n, "%s{\"ip\":\"%s\",\"name\":\"%s\"}", told++ ? "," : "", ip, p->name);
        else if (p->ip != c->ip) snprintf(heard, sizeof(heard), "%s", ip);
    }
    snprintf(out + n, CABLE_SAID - n, "],\"heard\":\"%s\",\"why\":\"%s\"", heard, wrong(c, ms));
}
