// The machines on the cable: two that ask for an address and answer at every port, or are at an address of their own, and
// one that can give addresses out. Each says hello to whoever connects.
#include <arpa/inet.h>
#include <stdlib.h>
#include <string.h>

#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "played.h"

#define HELLO "hello\r\n"
#define CONNS 12
enum { DISCOVER = 1, OFFER, REQUEST, ACK = 5, NAK };
enum { T_FIN = 1, T_SYN = 2, T_RST = 4, T_PSH = 8, T_ACK = 16 };

typedef struct {
    int here, there;             // its port, and the stick's. 0: none
    uint32_t them, sent, had;
    bool up;
} conn_t;

typedef struct {
    const char *name;
    uint8_t mac[6];
    bool on, asks, gives;
    uint32_t ip;
    int step;                    // of asking for an address: 1 asked, 2 took what was offered, 3 has it
    int64_t next;
    conn_t conn[CONNS];
    int made;
} machine_t;

static machine_t all[] = {
    {.name = "A", .mac = {0, 0x11, 0x22, 0xAA, 0xAA, 0xAA}},
    {.name = "B", .mac = {0, 0x11, 0x22, 0xBB, 0xBB, 0xBB}},
    {.name = "R", .mac = {0, 0x11, 0x22, 0xCC, 0xCC, 0xCC}},
};
#define EACH(m) for (machine_t *m = all; m < all + sizeof(all) / sizeof(all[0]); m++)
static const uint8_t EVERYBODY[6] = {255, 255, 255, 255, 255, 255};
static SemaphoreHandle_t busy;   // around them

static void put16(uint8_t *p, unsigned v) { p[0] = v >> 8; p[1] = v; }
static void put32(uint8_t *p, uint32_t v) { put16(p, v >> 16); put16(p + 2, v & 0xFFFF); }
static unsigned get16(const uint8_t *p) { return p[0] << 8 | p[1]; }
static uint32_t get32(const uint8_t *p) { return (uint32_t)get16(p) << 16 | get16(p + 2); }

static char *dotted(uint32_t ip, char out[16])
{
    snprintf(out, 16, "%u.%u.%u.%u", (unsigned)(ip >> 24), (unsigned)(ip >> 16 & 255), (unsigned)(ip >> 8 & 255), (unsigned)(ip & 255));
    return out;
}

// ---- what they send ----

static uint32_t added(const uint8_t *p, size_t n, uint32_t to)
{
    for (size_t i = 0; i < n; i++) to += i & 1 ? p[i] : p[i] << 8;
    while (to >> 16) to = (to & 0xFFFF) + (to >> 16);
    return to;
}

static void send_ip(const machine_t *m, const uint8_t to[6], uint32_t from_ip, uint32_t to_ip, int kind, int sum_at, uint8_t *what, size_t n)
{
    uint8_t f[1500] = {0}, *ip = f + 14;
    memcpy(f, to, 6);
    memcpy(f + 6, m->mac, 6);
    put16(f + 12, 0x0800);
    ip[0] = 0x45, ip[8] = 64, ip[9] = kind;
    put16(ip + 2, 20 + n);
    put32(ip + 12, from_ip);
    put32(ip + 16, to_ip);
    put16(ip + 10, ~added(ip, 20, 0));
    put16(what + sum_at, 0);
    put16(what + sum_at, ~added(what, n, added(ip + 12, 8, kind + n)));
    memcpy(ip + 20, what, n);
    to_stick(f, 34 + n);
}

static void send_arp(const machine_t *m, bool answer, const uint8_t to[6], uint32_t ip)
{
    static const uint8_t KIND[8] = {0, 1, 8, 0, 6, 4, 0, 0};
    uint8_t f[42] = {0};
    memcpy(f, to, 6);
    memcpy(f + 6, m->mac, 6);
    put16(f + 12, 0x0806);
    memcpy(f + 14, KIND, 8);
    put16(f + 20, answer ? 2 : 1);
    memcpy(f + 22, m->mac, 6);
    put32(f + 28, m->ip);
    memcpy(f + 32, to, 6);
    put32(f + 38, ip);
    to_stick(f, sizeof(f));
}

// asked: what is being answered, or NULL. address: the one it would have, or gives
static void send_dhcp(const machine_t *m, int type, uint32_t address, uint32_t server, const uint8_t *asked)
{
    uint8_t u[308] = {0}, *d = u + 8, *o = d + 240;
    put16(u, asked ? 67 : 68);
    put16(u + 2, asked ? 68 : 67);
    put16(u + 4, sizeof(u));
    d[0] = asked ? 2 : 1, d[1] = 1, d[2] = 6;
    memcpy(d + 4, asked ? asked + 4 : m->mac + 2, 4);
    put16(d + 10, 0x8000);
    memcpy(d + 28, asked ? asked + 28 : m->mac, 6);
    put32(d + 236, 0x63825363);
    *o++ = 53, *o++ = 1, *o++ = type;
    if (server) *o++ = 54, *o++ = 4, put32(o, server), o += 4;
    if (asked) {
        put32(d + 16, address);
        *o++ = 51, *o++ = 4, put32(o, 3600), o += 4;
        *o++ = 1, *o++ = 4, put32(o, 0xFFFFFF00), o += 4;
    } else {
        if (address) *o++ = 50, *o++ = 4, put32(o, address), o += 4;
        *o++ = 12, *o++ = 7, memcpy(o, "machine", 7), o += 7;
    }
    *o = 255;
    send_ip(m, EVERYBODY, asked ? m->ip : 0, 0xFFFFFFFF, 17, 6, u, sizeof(u));
}

static void send_tcp(const machine_t *m, conn_t *c, int flags, const char *text)
{
    uint8_t t[60] = {0};
    size_t n = strlen(text);
    put16(t, c->here);
    put16(t + 2, c->there);
    put32(t + 4, c->sent);
    put32(t + 8, c->had);
    t[12] = 5 << 4, t[13] = flags;
    put16(t + 14, 8000);
    memcpy(t + 20, text, n);
    send_ip(m, own_mac, m->ip, c->them, 6, 16, t, 20 + n);
    c->sent += n + (flags & (T_SYN | T_FIN) ? 1 : 0);
}

// ---- what they make of what they hear ----

static void dhcp(machine_t *m, const uint8_t *d, size_t n)
{
    char ip[16], from[16];
    int type = 0;
    uint32_t server = 0, wants = get32(d + 12), offered = get32(d + 16);
    for (const uint8_t *o = d + 240; o < d + n && *o != 255; o += *o ? 2 + o[1] : 1) {
        if (*o == 53) type = o[2];
        if (*o == 54) server = get32(o + 2);
        if (*o == 50) wants = get32(o + 2);
    }
    if (d[0] == 1) {                                       // somebody asks
        uint32_t gets = (m->ip & 0xFFFFFF00) + 50;
        if (!m->gives || (server && server != m->ip)) return;
        if (type == DISCOVER) send_dhcp(m, OFFER, gets, m->ip, d);
        if (type == REQUEST) send_dhcp(m, wants == gets ? ACK : NAK, gets, m->ip, d);
    } else if (!memcmp(d + 28, m->mac, 6)) {
        if (type == OFFER && m->step == 1) {
            m->step = 2;
            m->next = ms() + 3000;
            send_dhcp(m, REQUEST, offered, server, NULL);
        } else if (type == ACK && m->step == 2) {
            m->step = 3;
            m->ip = offered;
            tell("{\"%s\":\"has\",\"ip\":\"%s\",\"from\":\"%s\"}", m->name, dotted(offered, ip), dotted(server, from));
        } else if (type == NAK) {
            tell("{\"%s\":\"refused\"}", m->name);
            m->step = 0;
            m->asks = true;
            m->next = ms() + 500;
        }
    }
}

static void tcp(machine_t *m, const uint8_t *ip)
{
    const uint8_t *t = ip + 20, *data = t + (t[12] >> 4) * 4;
    int here = get16(t + 2), there = get16(t), n = ip + get16(ip + 2) - data, flags = t[13];
    conn_t *c = NULL;
    for (int i = 0; i < CONNS; i++)
        if (m->conn[i].here == here && m->conn[i].there == there) c = &m->conn[i];
    if (flags & T_RST) {
        if (c) tell("{\"%s\":\"cut off\"}", m->name), *c = (conn_t) {0};
        return;
    }
    if (flags & T_SYN) {
        if (!c) c = &m->conn[m->made++ % CONNS];
        *c = (conn_t) {.here = here, .there = there, .them = get32(ip + 12), .sent = 5000, .had = get32(t + 4) + 1};
        send_tcp(m, c, T_SYN | T_ACK, "");
        return;
    }
    if (!c) return;
    if (!c->up) {
        c->up = true;
        tell("{\"%s\":\"connected\"}", m->name);
        send_tcp(m, c, T_PSH | T_ACK, HELLO);
    }
    if (n > 0 && get32(t + 4) == c->had) {
        c->had += n;
        tell("{\"%s\":\"was sent\",\"text\":\"%.*s\"}", m->name, n, data);
    }
    if (n > 0) send_tcp(m, c, T_ACK, "");
    if (flags & T_FIN && get32(t + 4) + n == c->had) {
        c->had++;
        send_tcp(m, c, T_FIN | T_ACK, "");
        tell("{\"%s\":\"hung up on\"}", m->name);
    }
}

static void hears(machine_t *m, const uint8_t *f, size_t n)
{
    if (!m->on || (!(f[0] & 1) && memcmp(f, m->mac, 6))) return;
    const uint8_t *ip = f + 14;
    if (get16(f + 12) == 0x0806 && get16(f + 20) == 1 && m->ip && get32(f + 38) == m->ip) send_arp(m, true, f + 6, get32(f + 28));
    if (get16(f + 12) != 0x0800) return;
    if (ip[9] == 17 && (get16(ip + 22) == 67 || get16(ip + 22) == 68)) dhcp(m, ip + 28, n - 42);
    if (ip[9] == 6 && m->ip && get32(ip + 16) == m->ip) tcp(m, ip);
}

void machines_hear(const uint8_t *frame, size_t n)
{
    xSemaphoreTake(busy, portMAX_DELAY);
    EACH(m) hears(m, frame, n);
    xSemaphoreGive(busy);
}

void machines_see_the_link_go(int64_t back_at)             // (as they are all plugged straight into the stick)
{
    xSemaphoreTake(busy, portMAX_DELAY);
    EACH(m) {
        m->step = 0;
        m->next = back_at + 600;
        if (m->asks) m->ip = 0;
        memset(m->conn, 0, sizeof(m->conn));
    }
    xSemaphoreGive(busy);
}

static void ask(void *arg)
{
    for (;; vTaskDelay(pdMS_TO_TICKS(20))) {
        xSemaphoreTake(busy, portMAX_DELAY);
        EACH(m) {
            if (!m->on || !m->asks || m->step == 3 || ms() < m->next) continue;
            m->step = 1;
            m->next = ms() + 4000;
            send_dhcp(m, DISCOVER, 0, 0, NULL);
        }
        xSemaphoreGive(busy);
    }
}

void machines_start(void)
{
    busy = xSemaphoreCreateMutex();
    xTaskCreate(ask, "machines", 32768, NULL, 3, NULL);
}

// ---- what the test has them do ----

bool machine_does(const char *what, char *with)
{
    char *name = strtok(with, " "), *ip = strtok(NULL, " "), *server = strtok(NULL, " ");
    bool known = false;
    xSemaphoreTake(busy, portMAX_DELAY);
    EACH(m) {
        if (!name || strcmp(m->name, name)) continue;
        uint32_t at = ip ? ntohl(inet_addr(ip)) : 0;
        known = true;
        if (!strcmp(what, "on")) {                         // at that address, or it asks for one
            m->on = true, m->asks = !ip, m->ip = at, m->step = 0, m->next = ms();
        } else if (!strcmp(what, "gives")) {               // and it gives them out
            m->on = m->gives = true, m->ip = at;
        } else if (!strcmp(what, "off")) {
            m->on = false;
        } else if (!strcmp(what, "says")) {                // who it is, to everybody
            send_arp(m, false, EVERYBODY, m->ip);
        } else if (!strcmp(what, "had")) {                 // an address, which it asks for again; or takes, from that server
            send_dhcp(m, REQUEST, at, server ? ntohl(inet_addr(server)) : 0, NULL);
        } else {
            known = false;
        }
    }
    xSemaphoreGive(busy);
    return known;
}
