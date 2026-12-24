#include "restart.h"

#include "esp_attr.h"
#include "esp_clk_tree.h"
#include "esp_cpu.h"
#include "esp_rom_sys.h"
#include "esp_system.h"
#include "hal/wdt_hal.h"
#include "net.h"
#include "riscv/rv_utils.h"
#include "soc/cache_reg.h"
#include "soc/rtc.h"
#include "usb_dev.h"

#define SURELY_MS 15000

void restart_in(uint32_t ms)
{
    uint32_t hz = 0;             // of its clock, as measured: it is a sixth slower than it should be (2026-12-23)
    esp_clk_tree_src_get_freq_hz(SOC_MOD_CLK_RTC_SLOW, ESP_CLK_TREE_SRC_FREQ_PRECISION_CACHED, &hz);
    if (!hz) hz = rtc_clk_slow_freq_get_hz();
    wdt_hal_context_t w = RWDT_HAL_CONTEXT_DEFAULT();
    wdt_hal_write_protect_disable(&w);
    wdt_hal_disable(&w);
    if (ms) {
        wdt_hal_init(&w, WDT_RWDT, 0, false);
        wdt_hal_write_protect_disable(&w);
        wdt_hal_config_stage(&w, WDT_STAGE0, (uint32_t)((uint64_t)ms * hz / 1000), WDT_STAGE_ACTION_RESET_RTC);
        wdt_hal_enable(&w);
    }
    wdt_hal_write_protect_enable(&w);
}

volatile restart_memory_t *restart_memory(void)
{
    static RTC_NOINIT_ATTR restart_memory_t kept;
    return &kept;
}

// ESP-IDF resets the other core wherever it is, and turns the cache off next. With that core cut off in the middle of
// work on the cache, this one crashes there instead of restarting: 22 times in 448, the other core kept busy (ESP-IDF
// 6.1.1, chip v3.2, 2026-12-23). So the other is stopped first, and what it had begun runs out. ESP-IDF's master has a
// fix like it: this can go with the release that does. (CMakeLists.txt puts it in front of ESP-IDF's own, for every way
// of restarting.)
#define AT_WORK (CACHE_INVALIDATE_ENA | CACHE_CLEAN_ENA | CACHE_WRITEBACK_ENA | CACHE_WRITEBACK_INVALIDATE_ENA)

void __real_esp_restart_noos(void) __attribute__((noreturn));
void __wrap_esp_restart_noos(void) __attribute__((noreturn));

void IRAM_ATTR __wrap_esp_restart_noos(void)
{
    rv_utils_intr_global_disable();
    esp_cpu_stall(!esp_cpu_get_core_id());
    esp_rom_delay_us(100);
    for (int i = 0; i < 1000 && (REG_READ(CACHE_SYNC_CTRL_REG) & AT_WORK); i++) esp_rom_delay_us(10);
    __real_esp_restart_noos();
}

static void __attribute__((noreturn)) again(const char *why, bool hung)
{
    restart_note(why, hung);
    restart_in(SURELY_MS);
    if (!hung) {
        net_bye();               // (some seconds, at most. The lamp's guard is at work until they are over)
        usb_dev_hold();
    }
    // esp_restart() asks the radio to stop first, and a radio that doesn't answer can be why we are here
    restart_in(SURELY_MS);
    esp_restart();
}

void restart(const char *why) { again(why, false); }
void restart_as_hung(const char *why) { again(why, true); }
