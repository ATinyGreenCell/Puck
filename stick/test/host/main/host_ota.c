// The boot loader, ESP-IDF's app_update (6.1.1) and the chip's watchdog, as far as main/update.c uses them, on this
// computer. The flash is a folder, STICK_FLASH: slot0 and slot1 hold programs, otadata which of them runs, "ended" how
// the last run did, "core" what a crash left, and "rtc" the memory a restart doesn't clear. A restart is the end of this process, and the test starts it again, as the chip would.
//
// A program is an image as the real ones are, with its description and its SHA-256 in place, around nothing that could
// run: what runs is this process, and it takes its name and its faults from the image (host_is).
#include "host_ota.h"

#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>

#include "esp_app_desc.h"
#include "esp_app_format.h"
#include "esp_chip_info.h"
#include "esp_core_dump.h"
#include "esp_ota_ops.h"
#include "esp_partition.h"
#include "esp_system.h"
#include "psa/crypto.h"
#include "net.h"
#include "restart.h"
#include "usb_dev.h"

#define HEAD (sizeof(esp_image_header_t) + sizeof(esp_image_segment_header_t))
#define SHA 32

static const esp_partition_t SLOTS[2] = {
    {.type = ESP_PARTITION_TYPE_APP, .subtype = ESP_PARTITION_SUBTYPE_APP_OTA_0, .size = 3 << 20, .label = "ota_0"},
    {.type = ESP_PARTITION_TYPE_APP, .subtype = ESP_PARTITION_SUBTYPE_APP_OTA_1, .size = 3 << 20, .label = "ota_1"},
};
static struct { unsigned seq, state; } ota[2];   // (seq 0: an entry never written)
static int running;
static FILE *coming;
static bool began;
static esp_app_desc_t desc = {.version = "0.0.0-host", .project_name = "puck_stick"};
static char faults[64], ended[128];
static restart_memory_t nowhere, *rtc = &nowhere;

static FILE *file(const char *name, const char *mode)
{
    char path[512];
    if (!getenv("STICK_FLASH")) return NULL;
    snprintf(path, sizeof(path), "%s/%s", getenv("STICK_FLASH"), name);
    return fopen(path, mode);
}

static void write_otadata(void)
{
    FILE *f = file("otadata", "w");
    if (!f) return;
    fprintf(f, "%u %u\n%u %u\n", ota[0].seq, ota[0].state, ota[1].seq, ota[1].state);
    fclose(f);
}

static uint8_t *image(int slot, size_t *n)
{
    FILE *f = file(slot ? "slot1" : "slot0", "rb");
    uint8_t *b = f ? malloc(SLOTS[0].size) : NULL;
    *n = b ? fread(b, 1, SLOTS[0].size, f) : 0;
    if (f) fclose(f);
    return b;
}

static bool whole(int slot)          // as esp_image_verify() has it
{
    size_t n, k = 0;
    uint8_t *b = image(slot, &n), sum[SHA];
    bool ok = b && n > HEAD + sizeof(desc) + SHA && b[0] == ESP_IMAGE_HEADER_MAGIC
              && esp_ota_check_image_validity(ESP_PARTITION_TYPE_APP, (esp_image_header_t *)b, NULL) == ESP_OK
              && psa_hash_compute(PSA_ALG_SHA_256, b, n - SHA, sum, SHA, &k) == PSA_SUCCESS && !memcmp(sum, b + n - SHA, SHA);
    free(b);
    return ok;
}

static int active(void)              // the entry the boot loader goes by, or -1
{
    int best = -1;
    for (int i = 0; i < 2; i++)
        if (ota[i].seq && ota[i].state != ESP_OTA_IMG_INVALID && ota[i].state != ESP_OTA_IMG_ABORTED
                && (best < 0 || ota[i].seq > ota[best].seq)) best = i;
    return best;
}

bool host_radio_gone(void)
{
    char path[512];
    if (!getenv("STICK_FLASH")) return false;
    snprintf(path, sizeof(path), "%s/radio", getenv("STICK_FLASH"));
    return unlink(path) == 0;
}

static _Noreturn void end_as(const char *how, int code)
{
    FILE *f = file("ended", "w");
    if (f) {
        fprintf(f, "%s", how);
        fclose(f);
    }
    fflush(stdout);
    _exit(code);
}

static void crashed(int sig)
{
    FILE *f = file("core", "w");
    if (f) fclose(f);
    end_as("crash", 4);
}

void host_boot(void)
{
    if (!getenv("STICK_FLASH")) return;
    signal(SIGABRT, crashed);
    psa_crypto_init();
    FILE *f = file("ended", "r");
    if (f) {
        if (!fgets(ended, sizeof(ended), f)) ended[0] = '\0';
        fclose(f);
        fclose(file("ended", "w"));
    }
    f = file("rtc", "a+");
    if (f && !ftruncate(fileno(f), sizeof(*rtc))) {
        void *at = mmap(NULL, sizeof(*rtc), PROT_READ | PROT_WRITE, MAP_SHARED, fileno(f), 0);
        if (at != MAP_FAILED) rtc = at;
        fclose(f);
    }
    // (After a power cut that memory may hold anything. Here it holds what it did, which is the worst it could.)
    f = file("otadata", "r");
    if (f) {
        if (fscanf(f, "%u %u %u %u", &ota[0].seq, &ota[0].state, &ota[1].seq, &ota[1].state) != 4) memset(ota, 0, sizeof(ota));
        fclose(f);
    }
    for (int i = 0; i < 2; i++)
        if (ota[i].seq && ota[i].state == ESP_OTA_IMG_PENDING_VERIFY) ota[i].state = ESP_OTA_IMG_ABORTED;
    int a = active();
    running = a < 0 ? 0 : (ota[a].seq - 1) % 2;
    if (!whole(running)) running = !running;
    if (!whole(running)) {
        printf("BRICKED: neither slot holds a program\n");
        exit(9);
    }
    if (a < 0) ota[0].seq = running + 1, ota[0].state = ESP_OTA_IMG_VALID;
    else if (ota[a].state == ESP_OTA_IMG_NEW) ota[a].state = ESP_OTA_IMG_PENDING_VERIFY;
    write_otadata();
    size_t n;
    uint8_t *b = image(running, &n);
    memcpy(&desc, b + HEAD, sizeof(desc));
    snprintf(faults, sizeof(faults), "%s", (char *)b + HEAD + sizeof(desc) + 32);     // (behind the board it is for)
    free(b);
    printf("BOOT ota_%d %s\n", running, desc.version);
    if (host_is("dies")) end_as("hang", 4);              // (nobody is there yet to tell of a crash: the watchdog ends it)
}

bool host_is(const char *fault) { return strstr(faults, fault) != NULL; }
int host_well_s(void) { return getenv("STICK_WELL") ? atoi(getenv("STICK_WELL")) : 2; }
volatile restart_memory_t *restart_memory(void) { return rtc; }

const esp_app_desc_t *esp_app_get_description(void) { return &desc; }
const esp_partition_t *esp_ota_get_running_partition(void) { return &SLOTS[running]; }

const esp_partition_t *esp_ota_get_next_update_partition(const esp_partition_t *from)
{
    return getenv("STICK_FLASH") ? &SLOTS[!running] : NULL;
}

static int entry_of(int slot)
{
    for (int i = 0; i < 2; i++)
        if (ota[i].seq && (int)(ota[i].seq - 1) % 2 == slot) return i;
    return -1;
}

bool host_on_trial(void)
{
    int i = entry_of(running);
    return i >= 0 && ota[i].state == ESP_OTA_IMG_PENDING_VERIFY;
}

esp_err_t esp_ota_get_state_partition(const esp_partition_t *p, esp_ota_img_states_t *state)
{
    int i = entry_of(p - SLOTS);
    if (i < 0) return ESP_ERR_NOT_FOUND;
    *state = ota[i].state;
    return ESP_OK;
}

esp_err_t esp_ota_get_partition_description(const esp_partition_t *p, esp_app_desc_t *d)
{
    size_t n;
    uint8_t *b = image(p - SLOTS, &n);
    bool ok = b && n >= HEAD + sizeof(*d);
    if (ok) memcpy(d, b + HEAD, sizeof(*d));
    free(b);
    return !ok ? ESP_ERR_NOT_FOUND : d->magic_word == ESP_APP_DESC_MAGIC_WORD ? ESP_OK : ESP_ERR_NOT_FOUND;
}

const esp_partition_t *esp_ota_get_last_invalid_partition(void)
{
    for (int i = 0; i < 2; i++)
        if (ota[i].seq && (ota[i].state == ESP_OTA_IMG_INVALID || ota[i].state == ESP_OTA_IMG_ABORTED)) {
            int slot = (ota[i].seq - 1) % 2;
            return whole(slot) ? &SLOTS[slot] : NULL;
        }
    return NULL;
}

esp_err_t esp_ota_check_image_validity(esp_partition_type_t type, const esp_image_header_t *h, const esp_app_desc_t *d)
{
    int rev = getenv("STICK_REV") ? atoi(getenv("STICK_REV")) : 302;
    return h->chip_id == ESP_CHIP_ID_ESP32P4 && h->min_chip_rev_full <= rev && h->max_chip_rev_full >= rev
           ? ESP_OK : ESP_ERR_INVALID_VERSION;
}

esp_err_t esp_ota_begin(const esp_partition_t *p, size_t size, esp_ota_handle_t *out)
{
    int i = entry_of(running);
    if (p == &SLOTS[running]) return ESP_ERR_OTA_PARTITION_CONFLICT;
    if (began) return ESP_ERR_INVALID_STATE;
    if (i >= 0 && ota[i].state == ESP_OTA_IMG_PENDING_VERIFY) return ESP_ERR_OTA_ROLLBACK_INVALID_STATE;
    int gone = entry_of(!running);   // (what was in that slot can't be gone back to from here on, whatever comes)
    if (gone >= 0) {
        ota[gone].seq = 0;
        write_otadata();
    }
    coming = file(running ? "slot0" : "slot1", "wb");
    began = true;
    *out = 1;
    return coming ? ESP_OK : ESP_FAIL;
}

esp_err_t esp_ota_write(esp_ota_handle_t h, const void *b, size_t n)
{
    FILE *worn = file("worn", "r");  // (the test's: this flash has had enough)
    if (worn) fclose(worn);
    if (!began) return ESP_ERR_INVALID_ARG;
    if (worn) return ESP_FAIL;
    if (!ftell(coming) && *(const uint8_t *)b != ESP_IMAGE_HEADER_MAGIC) return ESP_ERR_OTA_VALIDATE_FAILED;
    return fwrite(b, 1, n, coming) == n && !fflush(coming) ? ESP_OK : ESP_FAIL;
}

static void over(void)
{
    if (coming) fclose(coming);
    coming = NULL;
    began = false;
}

esp_err_t esp_ota_end(esp_ota_handle_t h)
{
    if (!began) return ESP_ERR_NOT_FOUND;
    over();
    return whole(!running) ? ESP_OK : ESP_ERR_OTA_VALIDATE_FAILED;
}

esp_err_t esp_ota_abort(esp_ota_handle_t h)
{
    if (!began) return ESP_ERR_NOT_FOUND;
    over();
    return ESP_OK;
}

esp_err_t esp_ota_set_boot_partition(const esp_partition_t *p)
{
    int slot = p - SLOTS, a = active(), to = a < 0 ? 0 : !a;
    if (!whole(slot)) return ESP_ERR_OTA_VALIDATE_FAILED;
    unsigned seq = a < 0 ? 1 : ota[a].seq + 1;
    while ((int)(seq - 1) % 2 != slot) seq++;
    ota[to].seq = seq;
    ota[to].state = ESP_OTA_IMG_NEW;
    write_otadata();
    return ESP_OK;
}

esp_err_t esp_ota_mark_app_valid_cancel_rollback(void)
{
    ota[active()].state = ESP_OTA_IMG_VALID;
    write_otadata();
    return ESP_OK;
}

esp_err_t esp_ota_mark_app_invalid_rollback(void)
{
    int a = active(), other = !a;
    if (a < 0 || !ota[other].seq || ota[other].state == ESP_OTA_IMG_INVALID || ota[other].state == ESP_OTA_IMG_ABORTED
            || !whole((ota[other].seq - 1) % 2)) return ESP_ERR_OTA_ROLLBACK_FAILED;
    ota[a].state = ESP_OTA_IMG_INVALID;
    write_otadata();
    return ESP_OK;
}

void esp_chip_info(esp_chip_info_t *out)
{
    *out = (esp_chip_info_t) {.revision = getenv("STICK_REV") ? atoi(getenv("STICK_REV")) : 302};
}

// ---- how it ended: "ended" says, or nothing there, that the power was cut ----

void restart(const char *why)
{
    restart_note(why, false);
    net_bye();
    usb_dev_hold();
    end_as("restart", 3);
}

void restart_as_hung(const char *why)
{
    restart_note(why, true);
    end_as("restart", 3);
}

void restart_in(uint32_t ms)
{
    static timer_t t;
    static bool made;
    struct sigevent e = {.sigev_notify = SIGEV_SIGNAL, .sigev_signo = SIGKILL};
    if (!made && timer_create(CLOCK_MONOTONIC, &e, &t)) return;
    made = true;
    struct itimerspec when = {.it_value = {.tv_sec = ms / 1000, .tv_nsec = ms % 1000 * 1000000L}};
    timer_settime(t, 0, &when, NULL);
    FILE *f = file("ended", "w");    // (it does it without a word, so that is said now)
    if (f) {
        fprintf(f, "%s", ms ? "hang" : "");
        fclose(f);
    }
}

esp_reset_reason_t esp_reset_reason(void)
{
    return !strcmp(ended, "restart") ? ESP_RST_SW : !strcmp(ended, "crash") ? ESP_RST_PANIC
           : !strcmp(ended, "hang") ? ESP_RST_WDT : ESP_RST_POWERON;
}

esp_err_t esp_core_dump_image_check(void)
{
    FILE *f = file("core", "r");
    if (f) fclose(f);
    return f ? ESP_OK : ESP_ERR_NOT_FOUND;
}

esp_err_t esp_core_dump_image_erase(void)
{
    char path[512];
    snprintf(path, sizeof(path), "%s/core", getenv("STICK_FLASH"));
    return remove(path) ? ESP_FAIL : ESP_OK;
}

esp_err_t esp_core_dump_get_summary(esp_core_dump_summary_t *s)
{
    *s = (esp_core_dump_summary_t) {.exc_task = "a\"b\\c\n", .exc_pc = 0x4000abcd,      // (as a broken stack might leave it)
                                    .ex_info = {.ra = 0x40001234, .mcause = 5}, .app_elf_sha256 = "0123456789abcdef"};
    return ESP_OK;
}
