// Puck's end of it (main/link.h), and what the test has happen: a line at a time, from standard input.
#include <errno.h>
#include <poll.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include "esp_event.h"
#include "esp_log.h"
#include "esp_netif.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "link.h"
#include "net.h"
#include "played.h"
#include "restart.h"
#include "usb_dev.h"
#include "wire.h"

static SemaphoreHandle_t telling, tx;
static char message[LINK_ROOM + 1];
static volatile uint32_t session = 1, sessions = 1;

int64_t ms(void)
{
    return esp_timer_get_time() / 1000;
}

void tell(const char *form, ...)
{
    static char text[LINK_ROOM + 300];
    va_list a;
    xSemaphoreTake(telling, portMAX_DELAY);
    va_start(a, form);
    int n = vsnprintf(text, sizeof(text) - 1, form, a);
    va_end(a);
    for (int i = 0; i < n; i++)
        if (text[i] < ' ') text[i] = '~';                  // (a line of text that ends as those do: "hello~~")
    text[n++] = '\n';
    for (int done = 0; done < n;) {
        ssize_t some = write(1, text + done, n - done);
        if (some > 0) done += some;
        else if (errno != EINTR) _exit(3);                 // (the test has gone)
    }
    xSemaphoreGive(telling);
}

// ---- in link.c's place ----

char *link_begin(uint32_t which, int *n)
{
    xSemaphoreTake(tx, portMAX_DELAY);
    if (which && which == session) {
        *n = 1;
        message[0] = '{';
        return message;
    }
    xSemaphoreGive(tx);
    return NULL;
}

bool link_finish(size_t n)
{
    tell("{\"puck\":%.*s}", (int)n, message);
    xSemaphoreGive(tx);
    return true;
}

uint32_t link_session(void)
{
    return session;
}

static void hold_up(void *arg)                             // ...that is slow to take what it is told
{
    xSemaphoreTake(tx, portMAX_DELAY);
    vTaskDelay(pdMS_TO_TICKS((intptr_t)arg));
    xSemaphoreGive(tx);
    vTaskDelete(NULL);
}

// ---- in restart.c's, usb_dev.c's and config.c's ----

static volatile bool usb_in_use;

volatile restart_memory_t *restart_memory(void)
{
    static restart_memory_t kept;
    if (!kept.row && getenv("STICK_ROW")) kept.row = atoi(getenv("STICK_ROW"));
    return &kept;
}

void restart_as_hung(const char *why)
{
    tell("{\"starts again\":\"%s\"}", why);
    _exit(0);
}

void usb_dev_wait(void)
{
    while (usb_in_use) vTaskDelay(pdMS_TO_TICKS(100));
    tell("{\"usb\":\"held\"}");
}

bool config_led(const cable_known_t *to)
{
    char led[CABLE_KEPT];
    cable_kept(to, led);
    tell("{\"kept\":\"%s\"}", led);
    return true;
}

// ---- in the Wi-Fi's: something that has an address, and a server for names ----

static esp_err_t nowhere(void *h, void *data, size_t n) { return ESP_OK; }
static void nothing(void *h, void *data) { }

static esp_netif_t *home;

static void wifi_at(const char *ip)                        // its address, or 0.0.0.0 while it has none
{
    esp_netif_ip_info_t at = {.netmask.addr = ESP_IP4TOADDR(255, 255, 255, 0)};
    ESP_ERROR_CHECK(esp_netif_str_to_ip4(ip, &at.ip));
    if (!at.ip.addr) at.netmask.addr = 0;
    ESP_ERROR_CHECK(esp_netif_set_ip_info(home, &at));
}

static void wifi_on(void)
{
    static const esp_netif_ip_info_t AT = {.ip.addr = ESP_IP4TOADDR(192, 168, 1, 50), .netmask.addr = ESP_IP4TOADDR(255, 255, 255, 0),
                                           .gw.addr = ESP_IP4TOADDR(192, 168, 1, 1)};
    static const esp_netif_inherent_config_t BASE = {.ip_info = &AT, .if_key = "WIFI_STA_DEF", .if_desc = "sta", .route_prio = 100};
    const esp_netif_config_t config = {.base = &BASE, .stack = ESP_NETIF_NETSTACK_DEFAULT_ETH};
    const esp_netif_driver_ifconfig_t radio = {.handle = (void *)1, .transmit = nowhere, .driver_free_rx_buffer = nothing};
    esp_netif_dns_info_t names = {.ip = {.type = ESP_IPADDR_TYPE_V4, .u_addr.ip4.addr = ESP_IP4TOADDR(192, 168, 1, 1)}};
    esp_netif_t *it = home = esp_netif_new(&config);
    ESP_ERROR_CHECK(esp_netif_set_driver_config(it, &radio));
    esp_netif_action_start(it, NULL, 0, NULL);
    ESP_ERROR_CHECK(esp_netif_set_dns_info(it, ESP_NETIF_DNS_MAIN, &names));
    esp_netif_action_connected(it, NULL, 0, NULL);
}

// ---- what happens ----

ESP_EVENT_DEFINE_BASE(STUCK);
static void for_ever(void *arg, esp_event_base_t base, int32_t id, void *data) { vTaskDelay(portMAX_DELAY); }

static void happens(char *line)
{
    char *with = strchr(line, ' ');
    if (with) *with++ = '\0';
    else with = line + strlen(line);
    if (!strcmp(line, "plug")) {
        plug(true);
    } else if (!strcmp(line, "pull")) {
        plug(false);
    } else if (!strcmp(line, "takes")) {
        link_takes = atoi(with);
    } else if (!strcmp(line, "puck")) {                    // asks that
        cJSON *o = cJSON_Parse(with);
        net_asked(session, o);
        cJSON_Delete(o);
    } else if (!strcmp(line, "gone")) {                    // Puck is
        session = 0;
        net_lost();
    } else if (!strcmp(line, "back")) {
        session = ++sessions;
    } else if (!strcmp(line, "slow")) {                    // for so many ms
        xTaskCreate(hold_up, "hold_up", 32768, (void *)(intptr_t)atoi(with), 6, NULL);
        vTaskDelay(pdMS_TO_TICKS(50));
    } else if (!strcmp(line, "wifi")) {
        wifi_at(with);
    } else if (!strcmp(line, "usb")) {                     // is in use, or not
        usb_in_use = atoi(with);
    } else if (!strcmp(line, "sick")) {
        sick = true;
    } else if (!strcmp(line, "stuck")) {                   // whoever tells of what happens is
        ESP_ERROR_CHECK(esp_event_handler_register(STUCK, 0, for_ever, NULL));
        ESP_ERROR_CHECK(esp_event_post(STUCK, 0, NULL, 0, 0));
    } else if (!strcmp(line, "names")) {                   // where are they looked up, once the link to Puck is made anew?
        esp_netif_dns_info_t at = {0};
        wire_names();
        esp_netif_get_dns_info(NULL, ESP_NETIF_DNS_MAIN, &at);
        tell("{\"names\":\"" IPSTR "\"}", IP2STR(&at.ip.u_addr.ip4));
    } else if (!machine_does(line, with)) {
        tell("{\"what\":\"%s\"}", line);
    }
}

void app_main(void)
{
    static char heard[4096];
    size_t n = 0;
    telling = xSemaphoreCreateMutex();
    tx = xSemaphoreCreateMutex();
    esp_log_level_set("wire", ESP_LOG_INFO);
    esp_log_level_set("net", ESP_LOG_INFO);
    ESP_ERROR_CHECK(esp_netif_init());
    ESP_ERROR_CHECK(esp_event_loop_create_default());
    wifi_on();
    if (getenv("STICK_WIFI")) wifi_at(getenv("STICK_WIFI"));
    if (getenv("STICK_ALONE")) session = 0;                // (Puck isn't there yet)
    machines_start();
    chip_start(getenv("STICK_CHIP_FAILS") ? atoi(getenv("STICK_CHIP_FAILS")) : 0);
    net_start();
    stick_config_t c = {0};
    snprintf(c.ethernet, sizeof(c.ethernet), "%s", getenv("STICK_ETHERNET") ? getenv("STICK_ETHERNET") : "on");
    cable_known(getenv("STICK_LED") ? getenv("STICK_LED") : "", &c.led);
    wire_start(&c);
    for (;; vTaskDelay(pdMS_TO_TICKS(5))) {
        wire_remember();
        struct pollfd at = {.fd = 0, .events = POLLIN};
        if (poll(&at, 1, 0) < 1) continue;
        ssize_t some = read(0, heard + n, sizeof(heard) - 1 - n);
        if (!some) _exit(0);
        if (some < 0) continue;
        n += some;
        for (char *end; (end = memchr(heard, '\n', n));) {
            *end++ = '\0';
            happens(heard);
            n -= end - heard;
            memmove(heard, end, n);
        }
    }
}
