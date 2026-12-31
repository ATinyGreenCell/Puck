// Sockets, as the connections that PuckOS knows (wire.h). None of them ever waits.
#pragma once

#include <netinet/in.h>
#include <poll.h>

#include "../../src/wire.h"

#define CALLERS 6

typedef struct { pk_wire w; int fd; bool calling; struct sockaddr_in to; } plug;

typedef struct { int door; plug caller[CALLERS]; } net;    // door: where Puck calls, -1: shut

bool net_open(net *n, int port, pk_say *why);              // 0: it stays shut
plug *net_caller(net *n);                                  // somebody who is at the door, or NULL
void net_address(char *out, size_t size);                  // this instrument's own, "": it is on no network
bool net_to(plug *p, const char *where, pk_say *why);      // somebody to call: "127.0.0.1:7000"
int net_wait(const net *n, plug *const *others, int count, struct pollfd *fd, int most);
void net_close(net *n);
