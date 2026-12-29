// The Ethernet chip and the cable in it. What the stick sends goes to every machine there, as on a hub.
#include <stdlib.h>
#include <string.h>

#include "esp_eth.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/task.h"
#include "played.h"

typedef struct { uint8_t *data; size_t n; } frame_t;

uint8_t own_mac[6] = {0x30, 0xED, 0xA0, 1, 2, 3};
volatile int link_takes = 1800;
volatile bool sick;
static int fails, begun;         // the first by the part that has the frames, the next by the one that has the link, and so on
static TaskHandle_t rx;          // of the one there is. Its pins are taken for as long, and no other can be made (as on the board)
static bool phy_there;
static QueueHandle_t in, out;    // to the stick, and from it
static esp_eth_mediator_t *driver;
static volatile bool plugged, runs;
static volatile int64_t up_at;
static eth_link_t is = ETH_LINK_DOWN;

static void pass(QueueHandle_t to, const uint8_t *data, size_t n)
{
    frame_t f = {calloc(1, n < 60 ? 60 : n), n < 60 ? 60 : n};
    memcpy(f.data, data, n);
    if (xQueueSend(to, &f, 0) != pdTRUE) free(f.data);     // (as on a wire: what there is no room for is lost)
}

void to_stick(const uint8_t *frame, size_t n)
{
    if (plugged) pass(in, frame, n);
}

static void emac_rx(void *arg)
{
    for (frame_t f;;) {
        xQueueReceive(in, &f, portMAX_DELAY);
        if (runs) driver->stack_input(driver, f.data, f.n);
        else free(f.data);
    }
}

static void cable(void *arg)
{
    for (frame_t f;;) {
        xQueueReceive(out, &f, portMAX_DELAY);
        if (plugged) machines_hear(f.data, f.n);
        free(f.data);
    }
}

void chip_start(int n)
{
    fails = n;
    in = xQueueCreate(64, sizeof(frame_t));
    out = xQueueCreate(64, sizeof(frame_t));
    xTaskCreate(cable, "cable", 32768, NULL, 3, NULL);
}

void plug(bool now)
{
    up_at = ms() + link_takes;
    plugged = now;
    machines_see_the_link_go(up_at);
}

// ---- the part that has the frames ----

static esp_err_t mac_driver(esp_eth_mac_t *m, esp_eth_mediator_t *d) { driver = d; return ESP_OK; }
static esp_err_t mac_link(esp_eth_mac_t *m, eth_link_t to) { runs = to == ETH_LINK_UP; return ESP_OK; }
static esp_err_t mac_address(esp_eth_mac_t *m, uint8_t *a) { memcpy(a, own_mac, 6); return ESP_OK; }
static esp_err_t mac_send(esp_eth_mac_t *m, uint8_t *data, uint32_t n)
{
    if (!runs) return ESP_ERR_INVALID_STATE;
    pass(out, data, n);
    return ESP_OK;
}
static esp_err_t mac_well(esp_eth_mac_t *m) { return ESP_OK; }
static esp_err_t mac_begin(esp_eth_mac_t *m) { return begun <= fails && begun % 2 ? ESP_ERR_TIMEOUT : ESP_OK; }
static esp_err_t mac_del(esp_eth_mac_t *m) { vTaskDelete(rx); rx = NULL; return ESP_OK; }
static esp_err_t mac_filter(esp_eth_mac_t *m, uint8_t *a) { return ESP_OK; }
static esp_err_t mac_speed(esp_eth_mac_t *m, eth_speed_t to) { return ESP_OK; }
static esp_err_t mac_duplex(esp_eth_mac_t *m, eth_duplex_t to) { return ESP_OK; }
static esp_err_t mac_on(esp_eth_mac_t *m, bool on) { return ESP_OK; }
static esp_err_t mac_pause(esp_eth_mac_t *m, uint32_t n) { return ESP_OK; }

esp_eth_mac_t *esp_eth_mac_new_esp32(const eth_esp32_emac_config_t *pins, const eth_mac_config_t *config)
{
    static esp_eth_mac_t it = {
        .set_mediator = mac_driver, .set_link = mac_link, .get_addr = mac_address, .set_addr = mac_address, .transmit = mac_send,
        .init = mac_begin, .deinit = mac_well, .start = mac_well, .stop = mac_well, .del = mac_del,
        .add_mac_filter = mac_filter, .rm_mac_filter = mac_filter, .set_speed = mac_speed, .set_duplex = mac_duplex,
        .set_promiscuous = mac_on, .set_all_multicast = mac_on, .enable_flow_ctrl = mac_on, .set_peer_pause_ability = mac_pause,
    };
    begun++;
    tell("{\"chip\":\"begun\"}");
    if (rx) return NULL;
    xTaskCreate(emac_rx, "emac_rx", 32768, NULL, config->rx_task_prio, &rx);
    return &it;
}

// ---- and the part that has the link ----

static esp_err_t phy_driver(esp_eth_phy_t *p, esp_eth_mediator_t *d) { return ESP_OK; }
static esp_err_t phy_well(esp_eth_phy_t *p) { return ESP_OK; }
static esp_err_t phy_begin(esp_eth_phy_t *p) { return begun <= fails ? ESP_ERR_NOT_FOUND : ESP_OK; }
static esp_err_t phy_del(esp_eth_phy_t *p) { phy_there = false; return ESP_OK; }
static esp_err_t phy_address(esp_eth_phy_t *p, uint32_t *a) { *a = 1; return ESP_OK; }
static esp_err_t phy_agree(esp_eth_phy_t *p, eth_phy_autoneg_cmd_t to, bool *on)
{
    *on = true;
    if (to != ESP_ETH_PHY_AUTONEGO_RESTART) return ESP_OK;
    if (sick) return ESP_ERR_TIMEOUT;
    up_at = ms() + link_takes;
    machines_see_the_link_go(up_at);
    return ESP_OK;
}
static esp_err_t phy_set(esp_eth_phy_t *p, eth_link_t to)
{
    if (to == is) return ESP_OK;
    is = to;
    return driver->on_state_changed(driver, ETH_STATE_LINK, (void *)to);
}
static esp_err_t phy_look(esp_eth_phy_t *p)
{
    eth_link_t now = plugged && ms() >= up_at ? ETH_LINK_UP : ETH_LINK_DOWN;
    if (now == ETH_LINK_UP && is != now) driver->on_state_changed(driver, ETH_STATE_SPEED, (void *)ETH_SPEED_100M);
    return phy_set(p, now);
}

esp_eth_phy_t *esp_eth_phy_new_generic(const eth_phy_config_t *config)
{
    static esp_eth_phy_t it = {
        .set_mediator = phy_driver, .autonego_ctrl = phy_agree, .get_link = phy_look, .set_link = phy_set, .get_addr = phy_address,
        .reset = phy_well, .reset_hw = phy_well, .init = phy_begin, .deinit = phy_well, .del = phy_del,
    };
    if (phy_there) return NULL;
    phy_there = true;
    return &it;
}
