// The line to Puck: who is on it, and that nobody changes what goes over it. What is said on it is up to tells.h.
//
// Puck calls the instrument, at TCP port 7825: so it also works through the Ethernet socket of a Puck stick. Both prove that
// they hold the key which the instrument shows on its page about Puck, and which was typed into Puck once; neither ever
// sends it. What is said isn't hidden: whoever can listen on that network can read it.
//
//   PuckOS: {"type":"challenge","v":1,"nonce":N,"puckos":"0.1.0"}
//   Puck:   {"type":"hello","v":1,"cnonce":C,"mac":HMAC(key, "puckos v1 hello|N|C")}
//   PuckOS: {"type":"welcome","v":1,"mac":HMAC(key, "puckos v1 welcome|C|N")}, or {"type":"no","why":"..."}
//
// From then on every line is HMAC(S, WAY + json) + " " + json, where S = HMAC(key, "puckos v1 session|N|C"), WAY is "P" from
// Puck and "I" from the instrument, and the json has a "seq" that counts 1, 2, 3 each way. Puck asks, the instrument
// answers, one after the other; "re" in an answer is the "seq" it is for. N and C are 32 hex digits, new for every call;
// HMAC is SHA-256, written as 64 hex digits (S: its 32 bytes); the key is its 20 letters, without the lines between.
#pragma once

#include "json.h"
#include "wire.h"

#define PK_LINK_PORT 7825
#define PK_LINK_LINES 3          // who can be on it at once
#define PK_KEY 25                // "K7QF-2M9T-XW4B-H8DR-6NCP" and its end: 100 bits
#define PK_LINK_IN 20000
#define PK_LINK_OUT 28000

typedef bool (*pk_dice)(void *to, size_t n);               // bytes that nobody can guess. False: there are none

typedef struct {
    pk_wire *w;                  // NULL: nobody
    bool known, leaves;          // it has the key; it is hung up on once everything has gone out
    double since, quiet;         // seconds that it has been there, and that nothing has come
    char nonce[33];
    uint8_t s[32];
    double heard, said;          // the last "seq", each way
    char in[PK_LINK_IN], out[PK_LINK_OUT];
    int in_n, out_n, out_at;
} pk_link_line;

typedef struct {
    char key[PK_KEY];            // "": nobody is let in
    pk_dice dice;
    void (*answer)(void *with, const char *asked, pk_json *out);               // asked: a whole object. out: within one, too
    void *with;
    pk_link_line line[PK_LINK_LINES];
    double met;                  // seconds since Puck was heard last, less than 0: never
} pk_link;

void pk_link_begin(pk_link *l, pk_dice dice, void (*answer)(void *with, const char *asked, pk_json *out), void *with);
void pk_link_let(pk_link *l, const char *key);             // whoever has this key, from now on. "": nobody. Who is there is hung up on
bool pk_link_take(pk_link *l, pk_wire *w);                 // somebody calls. False: there is no room, or nobody is let in
void pk_link_tick(pk_link *l, float dt);

bool pk_key_new(char out[PK_KEY], pk_dice dice);
bool pk_key_read(char out[PK_KEY], const char *words);     // as somebody typed it: with or without lines, O for 0, l for 1
