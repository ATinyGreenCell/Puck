// A Puck stick: a small computer beside a machine that speaks USB, or Ethernet, and is on no network. It joins the home
// Wi-Fi, connects to Puck, and passes on what Puck and the machine say to each other: the NanoDrop first. README.md has
// the rest.
#include <stdio.h>

#include "config.h"
#include "esp_app_desc.h"
#include "esp_event.h"
#include "esp_log.h"
#include "esp_netif.h"
#include "esp_system.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "link.h"
#include "nvs_flash.h"
#include "restart.h"
#include "update.h"
#include "usb_dev.h"
#include "wifi.h"
#include "wire.h"

static const char *TAG = "stick";
#define ALONE_S 1800             // this long on the network and never through to Puck: it may be us, so start again
static stick_config_t config;

// What is left, at the least it has been: for the log, a minute after it starts and every hour from then on.
static void room_left(void)
{
    static const char *const TASKS[] = {"stick_link", "stick_worker", "wifi_join", "usb_client", "usb_lib", "usb_lamp",
                                        "stick_net", "stick_wire", "emac_rx"};
    char text[240];
    int n = snprintf(text, sizeof(text), "%u KB of memory (now %u)", (unsigned)esp_get_minimum_free_heap_size() / 1024,
                     (unsigned)esp_get_free_heap_size() / 1024);
    for (size_t i = 0; i < sizeof(TASKS) / sizeof(TASKS[0]); i++) {
        TaskHandle_t t = xTaskGetHandle(TASKS[i]);
        if (t) n += snprintf(text + n, sizeof(text) - n, ", %s %u", TASKS[i], (unsigned)uxTaskGetStackHighWaterMark(t));
    }
    ESP_LOGI(TAG, "least left: %s", text);
}

void app_main(void)
{
    update_boot();
    ESP_LOGI(TAG, "Puck stick %s", esp_app_get_description()->version);
    esp_err_t e = nvs_flash_init();
    if (e != ESP_OK) ESP_LOGE(TAG, "its settings can't be read (%s)", esp_err_to_name(e));
    ESP_ERROR_CHECK(esp_netif_init());
    ESP_ERROR_CHECK(esp_event_loop_create_default());
    bool set_up = config_load(&config);
    usb_dev_start(&config);
    if (!set_up) {
        ESP_LOGW(TAG, "not set up: tools/puck-stick setup NAME, with this cable in. Until then only its USB is on.");
        wifi_look();
        return;
    }
    ESP_LOGI(TAG, "I am the %s stick; Puck is at %s:%u; joining %s", config.name, config.host, config.port,
             config.ssid);
    wifi_start(&config);
    link_start(&config);
    bool wired = false;
    for (uint32_t second = 1;; second++) {
        vTaskDelay(pdMS_TO_TICKS(1000));
        // Its Ethernet is no use without Puck, and comes after it: should it ever get in the way of the Wi-Fi, each start
        // still has a moment in which Puck can switch it off
        if (!wired && second >= 5 && !link_alone_s()) {
            wire_start(&config);
            wired = true;
        }
        usb_dev_watch();
        update_watch();
        if (link_alone_s() > ALONE_S) {
            ESP_LOGE(TAG, "half an hour without Puck: restarting");
            restart("half an hour without Puck");
        }
        if (second == 60 || second % 3600 == 0) room_left();
    }
}
