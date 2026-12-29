// The stick's settings as config.c reads them: what tools/puck-stick would have written over the cable, from the
// environment, and what has been changed since, from the flash's folder.
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "nvs_flash.h"

static bool changed(const char *key, char out[256], const char *mode)
{
    char path[512];
    if (!getenv("STICK_FLASH")) return false;
    snprintf(path, sizeof(path), "%s/nvs-%s", getenv("STICK_FLASH"), key);
    FILE *f = fopen(path, mode);
    bool ok = f && (mode[0] == 'r' ? fgets(out, 256, f) != NULL : fputs(out, f) >= 0);
    if (f) fclose(f);
    return ok;
}

esp_err_t nvs_open(const char *space, nvs_open_mode_t mode, nvs_handle_t *h)
{
    *h = 1;
    return strcmp(space, "stick") ? ESP_ERR_NVS_NOT_FOUND : ESP_OK;
}

void nvs_close(nvs_handle_t h) {}
esp_err_t nvs_commit(nvs_handle_t h) { return ESP_OK; }

esp_err_t nvs_get_str(nvs_handle_t h, const char *key, char *out, size_t *n)
{
    // (STICK_PUCK: where it was told that Puck is)
    const char *const SET[][2] = {{"host", getenv("STICK_PUCK") ? getenv("STICK_PUCK") : "127.0.0.1"}, {"ssid", "home"},
                                  {"psk", "not a secret"}};
    char text[256];
    const char *v = changed(key, text, "r") ? text : !strcmp(key, "name") ? getenv("STICK_NAME")
                    : !strcmp(key, "allow") ? getenv("STICK_ALLOW") : !strcmp(key, "ethernet") ? getenv("STICK_ETHERNET") : NULL;
    for (size_t i = 0; i < sizeof(SET) / sizeof(SET[0]); i++)
        if (!strcmp(key, SET[i][0])) v = SET[i][1];
    if (!v) return ESP_ERR_NVS_NOT_FOUND;
    if (strlen(v) >= *n) return ESP_ERR_NVS_INVALID_LENGTH;
    *n = strlen(strcpy(out, v)) + 1;
    return ESP_OK;
}

esp_err_t nvs_set_str(nvs_handle_t h, const char *key, const char *value)
{
    char text[256];
    snprintf(text, sizeof(text), "%s", value);
    return changed(key, text, "w") ? ESP_OK : ESP_FAIL;
}

esp_err_t nvs_get_blob(nvs_handle_t h, const char *key, void *out, size_t *n)
{
    for (size_t i = 0; i < *n; i++)
        if (strcmp(key, "key") || sscanf(getenv("STICK_KEY") + 2 * i, "%2hhx", (uint8_t *)out + i) != 1) return ESP_FAIL;
    return ESP_OK;
}

esp_err_t nvs_get_u16(nvs_handle_t h, const char *key, uint16_t *out)
{
    *out = atoi(getenv("STICK_PORT"));
    return ESP_OK;
}
