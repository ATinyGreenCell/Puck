// The stick's link.c, usb_dev.c, net.c, update.c and config.c on this computer. Its settings come from the environment
// (host_nvs.c), it is always "on the Wi-Fi", what is plugged into it is the test (host_usb.c) and this computer
// (host_wire.c), and its flash is a folder (host_ota.c).
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#include "config.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "host_ota.h"
#include "link.h"
#include "restart.h"
#include "update.h"
#include "usb_dev.h"
#include "wifi.h"
#include "wire.h"

static stick_config_t config;

// Two that ESP-IDF's Linux target leaves out
int64_t esp_timer_get_time(void)
{
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec * 1000000LL + t.tv_nsec / 1000;
}

char *strnstr(const char *in, const char *what, size_t n)
{
    size_t k = strlen(what);
    for (size_t i = 0; i + k <= n && (!k || in[i]); i++)
        if (!strncmp(in + i, what, k)) return (char *)in + i;
    return NULL;
}

bool wifi_up(void) { return true; }
bool wifi_wait(int timeout_ms) { return true; }
void wifi_start(const stick_config_t *c) {}
void wifi_name(char out[]) { out[0] = '\0'; }
bool wifi_find(const char *name, char ip[16])        // STICK_FOUND: who answers there, and where: "tiinyhost=127.0.0.1"
{
    const char *who = getenv("STICK_FOUND");
    size_t n = strlen(name);
    if (!who || strncmp(who, name, n) || who[n] != '=') return false;
    snprintf(ip, 16, "%s", who + n + 1);
    return true;
}

void app_main(void)
{
    setvbuf(stdout, NULL, _IOLBF, 0);
    signal(SIGPIPE, SIG_IGN);          // (there is no such thing on the stick)
    host_boot();
    update_boot();
    if (host_is("crashes")) abort();
    if (!config_load(&config)) return;
    if (host_is("blind")) config.allowed = 0;
    usb_dev_start(&config);
    wire_start(&config);
    if (!host_is("deaf")) link_start(&config);
    if (host_is("hangs")) vTaskDelete(NULL);
    for (int second = 1;; second++) {
        vTaskDelay(pdMS_TO_TICKS(1000));
        if (host_is("falls") && second == 2) abort();
        if (!host_on_trial() && ((host_is("sours") && second == 1) || (host_is("tires") && second == WELL_S + 2))) abort();
        if ((!host_on_trial() && host_is("strays")) || host_radio_gone()) restart("the radio stopped answering");      // (as wifi.c does)
        usb_dev_watch();
        update_watch();
    }
}
