#include "config.h"

#include <stdio.h>
#include <string.h>

#include "cable.h"
#include "esp_log.h"
#include "nvs_flash.h"

static const char *TAG = "config";

static bool text(nvs_handle_t h, const char *key, char *out, size_t room)
{
    size_t n = room;
    if (nvs_get_str(h, key, out, &n) == ESP_OK && out[0]) return true;
    out[0] = '\0';
    return false;
}

// False when there is anything else in the list than devices (those are taken all the same), or none, or too many.
static bool allow_from(stick_config_t *c, const char *list)
{
    bool ok = list[0] != '\0';
    for (const char *p = list; p && *p;) {
        unsigned vid, pid;
        int n = 0;
        if (c->allowed < MAX_ALLOW && sscanf(p, "%4x:%4x%n", &vid, &pid, &n) == 2) {
            c->allow[c->allowed].vid = vid;
            c->allow[c->allowed++].pid = pid;
        }
        if (n != 9 || (p[9] && p[9] != ',')) ok = false;
        p = strchr(p, ',');
        if (p && !*++p) ok = false;
    }
    return ok;
}

// As a machine is called on a network at home
static bool is_name(const char *s)
{
    size_t n = strspn(s, "abcdefghijklmnopqrstuvwxyz0123456789-");
    return n && n < sizeof(((stick_config_t *)0)->called) && !s[n] && s[0] != '-';
}

bool config_load(stick_config_t *c)
{
    memset(c, 0, sizeof(*c));
    char list[ALLOW_ROOM] = "", led[CABLE_KEPT] = "";
    bool ok = false;
    nvs_handle_t h;
    if (nvs_open("stick", NVS_READONLY, &h) == ESP_OK) {
        size_t n = sizeof(c->key);
        bool name = text(h, "name", c->name, sizeof(c->name)), host = text(h, "host", c->host, sizeof(c->host)),
             ssid = text(h, "ssid", c->ssid, sizeof(c->ssid)),
             key = nvs_get_blob(h, "key", c->key, &n) == ESP_OK && n == sizeof(c->key);
        text(h, "psk", c->psk, sizeof(c->psk));
        text(h, "called", c->called, sizeof(c->called));
        text(h, "allow", list, sizeof(list));
        text(h, "ethernet", c->ethernet, sizeof(c->ethernet));
        text(h, "led", led, sizeof(led));
        if (nvs_get_u16(h, "port", &c->port) != ESP_OK) c->port = 8000;
        nvs_close(h);
        ok = name && host && ssid && key;
        if (!ok) ESP_LOGW(TAG, "missing:%s%s%s%s", name ? "" : " name", key ? "" : " key", host ? "" : " host",
                          ssid ? "" : " Wi-Fi");
    }
    allow_from(c, list);
    if (!c->allowed) allow_from(c, "2457:1002");
    uint32_t ip;
    int bits;
    if (cable_setting(c->ethernet, &ip, &bits) == CABLE_NONSENSE) strcpy(c->ethernet, "off");
    if (!is_name(c->called)) c->called[0] = '\0';
    cable_known(led, &c->led);
    return ok;
}

void config_allowed(const stick_config_t *c, char out[ALLOW_ROOM])
{
    out[0] = '\0';
    for (int i = 0; i < c->allowed; i++)
        snprintf(out + strlen(out), ALLOW_ROOM - strlen(out), "%s%04x:%04x", i ? "," : "", c->allow[i].vid, c->allow[i].pid);
}

static bool keep(const char *key, const char *value)
{
    nvs_handle_t h;
    if (nvs_open("stick", NVS_READWRITE, &h) != ESP_OK) return false;
    bool ok = nvs_set_str(h, key, value) == ESP_OK && nvs_commit(h) == ESP_OK;
    nvs_close(h);
    return ok;
}

bool config_allow(const char *list)
{
    stick_config_t c = {0};
    bool ok = allow_from(&c, list) && keep("allow", list);
    if (ok) ESP_LOGI(TAG, "from the next start it serves %s", list);
    return ok;
}

bool config_ethernet(const char *to)
{
    uint32_t ip;
    int bits;
    bool ok = cable_setting(to, &ip, &bits) != CABLE_NONSENSE && keep("ethernet", to);
    if (ok) ESP_LOGI(TAG, "from the next start its Ethernet is %s", to);
    return ok;
}

bool config_called(const char *name)
{
    bool ok = is_name(name) && keep("called", name);
    if (ok) ESP_LOGI(TAG, "Puck's machine is called %s: that is how it is found, should its address change", name);
    return ok;
}

bool config_led(const cable_known_t *to)
{
    char led[CABLE_KEPT];
    cable_kept(to, led);
    bool ok = keep("led", led);
    ESP_LOGI(TAG, "its Ethernet leads to a %s: %s for the next start", led, ok ? "kept" : "it couldn't be kept");
    return ok;
}
