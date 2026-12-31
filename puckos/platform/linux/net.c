#define _DEFAULT_SOURCE
#include "net.h"

#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <ifaddrs.h>
#include <net/if.h>
#include <netinet/tcp.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

static void quick(int fd)                                  // it doesn't wait, isn't handed on, and sends at once
{
    int on = 1;
    fcntl(fd, F_SETFL, fcntl(fd, F_GETFL) | O_NONBLOCK);
    fcntl(fd, F_SETFD, FD_CLOEXEC);
    setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &on, sizeof on);
    setsockopt(fd, SOL_SOCKET, SO_KEEPALIVE, &on, sizeof on);
}

static void hang_up(pk_wire *w)
{
    plug *p = (plug *)w;
    if (p->fd >= 0) close(p->fd);
    p->fd = -1;
    p->calling = false;
}

static bool call(pk_wire *w)
{
    plug *p = (plug *)w;
    hang_up(w);
    p->fd = socket(AF_INET, SOCK_STREAM, 0);
    if (p->fd < 0) return false;
    quick(p->fd);
    p->calling = true;
    if (!connect(p->fd, (struct sockaddr *)&p->to, sizeof p->to)) { p->calling = false; return true; }
    if (errno == EINPROGRESS || errno == EINTR) return true;
    hang_up(w);
    return false;
}

static pk_wire_state state(pk_wire *w)
{
    plug *p = (plug *)w;
    if (p->fd < 0) return PK_GONE;
    if (!p->calling) return PK_LINKED;
    struct pollfd f = { .fd = p->fd, .events = POLLOUT };
    int no = 0;
    socklen_t size = sizeof no;
    if (poll(&f, 1, 0) < 1) return PK_CALLING;
    if (getsockopt(p->fd, SOL_SOCKET, SO_ERROR, &no, &size) || no) { hang_up(w); return PK_GONE; }
    p->calling = false;
    return PK_LINKED;
}

static int moved(ssize_t n) { return n >= 0 ? (int)n : errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR ? 0 : -1; }

static int put(pk_wire *w, const char *data, int n)
{
    plug *p = (plug *)w;
    return p->fd < 0 ? -1 : moved(send(p->fd, data, (size_t)n, MSG_DONTWAIT | MSG_NOSIGNAL));
}

static int get(pk_wire *w, char *to, int size)
{
    plug *p = (plug *)w;
    if (p->fd < 0) return -1;
    if (size <= 0) return 0;
    ssize_t n = recv(p->fd, to, (size_t)size, MSG_DONTWAIT);
    return n == 0 ? -1 : moved(n);                         // (0: the other end has hung up)
}

static void plug_begin(plug *p) { memset(p, 0, sizeof *p); p->fd = -1; p->w = (pk_wire){ call, state, put, get, hang_up }; }

bool net_open(net *n, int port, pk_say *why)
{
    int on = 1;
    n->door = -1;
    for (int i = 0; i < CALLERS; i++) plug_begin(&n->caller[i]);
    if (!port) return true;
    struct sockaddr_in at = { .sin_family = AF_INET, .sin_port = htons((uint16_t)port), .sin_addr = { htonl(INADDR_ANY) } };
    n->door = socket(AF_INET, SOCK_STREAM, 0);
    if (n->door >= 0) {
        quick(n->door);
        setsockopt(n->door, SOL_SOCKET, SO_REUSEADDR, &on, sizeof on);
        if (!bind(n->door, (struct sockaddr *)&at, sizeof at) && !listen(n->door, 8)) return true;
    }
    pk_format(why->words, sizeof why->words, "port %d: %s", port, strerror(errno));
    net_close(n);
    return false;
}

plug *net_caller(net *n)
{
    if (n->door < 0) return NULL;
    int fd = accept(n->door, NULL, NULL);
    if (fd < 0) return NULL;
    quick(fd);
    for (int i = 0; i < CALLERS; i++) if (n->caller[i].fd < 0) { n->caller[i].fd = fd; return &n->caller[i]; }
    close(fd);
    return NULL;
}

void net_address(char *out, size_t size)
{
    struct ifaddrs *all, *i;
    char here[INET_ADDRSTRLEN];
    out[0] = 0;
    if (getifaddrs(&all)) return;
    for (i = all; i && !out[0]; i = i->ifa_next) {
        if (!i->ifa_addr || i->ifa_addr->sa_family != AF_INET || !(i->ifa_flags & IFF_UP) || (i->ifa_flags & IFF_LOOPBACK)) continue;
        const struct sockaddr_in *a = (const struct sockaddr_in *)i->ifa_addr;
        if (inet_ntop(AF_INET, &a->sin_addr, here, sizeof here)) pk_copy(out, size, here);
    }
    freeifaddrs(all);
}

bool net_to(plug *p, const char *where, pk_say *why)
{
    char host[64];
    const char *port = strrchr(where, ':');
    plug_begin(p);
    p->to.sin_family = AF_INET;
    if (port) {
        pk_format(host, sizeof host, "%.*s", (int)(port - where), where);
        long n = strtol(port + 1, NULL, 10);
        p->to.sin_port = htons((uint16_t)n);
        if (n > 0 && n < 65536 && inet_pton(AF_INET, host, &p->to.sin_addr) == 1) return true;
    }
    pk_format(why->words, sizeof why->words, "%s isn't an address like 127.0.0.1:7000", where);
    return false;
}

int net_wait(const net *n, plug *const *others, int count, struct pollfd *fd, int most)
{
    int k = 0;
    if (n->door >= 0 && k < most) fd[k++] = (struct pollfd){ .fd = n->door, .events = POLLIN };
    for (int i = 0; i < CALLERS && k < most; i++) if (n->caller[i].fd >= 0) fd[k++] = (struct pollfd){ .fd = n->caller[i].fd, .events = POLLIN };
    for (int i = 0; i < count && k < most; i++) if (others[i]->fd >= 0) fd[k++] = (struct pollfd){ .fd = others[i]->fd, .events = (short)(others[i]->calling ? POLLOUT : POLLIN) };
    return k;
}

void net_close(net *n)
{
    if (n->door >= 0) close(n->door);
    n->door = -1;
    for (int i = 0; i < CALLERS; i++) hang_up(&n->caller[i].w);
}
