// Reading what Puck asks: a message's JSON, whose parts may be missing or be anything.
#pragma once
#include <stdbool.h>
#include <stdint.h>
#include <string.h>

#include "cJSON.h"
#include "mbedtls/base64.h"

#define TIMEOUT_MAX_MS 60000

static inline int number(const cJSON *o, const char *name, int otherwise)
{
    const cJSON *v = cJSON_GetObjectItemCaseSensitive(o, name);
    return cJSON_IsNumber(v) ? v->valueint : otherwise;
}

static inline const char *string(const cJSON *o, const char *name)
{
    const cJSON *v = cJSON_GetObjectItemCaseSensitive(o, name);
    return cJSON_IsString(v) && v->valuestring ? v->valuestring : "";
}

static inline bool decode(const char *b64, uint8_t *to, size_t room, size_t *n)
{
    size_t len = strlen(b64);
    return len && !mbedtls_base64_decode(to, room, n, (const unsigned char *)b64, len);
}

static inline int timeout_ms(const cJSON *o)
{
    int ms = number(o, "timeout_ms", 1000);
    return ms < 1 ? 1 : ms > TIMEOUT_MAX_MS ? TIMEOUT_MAX_MS : ms;
}
