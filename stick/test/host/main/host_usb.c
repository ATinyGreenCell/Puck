// Espressif's USB host library as usb_dev.c sees it, with the test in the place of the wire: each packet is a line to
// the port STICK_USB, and the answer a line back. What it takes, refuses, and leaves to whoever uses it is the real
// one's (espressif/usb 1.6.1: usb_host.c, usbh.c, hub.c, enum.c, hcd_dwc.c), both ends' data toggles included. Where
// that would stop the chip, this stops the program.
#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <netinet/in.h>
#include <sched.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "soc/usb_dwc_struct.h"
#include "usb/usb_host.h"

usb_dwc_dev_t USB_DWC_HS;              // the port as it is: its power on, enabled, and something on it, or not

#define MPS 64
#define EPS 4

// The ND-1000 as it describes itself (read from the instrument, 2026-12-21)
static const uint8_t ADDR[EPS] = {0x02, 0x82, 0x07, 0x87};
static usb_device_desc_t device = {
    .bLength = 18, .bDescriptorType = 1, .bcdUSB = 0x1020, .bMaxPacketSize0 = 64, .bcdDevice = 2, .iManufacturer = 1,
    .iProduct = 2, .bNumConfigurations = 1,
};
static const uint8_t config[] = {
    9, 2, 46, 0, 1, 1, 0, 0x80, 50, 9, 4, 0, 0, 4, 0xFF, 0, 0, 0,
    7, 5, 0x02, 2, 64, 0, 0, 7, 5, 0x82, 2, 64, 0, 0, 7, 5, 0x07, 2, 64, 0, 0, 7, 5, 0x87, 2, 64, 0, 0,
};
static const uint8_t product[] = {
    32, 3, 'N', 0, 'a', 0, 'n', 0, 'o', 0, 'D', 0, 'r', 0, 'o', 0, 'p', 0, ' ', 0, 'D', 0, 'e', 0, 'v', 0, 'i', 0,
    'c', 0, 'e', 0,
};

typedef struct {
    bool halted, failed;               // failed: its last transfer ended in an error, and the client hasn't heard yet
    int host, dev;                     // each end's data toggle
    usb_transfer_t *now, *done;        // on the wire; waiting for the client's task
    int at;
} wire_t;

static struct {
    SemaphoreHandle_t m;               // everything here, and the line to the test
    SemaphoreHandle_t lib, client;     // there is something to do, for each one's task
    QueueHandle_t said;
    usb_host_client_config_t asked;
    enum { OFF, EMPTY, UP, DISABLED, LEFT } port;       // hcd_dwc.c's NOT_POWERED, DISCONNECTED ... RECOVERY
    bool power;                        // hub.c's: what was asked for last
    bool cut, left, came, freed;       // seen or done, and not dealt with yet
    bool hung;                         // the library's own task waits for something that has gone by
    int slow;                          // ticks until a port switched off is seen to be (it can take that long)
    bool late;                         // the library knows that it left, and the program hears of it only a while later
    int there;                         // the device object: which plugging-in it is, 0 for none
    bool known, gone, open, claimed;
    uint8_t address;
    wire_t ep[EPS];
    usb_transfer_t *ctrl, *ctrl_done;
} h;

static int test = -1;
static char line[512];

static void die(const char *why)
{
    printf("the USB library would have stopped the stick: %s\n", why);
    fflush(stdout);
    _exit(3);
}

static void lock(void) { xSemaphoreTake(h.m, portMAX_DELAY); }
static void unlock(void) { xSemaphoreGive(h.m); }

// "=..." is an answer, and true; "!nak" and the like aren't. Never blocked in the kernel: the scheduler would think it
// busy.
static bool ask(const char *format, ...)
{
    char text[256];
    va_list a;
    va_start(a, format);
    int n = vsnprintf(text, sizeof(text), format, a);
    va_end(a);
    for (int at = 0; at < n;) {
        ssize_t k = write(test, text + at, n - at);
        if (k > 0) at += k;
        else if (errno == EAGAIN || errno == EINTR) vTaskDelay(1);
        else _exit(0);
    }
    size_t have = 0;
    for (int64_t since = esp_timer_get_time();;) {
        ssize_t k = read(test, line + have, sizeof(line) - 1 - have);
        if (k > 0 && line[(have += k) - 1] == '\n') break;
        if (k == 0) _exit(0);          // the test is over
        if (k > 0) continue;
        if (esp_timer_get_time() - since < 2000) sched_yield();
        else vTaskDelay(1);
    }
    line[have - 1] = '\0';
    if (line[0] != '=' && line[0] != '!') die("an answer it can't read");
    return line[0] == '=';
}

// ---- the wire: what the chip's USB hardware does by itself ----

static void finish(wire_t *e, usb_transfer_status_t status)
{
    e->now->status = status;
    e->now->actual_num_bytes = status == USB_TRANSFER_STATUS_COMPLETED ? e->at : 0;   // (what had come of it is lost)
    e->failed = status == USB_TRANSFER_STATUS_ERROR || status == USB_TRANSFER_STATUS_STALL;
    if (e->failed) e->halted = true;
    e->done = e->now;
    e->now = NULL;
    xSemaphoreGive(h.client);
}

static bool refused(wire_t *e)         // the device's "!...": false for a NAK, which is asked again
{
    if (!strcmp(line, "!nak")) return false;
    finish(e, !strcmp(line, "!stall") ? USB_TRANSFER_STATUS_STALL : USB_TRANSFER_STATUS_ERROR);
    return true;
}

// Both ends count the packets, one bit of it: one that comes with the wrong bit is taken for a repeat, and thrown away.
static bool packet(int i)
{
    wire_t *e = &h.ep[i];
    usb_transfer_t *t = e->now;
    bool fresh = e->host == e->dev;
    if (ADDR[i] & 0x80) {
        if (!ask("in %d\n", ADDR[i])) return refused(e);
        e->dev ^= 1;
        if (!fresh) return true;
        int n = strlen(line + 1) / 2;
        if (n > MPS) die("a packet bigger than its endpoint's");
        for (int k = 0; k < n; k++) sscanf(line + 1 + 2 * k, "%2hhx", &t->data_buffer[e->at + k]);
        e->host ^= 1;
        e->at += n;
        if (n < MPS || e->at >= t->num_bytes) finish(e, USB_TRANSFER_STATUS_COMPLETED);
    } else {
        int n = t->num_bytes - e->at < MPS ? t->num_bytes - e->at : MPS;
        if (fresh) {
            char hex[2 * MPS + 1];
            for (int k = 0; k < n; k++) sprintf(hex + 2 * k, "%02x", t->data_buffer[e->at + k]);
            if (!ask("out %d %s\n", ADDR[i], hex)) return refused(e);
            e->dev ^= 1;
        }
        e->host ^= 1;
        e->at += n;
        if (e->at >= t->num_bytes) finish(e, USB_TRANSFER_STATUS_COMPLETED);
    }
    return true;
}

static void control(void)              // CLEAR_FEATURE(ENDPOINT_HALT): the one usb_dev.c sends
{
    usb_setup_packet_t *p = (usb_setup_packet_t *)h.ctrl->data_buffer;
    if (p->bmRequestType != 2 || p->bRequest != 1 || p->wValue || p->wLength) die("a request it doesn't know");
    bool ok = ask("clear %d\n", p->wIndex);
    if (!ok && !strcmp(line, "!nak")) return;
    for (int i = 0; ok && i < EPS; i++)
        if (ADDR[i] == p->wIndex) h.ep[i].dev = 0;
    h.ctrl->status = ok ? USB_TRANSFER_STATUS_COMPLETED : USB_TRANSFER_STATUS_STALL;
    h.ctrl_done = h.ctrl;
    h.ctrl = NULL;
    xSemaphoreGive(h.client);
}

static void look(void)                 // is it still in, or has one been plugged in?
{
    ask("port\n");
    int n = atoi(line + 1);
    if ((h.port == UP || h.port == DISABLED) && n != h.there) {        // (another plugging-in at once: it never let go,
        h.cut = true;                                                  // an error on the wire shut the port)
        h.late = strstr(line, " late") != NULL;
        USB_DWC_HS.hprt_reg.val = n ? 0x1001 : 0x1000;
    }
    if (h.port == EMPTY && n) {
        h.came = true;
        xSemaphoreGive(h.lib);
    }
}

static void hardware(void *arg)
{
    for (int tick = 0;; tick++) {
        bool moved = false;
        lock();
        if (h.power && tick % 5 == 0) look();
        if (h.cut && h.slow-- <= 0) {
            h.cut = false;
            h.port = LEFT;
            h.left = true;
            xSemaphoreGive(h.lib);
        }
        for (int i = 0; h.port == UP && i < EPS; i++)
            while (h.ep[i].now && packet(i)) moved = true;
        if (h.port == UP && h.ctrl) control();
        unlock();
        if (!moved) vTaskDelay(1);
        else taskYIELD();
    }
}

// ---- the library's own task ----

static void tell(usb_host_client_event_t event)
{
    usb_host_client_event_msg_t m = {.event = event};
    if (event == USB_HOST_CLIENT_EVENT_NEW_DEV) m.new_dev.address = h.address;
    if (event == USB_HOST_CLIENT_EVENT_DEV_GONE) m.dev_gone.dev_hdl = (usb_device_handle_t)(intptr_t)h.there;
    if (event == USB_HOST_CLIENT_EVENT_DEV_REMOVED) m.dev_removed.address = h.address;
    if (xQueueSend(h.said, &m, 0) != pdTRUE) printf("E USB HOST: Client event message queue full\n");
    xSemaphoreGive(h.client);
}

static void free_it(void)
{
    if (h.port != LEFT) die("root_port_recycle(): the port is in no state to be recycled");
    h.there = 0;
    h.known = h.gone = false;
    h.port = h.power ? EMPTY : OFF;
}

static void it_left(void)
{
    if (!h.there) die("it left without having been there");
    h.gone = true;
    for (int i = 0; i < EPS; i++) {
        h.ep[i].halted = true;
        if (h.ep[i].now) finish(&h.ep[i], USB_TRANSFER_STATUS_NO_DEVICE);
    }
    if (h.ctrl) {
        h.ctrl->status = USB_TRANSFER_STATUS_NO_DEVICE;
        h.ctrl_done = h.ctrl;
        h.ctrl = NULL;
        xSemaphoreGive(h.client);
    }
    if (h.open) {
        if (h.late) {
            unlock();
            vTaskDelay(200);
            lock();
        }
        tell(USB_HOST_CLIENT_EVENT_DEV_GONE);            // freed once the client has closed it
        return;
    }
    if (h.asked.flags.notify_dev_removed) tell(USB_HOST_CLIENT_EVENT_DEV_REMOVED);
    free_it();
}

static void it_came(void)
{
    unlock();
    vTaskDelay(30);                    // (a tenth of the real one's)
    lock();
    ask("port\n");
    int n = atoi(line + 1);
    if (h.port != EMPTY || !n) return;
    unsigned vid, pid;
    sscanf(line + 1, "%*d %4x:%4x", &vid, &pid);
    ask("reset\n");
    char met[16];
    snprintf(met, sizeof(met), "%.15s", line);
    bool mute = !strcmp(met, "=mute"), shy = !strcmp(met, "=shy");
    h.port = UP;
    USB_DWC_HS.hprt_reg.val = 0x21005;
    h.there = n;
    for (int i = 0; i < EPS; i++) h.ep[i].dev = 0;
    if (mute) return;                                    // it sits on the first question
    unlock();
    vTaskDelay(10);
    lock();
    if (h.port != UP || h.there != n) return;
    if (!strcmp(met, "=hang")) {                         // it failed, and left as its port was being shut:
        h.port = DISABLED;                               // _internal_port_event_wait() never hears of that
        h.hung = true;
        unlock();
        for (;;) vTaskDelay(1000);
    }
    if (shy) {
        printf("E ENUM: Bad transfer status 1: CHECK_SHORT_DEV_DESC\n");
        h.port = DISABLED;                               // and nobody is told; the object stays until it is unplugged
        return;
    }
    device.idVendor = vid;
    device.idProduct = pid;
    h.known = true;
    h.address = h.address % 127 + 1;
    tell(USB_HOST_CLIENT_EVENT_NEW_DEV);
}

esp_err_t usb_host_lib_handle_events(TickType_t wait, uint32_t *flags)
{
    if (flags) *flags = 0;
    if (xSemaphoreTake(h.lib, wait) != pdTRUE) return ESP_ERR_TIMEOUT;
    lock();
    if (h.left) {
        h.left = false;
        it_left();
    }
    if (h.freed) {
        h.freed = false;
        free_it();
    }
    if (h.came) {
        it_came();
        h.came = false;
    }
    unlock();
    return ESP_OK;
}

esp_err_t usb_host_lib_info(usb_host_lib_info_t *info)
{
    lock();
    *info = (usb_host_lib_info_t) {.num_devices = h.there != 0, .num_clients = 1};
    unlock();
    return ESP_OK;
}

esp_err_t usb_host_lib_set_root_port_power(bool on)
{
    esp_err_t e = ESP_OK;
    while (h.hung) vTaskDelay(1000);                     // (that task holds the port)
    lock();
    if (on) {
        if (h.power || h.port != OFF) e = ESP_ERR_INVALID_STATE;
        else if (h.there) die("the port got its power back before the library had seen the device go");
        else {
            h.power = true;
            h.port = EMPTY;
        }
    } else if (h.power) {
        h.power = false;
        h.cut = h.port == UP || h.port == DISABLED;
        h.slow = 30;
        h.port = OFF;
    }
    unlock();
    return e;
}

esp_err_t usb_host_install(const usb_host_config_t *c)
{
    struct sockaddr_in a = {.sin_family = AF_INET, .sin_port = htons(atoi(getenv("STICK_USB"))),
                            .sin_addr.s_addr = htonl(INADDR_LOOPBACK)};
    test = socket(AF_INET, SOCK_STREAM, 0);
    while (connect(test, (struct sockaddr *)&a, sizeof(a)) && errno != EISCONN)
        if (errno != EINTR && errno != EALREADY) _exit(2);
    fcntl(test, F_SETFL, O_NONBLOCK);
    h.m = xSemaphoreCreateMutex();
    h.lib = xSemaphoreCreateBinary();
    h.client = xSemaphoreCreateBinary();
    h.power = true;
    h.port = EMPTY;
    return ESP_OK;
}

// ---- the client's side ----

esp_err_t usb_host_client_register(const usb_host_client_config_t *c, usb_host_client_handle_t *client)
{
    h.asked = *c;
    h.said = xQueueCreate(c->max_num_event_msg, sizeof(usb_host_client_event_msg_t));
    *client = (usb_host_client_handle_t)&h;
    xTaskCreate(hardware, "hardware", 4096, NULL, 20, NULL);
    return ESP_OK;
}

esp_err_t usb_host_client_handle_events(usb_host_client_handle_t client, TickType_t wait)
{
    if (xSemaphoreTake(h.client, wait) != pdTRUE) return ESP_ERR_TIMEOUT;
    do {
        for (int i = 0; i < EPS; i++) {
            lock();
            usb_transfer_t *t = h.ep[i].done;
            if (t && h.ep[i].failed && !h.ep[i].halted) die("_handle_pending_ep(): the endpoint was cleared too soon");
            h.ep[i].failed = false;
            h.ep[i].done = NULL;
            unlock();
            if (t) t->callback(t);
        }
        lock();
        usb_transfer_t *t = h.ctrl_done;
        h.ctrl_done = NULL;
        unlock();
        if (t) t->callback(t);
        usb_host_client_event_msg_t m;
        while (xQueueReceive(h.said, &m, 0) == pdTRUE)
            h.asked.async.client_event_callback(&m, h.asked.async.callback_arg);
    } while (xSemaphoreTake(h.client, 0) == pdTRUE);
    return ESP_OK;
}

static void ours(usb_device_handle_t dev)                // h.m held
{
    if (!h.there || (intptr_t)dev != h.there) die("a device that has been freed");
}

static wire_t *wire(usb_device_handle_t dev, uint8_t ep)
{
    ours(dev);
    for (int i = 0; h.claimed && i < EPS; i++)
        if (ADDR[i] == ep) return &h.ep[i];
    return NULL;
}

esp_err_t usb_host_device_open(usb_host_client_handle_t client, uint8_t address, usb_device_handle_t *dev)
{
    lock();
    esp_err_t e = !h.there || !h.known || h.address != address ? ESP_ERR_NOT_FOUND
                  : h.gone || h.open ? ESP_ERR_INVALID_STATE : ESP_OK;
    if (e == ESP_OK) {
        h.open = true;
        *dev = (usb_device_handle_t)(intptr_t)h.there;
    }
    unlock();
    return e;
}

esp_err_t usb_host_device_close(usb_host_client_handle_t client, usb_device_handle_t dev)
{
    lock();
    ours(dev);
    esp_err_t e = h.claimed ? ESP_ERR_INVALID_STATE : !h.open ? ESP_ERR_NOT_FOUND : ESP_OK;
    if (e == ESP_OK) {
        if (h.ctrl || h.ctrl_done) die("usbh_dev_close(): a control transfer is still in flight");
        h.open = false;
        h.freed = h.gone;
        if (h.gone) xSemaphoreGive(h.lib);
    }
    unlock();
    return e;
}

esp_err_t usb_host_get_device_descriptor(usb_device_handle_t dev, const usb_device_desc_t **d)
{
    *d = &device;
    return ESP_OK;
}

esp_err_t usb_host_get_active_config_descriptor(usb_device_handle_t dev, const usb_config_desc_t **c)
{
    *c = (const usb_config_desc_t *)config;
    return ESP_OK;
}

esp_err_t usb_host_device_info(usb_device_handle_t dev, usb_device_info_t *info)
{
    *info = (usb_device_info_t) {.speed = USB_SPEED_FULL, .dev_addr = h.address, .bMaxPacketSize0 = 64,
                                 .bConfigurationValue = 1, .str_desc_product = (const usb_str_desc_t *)product};
    return ESP_OK;
}

esp_err_t usb_host_interface_claim(usb_host_client_handle_t client, usb_device_handle_t dev, uint8_t n, uint8_t alt)
{
    lock();
    ours(dev);
    if (!ask("claim\n")) {                               // unplugged between being opened and being claimed
        h.cut = false;
        h.port = LEFT;
        h.left = true;
        xSemaphoreGive(h.lib);
    }
    esp_err_t e = !h.open || h.claimed || h.port != UP ? ESP_ERR_INVALID_STATE : n || alt ? ESP_ERR_NOT_FOUND : ESP_OK;
    if (e == ESP_OK) {
        h.claimed = true;
        for (int i = 0; i < EPS; i++) h.ep[i] = (wire_t) {.dev = h.ep[i].dev};     // (our end's toggle starts over)
    }
    unlock();
    return e;
}

esp_err_t usb_host_interface_release(usb_host_client_handle_t client, usb_device_handle_t dev, uint8_t n)
{
    lock();
    ours(dev);
    esp_err_t e = h.claimed ? ESP_OK : ESP_ERR_NOT_FOUND;
    for (int i = 0; i < EPS; i++)
        if (h.ep[i].now || h.ep[i].done) e = ESP_ERR_INVALID_STATE;
    if (e == ESP_OK) h.claimed = false;
    unlock();
    return e;
}

esp_err_t usb_host_transfer_alloc(size_t size, int isoc, usb_transfer_t **out)
{
    usb_transfer_t *t = calloc(1, sizeof(*t));
    *(uint8_t **)&t->data_buffer = calloc(1, size);
    *(size_t *)&t->data_buffer_size = size;
    *out = t;
    return ESP_OK;
}

esp_err_t usb_host_transfer_submit(usb_transfer_t *t)
{
    lock();
    wire_t *e = wire(t->device_handle, t->bEndpointAddress);
    esp_err_t r = !e ? ESP_ERR_NOT_FOUND : e->now || e->done ? ESP_ERR_NOT_FINISHED
                  : t->num_bytes < 0 || t->num_bytes > t->data_buffer_size
                    || ((t->bEndpointAddress & 0x80) && t->num_bytes % MPS) ? ESP_ERR_INVALID_ARG
                  : h.port != UP || e->halted ? ESP_ERR_INVALID_STATE : ESP_OK;
    if (r == ESP_OK) {
        e->now = t;
        e->at = 0;
    }
    unlock();
    return r;
}

esp_err_t usb_host_transfer_submit_control(usb_host_client_handle_t client, usb_transfer_t *t)
{
    lock();
    ours(t->device_handle);
    esp_err_t r = h.ctrl || h.ctrl_done ? ESP_ERR_NOT_FINISHED : t->bEndpointAddress ? ESP_ERR_INVALID_ARG
                  : h.port != UP ? ESP_ERR_INVALID_STATE : ESP_OK;
    if (r == ESP_OK) h.ctrl = t;
    unlock();
    return r;
}

esp_err_t usb_host_endpoint_halt(usb_device_handle_t dev, uint8_t ep)
{
    lock();
    wire_t *e = wire(dev, ep);
    if (e && e->now && !ask("halt %d\n", ep)) {          // an error just as it is being called back: _pipe_cmd_halt()
        unlock();                                        // then waits for a word that never comes
        for (;;) vTaskDelay(1000);
    }
    if (e && e->now && h.port == UP) {
        packet(e - h.ep);                                // one that is on its way as it is called back still gets
        if (e->done && e->done->status == USB_TRANSFER_STATUS_COMPLETED) {      // there, and is given as if it hadn't:
            e->done->status = USB_TRANSFER_STATUS_CANCELED;                     // _buffer_parse_error()
            e->done->actual_num_bytes = 0;
        }
    }
    if (e && !e->halted) {
        e->halted = true;
        if (e->now) finish(e, USB_TRANSFER_STATUS_CANCELED);
    }
    unlock();
    return e ? ESP_OK : ESP_ERR_NOT_FOUND;
}

esp_err_t usb_host_endpoint_flush(usb_device_handle_t dev, uint8_t ep)
{
    lock();
    wire_t *e = wire(dev, ep);
    esp_err_t r = !e ? ESP_ERR_NOT_FOUND : !e->halted ? ESP_ERR_INVALID_STATE : ESP_OK;
    unlock();
    return r;
}

esp_err_t usb_host_endpoint_clear(usb_device_handle_t dev, uint8_t ep)
{
    lock();
    wire_t *e = wire(dev, ep);
    esp_err_t r = !e ? ESP_ERR_NOT_FOUND : !e->halted || h.port != UP ? ESP_ERR_INVALID_STATE : ESP_OK;
    if (r == ESP_OK) e->halted = false;
    unlock();
    return r;
}

esp_err_t usb_host_endpoint_reset_data_toggle(usb_device_handle_t dev, uint8_t ep)
{
    lock();
    wire_t *e = wire(dev, ep);
    esp_err_t r = !e ? ESP_ERR_NOT_FOUND : !e->halted ? ESP_ERR_INVALID_STATE : ESP_OK;
    if (r == ESP_OK) e->host = 0;
    unlock();
    return r;
}
