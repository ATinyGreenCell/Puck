// esp_timer, which ESP-IDF doesn't have for this computer: as much of it as its Ethernet driver uses
#include <stdlib.h>
#include <time.h>

#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"
#include "freertos/task.h"

struct esp_timer {
    esp_timer_create_args_t is;
    int64_t every, next;
    volatile bool on;
    struct esp_timer *after;
};
static struct esp_timer *volatile first;
static SemaphoreHandle_t busy;

int64_t esp_timer_get_time(void)
{
    static int64_t began;
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    int64_t us = t.tv_sec * 1000000LL + t.tv_nsec / 1000;
    if (!began) began = us;
    return us - began;
}

static void run(void *arg)
{
    for (;;) {
        vTaskDelay(pdMS_TO_TICKS(10));
        for (struct esp_timer *t = first; t; t = t->after) {
            xSemaphoreTake(busy, portMAX_DELAY);
            if (t->on && esp_timer_get_time() >= t->next) {
                t->next = esp_timer_get_time() + t->every;
                t->is.callback(t->is.arg);
            }
            xSemaphoreGive(busy);
        }
    }
}

esp_err_t esp_timer_create(const esp_timer_create_args_t *is, esp_timer_handle_t *out)
{
    if (!busy) {
        busy = xSemaphoreCreateMutex();
        xTaskCreate(run, "esp_timer", 32768, NULL, 22, NULL);
    }
    struct esp_timer *t = calloc(1, sizeof(*t));
    t->is = *is;
    t->after = first;
    first = *out = t;
    return ESP_OK;
}

esp_err_t esp_timer_start_periodic(esp_timer_handle_t t, uint64_t us)
{
    t->every = us;
    t->next = esp_timer_get_time() + us;
    t->on = true;
    return ESP_OK;
}

esp_err_t esp_timer_stop_blocking(esp_timer_handle_t t, uint32_t ticks)
{
    xSemaphoreTake(busy, portMAX_DELAY);
    t->on = false;
    xSemaphoreGive(busy);
    return ESP_OK;
}

esp_err_t esp_timer_delete(esp_timer_handle_t t)
{
    return esp_timer_stop_blocking(t, 0);
}
