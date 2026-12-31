// A connection to something that speaks in bytes. Nothing here ever waits: whoever has one comes by again.
#pragma once

#include "pk.h"

typedef enum { PK_GONE, PK_CALLING, PK_LINKED } pk_wire_state;

typedef struct pk_wire pk_wire;
struct pk_wire {
    bool (*call)(pk_wire *w);                              // begins to connect. False: it can't even try
    pk_wire_state (*state)(pk_wire *w);
    int (*send)(pk_wire *w, const char *data, int n);      // how many of them went, 0 to n. -1: it is gone
    int (*recv)(pk_wire *w, char *to, int size);           // how many came, 0: none yet. -1: it is gone
    void (*hang_up)(pk_wire *w);
};
