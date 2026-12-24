#include "wire.h"

#include <net/if.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>

#include "dhcpserver/dhcpserver.h"
#include "esp_eth.h"
#include "esp_event.h"
#include "esp_log.h"
#include "esp_netif.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "restart.h"

static const char *TAG = "wire";

// The Waveshare board's: an IP101GRI, which gives the clock (GPIO 50). The other pins are what ESP-IDF takes for a P4.
#define PHY_ADDRESS 1
#define PHY_RESET 51
#define LOOK_MS 250
#define LEASE_MIN 10             // for an address it gives out. Should it be given out by mistake, that is soon over
#define CRASHES 2                // in a row, and this stays off for once: Puck can still be told, and can switch it off
#define STOP_MS 10000            // for the event loop to be through with a stop. Longer, and something is badly wrong

static struct {
    bool on;
    cable_t cable;               // what is known of it: by the driver's own task as things come in, too
    portMUX_TYPE lock;           // around that
    uint32_t ip;                 // the address it was told to have there...
    int bits;
    esp_eth_handle_t eth;
    SemaphoreHandle_t up;        // around the interface: it isn't taken away while something goes in, or is tied to it
    esp_netif_t *as[3];          // one for each cable_role_t, made when it is first needed and never unmade: what came in by
                                 // it, and nobody has read yet, is given back through it, however much later that is
    esp_netif_t *netif;          // the one in use
    esp_eth_netif_glue_handle_t glue;
    SemaphoreHandle_t stopped;
    TaskHandle_t task;
} W = {.lock = portMUX_INITIALIZER_UNLOCKED};

#define KNOWN(what) do { portENTER_CRITICAL(&W.lock); what; portEXIT_CRITICAL(&W.lock); } while (0)

static int64_t now_ms(void)
{
    return esp_timer_get_time() / 1000;
}

// ---- what comes in ----

static esp_err_t heard(esp_eth_handle_t eth, uint8_t *frame, uint32_t n, void *priv, void *info)
{
    bool in, others;
    KNOWN(in = cable_heard(&W.cable, frame, n); others = W.cable.role == CABLE_SERVES && (W.cable.network || W.cable.gives));
    if (others) xTaskNotifyGive(W.task);                   // (out of there, now)
    xSemaphoreTake(W.up, portMAX_DELAY);
    esp_err_t e = ESP_OK;
    if (in && W.netif) e = esp_netif_receive(W.netif, frame, n, NULL);
    else free(frame);
    xSemaphoreGive(W.up);
    return e;
}

static void on_eth(void *arg, esp_event_base_t base, int32_t id, void *data)
{
    if (id == ETHERNET_EVENT_STOP) xSemaphoreGive(W.stopped);
    if (id != ETHERNET_EVENT_CONNECTED && id != ETHERNET_EVENT_DISCONNECTED) return;
    bool up = id == ETHERNET_EVENT_CONNECTED;
    eth_speed_t speed = ETH_SPEED_10M;
    if (up) esp_eth_ioctl(W.eth, ETH_CMD_G_SPEED, &speed);
    KNOWN(cable_link(&W.cable, up, speed == ETH_SPEED_100M ? 100 : 10, now_ms()));
    xTaskNotifyGive(W.task);
}

static void on_lease(void *arg, esp_event_base_t base, int32_t id, void *data)
{
    const ip_event_assigned_ip_to_client_t *e = data;
    if (e->esp_netif == W.netif) KNOWN(cable_leased(&W.cable, e->mac, lwip_ntohl(e->ip.addr), e->hostname));
}

// ---- what the stick is there ----

static esp_err_t take_down(void)                           // W.up held
{
    if (!W.glue) return ESP_OK;                            // (the first time)
    // (Not ended with the interface: it would keep the port for good, and no other could give out addresses again)
    if (W.netif == W.as[CABLE_SERVES]) esp_netif_dhcps_stop(W.netif);
    xSemaphoreTake(W.stopped, 0);
    esp_err_t e = esp_eth_stop(W.eth);
    if (e == ESP_OK && xSemaphoreTake(W.stopped, pdMS_TO_TICKS(STOP_MS)) != pdTRUE) e = ESP_ERR_TIMEOUT;
    // (this waits for the event loop to be through with that stop, which goes on using the interface)
    if (e == ESP_OK) e = esp_eth_del_netif_glue(W.glue);
    if (e == ESP_OK) W.glue = NULL;
    return e;
}

// One interface can't both ask for addresses and give them out: it makes way for another. The link goes down for that and
// comes up again, and a machine that sees it do so asks for an address anew.
static esp_err_t become(cable_role_t role)
{
    static const char *const AS[] = {"it asks for an address there", "it gives out the address there", "at the address it was told"};
    static const char *const KEY[] = {"cable", "cable_serves", "cable_fixed"};
    uint32_t ip = role == CABLE_FIXED ? W.ip : 0;
    int bits = role == CABLE_FIXED ? W.bits : 24;
    if (role == CABLE_SERVES) {
        esp_netif_ip_info_t wifi = {0};
        esp_netif_t *home = esp_netif_get_handle_from_ifkey("WIFI_STA_DEF");
        if (home) esp_netif_get_ip_info(home, &wifi);
        ip = cable_serves_at(lwip_ntohl(wifi.ip.addr), __builtin_popcount(wifi.netmask.addr));
    }
    const esp_netif_ip_info_t at = {.ip.addr = lwip_htonl(ip), .netmask.addr = lwip_htonl(~0u << (32 - bits))};
    const esp_netif_inherent_config_t base = {
        .flags = role == CABLE_GUEST ? ESP_NETIF_DHCP_CLIENT : role == CABLE_SERVES ? ESP_NETIF_DHCP_SERVER : 0,
        .ip_info = ip ? &at : NULL, .get_ip_event = IP_EVENT_ETH_GOT_IP, .lost_ip_event = IP_EVENT_ETH_LOST_IP,
        .if_key = KEY[role], .if_desc = KEY[role], .route_prio = 1,       // (the Wi-Fi's is 100: what isn't for the cable goes there)
    };
    const esp_netif_config_t config = {.base = &base, .stack = ESP_NETIF_NETSTACK_DEFAULT_ETH};
    ESP_LOGI(TAG, "%s", AS[role]);
    xSemaphoreTake(W.up, portMAX_DELAY);
    KNOWN(cable_is(&W.cable, role, ip, ip ? bits : 0, now_ms()));
    esp_err_t e = take_down();
    if (e == ESP_OK && !W.as[role] && !(W.as[role] = esp_netif_new(&config))) e = ESP_ERR_NO_MEM;
    if (e == ESP_OK) W.netif = W.as[role];
    if (e == ESP_OK && role == CABLE_SERVES) {             // (the Wi-Fi can be another one than the last time)
        esp_netif_dhcps_stop(W.netif);                     // (it isn't running, but takes no address before it has heard that)
        e = esp_netif_set_ip_info(W.netif, &at);
    }
    if (e == ESP_OK) e = (W.glue = esp_eth_new_netif_glue(W.eth)) ? esp_netif_attach(W.netif, W.glue) : ESP_ERR_NO_MEM;
    if (e == ESP_OK) e = esp_eth_update_input_path_info(W.eth, heard, NULL);
    if (e == ESP_OK) e = esp_eth_start(W.eth);
    xSemaphoreGive(W.up);
    return e;
}

// The addresses are given out for as long as something is plugged in, and begun afresh with whatever is plugged in next
static void give_out(bool link)
{
    esp_netif_dhcp_status_t is;
    if (esp_netif_dhcps_get_status(W.netif, &is) != ESP_OK || (is == ESP_NETIF_DHCP_STARTED) == link) return;
    if (!link) {
        esp_netif_dhcps_stop(W.netif);
        return;
    }
    if (!esp_netif_is_netif_up(W.netif)) return;           // (in a moment)
    uint8_t router = 0;                                    // (there is no way from there to anywhere)
    uint32_t minutes = LEASE_MIN;
    dhcps_lease_t pool = {.enable = true, .start_ip.addr = lwip_htonl(W.cable.ip + 1), .end_ip.addr = lwip_htonl(W.cable.ip + 2)};
    esp_err_t e = esp_netif_dhcps_option(W.netif, ESP_NETIF_OP_SET, ESP_NETIF_ROUTER_SOLICITATION_ADDRESS, &router, sizeof(router));
    if (e == ESP_OK) e = esp_netif_dhcps_option(W.netif, ESP_NETIF_OP_SET, ESP_NETIF_IP_ADDRESS_LEASE_TIME, &minutes, sizeof(minutes));
    if (e == ESP_OK) e = esp_netif_dhcps_option(W.netif, ESP_NETIF_OP_SET, ESP_NETIF_REQUESTED_IP_ADDRESS, &pool, sizeof(pool));
    if (e == ESP_OK) e = esp_netif_dhcps_start(W.netif);
    if (e != ESP_OK) ESP_LOGW(TAG, "it can't give out addresses: %s", esp_err_to_name(e));
}

static esp_err_t chip_on(void)
{
    eth_mac_config_t mac = ETH_MAC_DEFAULT_CONFIG();
    eth_phy_config_t phy = ETH_PHY_DEFAULT_CONFIG();
    eth_esp32_emac_config_t pins = ETH_ESP32_EMAC_DEFAULT_CONFIG();
    mac.rx_task_prio = 4;                                  // (below all that is on the USB: a busy network never holds up a lamp)
    phy.phy_addr = PHY_ADDRESS;
    phy.reset_gpio_num = PHY_RESET;
    esp_eth_config_t config = ETH_DEFAULT_CONFIG(esp_eth_mac_new_esp32(&pins, &mac), esp_eth_phy_new_generic(&phy));
    if (!config.mac || !config.phy) return ESP_ERR_NO_MEM;
    esp_err_t e = esp_eth_driver_install(&config, &W.eth);
    bool all = true;                                       // (what switches tell each other isn't meant for us)
    if (e == ESP_OK) e = esp_eth_ioctl(W.eth, ETH_CMD_S_ALL_MULTICAST, &all);
    if (e == ESP_OK) e = esp_event_handler_register(ETH_EVENT, ESP_EVENT_ANY_ID, on_eth, NULL);
    if (e == ESP_OK) e = esp_event_handler_register(IP_EVENT, IP_EVENT_ASSIGNED_IP_TO_CLIENT, on_lease, NULL);
    return e;
}

// It is only this that doesn't work: the rest goes on. (The task stays, asleep: the driver may still have something to tell it)
static void __attribute__((noreturn)) broken(const char *what, esp_err_t e)
{
    static char why[96];
    if (e == ESP_OK) snprintf(why, sizeof(why), "%s", what);
    else snprintf(why, sizeof(why), "%s (%s)", what, esp_err_to_name(e));
    ESP_LOGE(TAG, "%s", why);
    KNOWN(W.cable.why = why);
    for (;;) vTaskDelay(portMAX_DELAY);
}

static void task(void *arg)
{
    if ((restart_memory()->row & 0xff) >= CRASHES) broken("left off for now: the stick crashed or hung twice in a row", ESP_OK);
    esp_err_t e = chip_on();
    if (e != ESP_OK) broken("its Ethernet chip doesn't start", e);
    uint8_t mac[6] = {0};
    esp_eth_ioctl(W.eth, ETH_CMD_G_MAC_ADDR, mac);
    KNOWN(memcpy(W.cable.mac, mac, sizeof(mac)));
    cable_role_t is = W.cable.fixed ? CABLE_FIXED : CABLE_GUEST;
    e = become(is);
    for (;;) {
        if (e != ESP_OK) broken("its Ethernet doesn't work", e);
        ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(LOOK_MS));
        bool link;
        cable_role_t next;
        esp_netif_ip_info_t at = {0};
        if (is == CABLE_GUEST) esp_netif_get_ip_info(W.netif, &at);
        KNOWN(
            if (is == CABLE_GUEST) cable_has(&W.cable, lwip_ntohl(at.ip.addr), __builtin_popcount(at.netmask.addr), now_ms());
            next = cable_next(&W.cable, now_ms());
            link = W.cable.link;
        );
        if (next != is) e = become(is = next);
        else if (is == CABLE_SERVES) give_out(link);
    }
}

// ---- called by others ----

void wire_start(const stick_config_t *c)
{
    static const uint8_t NONE[6];
    cable_setting_t to = cable_setting(c->ethernet, &W.ip, &W.bits);
    if (to != CABLE_ON && to != CABLE_ADDRESS) return;
    cable_begin(&W.cable, to == CABLE_ADDRESS, NONE, now_ms());
    W.up = xSemaphoreCreateMutex();
    W.stopped = xSemaphoreCreateBinary();
    if (!W.up || !W.stopped || xTaskCreate(task, "stick_wire", 4096, NULL, 4, &W.task) != pdPASS) {
        ESP_LOGE(TAG, "no memory for its Ethernet");
        W.cable.why = "the stick has no memory left for its Ethernet";
    }
    W.on = true;
}

static cable_t known(void)
{
    cable_t c;
    KNOWN(c = W.cable);
    return c;
}

bool wire_say(char out[CABLE_SAID])
{
    if (!W.on) return false;
    const cable_t c = known();
    cable_say(&c, now_ms(), out);
    return true;
}

bool wire_find(const char *to, char at[16], char why[CABLE_WHY], bool *gone)
{
    uint32_t ip;
    if (!W.on) {
        snprintf(why, CABLE_WHY, "its Ethernet is off: tools/puck-stick ethernet NAME on");
        *gone = false;
        return false;
    }
    const cable_t c = known();
    if (!cable_find(&c, to, &ip, why, gone)) return false;
    cable_dotted(ip, at);
    return true;
}

// ESP-IDF forgets where names are looked up, for every interface, as something begins to ask for an address on the cable
// (dns_clear_servers, in its esp_netif_lwip.c): until it has one, or for good on a cable where nothing gives any out
void wire_names(void)
{
    esp_netif_t *home = esp_netif_get_handle_from_ifkey("WIFI_STA_DEF");
    esp_netif_dns_info_t at;
    for (int i = ESP_NETIF_DNS_MAIN; W.on && home && i <= ESP_NETIF_DNS_BACKUP; i++)
        if (esp_netif_get_dns_info(home, i, &at) == ESP_OK) esp_netif_set_dns_info(NULL, i, &at);      // (no address: it does nothing)
}

bool wire_bind(int fd)
{
    struct ifreq it = {0};
    if (!W.on || !W.up) return false;
    xSemaphoreTake(W.up, portMAX_DELAY);
    bool ok = W.netif && esp_netif_get_netif_impl_name(W.netif, it.ifr_name) == ESP_OK
              && setsockopt(fd, SOL_SOCKET, SO_BINDTODEVICE, &it, sizeof(it)) == 0;
    xSemaphoreGive(W.up);
    return ok;
}
