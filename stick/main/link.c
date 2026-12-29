#include "link.h"

#include <inttypes.h>
#include <net/if.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>

#include "ask.h"
#include "esp_app_desc.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "esp_transport.h"
#include "esp_transport_tcp.h"
#include "esp_transport_ws.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "net.h"
#include "psa/crypto.h"
#include "restart.h"
#include "update.h"
#include "usb_dev.h"
#include "wifi.h"
#include "wire.h"

static const char *TAG = "link";

#define PATH "/puck/stick/v1"
#define CONNECT_MS 10000
#define HELLO_MS 10000
#define SEND_MS 5000
#define QUIET_MS 40000           // this long without a word from Puck and it isn't there any more...
#define ASK_MS 15000             // ...and after this long of nothing, the stick pings it to see (Puck answers at once)
#define IN_USE_MS 60000          // a device Puck opened and never closed isn't in use any more after this long
#define READ_MAX LINK_PART       // bytes in one read, or one write, or all the reads of one run
#define FRAME_MAX LINK_ROOM
#define TAG_LEN 64               // a frame: 64 hex characters, a space, the JSON
#define STRANGER_MAX 512         // before anyone has proved who they are: parsing takes many times a message's length
#define LOST_MAX 8               // writes to do if the connection ends, and the bytes in each
#define LOST_BYTES 64
#define RUN_MAX 16               // steps in one run, and the bytes in each of its writes, which each have this long
#define RUN_BYTES 64
#define RUN_WRITE_MS 200

typedef enum {
    OP_OPEN, OP_WRITE, OP_READ, OP_RUN, OP_CLEAR, OP_RESET, OP_CLOSE, OP_REFUSE, OP_LINK_LOST,
    OP_BEGIN, OP_PART, OP_INSTALL, OP_KEEP, OP_BACK,     // "update": this stick's own program (update.h)
    OP_ALLOW, OP_ETHERNET,                               // and what it serves (config.h)
    OP_CALLED,                                           // and what Puck's machine is called
} op_t;

// What Puck wants done with a device if this connection ends while it is open: "lost", in its "open"
typedef struct {
    int n;
    struct { uint8_t ep; size_t len; uint8_t data[LOST_BYTES]; } write[LOST_MAX];
    bool reset;
    uint16_t vid, pid;           // whose it is
    char serial[65];
} lost_t;

typedef struct {
    int n, done;
    usb_step_t step[RUN_MAX];
    uint8_t data[RUN_MAX][RUN_BYTES];
} run_t;

typedef struct {
    op_t op;
    uint32_t session;            // a reply goes to the session that asked, or nowhere
    int id;
    uint16_t vid, pid;
    char serial[65];
    int ep, timeout_ms;
    size_t size;                 // a read's, or a new program's
    size_t at;                   // where a part of one goes
    uint8_t *data;               // a write's, a part's, or a program's SHA-256: freed by the worker
    size_t len;
    lost_t *lost;                // an open's, or NULL: the worker's from then on
    run_t *run;                  // a run's: freed by the worker
    const char *why;             // OP_REFUSE
    bool update;                 // asked as "update", and answered so
} req_t;

static struct {
    const stick_config_t *cfg;
    esp_transport_handle_t ws;
    psa_key_id_t key, skey;
    QueueHandle_t asked;
    SemaphoreHandle_t tx;        // the socket's writing side, and everything below
    bool live;                   // Puck has proved who it is
    bool broken;                 // a send failed: the reader ends the session
    uint32_t session, seq_out;
    char *frame;                 // TAG_LEN + 1 + JSON, being sent
    uint32_t seq_in;             // the reader's
    char *heard;
    uint32_t last_live;          // when Puck was last there, in seconds from the start
    char boot[9];                // another one each time the stick starts: what it counts begins at nothing then
    char called[64];             // Puck's machine, on the network at home. "": Puck hasn't said yet
} L;

// ---- what both ends sign with ----

static bool hmac(psa_key_id_t key, const char *a, size_t an, const char *b, size_t bn, uint8_t out[32])
{
    psa_mac_operation_t op = PSA_MAC_OPERATION_INIT;
    size_t n = 0;
    bool ok = psa_mac_sign_setup(&op, key, PSA_ALG_HMAC(PSA_ALG_SHA_256)) == PSA_SUCCESS
              && psa_mac_update(&op, (const uint8_t *)a, an) == PSA_SUCCESS
              && (!bn || psa_mac_update(&op, (const uint8_t *)b, bn) == PSA_SUCCESS)
              && psa_mac_sign_finish(&op, out, 32, &n) == PSA_SUCCESS && n == 32;
    if (!ok) psa_mac_abort(&op);
    return ok;
}

static void hex(const uint8_t *b, size_t n, char *out)
{
    for (size_t i = 0; i < n; i++) snprintf(out + 2 * i, 3, "%02x", b[i]);
}

static bool same(const char *a, const char *b, size_t n)
{
    uint8_t d = 0;               // the same time whatever differs
    for (size_t i = 0; i < n; i++) d |= a[i] ^ b[i];
    return d == 0;
}

static bool is_hex64(const char *t)
{
    return t && strlen(t) == 64 && strspn(t, "0123456789abcdef") == 64;
}

static bool import(const uint8_t *key, size_t n, psa_key_id_t *id)
{
    psa_key_attributes_t a = PSA_KEY_ATTRIBUTES_INIT;
    psa_set_key_type(&a, PSA_KEY_TYPE_HMAC);
    psa_set_key_usage_flags(&a, PSA_KEY_USAGE_SIGN_MESSAGE);
    psa_set_key_algorithm(&a, PSA_ALG_HMAC(PSA_ALG_SHA_256));
    return psa_import_key(&a, key, n, id) == PSA_SUCCESS;
}

// ---- sending ----

static bool put(char *text, size_t n)        // L.tx held
{
    int sent = esp_transport_ws_send_raw(L.ws, WS_TRANSPORT_OPCODES_TEXT | WS_TRANSPORT_OPCODES_FIN, text, (int)n,
                                         SEND_MS);
    if (sent == (int)n) return true;
    L.broken = true;
    return false;
}

// Takes L.tx and gives where the JSON goes, with its sequence number already in; NULL when the session that asked is
// over (and L.tx isn't held then).
char *link_begin(uint32_t session, int *n)
{
    xSemaphoreTake(L.tx, portMAX_DELAY);
    if (!L.live || L.broken || L.session != session) {
        xSemaphoreGive(L.tx);
        return NULL;
    }
    char *json = L.frame + TAG_LEN + 1;
    *n = snprintf(json, FRAME_MAX, "{\"seq\":%" PRIu32 ",", ++L.seq_out);
    return json;
}

bool link_finish(size_t n)                   // signs the n bytes of JSON, sends them, gives L.tx back
{
    uint8_t mac[32];
    bool ok = hmac(L.skey, "S", 1, L.frame + TAG_LEN + 1, n, mac);
    if (ok) {
        hex(mac, sizeof(mac), L.frame);
        L.frame[TAG_LEN] = ' ';
        ok = put(L.frame, TAG_LEN + 1 + n);
    } else {
        L.broken = true;
    }
    xSemaphoreGive(L.tx);
    return ok;
}

static const char *const ERRORS[] = {"", "timeout", "gone", "usb", "refused"};       // by usb_result_t

static void reply(const req_t *r, usb_result_t result, const char *why, size_t n_out, const uint8_t *data, size_t len)
{
    int n;
    char *json = link_begin(r->session, &n);
    if (!json) return;
    n += snprintf(json + n, FRAME_MAX - n, "\"type\":\"usb\",\"id\":%d,", r->id);
    if (result != USB_DONE) {
        n += snprintf(json + n, FRAME_MAX - n, "\"ok\":false,\"error\":\"%s\",\"why\":\"%s\"}", ERRORS[result], why);
    } else if (data) {
        n += snprintf(json + n, FRAME_MAX - n, "\"ok\":true,\"data\":\"");
        size_t b64 = 0;
        if (mbedtls_base64_encode((unsigned char *)json + n, FRAME_MAX - n - 3, &b64, data, len)) b64 = 0;
        n += b64;
        n += snprintf(json + n, FRAME_MAX - n, "\"}");
    } else {
        n += snprintf(json + n, FRAME_MAX - n, "\"ok\":true,\"n\":%u}", (unsigned)n_out);
    }
    link_finish(n);
}

static void reply_run(const req_t *r, usb_result_t result, const char *why, const uint8_t *data)
{
    const run_t *run = r->run;
    size_t len = 0;
    int n;
    char *json = link_begin(r->session, &n);
    if (!json) return;
    n += snprintf(json + n, FRAME_MAX - n, "\"type\":\"usb\",\"id\":%d,\"at\":[", r->id);
    for (int i = 0; i < run->done; i++) n += snprintf(json + n, FRAME_MAX - n, "%s%d", i ? "," : "", run->step[i].at);
    if (result != USB_DONE) {
        n += snprintf(json + n, FRAME_MAX - n, "],\"step\":%d,\"ok\":false,\"error\":\"%s\",\"why\":\"%s\"}", run->done,
                      ERRORS[result], why);
        link_finish(n);
        return;
    }
    n += snprintf(json + n, FRAME_MAX - n, "],\"got\":[");
    for (int i = 0, reads = 0; i < run->n; i++) {
        if (run->step[i].what != USB_READ) continue;
        n += snprintf(json + n, FRAME_MAX - n, "%s%u", reads++ ? "," : "", (unsigned)run->step[i].got);
        len += run->step[i].got;
    }
    n += snprintf(json + n, FRAME_MAX - n, "],\"ok\":true,\"data\":\"");
    size_t b64 = 0;
    if (mbedtls_base64_encode((unsigned char *)json + n, FRAME_MAX - n - 3, &b64, data, len)) b64 = 0;
    n += b64;
    n += snprintf(json + n, FRAME_MAX - n, "\"}");
    link_finish(n);
}

// ---- doing what Puck asks: one thing at a time, in the order asked ----

static void tell_devices(uint32_t session, char *told, size_t room)
{
    char now[256];
    usb_dev_list(now, sizeof(now));
    if (!strcmp(now, told)) return;
    int n;
    char *json = link_begin(session, &n);
    if (!json) return;
    n += snprintf(json + n, FRAME_MAX - n, "\"type\":\"devices\",\"devices\":%s}", now);
    if (link_finish(n)) snprintf(told, room, "%s", now);
}

static char told[256];           // the devices Puck last heard of in this session

static void tell_notes(uint32_t session)
{
    char note[USB_NOTE_ROOM];    // (words of usb_dev.c's own: nothing in them that JSON would mind)
    while (usb_dev_note(note)) {
        int n;
        char *json = link_begin(session, &n);
        if (!json) return;
        n += snprintf(json + n, FRAME_MAX - n, "\"type\":\"note\",\"text\":\"%s\"}", note);
        if (!link_finish(n)) return;
        usb_dev_noted();
    }
}

static void tell_lamp(uint32_t session)      // of a NanoDrop: what it says of it, and how long it has been lit in all
{
    static uint32_t told_n, told_in;
    usb_lamp_t now;
    if (!usb_dev_lamp(&now) || (now.n == told_n && session == told_in)) return;
    int n, ago = (int)((uint32_t)(esp_timer_get_time() / 1000) - now.at);
    char *json = link_begin(session, &n);
    if (!json) return;
    n += snprintf(json + n, FRAME_MAX - n, "\"type\":\"lamp\",\"lit\":%d,\"stuck\":%s,\"ago_ms\":%d,\"on_us\":%" PRId64
                  ",\"times\":%" PRIu32 ",\"found\":%" PRIu32 "}", now.lit, now.stuck ? "true" : "false",
                  ago > 0 ? ago : 0, now.lit_us, now.times, now.found);
    if (!link_finish(n)) return;
    told_n = now.n;
    told_in = session;
}

static void say_about(uint32_t session)
{
    char about[640], allowed[ALLOW_ROOM];
    update_about(about, sizeof(about));
    config_allowed(L.cfg, allowed);
    int n;
    char *json = link_begin(session, &n);
    if (!json) return;
    // (L.called: only the worker changes it, and not before Puck has heard this)
    n += snprintf(json + n, FRAME_MAX - n, "\"type\":\"about\",%s,\"allow\":\"%s\",\"ethernet\":\"%s\",\"called\":\"%s\","
                  "\"boot\":\"%s\"}", about, allowed, L.cfg->ethernet, L.called, L.boot);
    link_finish(n);
}

static bool called(const char *name)
{
    if (!config_called(name)) return false;
    xSemaphoreTake(L.tx, portMAX_DELAY);
    snprintf(L.called, sizeof(L.called), "%s", name);
    xSemaphoreGive(L.tx);
    return true;
}

static void reply_update(const req_t *r, const char *error, const char *why)     // why: NULL when it was done
{
    int n;
    char *json = link_begin(r->session, &n);
    if (!json) return;
    n += snprintf(json + n, FRAME_MAX - n, "\"type\":\"update\",\"id\":%d,", r->id);
    n += why ? snprintf(json + n, FRAME_MAX - n, "\"ok\":false,\"error\":\"%s\",\"why\":\"%s\"}", error, why)
             : snprintf(json + n, FRAME_MAX - n, "\"ok\":true}");
    link_finish(n);
}

// An "update": Puck's part in replacing the program this stick runs, or in giving it another machine to serve. in_use: a
// machine is, and a restart would take it away in the middle of something.
static void update(const req_t *r, bool in_use)
{
    bool restarts = r->op == OP_INSTALL || r->op == OP_BACK || r->op == OP_ALLOW || r->op == OP_ETHERNET;
    bool busy = restarts && in_use;
    const char *why = r->why;
    if (busy) {
        why = "what is plugged into it is in use";
    } else {
        switch (r->op) {
        case OP_BEGIN: why = update_begin(r->size, r->data); break;
        case OP_PART: why = update_part(r->at, r->data, r->len); break;
        case OP_INSTALL: why = update_install(); break;
        case OP_KEEP: why = update_keep(); break;
        case OP_BACK: why = update_back(); break;
        case OP_ALLOW: why = config_allow((const char *)r->data) ? NULL : "that isn't a list of devices it can keep"; break;
        case OP_ETHERNET: why = config_ethernet((const char *)r->data) ? NULL : "its Ethernet can't be that"; break;
        case OP_CALLED: why = called((const char *)r->data) ? NULL : "that isn't a name it can keep"; break;
        default: break;
        }
    }
    reply_update(r, busy ? "busy" : "refused", why);
    if (restarts && !why) {
        vTaskDelay(pdMS_TO_TICKS(500));                    // (for Puck to hear it)
        restart(NULL);
    }
}

static void leave_it_as_asked(const lost_t *lost)
{
    ESP_LOGW(TAG, "Puck went away with a device open: leaving it as Puck asked");
    if (usb_dev_open(lost->vid, lost->pid, lost->serial, true, 3000) != USB_DONE) return;      // (unplugged, or another)
    for (int i = 0; i < lost->n; i++) {
        size_t n;
        if (usb_dev_write(lost->write[i].ep, lost->write[i].data, lost->write[i].len, 1000, &n) != USB_DONE)
            ESP_LOGW(TAG, "it didn't take that: %s", usb_dev_why());
    }
    if (lost->reset && usb_dev_reset() != USB_DONE) ESP_LOGW(TAG, "it wasn't reset: %s", usb_dev_why());
}

static void worker(void *arg)
{
    uint8_t *buf = malloc(READ_MAX);
    lost_t *lost = NULL;                                  // of the device Puck has open
    int64_t used = -IN_USE_MS * 1000LL;                   // when Puck last had it do something
    ESP_ERROR_CHECK(buf ? ESP_OK : ESP_ERR_NO_MEM);
    for (;;) {
        req_t r;
        if (xQueueReceive(L.asked, &r, pdMS_TO_TICKS(1000)) == pdTRUE) {
            size_t n = 0;
            usb_result_t result = USB_DONE;
            if (r.op == OP_LINK_LOST) {
                if (lost) leave_it_as_asked(lost);
                free(lost);
                lost = NULL;
                used = -IN_USE_MS * 1000LL;
                usb_dev_nobody_uses_it();
                update_drop();
                continue;
            }
            if (r.op == OP_REFUSE && !r.update) {
                reply(&r, USB_REFUSED, r.why, 0, NULL, 0);
                continue;
            }
            if (!L.live || r.session != L.session) {       // asked before the link was lost: not now
                free(r.data);
                free(r.lost);
                free(r.run);
                continue;
            }
            if (r.update) {
                update(&r, esp_timer_get_time() - used < IN_USE_MS * 1000LL || net_in_use());
                free(r.data);
                continue;
            }
            // Each names its device: what is plugged in now may not be what was opened
            result = r.op == OP_CLOSE ? USB_DONE : usb_dev_open(r.vid, r.pid, r.serial, r.op == OP_OPEN,
                                                                r.timeout_ms > 3000 ? 3000 : r.timeout_ms);
            if (result == USB_DONE) {
                switch (r.op) {
                case OP_WRITE: result = usb_dev_write(r.ep, r.data, r.len, r.timeout_ms, &n); break;
                case OP_READ: result = usb_dev_read(r.ep, buf, r.size, r.timeout_ms, &n); break;
                case OP_RUN: result = usb_dev_run(r.run->step, r.run->n, buf, READ_MAX, &r.run->done); break;
                case OP_CLEAR: result = usb_dev_clear_halt(r.ep); break;
                case OP_RESET: result = usb_dev_reset(); break;
                default: break;                            // (open and close: it stays claimed while it is plugged in)
                }
            }
            if (r.lost && result == USB_DONE) {
                free(lost);
                lost = r.lost;
                r.lost = NULL;
                lost->vid = r.vid;
                lost->pid = r.pid;
                snprintf(lost->serial, sizeof(lost->serial), "%s", r.serial);
            } else if ((r.op == OP_CLOSE || r.op == OP_RESET || result == USB_GONE) && lost && lost->vid == r.vid
                       && lost->pid == r.pid && !strcmp(lost->serial, r.serial)) {
                free(lost);                                // it isn't open any more
                lost = NULL;
            }
            used = r.op == OP_CLOSE || result == USB_GONE ? -IN_USE_MS * 1000LL : esp_timer_get_time();
            if (r.op == OP_RUN) reply_run(&r, result, usb_dev_why(), buf);
            else reply(&r, result, usb_dev_why(), n, r.op == OP_READ ? buf : NULL, n);
            free(r.data);
            free(r.lost);
            free(r.run);
        }
        wire_remember();
        if (L.live) tell_devices(L.session, told, sizeof(told));
        if (L.live) tell_notes(L.session);
        if (L.live) tell_lamp(L.session);
    }
}

// ---- hearing ----

// {"write": [[2, "AwA="], ...], "reset": true}: false if it isn't one
static bool lost_from(const cJSON *o, lost_t *to)
{
    const cJSON *writes = cJSON_GetObjectItemCaseSensitive(o, "write"), *w;
    if (!cJSON_IsArray(writes) || cJSON_GetArraySize(writes) > LOST_MAX) return false;
    cJSON_ArrayForEach(w, writes) {
        const cJSON *ep = cJSON_GetArrayItem(w, 0), *data = cJSON_GetArrayItem(w, 1);
        if (!cJSON_IsNumber(ep) || ep->valueint < 0 || ep->valueint > 255 || !cJSON_IsString(data)
                || !decode(data->valuestring, to->write[to->n].data, LOST_BYTES, &to->write[to->n].len)) return false;
        to->write[to->n++].ep = ep->valueint;
    }
    to->reset = cJSON_IsTrue(cJSON_GetObjectItemCaseSensitive(o, "reset"));
    return true;
}

// [["write", 2, "AwA="], ["wait", 12000], ["read", 130, 4160, 3000]]: bytes to an endpoint; microseconds; and from an
// endpoint so many bytes at the most, within so many milliseconds. False if it isn't one.
static bool run_from(const cJSON *steps, run_t *to)
{
    const cJSON *o;
    if (!cJSON_IsArray(steps) || cJSON_GetArraySize(steps) < 1 || cJSON_GetArraySize(steps) > RUN_MAX) return false;
    cJSON_ArrayForEach(o, steps) {
        usb_step_t *t = &to->step[to->n];
        const cJSON *what = cJSON_GetArrayItem(o, 0), *a = cJSON_GetArrayItem(o, 1), *b = cJSON_GetArrayItem(o, 2),
                    *c = cJSON_GetArrayItem(o, 3);
        int first = cJSON_IsNumber(a) ? a->valueint : -1;
        if (!cJSON_IsString(what) || first < 0) return false;
        if (!strcmp(what->valuestring, "wait")) {
            if (first > TIMEOUT_MAX_MS * 1000) return false;
            *t = (usb_step_t) {.what = USB_WAIT, .us = first};
        } else if (first > 255) {
            return false;
        } else if (!strcmp(what->valuestring, "write")) {
            *t = (usb_step_t) {.what = USB_WRITE, .ep = first, .data = to->data[to->n], .us = RUN_WRITE_MS * 1000};
            if (!cJSON_IsString(b) || !decode(b->valuestring, to->data[to->n], RUN_BYTES, &t->n)) return false;
        } else if (!strcmp(what->valuestring, "read")) {
            if (!cJSON_IsNumber(b) || b->valueint < 1 || b->valueint > READ_MAX || !cJSON_IsNumber(c)
                    || c->valueint < 1 || c->valueint > TIMEOUT_MAX_MS) return false;
            *t = (usb_step_t) {.what = USB_READ, .ep = first, .n = b->valueint, .us = c->valueint * 1000};
        } else {
            return false;
        }
        to->n++;
    }
    return true;
}

// To the worker. What it has no room for is turned down, and at once: whoever reads this answers Puck's pings too
static void hand_over(const req_t *r)
{
    static const char FULL[] = "too much is being asked of it at once";
    if (xQueueSend(L.asked, r, 0) == pdTRUE) return;
    if (r->update) reply_update(r, ERRORS[USB_REFUSED], FULL);
    else reply(r, USB_REFUSED, FULL, 0, NULL, 0);
    free(r->data);
    free(r->lost);
    free(r->run);
}

static void update_asked(const cJSON *o)
{
    static const struct { const char *name; op_t op; } OPS[] = {
        {"begin", OP_BEGIN}, {"part", OP_PART}, {"install", OP_INSTALL}, {"keep", OP_KEEP}, {"back", OP_BACK},
        {"allow", OP_ALLOW}, {"ethernet", OP_ETHERNET}, {"called", OP_CALLED},
    };
    req_t r = {.op = OP_REFUSE, .update = true, .session = L.session, .id = number(o, "id", 0),
               .why = "no such op"};
    const char *op = string(o, "op"), *b64 = string(o, "data");
    for (size_t i = 0; i < sizeof(OPS) / sizeof(OPS[0]); i++)
        if (!strcmp(op, OPS[i].name)) r.op = OPS[i].op;
    int size = number(o, "size", 0), at = number(o, "at", -1);
    if (r.op == OP_BEGIN || r.op == OP_PART) {             // each with bytes: its SHA-256, or the part itself
        size_t room = strlen(b64) * 3 / 4 + 4;
        r.data = malloc(room);
        if (!r.data || !decode(b64, r.data, room, &r.len) || (r.op == OP_BEGIN ? size < 1 || r.len != 32 : at < 0)) {
            free(r.data);
            r.data = NULL;
            r.op = OP_REFUSE;
            r.why = "a request it couldn't read";
        }
        r.size = size;
        r.at = at;
    }
    if ((r.op == OP_ALLOW || r.op == OP_ETHERNET || r.op == OP_CALLED)
            && !(r.data = (uint8_t *)strdup(string(o, r.op == OP_ALLOW ? "devices" : "to")))) {
        r.op = OP_REFUSE;
        r.why = "a request it couldn't read";
    }
    hand_over(&r);
}

static void asked(const cJSON *o)
{
    static const struct { const char *name; op_t op; } OPS[] = {
        {"open", OP_OPEN}, {"write", OP_WRITE}, {"read", OP_READ}, {"run", OP_RUN}, {"clear_halt", OP_CLEAR},
        {"reset", OP_RESET}, {"close", OP_CLOSE},
    };
    req_t r = {.op = OP_REFUSE, .session = L.session, .id = number(o, "id", 0), .ep = number(o, "ep", -1),
               .timeout_ms = timeout_ms(o), .why = "no such op"};
    snprintf(r.serial, sizeof(r.serial), "%s", string(o, "serial"));
    const char *op = string(o, "op"), *dev = string(o, "dev");
    for (size_t i = 0; i < sizeof(OPS) / sizeof(OPS[0]); i++)
        if (!strcmp(op, OPS[i].name)) r.op = OPS[i].op;
    unsigned vid, pid;
    int end = 0;
    if (sscanf(dev, "%4x:%4x%n", &vid, &pid, &end) == 2 && end == 9 && !dev[9]) {
        r.vid = vid;
        r.pid = pid;
    } else {
        r.op = OP_REFUSE;
        r.why = "not a vendor:product pair";
    }
    bool needs_ep = r.op == OP_WRITE || r.op == OP_READ || r.op == OP_CLEAR;
    if (needs_ep && (r.ep < 0 || r.ep > 255)) {
        r.op = OP_REFUSE;
        r.why = "a request it couldn't read";
    }
    if (r.op == OP_READ) {
        int size = number(o, "size", 64);
        r.size = size < 1 ? 1 : size > READ_MAX ? READ_MAX : size;
    }
    const cJSON *lost = cJSON_GetObjectItemCaseSensitive(o, "lost");
    if (r.op == OP_OPEN && cJSON_IsObject(lost)) {
        r.lost = calloc(1, sizeof(lost_t));
        if (!r.lost || !lost_from(lost, r.lost)) {
            free(r.lost);
            r.lost = NULL;
            r.op = OP_REFUSE;
            r.why = "a request it couldn't read";
        }
    }
    if (r.op == OP_RUN) {
        r.run = calloc(1, sizeof(run_t));
        if (!r.run || !run_from(cJSON_GetObjectItemCaseSensitive(o, "steps"), r.run)) {
            free(r.run);
            r.run = NULL;
            r.op = OP_REFUSE;
            r.why = "a request it couldn't read";
        }
    }
    if (r.op == OP_WRITE) {
        const char *b64 = string(o, "data");
        size_t room = strlen(b64) * 3 / 4 + 4;
        r.data = malloc(room);
        if (!r.data || !decode(b64, r.data, room, &r.len)) {
            free(r.data);
            r.data = NULL;
            r.op = OP_REFUSE;
            r.why = "a request it couldn't read";
        }
    }
    hand_over(&r);
}

// The next message, whole, ended with a zero, in L.heard: its length; 0 when nothing at all came for timeout_ms; -1
// when the connection is over. Pings are answered here.
static int hear(int timeout_ms)
{
    size_t have = 0;
    int in_frame = 0;
    int64_t deadline = esp_timer_get_time() + timeout_ms * 1000LL;
    int64_t ask_at = esp_timer_get_time() + ASK_MS * 1000LL;
    for (;;) {
        if (L.broken || !wifi_up()) return -1;
        if (esp_timer_get_time() > deadline) return 0;
        // Puck's own heartbeat only pings a connection that has been quiet, and a stick that says something every few
        // seconds -- a NanoDrop's lamp -- is never quiet. So it would hear nothing back for QUIET_MS and drop a
        // connection that was perfectly well (seen on the instrument, 2026-12-23). It asks instead.
        if (L.live && esp_timer_get_time() > ask_at) {
            ask_at = esp_timer_get_time() + ASK_MS * 1000LL;
            xSemaphoreTake(L.tx, portMAX_DELAY);
            esp_transport_ws_send_raw(L.ws, WS_TRANSPORT_OPCODES_PING | WS_TRANSPORT_OPCODES_FIN, "", 0, SEND_MS);
            xSemaphoreGive(L.tx);
        }
        int n = esp_transport_read(L.ws, L.heard + have, FRAME_MAX - have, 1000);
        if (n < 0) return -1;
        ws_transport_opcodes_t op = esp_transport_ws_get_read_opcode(L.ws);
        if (n == 0 && (op == WS_TRANSPORT_OPCODES_NONE || in_frame)) continue;
        if (L.live) {   // (a ping or a pong alone doesn't prove who it is, but it proves somebody is still there)
            deadline = esp_timer_get_time() + timeout_ms * 1000LL;
            ask_at = esp_timer_get_time() + ASK_MS * 1000LL;
        }
        if (op == WS_TRANSPORT_OPCODES_PING) {
            xSemaphoreTake(L.tx, portMAX_DELAY);
            esp_transport_ws_send_raw(L.ws, WS_TRANSPORT_OPCODES_PONG | WS_TRANSPORT_OPCODES_FIN, L.heard + have, n,
                                      SEND_MS);
            xSemaphoreGive(L.tx);
            continue;
        }
        if (op == WS_TRANSPORT_OPCODES_PONG) continue;
        if (op == WS_TRANSPORT_OPCODES_CLOSE) {
            int code = n >= 2 ? (uint8_t)L.heard[have] << 8 | (uint8_t)L.heard[have + 1] : 0;
            ESP_LOGW(TAG, "Puck closed the connection (%d%s)", code,
                     code == 4401 ? ": it doesn't know this stick's key" : code == 4403 ? ": the stick was forgotten"
                     : code == 4409 ? ": another stick has this one's name" : "");
            return -1;
        }
        have += n;
        in_frame += n;
        if (have >= FRAME_MAX - 4) {                       // (the transport writes a mask's four bytes without looking)
            ESP_LOGW(TAG, "a message too long to be one of Puck's");
            return -1;
        }
        if (in_frame < esp_transport_ws_get_read_payload_len(L.ws)) continue;
        in_frame = 0;
        if (!esp_transport_ws_get_fin_flag(L.ws)) continue;
        L.heard[have] = '\0';
        return (int)have;
    }
}

static bool say_hello(const char *nonce, const char *cnonce)
{
    char text[256], mac[65], devices[256];
    uint8_t raw[32];
    int n = snprintf(text, sizeof(text), "puck-stick v1 hello|%s|%s|%s", nonce, cnonce, L.cfg->name);
    if (!hmac(L.key, text, n, NULL, 0, raw)) return false;
    hex(raw, sizeof(raw), mac);
    usb_dev_list(devices, sizeof(devices));
    snprintf(told, sizeof(told), "%s", devices);
    xSemaphoreTake(L.tx, portMAX_DELAY);
    n = snprintf(L.frame, FRAME_MAX, "{\"type\":\"hello\",\"v\":1,\"stick\":\"%s\",\"cnonce\":\"%s\","
                 "\"fw\":\"puck-stick %s esp32p4\",\"devices\":%s,\"mac\":\"%s\"}", L.cfg->name, cnonce,
                 esp_app_get_description()->version, devices, mac);
    bool ok = put(L.frame, n);
    xSemaphoreGive(L.tx);
    return ok;
}

// From the challenge to the welcome: true once both ends have proved they hold the key.
static bool prove(void)
{
    char nonce[65] = "", cnonce[65], text[256], want[65];
    uint8_t raw[32];
    int n = hear(HELLO_MS);
    if (n <= 0) return false;
    cJSON *o = n < STRANGER_MAX ? cJSON_Parse(L.heard) : NULL;
    if (!strcmp(string(o, "type"), "challenge") && is_hex64(string(o, "nonce")))
        snprintf(nonce, sizeof(nonce), "%s", string(o, "nonce"));
    cJSON_Delete(o);
    if (!nonce[0]) {
        ESP_LOGW(TAG, "what answered isn't Puck: no challenge");
        return false;
    }
    if (psa_generate_random(raw, sizeof(raw)) != PSA_SUCCESS) return false;
    hex(raw, sizeof(raw), cnonce);
    if (!say_hello(nonce, cnonce)) return false;
    int said = hear(HELLO_MS);
    if (said <= 0) return false;
    n = snprintf(text, sizeof(text), "puck-stick v1 welcome|%s|%s", cnonce, nonce);
    if (!hmac(L.key, text, n, NULL, 0, raw)) return false;
    hex(raw, sizeof(raw), want);
    o = said < STRANGER_MAX ? cJSON_Parse(L.heard) : NULL;
    const char *mac = string(o, "mac");
    bool ok = !strcmp(string(o, "type"), "welcome") && is_hex64(mac) && same(mac, want, 64);
    cJSON_Delete(o);
    if (!ok) {
        ESP_LOGW(TAG, "what answered isn't Puck, or doesn't know this stick's key");
        return false;
    }
    n = snprintf(text, sizeof(text), "puck-stick v1 session|%s|%s", nonce, cnonce);
    return hmac(L.key, text, n, NULL, 0, raw) && import(raw, sizeof(raw), &L.skey);
}

static bool checks_out(int n, cJSON **o)
{
    uint8_t raw[32];
    char want[65];
    if (n <= TAG_LEN + 1 || L.heard[TAG_LEN] != ' '
            || !hmac(L.skey, "B", 1, L.heard + TAG_LEN + 1, n - TAG_LEN - 1, raw)) return false;
    hex(raw, sizeof(raw), want);
    if (!same(L.heard, want, TAG_LEN)) return false;
    *o = cJSON_Parse(L.heard + TAG_LEN + 1);
    const cJSON *seq = cJSON_GetObjectItemCaseSensitive(*o, "seq");
    if (cJSON_IsNumber(seq) && seq->valuedouble == (double)L.seq_in + 1) {
        L.seq_in++;
        return true;
    }
    cJSON_Delete(*o);
    return false;
}

static void session(void)
{
    xSemaphoreTake(L.tx, portMAX_DELAY);
    L.session++;
    L.seq_out = L.seq_in = 0;
    L.live = true;
    xSemaphoreGive(L.tx);
    ESP_LOGI(TAG, "connected to Puck");
    say_about(L.session);
    int n;
    while ((n = hear(QUIET_MS)) > 0) {
        cJSON *o = NULL;
        if (!checks_out(n, &o)) {
            ESP_LOGW(TAG, "a message that doesn't check out: ending the session");
            break;
        }
        if (!strcmp(string(o, "type"), "usb")) asked(o);
        if (!strcmp(string(o, "type"), "update")) update_asked(o);
        if (!strcmp(string(o, "type"), "net")) net_asked(L.session, o);
        cJSON_Delete(o);
    }
    if (n == 0) ESP_LOGW(TAG, "not a word from Puck in %d s", QUIET_MS / 1000);
    L.last_live = esp_timer_get_time() / 1000000;
    L.live = false;
    const req_t lost = {.op = OP_LINK_LOST};
    xQueueSendToFront(L.asked, &lost, portMAX_DELAY);
    // (Not before that: whoever is in the middle of telling Puck something can take seconds to see that nobody is there)
    xSemaphoreTake(L.tx, portMAX_DELAY);
    psa_destroy_key(L.skey);
    xSemaphoreGive(L.tx);
    net_lost();
    ESP_LOGI(TAG, "disconnected from Puck");
}

static struct ifreq wifi;        // by name, once it is there

// at: where Puck wasn't, just now; and where it is looked for next. The router can give its machine another address, after
// a power cut say, but its name stays. (Whoever answers to that still has to prove to be Puck.)
static void look_elsewhere(char at[64])
{
    char name[64], ip[16];
    xSemaphoreTake(L.tx, portMAX_DELAY);
    snprintf(name, sizeof(name), "%s", L.called);
    xSemaphoreGive(L.tx);
    if (strcmp(at, L.cfg->host)) {
        snprintf(at, 64, "%s", L.cfg->host);
    } else if (name[0] && wifi_find(name, ip) && strcmp(ip, at)) {
        ESP_LOGW(TAG, "%s is at %s now", name, ip);
        snprintf(at, 64, "%s", ip);
    }
}

static void reader(void *arg)
{
    int wait = 1;
    char at[64];
    snprintf(at, sizeof(at), "%s", L.cfg->host);
    for (;;) {
        if (!wifi_wait(60000)) continue;
        wifi_name(wifi.ifr_name);
        wire_names();
        L.broken = false;
        int64_t since = 0;                                 // when it had proved it is Puck
        esp_transport_get_payload_transport_handle(L.ws);  // (which forgets a frame the last connection ended in)
        if (esp_transport_connect(L.ws, at, L.cfg->port, CONNECT_MS) != 0) {
            ESP_LOGW(TAG, "can't reach Puck at %s:%u%s", at, L.cfg->port,
                     esp_transport_ws_get_upgrade_request_status(L.ws) == 429 ? " (too many tries)" : "");
        } else {
            // Each message goes out as two small writes, header and text: without this the second waits for the
            // other side to acknowledge the first, 40 ms or so on every transfer.
            int on = 1, fd = esp_transport_get_socket(L.ws);
            if (fd >= 0) setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &on, sizeof(on));
            if (prove()) {
                since = esp_timer_get_time();
                session();
            }
        }
        xSemaphoreTake(L.tx, portMAX_DELAY);
        esp_transport_close(L.ws);
        xSemaphoreGive(L.tx);
        if (!since) look_elsewhere(at);                    // (where it was found, it is looked for first from then on)
        // (One that ended at once doesn't count: two sticks by one name would go on putting each other out.)
        if (since && esp_timer_get_time() - since > 10 * 1000000LL) wait = 1;
        vTaskDelay(pdMS_TO_TICKS(wait * 1000));
        wait = wait < 16 ? wait * 2 : 30;                  // (Puck turns away whoever fails 12 times in a minute)
    }
}

uint32_t link_session(void)
{
    return L.live ? L.session : 0;
}

int link_alone_s(void)
{
    return L.live ? 0 : (int)(esp_timer_get_time() / 1000000 - L.last_live);
}

void link_start(const stick_config_t *c)
{
    L.cfg = c;
    ESP_ERROR_CHECK(psa_crypto_init() == PSA_SUCCESS && import(c->key, sizeof(c->key), &L.key) ? ESP_OK : ESP_FAIL);
    L.tx = xSemaphoreCreateMutex();
    uint8_t boot[4];
    ESP_ERROR_CHECK(psa_generate_random(boot, sizeof(boot)) == PSA_SUCCESS ? ESP_OK : ESP_FAIL);
    hex(boot, sizeof(boot), L.boot);
    snprintf(L.called, sizeof(L.called), "%s", c->called);
    L.asked = xQueueCreate(8, sizeof(req_t));
    L.frame = malloc(TAG_LEN + 1 + FRAME_MAX);
    L.heard = malloc(FRAME_MAX);
    ESP_ERROR_CHECK(L.frame && L.heard ? ESP_OK : ESP_ERR_NO_MEM);
    // Over the Wi-Fi and nothing else: what is on the Ethernet cable (wire.c) can have the same addresses, or be the same
    // network, and what is meant for Puck would go to it
    esp_transport_handle_t tcp = esp_transport_tcp_init();
    esp_transport_tcp_set_interface_name(tcp, &wifi);
    L.ws = esp_transport_ws_init(tcp);
    const esp_transport_ws_config_t ws = {
        .ws_path = PATH,
        .user_agent = "puck-stick",
        .propagate_control_frames = true,                  // (pings are answered in hear(), one writer at a time)
    };
    ESP_ERROR_CHECK(esp_transport_ws_set_config(L.ws, &ws));
    net_start();
    xTaskCreate(worker, "stick_worker", 6144, NULL, 6, NULL);
    xTaskCreate(reader, "stick_link", 8192, NULL, 5, NULL);
}
