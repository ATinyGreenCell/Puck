#pragma once
#include <stdint.h>
#include "sdkconfig.h"
#undef CONFIG_IDF_TARGET
#define CONFIG_IDF_TARGET "esp32p4"  // (what the stick says it is, and the programs for it)
typedef struct { uint16_t revision; } esp_chip_info_t;
void esp_chip_info(esp_chip_info_t *out_info);
