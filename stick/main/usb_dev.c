#include "usb_dev.h"

#include <inttypes.h>
#include <stdarg.h>
#include <stdio.h>
#include <string.h>

#include "esp_bit_defs.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/event_groups.h"
#include "freertos/queue.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "nanodrop.h"
#include "restart.h"
#include "soc/usb_dwc_struct.h"
#include "usb/usb_host.h"

static const char *TAG = "usb";

#define MAX_EPS 8
#define IN_ROOM 512              // one packet at a time, whatever its size (see usb_dev_read)
#define OUT_ROOM 4096
#define CTRL_ROOM 64
#define BACK_MS 5000             // a device being reset is expected back within this
#define SHY_MS 6000              // plugged in, and no word on what it is after this long: asked again
#define STUCK_MS 10000           // an operation that takes this much longer than it may is never coming back
#define RUN_MAX_US 60000000
#define ORDER_US 200000          // a command to the NanoDrop, or its answer: they take a millisecond or two
#define LIT_MAX_US 500000        // its lamp is never lit for longer than this...
#define LIT_STUCK_MS 3000        // ...a run that has it lit and takes this much longer than it may is never coming back...
#ifndef LIT_HOUR_US              // (the tests have less time: test/host)
#define LIT_HOUR_US 60000000     // ...and it is lit for a minute in an hour at the most, whatever Puck asks
#define MAGNET_MS 60000          // the arm's magnet isn't held on for longer
#define LOOK_MS 10000            // with nobody asking anything of it, it is asked this often whether its lamp is lit
#define USED_MS 60000            // so long after the last thing asked of it, whatever is plugged in isn't in use any more
#endif
#define LAMP_TRIES 3             // resets for a lamp that stays lit. From then on it is only told off, at every look
#define AWAY_US 60000000         // one that left with it lit counts as lit for this long after, at the most
#define READY BIT0

static struct {
    const stick_config_t *cfg;
    usb_host_client_handle_t client;
    SemaphoreHandle_t lock;      // held for a whole operation, and by client_task while it lets a device go
    volatile uint32_t due;       // when the operation that holds it should have ended long ago (ms), 0 for none
    volatile uint32_t lib_round, client_round;   // when each of the two tasks below last came round (ms)
    SemaphoreHandle_t done;      // given by a transfer's callback
    EventGroupHandle_t bits;
    QueueHandle_t arrivals;      // addresses of devices just enumerated
    usb_transfer_t *in, *out, *ctrl;

    bool met;                    // whatever is plugged in, ours or not, has said what it is
    usb_device_handle_t dev;     // NULL: nothing of ours is plugged in
    volatile bool gone;          // it left: client_task closes it once no operation holds it
    uint16_t vid, pid;
    char serial[65], product[65];
    struct { uint8_t addr; uint16_t mps; } eps[MAX_EPS];
    int n_eps;
    struct { volatile bool there; uint16_t vid, pid; char serial[65], product[65]; } other;    // not ours to serve

    volatile uint32_t reset_at;  // when it was last reset by us (ms), 0 for never
    volatile bool cut;           // the port is being shut by us: that isn't a device leaving by itself
    bool ours;                   // and that is why the last one left
    volatile bool dropped;       // one left by itself, and none has been asked for anew since
    volatile uint32_t asked_at;  // when the last thing Puck asked for was over, or when it came (ms)
    volatile uint32_t left_at;   // when the last one left (ms)
    nd_t nd;

    // The NanoDrop's lamp
    volatile bool fresh;         // it has just come, and hasn't been asked yet
    volatile bool uneasy;        // it may be lit, or the arm's magnet on, with nobody about to see to that
    volatile bool stuck;         // it is lit, or may be, and there is no putting it out from here
    int lit;                     // what it said last (usb_lamp_t)
    volatile uint32_t looked_at; // when it was last asked (ms)
    int64_t lit_at;              // when it was told on, or found lit, until it says that it isn't: 0 from then on
    int64_t off_at;              // and when it took the order to go out
    int64_t lit_us;              // how long it has been lit in all, and how many times
    int64_t spent_us, spent_at;  // the same, a sixtieth of the time since then taken off: what LIT_HOUR_US is held against
    uint32_t times, found, news_n;
    bool since_when;             // it was found lit: for how long before that isn't known
    volatile uint32_t magnet_at; // when the arm's magnet was last switched on (ms)
    bool quiet;                  // in a run nothing is printed: a line can take longer than a flash
    int resets;                  // that didn't put it out, one after another
    QueueHandle_t news;          // the last usb_lamp_t
    TaskHandle_t lamp_task;
    QueueHandle_t notes;
    char why[96];
} s;

static uint32_t ms(void)         // (never 0; two tasks can read one of these, where 64 bits could be half written)
{
    return (uint32_t)(esp_timer_get_time() / 1000) | 1;
}

static bool is_nanodrop(void)
{
    return s.vid == ND_VID && s.pid == ND_PID;
}

static usb_result_t because(usb_result_t r, const char *why)
{
    snprintf(s.why, sizeof(s.why), "%s", why);
    return r;
}

const char *usb_dev_why(void)
{
    return s.why;
}

static void note(const char *format, ...)
{
    char text[USB_NOTE_ROOM] = "";
    va_list a;
    va_start(a, format);
    vsnprintf(text, sizeof(text), format, a);
    va_end(a);
    ESP_LOGW(TAG, "%s", text);
    xQueueSend(s.notes, text, 0);          // (full: Puck has been away for a while, and has the first ones to come)
}

bool usb_dev_note(char note[USB_NOTE_ROOM])
{
    return xQueuePeek(s.notes, note, 0) == pdTRUE;
}

void usb_dev_noted(void)
{
    char told[USB_NOTE_ROOM];
    xQueueReceive(s.notes, told, 0);
}

// ---- transfers (s.lock held) ----

static void on_done(usb_transfer_t *t)
{
    xSemaphoreGive(s.done);
}

static TickType_t ticks_left(int64_t deadline)
{
    int64_t us = deadline - esp_timer_get_time();
    return us <= 0 ? 0 : pdMS_TO_TICKS((us + 999) / 1000) + 1;
}

// Nothing here can free it. Another program may do better with this machine, so it counts (update.c).
static void stuck(const char *why)
{
    ESP_LOGE(TAG, "%s: restarting", why);
    restart_as_hung(why);
}

static void wait_called_back(void)
{
    // A cancelled transfer always comes back. If it doesn't, the USB stack is stuck.
    if (xSemaphoreTake(s.done, pdMS_TO_TICKS(5000)) != pdTRUE) stuck("a cancelled USB transfer never came back");
}

static usb_transfer_status_t run(usb_transfer_t *t, int64_t deadline)
{
    if (s.gone) return USB_TRANSFER_STATUS_NO_DEVICE;
    xSemaphoreTake(s.done, 0);
    t->device_handle = s.dev;
    t->callback = on_done;
    esp_err_t e = usb_host_transfer_submit(t);
    if (e != ESP_OK) {
        if (!s.gone) ESP_LOGW(TAG, "transfer on 0x%02x not taken: %s", t->bEndpointAddress, esp_err_to_name(e));
        return s.gone ? USB_TRANSFER_STATUS_NO_DEVICE : USB_TRANSFER_STATUS_ERROR;
    }
    uint8_t ep = t->bEndpointAddress;
    if (xSemaphoreTake(s.done, ticks_left(deadline)) != pdTRUE) {
        // Time is up: called back. The endpoint's data toggle stays where it is, on both sides.
        usb_host_endpoint_halt(s.dev, ep);
        usb_host_endpoint_flush(s.dev, ep);
        wait_called_back();
        usb_host_endpoint_clear(s.dev, ep);
        return t->status == USB_TRANSFER_STATUS_CANCELED ? USB_TRANSFER_STATUS_TIMED_OUT : t->status;
    }
    if (t->status != USB_TRANSFER_STATUS_COMPLETED && t->status != USB_TRANSFER_STATUS_NO_DEVICE) {
        usb_host_endpoint_flush(s.dev, ep);     // (an error leaves the endpoint halted on our side)
        usb_host_endpoint_clear(s.dev, ep);
    }
    return t->status;
}

static usb_result_t failed(usb_transfer_status_t st)
{
    switch (st) {
    case USB_TRANSFER_STATUS_TIMED_OUT: return because(USB_TIMEOUT, "no answer in time");
    case USB_TRANSFER_STATUS_NO_DEVICE: return because(USB_GONE, "it left the USB in the middle of it");
    case USB_TRANSFER_STATUS_STALL: return because(USB_FAILED, "the device refused it (stall)");
    case USB_TRANSFER_STATUS_OVERFLOW: return because(USB_FAILED, "it sent more than was asked for (overflow)");
    default: return because(USB_FAILED, "a transfer error on the USB");
    }
}

static int packet_size(uint8_t ep)
{
    for (int i = 0; i < s.n_eps; i++)
        if (s.eps[i].addr == ep) return s.eps[i].mps;
    return 0;
}

static usb_result_t begin(int may_take_ms)
{
    xSemaphoreTake(s.lock, portMAX_DELAY);
    s.due = (ms() + may_take_ms + STUCK_MS) | 1;
    if (s.dev && !s.gone && !s.cut) return USB_DONE;
    s.due = 0;
    xSemaphoreGive(s.lock);
    return because(USB_GONE, "the device isn't plugged in");
}

static usb_result_t end(usb_result_t r)
{
    s.due = 0;
    xSemaphoreGive(s.lock);
    return r;
}

static void nd_says(const char *say)
{
    if (say[0] && !s.quiet) ESP_LOGI("nanodrop", "%s", say);
}

static usb_result_t write_held(uint8_t ep, const uint8_t *data, size_t len, int64_t deadline, size_t *wrote)
{
    *wrote = 0;
    if ((ep & 0x80) || !packet_size(ep)) return because(USB_REFUSED, "it has no such endpoint to write to");
    bool order = is_nanodrop() && ep == ND_EP_CMD;
    if (order && nd_lights(data, len)) {      // (before it is sent: one said to have failed can have got there all the same)
        if (!s.lit_at) {
            s.lit_at = esp_timer_get_time();
            s.since_when = false;
            s.times++;
        }
        s.off_at = 0;
    }
    while (*wrote < len) {
        size_t n = len - *wrote < OUT_ROOM ? len - *wrote : OUT_ROOM;
        memcpy(s.out->data_buffer, data + *wrote, n);
        s.out->bEndpointAddress = ep;
        s.out->num_bytes = n;
        usb_transfer_status_t st = run(s.out, deadline);
        if (st == USB_TRANSFER_STATUS_TIMED_OUT && *wrote) break;
        if (st != USB_TRANSFER_STATUS_COMPLETED) return failed(st);
        *wrote += n;
    }
    if (order) {
        char say[80];
        bool held = s.nd.magnet;
        nd_out(&s.nd, data, *wrote, say, sizeof(say));
        nd_says(say);
        if (s.nd.magnet && !held) s.magnet_at = ms();
        if (nd_darkens(data, len) && !s.off_at) s.off_at = esp_timer_get_time();
    }
    return USB_DONE;
}

// Why something isn't written to it, NULL for what is: a NanoDrop takes the commands it is known to be safe with
static const char *kept_from_it(uint8_t ep, const uint8_t *data, size_t len)
{
    if (!is_nanodrop()) return NULL;
    return ep == ND_EP_CMD ? nd_refused(data, len) : "a NanoDrop takes its commands on 0x02";
}

usb_result_t usb_dev_write(uint8_t ep, const uint8_t *data, size_t len, int timeout_ms, size_t *wrote)
{
    int64_t deadline = esp_timer_get_time() + timeout_ms * 1000LL;
    usb_result_t r = begin(timeout_ms);
    if (r != USB_DONE) return r;
    const char *no = kept_from_it(ep, data, len);
    if (!no && is_nanodrop() && nd_lights(data, len))
        no = "a NanoDrop's lamp is lit in a run, which puts it out again, or not at all";
    r = no ? because(USB_REFUSED, no) : write_held(ep, data, len, deadline, wrote);
    s.asked_at = ms();
    return end(r);
}

static usb_result_t read_held(uint8_t ep, uint8_t *to, size_t size, int64_t deadline, size_t *got)
{
    // A packet at a time. The library gives a transfer that ran out of time as empty, whatever had already come in
    // it: with one packet to each, only one that comes in the very moment it is called back is lost.
    *got = 0;
    int mps = packet_size(ep);
    if (!(ep & 0x80) || !mps || mps > IN_ROOM) return because(USB_REFUSED, "it has no such endpoint to read");
    while (*got < size) {
        s.in->bEndpointAddress = ep;
        s.in->num_bytes = mps;
        usb_transfer_status_t st = run(s.in, deadline);
        if (st == USB_TRANSFER_STATUS_TIMED_OUT && *got) break;
        if (st != USB_TRANSFER_STATUS_COMPLETED) return failed(st);
        size_t n = s.in->actual_num_bytes;
        if (is_nanodrop()) {
            char say[120];
            nd_in(&s.nd, ep, s.in->data_buffer, n, say, sizeof(say));
            nd_says(say);
        }
        if (n > size - *got) return failed(USB_TRANSFER_STATUS_OVERFLOW);
        memcpy(to + *got, s.in->data_buffer, n);
        *got += n;
        if (n < (size_t)mps) break;       // a short packet: the end of what it had to say
    }
    return USB_DONE;
}

static void lamp_said(int lit);

// Puck asks a NanoDrop about its lamp too
static usb_result_t overheard(usb_result_t r, uint8_t ep, const uint8_t *b, size_t n)
{
    int lit = r == USB_DONE && is_nanodrop() && ep == ND_EP_TEXT ? nd_says_lit(b, n) : -1;
    if (lit >= 0) lamp_said(lit);
    return r;
}

usb_result_t usb_dev_read(uint8_t ep, uint8_t *to, size_t size, int timeout_ms, size_t *got)
{
    int64_t deadline = esp_timer_get_time() + timeout_ms * 1000LL;
    *got = 0;
    usb_result_t r = begin(timeout_ms);
    if (r != USB_DONE) return r;
    r = overheard(read_held(ep, to, size, deadline, got), ep, to, *got);
    s.asked_at = ms();
    return end(r);
}

// ---- several in a row ----

static int64_t spent(void)       // how long the lamp has been lit lately (LIT_HOUR_US)
{
    int64_t now = esp_timer_get_time(), left = s.spent_us - (now - s.spent_at) / 60;
    s.spent_at = now;
    return s.spent_us = left > 0 ? left : 0;
}

// Why a run isn't begun, NULL for one that is; how long it can take, and whether it has a NanoDrop's lamp lit.
static const char *unfit(const usb_step_t *t, int n, size_t room, int64_t *most_us, bool *lights)
{
    int64_t lit = -1, in_all = 0;     // for how long it has been lit by now (-1: it isn't), and before that
    size_t reads = 0;
    *most_us = 0;
    *lights = false;
    for (; n > 0; n--, t++) {
        *most_us += t->us;
        if (lit >= 0 && t->what != USB_WRITE) lit += t->us;
        if (t->what == USB_READ) {
            // With its lamp flashing and something being read, it came off the bus four times in four; with nothing
            // being read, not once in nine (2026-12-23). And then it stays lit until it is back.
            if (lit >= 0) return "nothing is read from a NanoDrop while its lamp is lit";
            reads += t->n;
        } else if (t->what == USB_WRITE) {
            const char *no = kept_from_it(t->ep, t->data, t->n);
            if (no) return no;
            if (is_nanodrop() && nd_lights(t->data, t->n)) {
                if (lit < 0) lit = 0;
                *lights = true;
            } else if (is_nanodrop() && nd_darkens(t->data, t->n) && lit >= 0) {
                in_all += lit;
                lit = -1;
            }
        }
        if (lit > LIT_MAX_US) return "a NanoDrop's lamp is lit for half a second at the most";
    }
    if (lit >= 0) return "a run that lights a NanoDrop's lamp has to put it out";
    if (*lights && spent() + in_all > LIT_HOUR_US) return "the NanoDrop's lamp has been lit for a minute within the hour: it is to rest";
    if (reads > room) return "more than fits in one answer";
    if (*most_us > RUN_MAX_US) return "a run takes a minute at the most";
    return NULL;
}

static bool wait_until(int64_t when)       // to a few microseconds. False: it left meanwhile
{
    for (int64_t left; !s.gone && (left = when - esp_timer_get_time()) > 0;)
        if (left > 2000) vTaskDelay(pdMS_TO_TICKS(left > 20000 ? 10 : left / 1000 - 1));     // (up to a tick less)
    return !s.gone;
}

static bool order(uint8_t what, uint8_t how);
static int ask_lamp(void);

usb_result_t usb_dev_run(usb_step_t *t, int n, uint8_t *to, size_t room, int *done)
{
    int64_t most;
    bool lights;
    *done = 0;
    usb_result_t r = begin(0);
    if (r != USB_DONE) return r;
    const char *no = unfit(t, n, room, &most, &lights);
    if (no) return end(because(USB_REFUSED, no));
    s.due = (ms() + most / 1000 + (lights ? LIT_STUCK_MS : STUCK_MS)) | 1;
    int64_t start = esp_timer_get_time(), lit_before = s.lit_us;
    s.quiet = true;
    for (; *done < n; ++*done, t++) {
        int64_t until = esp_timer_get_time() + t->us;
        size_t wrote;
        if (t->what == USB_WAIT) r = wait_until(until) ? USB_DONE : failed(USB_TRANSFER_STATUS_NO_DEVICE);
        else if (t->what == USB_WRITE) r = write_held(t->ep, t->data, t->n, until, &wrote);
        else r = overheard(read_held(t->ep, to, t->n, until, &t->got), t->ep, to, t->got);
        t->at = (int)(esp_timer_get_time() - start);
        if (r == USB_DONE && s.lit_at && s.off_at && ask_lamp() != 0)         // (told off, just now: before anything is read)
            r = because(USB_FAILED, "the NanoDrop's lamp didn't go out when it was told to");
        if (r != USB_DONE) break;
        if (t->what == USB_READ) to += t->got;
    }
    if (s.lit_at) {                            // it went wrong while it was lit
        char why[sizeof(s.why)];
        memcpy(why, s.why, sizeof(why));
        for (int i = 0; i < 3 && !s.gone && !order(0x03, 0x00); i++) {}
        if (ask_lamp() != 0) {
            s.uneasy = true;
            xTaskNotifyGive(s.lamp_task);
        }
        memcpy(s.why, why, sizeof(why));
    }
    s.quiet = false;
    if (lights) ESP_LOGI("nanodrop", "%d steps of %d in %d ms: its lamp was lit for %d us", *done, n,
                         (int)((esp_timer_get_time() - start) / 1000), (int)(s.lit_us - lit_before));
    s.asked_at = ms();
    return end(r);
}

// Its port off, and it is reset by power_back(). False: it has just left by itself. The library knows that before we do,
// and stops the stick, as the device is let go, if its port was shut in between (root_port_recycle()).
static bool shut_port(void)                // s.lock held
{
    for (int i = 0; i < 100 && !s.gone && !USB_DWC_HS.hprt_reg.prtena; i++) vTaskDelay(pdMS_TO_TICKS(10));
    if (s.gone) return false;
    s.reset_at = ms();
    s.cut = true;
    usb_host_lib_set_root_port_power(false);   // (the 5 V stays on: the device sees the bus stop, then a reset)
    return true;
}

static void power_back(void)
{
    // The library has to be done with the device that left first: it would take a port that has its power back sooner
    // for a new device's, and never let go of the old one.
    for (int i = 0; i < 200; i++) {
        vTaskDelay(pdMS_TO_TICKS(20));
        usb_host_lib_info_t now;
        if (usb_host_lib_info(&now) == ESP_OK && !now.num_devices && usb_host_lib_set_root_port_power(true) == ESP_OK)
            return;
    }
    stuck("the USB port didn't come back");
}

usb_result_t usb_dev_clear_halt(uint8_t ep)
{
    bool cut = false;
    usb_result_t r = begin(6000);
    if (r != USB_DONE) return r;
    s.asked_at = ms();
    if (!packet_size(ep)) return end(because(USB_REFUSED, "it has no such endpoint"));
    usb_host_endpoint_halt(s.dev, ep);
    usb_host_endpoint_flush(s.dev, ep);
    usb_setup_packet_t *p = (usb_setup_packet_t *)s.ctrl->data_buffer;
    *p = (usb_setup_packet_t) {
        .bmRequestType = USB_BM_REQUEST_TYPE_DIR_OUT | USB_BM_REQUEST_TYPE_TYPE_STANDARD
                         | USB_BM_REQUEST_TYPE_RECIP_ENDPOINT,
        .bRequest = 1,                    // CLEAR_FEATURE, ENDPOINT_HALT (0)
        .wValue = 0,
        .wIndex = ep,
        .wLength = 0,
    };
    s.ctrl->device_handle = s.dev;
    s.ctrl->bEndpointAddress = 0;
    s.ctrl->num_bytes = sizeof(*p);
    s.ctrl->callback = on_done;
    xSemaphoreTake(s.done, 0);
    esp_err_t e = usb_host_transfer_submit_control(s.client, s.ctrl);
    if (e != ESP_OK) {
        r = because(s.gone ? USB_GONE : USB_FAILED, "it didn't take the request");
    } else if (xSemaphoreTake(s.done, pdMS_TO_TICKS(1000)) != pdTRUE) {
        // The default endpoint can't be called back: the device that sits on a request is reset instead.
        ESP_LOGW(TAG, "no answer to a request in a second: resetting it");
        cut = shut_port();
        wait_called_back();
        r = because(USB_TIMEOUT, "no answer in time");
    } else if (s.ctrl->status != USB_TRANSFER_STATUS_COMPLETED) {
        r = failed(s.ctrl->status);
    } else {
        usb_host_endpoint_reset_data_toggle(s.dev, ep);   // (the device's went back to the start with the request)
    }
    if (!s.gone) usb_host_endpoint_clear(s.dev, ep);
    end(r);
    if (cut) power_back();
    return r;
}

usb_result_t usb_dev_reset(void)
{
    usb_result_t r = begin(0);
    if (r != USB_DONE) return r;
    s.asked_at = ms();
    if (!shut_port()) return end(because(USB_GONE, "it left the USB just now"));
    end(USB_DONE);
    power_back();
    return USB_DONE;
}

void usb_dev_watch(void)
{
    // The USB library can wait for ever, in a call of ours or in its own task, for something that has gone by: an error
    // as a transfer is called back, a device leaving as its port is shut. That can't be ended from here. A lamp left on
    // is put out after the start (look_after_lamp).
    uint32_t now = ms(), due = s.due, lib = s.lib_round, client = s.client_round;
    if (!(due && (int32_t)(now - due) >= 0) && !(lib && (int32_t)(now - lib) > STUCK_MS)
            && !(client && (int32_t)(now - client) > STUCK_MS)) return;
    stuck("the USB is stuck");
}

// ---- the NanoDrop's lamp ----

// It left four times in the middle of a flash (2026-12-23), was back a second later with the lamp still flashing, and once
// went on so for 26 seconds. The order to go out isn't taken at its word either: what the instrument says of its lamp is.

static void tell(bool stuck)
{
    s.stuck = stuck;
    const usb_lamp_t now = {.n = ++s.news_n, .lit = s.lit, .stuck = stuck, .at = ms(), .lit_us = s.lit_us,
                            .times = s.times, .found = s.found};
    xQueueOverwrite(s.news, &now);
}

bool usb_dev_lamp(usb_lamp_t *now)
{
    return xQueuePeek(s.news, now, 0) == pdTRUE;
}

static void lamp_said(int lit)             // s.lock held, as in the four after it
{
    int64_t now = esp_timer_get_time();
    s.lit = lit;
    s.looked_at = ms();
    if (lit) {
        s.off_at = 0;                      // (an order it took, and didn't follow)
        if (!s.lit_at) {
            s.lit_at = now;
            s.since_when = true;
            s.times++;
            s.found++;
        }
    } else if (s.lit_at) {
        int64_t was = (s.off_at ? s.off_at : now) - s.lit_at;
        s.lit_us += was;
        s.spent_us = spent() + was;
        s.lit_at = s.off_at = 0;
    }
    tell(lit && s.stuck);
}

static bool order(uint8_t what, uint8_t how)
{
    size_t n;
    return write_held(ND_EP_CMD, (const uint8_t[]) {what, how}, 2, esp_timer_get_time() + ORDER_US, &n) == USB_DONE;
}

// 1: its lamp is lit, 0: it isn't, -1: it doesn't say. It has room for one answer, and one that nobody fetched is all it
// gives until somebody does, however old (2026-12-23): so what it says first isn't believed.
static int ask_lamp(void)
{
    uint8_t b[64];
    size_t n;
    for (int i = 0; i < 4 && !s.gone; i++) {
        int64_t until = esp_timer_get_time() + ORDER_US;
        if (write_held(ND_EP_CMD, (const uint8_t[]) {0xFE}, 1, until, &n) != USB_DONE
                || read_held(ND_EP_TEXT, b, sizeof(b), until, &n) != USB_DONE) continue;
        int lit = i ? nd_says_lit(b, n) : -1;
        if (lit < 0) continue;
        lamp_said(lit);
        return lit;
    }
    return -1;
}

static bool wants_a_look(void)
{
    uint32_t now = ms();
    return s.fresh || s.uneasy || (now - s.asked_at >= LOOK_MS && now - s.looked_at >= LOOK_MS)
           || (s.nd.magnet && now - s.magnet_at >= MAGNET_MS);
}

// Is it lit? One that is, or may be, is put out and asked again; one that won't go out is reset, which has helped.
static void look(void)
{
    if (begin(3000) != USB_DONE) return;
    if (!wants_a_look()) {                 // (somebody else has just done it)
        end(USB_DONE);
        return;
    }
    int64_t before = s.lit_us;
    size_t n;
    bool lit = s.lit_at || ask_lamp() != 0;                    // (one that was told on is told off before it is asked)
    if (lit || s.fresh || s.uneasy || s.nd.magnet) {
        if (s.nd.magnet) s.dropped = true;                     // (what Puck told it doesn't hold any more)
        if (s.resets) write_held(ND_EP_CMD, (const uint8_t[]) {0x01}, 1, esp_timer_get_time() + ORDER_US, &n);
        order(0x03, 0x00);
        order(0x0F, 0x00);
    }
    if (lit) lit = ask_lamp() != 0;
    s.fresh = s.uneasy = false;
    s.looked_at = ms();
    bool again = lit && s.resets < LAMP_TRIES;
    if (!lit) {
        s.resets = 0;
        if (s.lit_us > before) note("the NanoDrop's lamp was lit, for %d ms%s: it is out now",
                                    (int)((s.lit_us - before) / 1000), s.since_when ? " at the least" : "");
    } else if (again) {
        s.resets++;
        s.dropped = true;
        note("the NanoDrop's lamp %s: resetting it", s.lit == 1 ? "stays lit" : "may be lit, and it doesn't say");
    } else if (!s.stuck) {
        note("the NanoDrop's lamp %s, and can't be put out from here", s.lit == 1 ? "is lit" : "may be lit");
        tell(true);
    }
    end(USB_DONE);
    if (again) usb_dev_reset();            // (it is looked at again as it comes back)
}

static bool there(void)
{
    return (xEventGroupGetBits(s.bits) & READY) && !s.gone;
}

static void look_after_lamp(void)
{
    if (there()) {
        if (is_nanodrop() && wants_a_look()) look();
    } else if (s.lit_at && !s.stuck && ms() - s.left_at > BACK_MS) {
        note("the NanoDrop left with its lamp lit, and isn't back");
        tell(true);
    }
}

static void lamp_task(void *arg)           // (one of its own: Puck, its connection or the Wi-Fi may be what went wrong)
{
    for (;;) {
        ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(200));
        look_after_lamp();
    }
}

void usb_dev_nobody_uses_it(void)
{
    if (!is_nanodrop()) return;
    s.uneasy = true;
    look_after_lamp();
}

static bool hold(void)
{
    if (!s.lock) return true;    // (it starts again before it has looked at its USB at all: update_boot)
    return xSemaphoreTake(s.lock, pdMS_TO_TICKS(LIT_MAX_US / 1000 + 1000)) == pdTRUE;     // (a run ends before it, and none is begun after)
}

void usb_dev_hold(void)
{
    hold();
}

void usb_dev_wait(void)
{
    // In use whether it is there right now or not: one that is being reset is off the bus for a second, and a NanoDrop left in
    // the middle of a flash and was back a second later, still lit. What goes on now may be the first thing in a while: that is
    // known by the lock. And once that is over, it was in use just now.
    for (;; vTaskDelay(pdMS_TO_TICKS(1000))) {
        if (ms() - s.asked_at < USED_MS || !hold()) continue;
        if (ms() - s.asked_at >= USED_MS) return;
        xSemaphoreGive(s.lock);
    }
}

// ---- coming and going ----

static bool allowed(uint16_t vid, uint16_t pid)
{
    for (int i = 0; i < s.cfg->allowed; i++)
        if (s.cfg->allow[i].vid == vid && s.cfg->allow[i].pid == pid) return true;
    return false;
}

static void plain(char *out, size_t room, const usb_str_desc_t *d)
{
    // UTF-16 from a device: only what goes safely into a log and into JSON
    size_t n = 0;
    for (int i = 0; d && i < (d->bLength - 2) / 2 && n < room - 1; i++) {
        uint16_t c = d->wData[i];
        if (c >= 0x20 && c < 0x7F && c != '"' && c != '\\') out[n++] = (char)c;
    }
    out[n] = '\0';
}

static bool on_its_way_back(void)
{
    return s.reset_at && ms() - s.reset_at < BACK_MS;
}

static void take(uint8_t address)
{
    usb_device_handle_t dev;
    s.met = usb_host_device_open(s.client, address, &dev) == ESP_OK;
    if (!s.met) return;          // (gone again already; if there is one after all, ask_again sees to it)
    const usb_device_desc_t *d;
    const usb_config_desc_t *c;
    usb_device_info_t info;
    if (usb_host_get_device_descriptor(dev, &d) != ESP_OK || usb_host_get_active_config_descriptor(dev, &c) != ESP_OK
            || usb_host_device_info(dev, &info) != ESP_OK) {
        usb_host_device_close(s.client, dev);
        return;
    }
    if (s.dev || !allowed(d->idVendor, d->idProduct)) {
        ESP_LOGI(TAG, "%04x:%04x plugged in: %s", d->idVendor, d->idProduct,
                 s.dev ? "there is one already" : "not one this stick serves");
        s.other.vid = d->idVendor;
        s.other.pid = d->idProduct;
        plain(s.other.serial, sizeof(s.other.serial), info.str_desc_serial_num);
        plain(s.other.product, sizeof(s.other.product), info.str_desc_product);
        s.other.there = true;
        usb_host_device_close(s.client, dev);
        return;
    }
    int offset = 0;
    const usb_intf_desc_t *intf = usb_parse_interface_descriptor(c, 0, 0, &offset);
    esp_err_t e = intf ? usb_host_interface_claim(s.client, dev, 0, 0) : ESP_ERR_NOT_FOUND;
    if (e != ESP_OK) {
        ESP_LOGE(TAG, "%04x:%04x plugged in, but its interface can't be used: %s", d->idVendor, d->idProduct,
                 esp_err_to_name(e));
        usb_host_device_close(s.client, dev);
        return;
    }
    // Claimed once, and kept until it is unplugged or reset: claiming again would start our side of each endpoint's
    // data toggle over, and not the device's, and the next packet would be taken for a repeat.
    s.n_eps = 0;
    for (int i = 0; i < intf->bNumEndpoints && s.n_eps < MAX_EPS; i++) {
        int at = offset;
        const usb_ep_desc_t *ep = usb_parse_endpoint_descriptor_by_index(intf, i, c->wTotalLength, &at);
        if (!ep) break;
        s.eps[s.n_eps].addr = ep->bEndpointAddress;
        s.eps[s.n_eps++].mps = USB_EP_DESC_GET_MPS(ep);
    }
    s.vid = d->idVendor;
    s.pid = d->idProduct;
    plain(s.serial, sizeof(s.serial), info.str_desc_serial_num);
    plain(s.product, sizeof(s.product), info.str_desc_product);
    nd_init(&s.nd);
    s.asked_at = ms();
    s.lit = -1;
    s.fresh = is_nanodrop();
    int64_t away = (int64_t)(ms() - s.left_at) * 1000;
    if (s.lit_at && away > AWAY_US) s.lit_at += away - AWAY_US;      // (its power may have been off: nobody can know)
    s.gone = false;
    s.dev = dev;
    ESP_LOGI(TAG, "%04x:%04x %s %s, %s speed, %d mA%s", s.vid, s.pid, s.product[0] ? s.product : "(no name)",
             is_nanodrop() ? "= a NanoDrop ND-1000" : "", info.speed == USB_SPEED_HIGH ? "high" : "full",
             c->bMaxPower * 2, on_its_way_back() ? " (reset)" : "");
    for (int i = 0; i < s.n_eps; i++) ESP_LOGI(TAG, "  endpoint 0x%02x, packets of %u", s.eps[i].addr, s.eps[i].mps);
    xEventGroupSetBits(s.bits, READY);
    xTaskNotifyGive(s.lamp_task);
}

static void let_go(void)
{
    xEventGroupClearBits(s.bits, READY);
    if (!s.ours) s.dropped = true;
    s.left_at = ms();
    if (usb_host_interface_release(s.client, s.dev, 0) != ESP_OK || usb_host_device_close(s.client, s.dev) != ESP_OK)
        stuck("the USB library won't let go of a device that left");                   // (the port would stay shut)
    s.dev = NULL;
    s.gone = false;
    nd_init(&s.nd);
}

// The library says that a device left, and not why: the port as it is just then, before the library starts it anew. One
// that is shut with something still on it had an error on the wire, which is what noise makes.
static void how_it_left(void)
{
    const usb_dwc_hprt_reg_t port = {.val = USB_DWC_HS.hprt_reg.val};
    char lit[48] = "";
    int64_t since = is_nanodrop() ? s.lit_at : 0;
    if (since) snprintf(lit, sizeof(lit), " %d ms after its lamp was told on", (int)((esp_timer_get_time() - since) / 1000));
    note("%04x:%04x left%s: %s (port %08" PRIx32 ")", s.vid, s.pid, lit,
         port.prtovrcurract ? "it took too much current"
         : !port.prtconnsts ? "it let go of the bus, as when it is unplugged or its power dips"
         : port.prtconndet ? "it let go of the bus for a moment"
         : "the port was shut on an error, with it still there", port.val);
}

// Something is plugged in, and the library hasn't said what: it asks a new device once, and one that isn't ready to
// answer yet is given up without a word (a NanoDrop takes two seconds to start). Its port off and on, and it is asked
// again.
static void ask_again(void)
{
    static uint32_t since;
    usb_host_lib_info_t now;
    if (s.met || usb_host_lib_info(&now) != ESP_OK || !now.num_devices) {
        since = 0;
        return;
    }
    if (!since) since = ms();
    if (ms() - since < SHY_MS || xSemaphoreTake(s.lock, 0) != pdTRUE) return;
    ESP_LOGW(TAG, "something is plugged in, and hasn't said what it is: asking again");
    usb_host_lib_set_root_port_power(false);
    power_back();
    xSemaphoreGive(s.lock);
    since = 0;
}

static void on_event(const usb_host_client_event_msg_t *m, void *arg)
{
    if (m->event == USB_HOST_CLIENT_EVENT_NEW_DEV) {
        s.met = true;
        s.other.there = false;
        xQueueSend(s.arrivals, &m->new_dev.address, 0);
    } else if (m->event == USB_HOST_CLIENT_EVENT_DEV_REMOVED) {      // one we hadn't opened
        s.met = s.other.there = false;
    } else if (m->event == USB_HOST_CLIENT_EVENT_DEV_GONE) {
        s.met = false;
        if (m->dev_gone.dev_hdl != s.dev) return;                    // (it left while it was being taken)
        s.ours = s.cut;
        s.cut = false;
        s.left_at = ms();
        s.gone = true;                                               // (first of all: a line in the log takes longer than much else)
        if (!s.ours) how_it_left();
    }
}

static void client_task(void *arg)
{
    for (;;) {
        s.client_round = ms();
        usb_host_client_handle_events(s.client, pdMS_TO_TICKS(s.gone ? 10 : 500));
        // Never waits for the lock: an operation that holds it is waiting for a callback only this task can make.
        if (s.gone && xSemaphoreTake(s.lock, 0) == pdTRUE) {
            let_go();
            xSemaphoreGive(s.lock);
        }
        uint8_t address;
        while (!s.gone && xQueueReceive(s.arrivals, &address, 0) == pdTRUE) take(address);
        ask_again();
    }
}

static void lib_task(void *arg)
{
    for (;;) {
        uint32_t flags;
        s.lib_round = ms();
        usb_host_lib_handle_events(pdMS_TO_TICKS(1000), &flags);
    }
}

static bool matches(uint16_t vid, uint16_t pid, const char *serial)
{
    return s.vid == vid && s.pid == pid && (!serial[0] || !strcmp(serial, s.serial));
}

usb_result_t usb_dev_open(uint16_t vid, uint16_t pid, const char *serial, bool anew, int timeout_ms)
{
    if (!allowed(vid, pid)) return because(USB_REFUSED, "not a device this stick serves");
    for (int i = 0; ; i++) {
        if (on_its_way_back())
            xEventGroupWaitBits(s.bits, READY, pdFALSE, pdFALSE, pdMS_TO_TICKS(timeout_ms));
        if (!(xEventGroupGetBits(s.bits) & READY) || !matches(vid, pid, serial))
            return because(USB_GONE, "it isn't plugged in");
        if (!s.fresh || i > LAMP_TRIES) break;
        look_after_lamp();                     // before anything else is asked of it (which may mean resetting it)
    }
    if (anew) s.dropped = false;
    return s.dropped ? because(USB_GONE, "it dropped off the USB, and has to be opened again") : USB_DONE;
}

void usb_dev_list(char *out, size_t room)
{
    bool there = (xEventGroupGetBits(s.bits) & READY) || (s.vid && on_its_way_back());
    if (there) snprintf(out, room, "[{\"dev\":\"%04x:%04x\",\"serial\":\"%s\",\"product\":\"%s\"}]", s.vid, s.pid,
                        s.serial, s.product);
    else if (s.other.there) snprintf(out, room, "[{\"dev\":\"%04x:%04x\",\"serial\":\"%s\",\"product\":\"%s\",\"served\":false}]",
                                     s.other.vid, s.other.pid, s.other.serial, s.other.product);
    else snprintf(out, room, "[]");
}

void usb_dev_start(const stick_config_t *c)
{
    s.cfg = c;
    s.lock = xSemaphoreCreateMutex();
    s.done = xSemaphoreCreateBinary();
    s.bits = xEventGroupCreate();
    s.arrivals = xQueueCreate(4, sizeof(uint8_t));
    s.notes = xQueueCreate(4, USB_NOTE_ROOM);
    s.news = xQueueCreate(1, sizeof(usb_lamp_t));
    xTaskCreate(lamp_task, "usb_lamp", 5120, NULL, 8, &s.lamp_task);
    const usb_host_config_t host = {.intr_flags = 0};
    ESP_ERROR_CHECK(usb_host_install(&host));
    xTaskCreate(lib_task, "usb_lib", 4096, NULL, 10, NULL);
    const usb_host_client_config_t client = {
        .max_num_event_msg = 10,
        .flags = {.notify_dev_removed = 1},
        .async = {.client_event_callback = on_event},
    };
    ESP_ERROR_CHECK(usb_host_client_register(&client, &s.client));
    ESP_ERROR_CHECK(usb_host_transfer_alloc(IN_ROOM, 0, &s.in));
    ESP_ERROR_CHECK(usb_host_transfer_alloc(OUT_ROOM, 0, &s.out));
    ESP_ERROR_CHECK(usb_host_transfer_alloc(CTRL_ROOM, 0, &s.ctrl));
    xTaskCreate(client_task, "usb_client", 6144, NULL, 9, NULL);
}
