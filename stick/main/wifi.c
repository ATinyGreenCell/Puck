#include "wifi.h"

#include <stdio.h>
#include <string.h>

#include "eh_host_event.h"
#include "esp_event.h"
#include "esp_log.h"
#include "esp_mac.h"
#include "esp_netif.h"
#include "esp_timer.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/event_groups.h"
#include "freertos/task.h"
#include "mdns.h"
#include "restart.h"

static const char *TAG = "wifi";

#define UP BIT0
#define LOST BIT1
#define STUCK_S 600                 // this long without joining: start again, radio and all
#define LOOK_MS 15000
#define FIND_MS 2000                // for a machine to say where it is

static EventGroupHandle_t bits;
static esp_netif_t *netif;
static char host[48];

static const char *reason(int r)
{
    switch (r) {
    case WIFI_REASON_NO_AP_FOUND: return "no such network in range on 2.4 GHz";
    case WIFI_REASON_4WAY_HANDSHAKE_TIMEOUT:
    case WIFI_REASON_HANDSHAKE_TIMEOUT:
    case WIFI_REASON_AUTH_FAIL: return "the password was refused";
    case WIFI_REASON_BEACON_TIMEOUT: return "the router went quiet";
    case WIFI_REASON_ASSOC_COMEBACK_TIME_TOO_LONG: return "the router still has it from before, and says to wait";
    case WIFI_REASON_CONNECTION_FAIL: return "the router didn't let it on";
    default: return "";
    }
}

static void on_wifi(void *arg, esp_event_base_t base, int32_t id, void *data)
{
    if (id == WIFI_EVENT_STA_START) {
        xEventGroupSetBits(bits, LOST);
    } else if (id == WIFI_EVENT_STA_DISCONNECTED) {
        const wifi_event_sta_disconnected_t *e = data;
        ESP_LOGW(TAG, "not on the network (%d%s%s)", e->reason, reason(e->reason)[0] ? ": " : "", reason(e->reason));
        xEventGroupClearBits(bits, UP);
        xEventGroupSetBits(bits, LOST);
    }
}

static void on_ip(void *arg, esp_event_base_t base, int32_t id, void *data)
{
    const ip_event_got_ip_t *e = data;
    ESP_LOGI(TAG, "on the network: " IPSTR ", %s.local", IP2STR(&e->ip_info.ip), host);
    xEventGroupSetBits(bits, UP);
}

// The Wi-Fi is another chip's (the C6), and one that fails is no fault of this program's: it doesn't count (update.c)
static void radio_lost(const char *why)
{
    ESP_LOGE(TAG, "%s: restarting", why);
    restart(why);
}

static void radio(esp_err_t e, const char *what)
{
    if (e == ESP_OK) return;
    char why[96];
    snprintf(why, sizeof(why), "the radio didn't %s (%s)", what, esp_err_to_name(e));
    radio_lost(why);
}

static void on_transport(void *arg, esp_event_base_t base, int32_t id, void *data)
{
    if (id == EH_HOST_EVENT_TRANSPORT_FAILURE) radio_lost("the radio stopped answering");
}

static void joiner(void *arg)
{
    int64_t since = esp_timer_get_time();
    int wait = 1, deaf = 0;
    bool told = false;
    for (;;) {
        // Woken by losing the network; otherwise a look every so often
        xEventGroupWaitBits(bits, LOST, pdTRUE, pdFALSE, pdMS_TO_TICKS(deaf ? 1000 : LOOK_MS));
        if (wifi_up()) {
            // Asked of the radio itself: it has been seen to stop talking to us, still on the network for all we knew
            wifi_ap_record_t ap;
            deaf = esp_wifi_sta_get_ap_info(&ap) == ESP_OK ? 0 : deaf + 1;
            if (deaf >= 2) {
                radio_lost("the radio doesn't answer");
            }
            if (!deaf && !told) ESP_LOGI(TAG, "signal %d dBm, channel %d", ap.rssi, ap.primary);
            told = !deaf;
            since = esp_timer_get_time();
            wait = 1;
            continue;
        }
        told = false;
        deaf = 0;
        if (esp_timer_get_time() - since > STUCK_S * 1000000LL) {
            ESP_LOGE(TAG, "ten minutes off the network: restarting");
            restart("ten minutes off the network");
        }
        esp_err_t e = esp_wifi_connect();
        if (e != ESP_OK) ESP_LOGW(TAG, "connect: %s", esp_err_to_name(e));
        for (int i = 0; i < wait * 10 && !wifi_up(); i++) vTaskDelay(pdMS_TO_TICKS(100));
        wait = wait < 16 ? wait * 2 : 30;
    }
}

// esp_hosted's own (3.1.0, eh_host_bus_sdio.c), and not in a public header
extern void eh_host_bus_sdio_set_rx_staging_target(uint32_t target_size);
#define FRAME 1536
#define C6_QUEUE 20

static void radio_on(void)
{
    wifi_init_config_t init = WIFI_INIT_CONFIG_DEFAULT();
    // (esp_hosted would end it with abort() when it loses the C6, which looks like a crash of ours: sdkconfig.defaults)
    ESP_ERROR_CHECK(esp_event_handler_register(EH_HOST_EVENT, ESP_EVENT_ANY_ID, on_transport, NULL));
    radio(esp_wifi_init(&init), "start");
    // The C6 comes from the factory with an early firmware, which hands over all it has at once, as many as 20 frames,
    // and doesn't say that it will. The driver then makes room for one, and the first time there were two it skipped
    // them and never received anything again (2026-12-22): make room for all it can have.
    eh_host_bus_sdio_set_rx_staging_target(C6_QUEUE * FRAME);
    radio(esp_wifi_set_storage(WIFI_STORAGE_RAM), "take its storage");     // the password isn't left in the C6's flash too
    radio(esp_wifi_set_mode(WIFI_MODE_STA), "take its mode");
}

void wifi_look(void)
{
    static wifi_ap_record_t ap[20];
    uint16_t n = sizeof(ap) / sizeof(ap[0]);
    esp_netif_create_default_wifi_sta();
    radio_on();
    radio(esp_wifi_start(), "go on");
    esp_err_t e = esp_wifi_scan_start(NULL, true);
    if (e == ESP_OK) e = esp_wifi_scan_get_ap_records(&n, ap);
    if (e != ESP_OK) {
        ESP_LOGE(TAG, "it can't look for networks: %s", esp_err_to_name(e));
        return;
    }
    ESP_LOGI(TAG, "%u networks in range%s", n, n ? ":" : "");
    for (int i = 0; i < n; i++) {
        for (uint8_t *p = ap[i].ssid; *p; p++)
            if (*p < 0x20 || *p == 0x7F) *p = '?';             // (a neighbour's choice of name, bound for a terminal)
        ESP_LOGI(TAG, "  %4d dBm  channel %2d  %s", ap[i].rssi, ap[i].primary, (char *)ap[i].ssid);
    }
}

void wifi_start(const stick_config_t *c)
{
    bits = xEventGroupCreate();
    snprintf(host, sizeof(host), "puck-stick-%s", c->name);
    for (char *p = host; *p; p++)
        if (*p == '_') *p = '-';
    netif = esp_netif_create_default_wifi_sta();
    esp_netif_set_hostname(netif, host);
    radio_on();
    ESP_ERROR_CHECK(esp_event_handler_register(WIFI_EVENT, ESP_EVENT_ANY_ID, on_wifi, NULL));
    ESP_ERROR_CHECK(esp_event_handler_register(IP_EVENT, IP_EVENT_STA_GOT_IP, on_ip, NULL));
    wifi_config_t w = {.sta = {.scan_method = WIFI_ALL_CHANNEL_SCAN, .sort_method = WIFI_CONNECT_AP_BY_SIGNAL}};
    // (32 bytes without an end is a full name to the driver, and the config's ends inside its 33)
    memcpy(w.sta.ssid, c->ssid, strnlen(c->ssid, sizeof(w.sta.ssid)));
    memcpy(w.sta.password, c->psk, strnlen(c->psk, sizeof(w.sta.password)));
    w.sta.threshold.authmode = c->psk[0] ? WIFI_AUTH_WPA2_PSK : WIFI_AUTH_OPEN;
    w.sta.sae_pwe_h2e = WPA3_SAE_PWE_BOTH;
    w.sta.pmf_cfg.capable = true;
    esp_err_t e = esp_wifi_set_config(WIFI_IF_STA, &w);
    memset(&w, 0, sizeof(w));
    radio(e, "take the network's name and password");
    radio(esp_wifi_start(), "go on");
    e = esp_wifi_set_ps(WIFI_PS_NONE);                         // on mains: every USB transfer is a round trip to Puck
    if (e != ESP_OK) ESP_LOGW(TAG, "power saving stays on: %s", esp_err_to_name(e));
    if (mdns_init() == ESP_OK) mdns_hostname_set(host);
    xTaskCreate(joiner, "wifi_join", 4096, NULL, 4, NULL);
}

bool wifi_up(void)
{
    return bits && xEventGroupGetBits(bits) & UP;
}

void wifi_name(char out[])
{
    if (esp_netif_get_netif_impl_name(netif, out) != ESP_OK) out[0] = '\0';
}

// (Asked on the Wi-Fi alone: what is on the Ethernet cable isn't asked, sdkconfig.defaults.)
bool wifi_find(const char *name, char ip[16])
{
    esp_ip4_addr_t at = {0};
    return mdns_query_a(name, FIND_MS, &at) == ESP_OK && at.addr && esp_ip4addr_ntoa(&at, ip, 16);
}

bool wifi_wait(int timeout_ms)
{
    return xEventGroupWaitBits(bits, UP, pdFALSE, pdFALSE, pdMS_TO_TICKS(timeout_ms)) & UP;
}
