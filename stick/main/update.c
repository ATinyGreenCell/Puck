#include "update.h"

#include <inttypes.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "esp_app_desc.h"
#include "esp_app_format.h"
#include "esp_chip_info.h"
#include "esp_core_dump.h"
#include "esp_log.h"
#include "esp_ota_ops.h"
#include "esp_partition.h"
#include "esp_system.h"
#include "esp_timer.h"
#include "psa/crypto.h"
#include "restart.h"

static const char *TAG = "update";

#ifndef TRIAL_S
#define TRIAL_S 300              // for Puck to keep it. It takes one that works a minute and a half
#define TRIAL_HARD_S 390         // by the chip's watchdog, whatever has become of the rest
#endif
#ifndef WELL_S
#define WELL_S 600               // up this long, it can start
#endif
#define TIMES 3                  // it may crash or hang before that, in a row
#define ROW 0x50756c00u          // in front of how many times it has, in restart_memory(): the rest there is ours too.
                                 // (Another number for each layout of it: 1.1.0's was 0x50756b00, the count and no more)
#define HEAD (sizeof(esp_image_header_t) + sizeof(esp_image_segment_header_t))   // then comes the program's description
#define BUILD 8                  // bytes of its ELF file's SHA-256: enough to tell one build from another

// The type of board it is for, right behind ESP-IDF's own description: Puck reads it there as well (stickware.py)
typedef struct {
    uint32_t magic;
    char board[28];
} board_desc_t;
#define BOARD_MAGIC 0x64426b50u  // "PkBd"
#define FIRST_BOARD "p4-nano"    // of one that doesn't say: it is from before there was another
_Static_assert(sizeof(CONFIG_STICK_BOARD) <= sizeof(((board_desc_t *)0)->board), "a board's type has 27 characters at most");
const __attribute__((section(".rodata_custom_desc"))) board_desc_t custom_app_desc = {BOARD_MAGIC, CONFIG_STICK_BOARD};

static struct {
    const esp_partition_t *slot; // where it goes. NULL: none is on its way
    esp_ota_handle_t to;
    size_t size, got;
    uint8_t sha256[32];
    psa_hash_operation_t sum;
} U;
static volatile bool trial;
static int64_t since, give_up;   // when it started, and when it goes if Puck hasn't kept it by then (us)
static char not_kept[2 * BUILD + 1];      // the program that made way for this one, if it is still in the other slot
static char crash[120];          // where the last one to run was when it crashed
static char why[96];             // or why it restarted by itself
static char ran[2 * BUILD + 1];  // which program that was, where the power stayed on in between. (It needn't be not_kept, long
                                 // after that one made way: Puck held against a new program what the old one did later)
static bool another;             // not this one, then: what it did isn't this one's to answer for
static const char *started;

static void build_of(const esp_app_desc_t *d, char out[2 * BUILD + 1])
{
    for (int i = 0; i < BUILD; i++) snprintf(out + 2 * i, 3, "%02x", d->app_elf_sha256[i]);
}

// What a crash left in flash: read once, by the program that starts after it
static void look_at_crash(void)
{
    if (esp_core_dump_image_check() != ESP_OK) return;
    esp_core_dump_summary_t *s = malloc(sizeof(*s));
    if (s && esp_core_dump_get_summary(s) == ESP_OK) {
        snprintf(crash, sizeof(crash), "%.15s at 0x%08" PRIx32 " from 0x%08" PRIx32 ", cause %" PRIu32 ", build %.16s",
                 s->exc_task, s->exc_pc, s->ex_info.ra, s->ex_info.mcause, (const char *)s->app_elf_sha256);
        for (char *p = crash; *p; p++)
            if (*p < ' ' || *p > '~' || *p == '"' || *p == '\\') *p = '?';      // (it goes into JSON as it is)
        ESP_LOGW(TAG, "it crashed before this: %s", crash);
    }
    free(s);
    esp_core_dump_image_erase();
}

// Whose this memory is from now on
static void note_ran(const esp_app_desc_t *d)
{
    char build[sizeof(ran)];
    build_of(d, build);
    for (size_t n = 0; n < sizeof(build); n++) restart_memory()->ran[n] = build[n];
}

// Written before a restart of ours, and read by the program that starts after it
void restart_note(const char *text, bool hung)
{
    volatile restart_memory_t *m = restart_memory();
    size_t n = 0;
    for (; text && text[n] && n < sizeof(m->why) - 1; n++) m->why[n] = text[n];
    m->why[n] = '\0';
    m->hung = hung ? HUNG : 0;
}

static void look_at_note(void)
{
    volatile restart_memory_t *m = restart_memory();
    bool ours = (m->row & ~0xffu) == ROW, hung = ours && m->hung == HUNG;
    for (size_t n = 0; ours && n < sizeof(why) - 1 && (why[n] = m->why[n]); n++)
        if (why[n] < ' ' || why[n] > '~' || why[n] == '"' || why[n] == '\\') why[n] = '?';
    restart_note(NULL, false);
    // (Power that came back finds what was there before it went, sometimes; and one the chip's watchdog had to finish was
    // a restart all the same.)
    if (strcmp(started, "restart") && strcmp(started, "hang")) why[0] = '\0';
    else if (why[0]) started = hung ? "hang" : "restart";
    bool stayed = ours && (!strcmp(started, "restart") || !strcmp(started, "hang") || !strcmp(started, "crash"));
    _Static_assert(sizeof(m->ran) == sizeof(ran), "a build is as long there as here");
    for (size_t n = 0; stayed && n < sizeof(ran) - 1; n++) ran[n] = m->ran[n];
    if (strspn(ran, "0123456789abcdef") != sizeof(ran) - 1) ran[0] = '\0';      // (one from before 1.5.0 leaves nothing there)
    note_ran(esp_app_get_description());
    char own[sizeof(ran)];
    build_of(esp_app_get_description(), own);
    another = ran[0] && strcmp(ran, own);
}

static const char *how_it_started(void)
{
    switch (esp_reset_reason()) {
    case ESP_RST_POWERON: return "power";
    case ESP_RST_SW: return "restart";
    case ESP_RST_PANIC:
    case ESP_RST_CPU_LOCKUP: return "crash";
    case ESP_RST_INT_WDT:
    case ESP_RST_TASK_WDT:
    case ESP_RST_WDT: return "hang";
    case ESP_RST_BROWNOUT:
    case ESP_RST_PWR_GLITCH: return "low power";
    default: return "other";
    }
}

// How many times in a row it has crashed or hung before it was up for long
static int in_a_row(void)
{
    uint32_t row = restart_memory()->row;
    bool again = !another && (!strcmp(started, "crash") || !strcmp(started, "hang"));
    row = !again ? ROW : (row & ~0xffu) == ROW && (row & 0xff) < 0xff ? row + 1 : ROW + 1;
    restart_memory()->row = row;
    return row & 0xff;
}

void update_boot(void)
{
    esp_ota_img_states_t state;
    started = how_it_started();
    look_at_note();
    int row = in_a_row();
    since = esp_timer_get_time();
    if (why[0]) ESP_LOGW(TAG, "it restarted before this: %s", why);
    if (esp_ota_get_state_partition(esp_ota_get_running_partition(), &state) == ESP_OK
            && state == ESP_OTA_IMG_PENDING_VERIFY) {
        trial = true;
        give_up = since + TRIAL_S * 1000000LL;
        restart_in(TRIAL_HARD_S * 1000);
        ESP_LOGW(TAG, "this program is on trial: Puck has %d s to keep it", TRIAL_S);
    } else if (row >= TIMES && esp_ota_mark_app_invalid_rollback() == ESP_OK) {
        // One that was kept, and can't start any more (with another machine plugged in, it may be), would never get as
        // far as Puck to be replaced. (Where there is none before it, or that one was no better, it goes on trying.)
        ESP_LOGE(TAG, "this program crashed or hung %d times in a row: back to the one before it", row);
        char text[sizeof(why)];
        snprintf(text, sizeof(text), "the program before crashed or hung %d times in a row%s%.30s", row, why[0] ? ": " : "", why);
        restart(text);
    }
    esp_app_desc_t d;
    const esp_partition_t *other = esp_ota_get_last_invalid_partition();
    if (other && esp_ota_get_partition_description(other, &d) == ESP_OK) {
        build_of(&d, not_kept);
        ESP_LOGW(TAG, "%s (%s) wasn't kept", d.version, not_kept);
    }
    look_at_crash();
}

void update_watch(void)
{
    if (esp_timer_get_time() - since > WELL_S * 1000000LL) restart_memory()->row = ROW;
    if (!trial || esp_timer_get_time() < give_up) return;
    ESP_LOGE(TAG, "Puck hasn't kept this program: back to the one before it");
    restart("it didn't get through to Puck for long enough");      // (the boot loader starts one on trial once)
}

void update_about(char *out, size_t room)
{
    const esp_app_desc_t *d = esp_app_get_description();
    const esp_partition_t *other = esp_ota_get_next_update_partition(NULL);
    esp_chip_info_t chip;
    char build[2 * BUILD + 1];
    esp_chip_info(&chip);
    build_of(d, build);
    snprintf(out, room, "\"fw\":\"%s\",\"build\":\"%s\",\"chip\":\"%s\",\"rev\":%u,\"board\":\"%s\",\"room\":%" PRIu32
             ",\"trial\":%s,\"started\":\"%s\",\"why\":\"%s\",\"ran\":\"%s\",\"not_kept\":\"%s\",\"crash\":\"%s\"",
             d->version, build, CONFIG_IDF_TARGET, chip.revision, CONFIG_STICK_BOARD, other ? other->size : 0,
             trial ? "true" : "false", started, why, ran, not_kept, crash);
}

void update_drop(void)
{
    if (!U.slot) return;
    ESP_LOGW(TAG, "the new program is dropped, %u bytes in", (unsigned)U.got);
    esp_ota_abort(U.to);
    psa_hash_abort(&U.sum);
    U.slot = NULL;
}

static const char *failed(const char *what, esp_err_t e)
{
    static char why[96];
    snprintf(why, sizeof(why), "%s (%s)", what, esp_err_to_name(e));
    ESP_LOGE(TAG, "%s", why);
    update_drop();
    return why;
}

static const char *no(const char *why)
{
    ESP_LOGW(TAG, "%s", why);
    update_drop();
    return why;
}

const char *update_begin(size_t size, const uint8_t sha256[32])
{
    update_drop();
    if (trial) return no("the program it runs is on trial itself");
    const esp_partition_t *slot = esp_ota_get_next_update_partition(NULL);
    if (!slot || size < HEAD + sizeof(esp_app_desc_t) || size > slot->size) return no("a program of that size doesn't fit");
    not_kept[0] = '\0';          // (it is being written over)
    esp_err_t e = esp_ota_begin(slot, OTA_WITH_SEQUENTIAL_WRITES, &U.to);
    if (e != ESP_OK) return failed("there is no writing it", e);
    U.slot = slot;
    U.size = size;
    U.got = 0;
    memcpy(U.sha256, sha256, sizeof(U.sha256));
    U.sum = psa_hash_operation_init();
    if (psa_hash_setup(&U.sum, PSA_ALG_SHA_256) != PSA_SUCCESS) return no("it can't be checked");
    ESP_LOGI(TAG, "a new program is coming: %u bytes, into %s", (unsigned)size, slot->label);
    return NULL;
}

// By its first part: is it this program, for this chip and this board?
static const char *fits(const uint8_t *b, size_t n)
{
    esp_image_header_t h;
    esp_app_desc_t d;
    board_desc_t to;
    if (n < HEAD + sizeof(d) + sizeof(to)) return "a first part too short to say what it is";
    memcpy(&h, b, sizeof(h));
    memcpy(&d, b + HEAD, sizeof(d));
    memcpy(&to, b + HEAD + sizeof(d), sizeof(to));
    if (h.magic != ESP_IMAGE_HEADER_MAGIC || d.magic_word != ESP_APP_DESC_MAGIC_WORD
            || strncmp(d.project_name, esp_app_get_description()->project_name, sizeof(d.project_name)))
        return "that isn't a stick's program";
    if (esp_ota_check_image_validity(ESP_PARTITION_TYPE_APP, &h, &d) != ESP_OK) return "that program is for another chip";
    if (strncmp(to.magic == BOARD_MAGIC ? to.board : FIRST_BOARD, CONFIG_STICK_BOARD, sizeof(to.board)))
        return "that program is for another type of board";
    return NULL;
}

const char *update_part(size_t at, const uint8_t *b, size_t n)
{
    if (!U.slot) return no("no program is on its way");
    if (at != U.got || !n || n > U.size - U.got) return no("a part that doesn't follow the one before");
    const char *why = at ? NULL : fits(b, n);
    if (why) return no(why);
    esp_err_t e = esp_ota_write(U.to, b, n);
    if (e != ESP_OK) return failed("it couldn't be written", e);
    if (psa_hash_update(&U.sum, b, n) != PSA_SUCCESS) return no("it can't be checked");
    U.got += n;
    return NULL;
}

const char *update_install(void)
{
    uint8_t sum[32];
    size_t n = 0;
    if (!U.slot) return no("no program is on its way");
    if (U.got != U.size) return no("it isn't all here");
    if (psa_hash_finish(&U.sum, sum, sizeof(sum), &n) != PSA_SUCCESS || n != sizeof(sum)
            || memcmp(sum, U.sha256, sizeof(sum))) return no("what came isn't what was sent");
    const esp_partition_t *slot = U.slot;
    U.slot = NULL;               // (esp_ota_end lets go of it, whatever it finds)
    esp_err_t e = esp_ota_end(U.to);
    if (e == ESP_OK) e = esp_ota_set_boot_partition(slot);
    if (e != ESP_OK) return failed("it doesn't check out", e);
    // It may go wrong before it can say that it was here. (The first one to do that on a real board, at its first instruction,
    // was taken for a power cut and sent again and again; and the program before it took the blame: its Ethernet stayed off.)
    esp_app_desc_t d;
    if (esp_ota_get_partition_description(slot, &d) == ESP_OK) note_ran(&d);
    ESP_LOGI(TAG, "the new program is in %s: restarting into it", slot->label);
    return NULL;
}

const char *update_keep(void)
{
    if (!trial) return NULL;
    esp_err_t e = esp_ota_mark_app_valid_cancel_rollback();
    if (e != ESP_OK) return failed("it can't be kept", e);
    trial = false;
    restart_in(0);
    ESP_LOGI(TAG, "Puck keeps this program");
    return NULL;
}

const char *update_back(void)
{
    update_drop();
    esp_err_t e = esp_ota_mark_app_invalid_rollback();
    if (e == ESP_ERR_OTA_ROLLBACK_FAILED) return no("there is no program before this one to go back to");
    if (e != ESP_OK) return failed("it can't go back", e);
    ESP_LOGW(TAG, "back to the program before this one");
    return NULL;
}
