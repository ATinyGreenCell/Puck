#include "net.h"

#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/select.h>
#include <sys/socket.h>
#include <unistd.h>

#include "ask.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/task.h"
#include "link.h"
#include "wire.h"

static const char *TAG = "net";

#define AT_ONCE 4               // connections at a time...
#define SLOTS 8                  // ...and as many again that are being ended. (lwIP has ten sockets, and Puck's is one)
#define LAST_MAX 256
#define TICK_MS 5                // between two looks, while something is waited for
#define SAY_MS 250               // and at what the socket itself has to say
#define END_MS 3000              // for what is still to go to a machine, once Puck has gone
#define PART_MS 1000             // for the machine to end its side too. (Cut off with something of its unread, it can lose
                                 // the last of what it was sent)
#define IN_USE_MS 60000
#define FULL_MS 7000             // for what is asked to be taken: longer than one message to Puck may take (link.c, SEND_MS)
#define BYE_MS (END_MS + PART_MS + 500)                    // all of that, and a little

typedef enum { NET_OPEN, NET_SEND, NET_RECV, NET_CLOSE, NET_REFUSE, NET_LOST, NET_BYE } op_t;

typedef struct {
    op_t op;
    uint32_t session;            // an answer goes to the connection to Puck that asked, or nowhere
    int id, sock, port;
    int64_t until;
    size_t size;
    char to[64];
    uint8_t *data;               // what to send, or an open's last word. Freed by who has it last
    size_t len;
    const char *why;             // NET_REFUSE
} ask_t;

typedef struct {                 // Puck waits to hear how this went
    bool on;
    uint32_t session;
    int id;
    int64_t until;
} wait_t;

typedef struct {
    int n;                       // what Puck knows it by: never the same again. 0: free
    int fd, port;
    char at[16];
    bool up;                     // the machine has answered
    bool ending, ended;          // Puck is done with it; and all that was to be sent is
    wait_t out, in;              // connecting or sending, and receiving: one of each at a time
    uint8_t *data, *last;        // on its way out; and what is to follow, if Puck goes
    size_t len, sent, last_len, size;
    int64_t until;               // ending: no longer than this
} sock_t;

static QueueHandle_t asked;
static sock_t socks[SLOTS];      // the task's own, all of it
static uint8_t *room;            // LINK_PART bytes, from the first one that is opened
static volatile int open_now, taken;                       // and with those that are being ended
static bool leaving;             // the stick is about to start again
static volatile uint32_t used_at;                          // seconds from the start, for another task to read whole

static int64_t now_ms(void)
{
    return esp_timer_get_time() / 1000;
}

static bool not_yet(int e)
{
    return e == EAGAIN || e == EWOULDBLOCK || e == EINTR;
}

// ---- answering ----

static void answer(uint32_t session, int id, const char *error, const char *why)       // error NULL: it is done
{
    int n;
    char *json = link_begin(session, &n);
    if (!json) return;
    n += snprintf(json + n, LINK_ROOM - n, "\"type\":\"net\",\"id\":%d,", id);
    n += error ? snprintf(json + n, LINK_ROOM - n, "\"ok\":false,\"error\":\"%s\",\"why\":\"%s\"}", error, why)
               : snprintf(json + n, LINK_ROOM - n, "\"ok\":true}");
    link_finish(n);
}

static void done(wait_t *w, const char *error, const char *why)
{
    if (w->on) answer(w->session, w->id, error, why);
    w->on = false;
}

static void opened(sock_t *s)
{
    int n;
    char *json = link_begin(s->out.session, &n);
    s->out.on = false;
    if (!json) return;
    n += snprintf(json + n, LINK_ROOM - n, "\"type\":\"net\",\"id\":%d,\"ok\":true,\"sock\":%d,\"at\":\"%s\"}", s->out.id, s->n,
                  s->at);
    link_finish(n);
}

static void got(sock_t *s, size_t len)                     // from `room`. None: the machine has hung up
{
    int n;
    char *json = link_begin(s->in.session, &n);
    s->in.on = false;
    if (!json) return;
    n += snprintf(json + n, LINK_ROOM - n, "\"type\":\"net\",\"id\":%d,\"ok\":true,\"data\":\"", s->in.id);
    size_t b64 = 0;
    if (mbedtls_base64_encode((unsigned char *)json + n, LINK_ROOM - n - 3, &b64, room, len)) b64 = 0;
    n += b64;
    n += snprintf(json + n, LINK_ROOM - n, "\"}");
    link_finish(n);
}

static void tell_wire(int64_t ms)                          // what is on the socket: when that changes, and first thing
{
    static char told[CABLE_SAID], now[CABLE_SAID];
    static uint32_t told_in;
    static int64_t at;
    uint32_t session = link_session();
    if (!session || ms - at < SAY_MS) return;
    at = ms;
    if (!wire_say(now) || (session == told_in && !strcmp(now, told))) return;
    int n;
    char *json = link_begin(session, &n);
    if (!json) return;
    n += snprintf(json + n, LINK_ROOM - n, "\"type\":\"wire\",%s}", now);
    if (!link_finish(n)) return;
    memcpy(told, now, sizeof(told));
    told_in = session;
}

// ---- one connection ----

static void shut(sock_t *s)
{
    done(&s->out, "gone", "that connection has ended");
    done(&s->in, "gone", "that connection has ended");
    close(s->fd);
    free(s->data);
    free(s->last);
    if (!s->ending) open_now--;
    taken--;
    *s = (sock_t) {0};
}

// Puck has closed it, or has gone (lost): then what it was in the middle of sending goes first, and its last word next.
static void end(sock_t *s, bool lost, int64_t ms)
{
    bool sending = s->out.on;
    done(&s->out, "gone", "that connection has ended");
    done(&s->in, "gone", "that connection has ended");
    if (!s->up) {
        shut(s);
        return;
    }
    if (!lost) {
        free(s->last);
        s->last = NULL;
        s->len = s->sent = 0;
    } else if (s->last) {
        ESP_LOGW(TAG, "Puck went away with %s open: telling it what Puck asked for then", s->at);
    } else if (!sending) {
        s->len = s->sent = 0;
    }
    s->ending = true;
    s->until = ms + END_MS;
    open_now--;
}

static void not_up(sock_t *s, int e)
{
    char why[96];
    bool late = e == ETIMEDOUT || e == ECONNABORTED || e == EINPROGRESS;
    if (e == ECONNREFUSED || e == ECONNRESET)              // (lwIP's word for it is the second)
        snprintf(why, sizeof(why), "%s is there, but nothing in it answers at port %d", s->at, s->port);
    else if (late)
        snprintf(why, sizeof(why), "%s doesn't answer", s->at);
    else
        snprintf(why, sizeof(why), "%s can't be reached (error %d)", s->at, e);
    done(&s->out, late ? "timeout" : "gone", why);
    shut(s);
}

// 0: it is up. EINPROGRESS: not yet. Any other error: it won't be
static int came_up(int fd)
{
    fd_set ready;
    struct timeval at_once = {0};
    int e = 0;
    socklen_t n = sizeof(e);
    FD_ZERO(&ready);
    FD_SET(fd, &ready);
    if (select(fd + 1, NULL, &ready, NULL, &at_once) < 1) return EINPROGRESS;
    return getsockopt(fd, SOL_SOCKET, SO_ERROR, &e, &n) ? errno : e;
}

static void set_up(int fd)
{
    // (one switched off at the wall says nothing: without this its connection would stand until something is sent)
    int on = 1, idle = 10, between = 5, times = 3;
    setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &on, sizeof(on));
    setsockopt(fd, SOL_SOCKET, SO_KEEPALIVE, &on, sizeof(on));
    setsockopt(fd, IPPROTO_TCP, TCP_KEEPIDLE, &idle, sizeof(idle));
    setsockopt(fd, IPPROTO_TCP, TCP_KEEPINTVL, &between, sizeof(between));
    setsockopt(fd, IPPROTO_TCP, TCP_KEEPCNT, &times, sizeof(times));
}

// As much as the machine takes now. False: the connection is no good for that any more
static bool send_some(sock_t *s)
{
    while (s->sent < s->len) {
        ssize_t n = send(s->fd, s->data + s->sent, s->len - s->sent, MSG_DONTWAIT);
        if (n < 0) return not_yet(errno);
        s->sent += n;
    }
    return true;
}

static void look_at_ending(sock_t *s, int64_t ms)
{
    bool good = send_some(s);
    if (good && s->sent == s->len && s->last) {
        free(s->data);
        s->data = s->last;
        s->len = s->last_len;
        s->sent = 0;
        s->last = NULL;
        good = send_some(s);
    }
    if (good && s->sent == s->len && !s->ended) {
        s->ended = true;
        s->until = ms + PART_MS;
        good = shutdown(s->fd, SHUT_WR) == 0;
    }
    ssize_t n = 1;
    for (int i = 0; good && s->ended && n > 0 && i < 8; i++) n = recv(s->fd, room, LINK_PART, MSG_DONTWAIT);
    if (!good || n == 0 || (n < 0 && !not_yet(errno)) || ms > s->until) shut(s);
}

static void look_at(sock_t *s, int64_t ms)
{
    if (s->ending) {
        look_at_ending(s, ms);
        return;
    }
    if (!s->up) {
        int e = came_up(s->fd);
        if (e == 0) {
            s->up = true;
            set_up(s->fd);
            opened(s);
        } else if (e != EINPROGRESS || ms > s->out.until) {
            not_up(s, e);
        }
        return;
    }
    if (s->out.on) {
        bool good = send_some(s), late = ms > s->out.until;
        if (!good) done(&s->out, "gone", "the connection ended");
        else if (s->sent == s->len) done(&s->out, NULL, NULL);
        else if (late) done(&s->out, "timeout", "no answer in time");
        // (What it didn't take isn't sent later, behind Puck's back. But if it has the beginning of something, and Puck goes
        // away then, it gets the end of that before the last word, which it wouldn't understand in the middle)
        if (!s->out.on && (!s->sent || s->sent == s->len)) s->len = s->sent = 0;
    }
    if (s->in.on) {
        ssize_t n = recv(s->fd, room, s->size, MSG_DONTWAIT);
        if (n >= 0) got(s, n);
        else if (!not_yet(errno)) done(&s->in, "gone", "the connection ended");
        else if (ms > s->in.until) done(&s->in, "timeout", "no answer in time");
    }
}

// ---- what Puck asks ----

static sock_t *free_slot(void)
{
    sock_t *first = NULL;
    for (sock_t *s = socks; s < socks + SLOTS; s++) {
        if (!s->n) return s;
        if (s->ending && (!first || s->until < first->until)) first = s;
    }
    shut(first);                 // (four at most aren't ending)
    return first;
}

static void open_one(ask_t *a)
{
    static int made;
    char at[16], why[CABLE_WHY];
    bool gone;
    if (leaving) {
        answer(a->session, a->id, "refused", "the stick is starting again");
        return;
    }
    if (open_now >= AT_ONCE) {
        snprintf(why, sizeof(why), "%d connections at a time, and no more", AT_ONCE);
        answer(a->session, a->id, "refused", why);
        return;
    }
    if (!wire_find(a->to, at, why, &gone)) {
        answer(a->session, a->id, gone ? "gone" : "refused", why);
        return;
    }
    if (!room && !(room = malloc(LINK_PART))) {
        answer(a->session, a->id, "net", "the stick has no memory left for that");
        return;
    }
    sock_t *s = free_slot();
    struct sockaddr_in to = {.sin_family = AF_INET, .sin_port = htons(a->port), .sin_addr.s_addr = inet_addr(at)};
    int fd = socket(AF_INET, SOCK_STREAM, 0), flags = fd < 0 ? -1 : fcntl(fd, F_GETFL, 0);
    if (flags < 0 || fcntl(fd, F_SETFL, flags | O_NONBLOCK) || !wire_bind(fd)) {
        if (fd >= 0) close(fd);
        answer(a->session, a->id, "net", "the stick couldn't make a connection on its Ethernet");
        return;
    }
    *s = (sock_t) {.n = ++made, .fd = fd, .port = a->port, .last = a->data, .last_len = a->len,
                   .out = {.on = true, .session = a->session, .id = a->id, .until = a->until}};
    a->data = NULL;
    snprintf(s->at, sizeof(s->at), "%s", at);
    open_now++;
    taken++;
    if (connect(fd, (struct sockaddr *)&to, sizeof(to)) && errno != EINPROGRESS) not_up(s, errno);
}

static void take(ask_t *a, int64_t ms)
{
    if (a->op == NET_LOST || a->op == NET_BYE) {
        leaving |= a->op == NET_BYE;
        for (sock_t *s = socks; s < socks + SLOTS; s++)
            if (s->n && !s->ending) end(s, true, ms);
        return;
    }
    used_at = ms / 1000;
    if (a->op == NET_REFUSE) {
        answer(a->session, a->id, "refused", a->why);
        return;
    }
    if (a->op == NET_OPEN) {
        open_one(a);
        return;
    }
    sock_t *s = NULL;
    for (sock_t *each = socks; each < socks + SLOTS; each++)
        if (each->n && each->n == a->sock && each->up && !each->ending) s = each;
    const wait_t w = {.on = true, .session = a->session, .id = a->id, .until = a->until};
    if (!s) {
        answer(a->session, a->id, "gone", "that connection has ended");
    } else if (a->op == NET_CLOSE) {
        end(s, false, ms);
        answer(a->session, a->id, NULL, NULL);
    } else if (a->op == NET_SEND ? s->out.on : s->in.on) {
        answer(a->session, a->id, "refused", "one at a time on a connection: the one before isn't over");
    } else if (a->op == NET_RECV) {
        s->in = w;
        s->size = a->size;
    } else {
        s->out = w;
        free(s->data);
        s->data = a->data;
        s->len = a->len;
        s->sent = 0;
        a->data = NULL;
    }
}

static void task(void *arg)
{
    for (;;) {
        ask_t a;
        bool waiting = false;
        for (sock_t *s = socks; s < socks + SLOTS; s++) waiting |= s->n && (s->out.on || s->in.on || s->ending);
        bool some = xQueueReceive(asked, &a, pdMS_TO_TICKS(waiting ? TICK_MS : SAY_MS)) == pdTRUE;
        int64_t ms = now_ms();
        if (some) {
            take(&a, ms);
            free(a.data);
        }
        for (sock_t *s = socks; s < socks + SLOTS; s++)
            if (s->n) look_at(s, ms);
        tell_wire(ms);
    }
}

// ---- called by others ----

void net_asked(uint32_t session, const cJSON *o)
{
    static const struct { const char *name; op_t op; } OPS[] = {
        {"open", NET_OPEN}, {"send", NET_SEND}, {"recv", NET_RECV}, {"close", NET_CLOSE},
    };
    ask_t a = {.op = NET_REFUSE, .session = session, .id = number(o, "id", 0), .sock = number(o, "sock", 0),
               .port = number(o, "port", 0), .until = now_ms() + timeout_ms(o), .why = "no such op"};
    const char *op = string(o, "op"), *to = string(o, "to");
    for (size_t i = 0; i < sizeof(OPS) / sizeof(OPS[0]); i++)
        if (!strcmp(op, OPS[i].name)) a.op = OPS[i].op;
    int size = number(o, "size", 4096);
    a.size = size < 1 ? 1 : size > LINK_PART ? LINK_PART : size;
    const cJSON *last = cJSON_GetObjectItemCaseSensitive(o, "last");
    const char *b64 = string(o, a.op == NET_OPEN ? "last" : "data");
    bool ok = a.op != NET_OPEN || (a.port > 0 && a.port < 65536 && strlen(to) < sizeof(a.to) && (!last || cJSON_IsString(last)));
    if (ok && (a.op == NET_SEND || (a.op == NET_OPEN && b64[0]))) {
        size_t most = strlen(b64) * 3 / 4 + 4;
        a.data = malloc(most);
        ok = a.data && decode(b64, a.data, most, &a.len);
        if (ok && a.op == NET_OPEN && a.len > LAST_MAX) {
            a.op = NET_REFUSE;
            a.why = "a last word has 256 bytes at most";
        }
    }
    if (!ok) {
        a.op = NET_REFUSE;
        a.why = "a request it couldn't read";
    }
    if (ok) snprintf(a.to, sizeof(a.to), "%s", to);
    // (The task takes the next one when it is through with telling Puck something. When that takes longer than this, the
    // connection to Puck is no good any more, and all of these end with it: none is lost that Puck goes on counting on)
    if (xQueueSend(asked, &a, pdMS_TO_TICKS(FULL_MS)) == pdTRUE) return;
    ESP_LOGW(TAG, "too much asked at once");
    answer(session, a.id, "refused", "too much was asked of the stick at once");
    free(a.data);
}

void net_lost(void)
{
    const ask_t lost = {.op = NET_LOST};
    xQueueSend(asked, &lost, portMAX_DELAY);               // (after what was asked before it, all of which it is over for)
}

void net_bye(void)
{
    const ask_t bye = {.op = NET_BYE};
    if (!asked || xQueueSend(asked, &bye, pdMS_TO_TICKS(BYE_MS)) != pdTRUE) return;
    for (int64_t until = now_ms() + BYE_MS; taken && now_ms() < until;) vTaskDelay(pdMS_TO_TICKS(TICK_MS));
}

bool net_in_use(void)
{
    return open_now && (uint32_t)(now_ms() / 1000) - used_at < IN_USE_MS / 1000;
}

void net_start(void)
{
    asked = xQueueCreate(12, sizeof(ask_t));
    ESP_ERROR_CHECK(asked && xTaskCreate(task, "stick_net", 6144, NULL, 5, NULL) == pdPASS ? ESP_OK : ESP_ERR_NO_MEM);
}
