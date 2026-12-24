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

volatile restart_memory_t *restart_memory(void)
{
    static restart_memory_t kept;
    return &kept;
}

// ---- in the Wi-Fi's: something that has an address, and a server for names ----

static esp_err_t nowhere(void *h, void *data, size_t n) { return ESP_OK; }
static void nothing(void *h, void *data) { }

static void wifi_on(void)
{
    static const esp_netif_ip_info_t AT = {.ip.addr = ESP_IP4TOADDR(192, 168, 1, 50), .netmask.addr = ESP_IP4TOADDR(255, 255, 255, 0),
                                           .gw.addr = ESP_IP4TOADDR(192, 168, 1, 1)};
    static const esp_netif_inherent_config_t BASE = {.ip_info = &AT, .if_key = "WIFI_STA_DEF", .if_desc = "sta", .route_prio = 100};
    const esp_netif_config_t config = {.base = &BASE, .stack = ESP_NETIF_NETSTACK_DEFAULT_ETH};
    const esp_netif_driver_ifconfig_t radio = {.handle = (void *)1, .transmit = nowhere, .driver_free_rx_buffer = nothing};
    esp_netif_dns_info_t names = {.ip = {.type = ESP_IPADDR_TYPE_V4, .u_addr.ip4.addr = ESP_IP4TOADDR(192, 168, 1, 1)}};
    esp_netif_t *it = esp_netif_new(&config);
    ESP_ERROR_CHECK(esp_netif_set_driver_config(it, &radio));
    esp_netif_action_start(it, NULL, 0, NULL);
    ESP_ERROR_CHECK(esp_netif_set_dns_info(it, ESP_NETIF_DNS_MAIN, &names));
    esp_netif_action_connected(it, NULL, 0, NULL);
}

// ---- what happens ----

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
    machines_start();
    chip_start();
    net_start();
    stick_config_t c = {0};
    snprintf(c.ethernet, sizeof(c.ethernet), "%s", getenv("STICK_ETHERNET") ? getenv("STICK_ETHERNET") : "on");
    wire_start(&c);
    for (;; vTaskDelay(pdMS_TO_TICKS(5))) {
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
