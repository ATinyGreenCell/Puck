#pragma once
#include <stdint.h>

#include "esp_err.h"
typedef struct {
    char exc_task[16];
    uint32_t exc_pc;
    struct { uint32_t ra, mcause; } ex_info;
    uint8_t app_elf_sha256[17];
} esp_core_dump_summary_t;
esp_err_t esp_core_dump_image_check(void);
esp_err_t esp_core_dump_get_summary(esp_core_dump_summary_t *summary);
esp_err_t esp_core_dump_image_erase(void);
