// The board's Ethernet chip, as main/wire.c knows it: main/chip.c plays it
#pragma once
#include "esp_eth_mac.h"
typedef struct { int nothing; } eth_esp32_emac_config_t;
#define ETH_ESP32_EMAC_DEFAULT_CONFIG() {0}
esp_eth_mac_t *esp_eth_mac_new_esp32(const eth_esp32_emac_config_t *pins, const eth_mac_config_t *config);
