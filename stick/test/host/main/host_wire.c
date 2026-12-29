// The stick's Ethernet socket (main/wire.c) on this computer. What is on the cable is this computer itself: a machine at
// each of the addresses in STICK_REACH, and the stick at another. What it makes of that is main/cable.c, as on the stick.
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include "esp_log.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "restart.h"
#include "usb_dev.h"
#include "wire.h"

#define ITSELF 0x7F0000FA            // 127.0.0.250/8

static cable_t cable;
static bool on;

static void goes_wrong(void *arg)    // once there is a "sick" beside its flash: main/wire.c's again()
{
    char sick[512];
    snprintf(sick, sizeof(sick), "%s/sick", getenv("STICK_FLASH"));
    while (unlink(sick)) vTaskDelay(pdMS_TO_TICKS(10));
    ESP_LOGE("wire", "its Ethernet doesn't work");
    usb_dev_wait();
    restart_as_hung("its Ethernet doesn't work");
}

void wire_start(const stick_config_t *c)
{
    static const uint8_t MAC[6] = {2, 0, 0, 0, 0, 1};
    char all[256];
    on = strcmp(c->ethernet, "off") != 0;
    if (getenv("STICK_FLASH")) xTaskCreate(goes_wrong, "stick_wire", 32768, NULL, 4, NULL);
    char led[CABLE_KEPT];
    cable_kept(&c->led, led);
    ESP_LOGW("wire", "before this start its cable led to \"%s\"", led);
    snprintf(all, sizeof(all), "%s", getenv("STICK_REACH") ? getenv("STICK_REACH") : "");
    cable_begin(&cable, true, &(cable_known_t) {0}, MAC, 0);
    cable_is(&cable, CABLE_FIXED, ITSELF, 8, 0);
    cable_link(&cable, all[0], 100, 0);
    uint8_t from = 1;
    for (char *each = strtok(all, ","); each; each = strtok(NULL, ",")) {
        unsigned a, b, c4, d;
        uint8_t arp[60] = {[6] = 2, [11] = ++from, [12] = 8, [13] = 6};
        if (sscanf(each, "%u.%u.%u.%u", &a, &b, &c4, &d) != 4) continue;
        arp[28] = a, arp[29] = b, arp[30] = c4, arp[31] = d;
        cable_heard(&cable, arp, sizeof(arp));
    }
}

bool wire_say(char out[CABLE_SAID])
{
    if (on) cable_say(&cable, esp_timer_get_time() / 1000, out);
    return on;
}

bool wire_find(const char *to, char at[16], char why[CABLE_WHY], bool *gone)
{
    uint32_t ip;
    *gone = false;
    if (!on) snprintf(why, CABLE_WHY, "its Ethernet is off: tools/puck-stick ethernet NAME on");
    if (!on || !cable_find(&cable, to, &ip, why, gone)) return false;
    cable_dotted(ip, at);
    return true;
}

// (Nothing to tie it to. STICK_REACH_FAILS: as when the interface has just been taken away)
bool wire_bind(int fd) { return !getenv("STICK_REACH_FAILS"); }

void wire_names(void) { }

void wire_remember(void)             // STICK_LEADS: what it finds that its cable leads to now
{
    static bool kept;
    if (!kept && getenv("STICK_LEADS")) config_led(&(cable_known_t) {.to = atoi(getenv("STICK_LEADS")), .machine = {0, 0x11, 0x22, 0xAA, 0xBB, 9}});
    kept = true;
}
