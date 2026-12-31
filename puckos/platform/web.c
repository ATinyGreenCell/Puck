// PuckOS in a browser: the same program, on a block that isn't there. web/index.html gives it time, fingers and a screen.
#include "../src/os.h"
#include "../src/own.h"

#include <string.h>

#define OUT(name) __attribute__((export_name(#name))) name

static pk_os os;
static pk_memory disk;
static pk_sim_block block;
static pk_own own;
static uint32_t px[PK_SCREEN_W * PK_SCREEN_H];
static uint8_t shown[PK_SCREEN_W * PK_SCREEN_H * 4], room[PK_PROTOCOL_TEXT + PK_RECORD_TEXT];
static double now, owed;

void OUT(web_begin)(void) { pk_memory_begin(&disk); }

void OUT(web_power)(double clock)            // it is switched on, or the power is back
{
    now = clock;
    owed = 0;
    if (!block.b.tick) pk_sim_block_begin(&block, &PK_SIMPLIAMP, 23);
    pk_own_begin(&own, &PK_SIMPLIAMP, &block.b);
    pk_os_begin(&os, &PK_SIMPLIAMP, &disk.f, &own.d, px, now);
}

void OUT(web_dark)(double seconds)           // no power for so long: the block goes to where the room is
{
    pk_want off = { 0 };
    pk_feel f;
    for (double s = 0; s < seconds && s < 7200; s += 1) pk_thermal_tick(&block.t, 1, &off, &f);
}

int OUT(web_frame)(float dt, double passed)  // passed: seconds on the instrument's clock. Gives how many rectangles changed
{
    owed += passed;
    for (int i = 0; owed >= 0.1 && i < 30000; i++) { owed -= 0.1; now += 0.1; pk_os_tick(&os, 0.1f, now); }
    pk_os_no_finger(&os, now);               // (where a finger lands, the browser knows: there is nothing to set)
    int n = pk_ui_draw(&os.ui, dt);
    for (int i = 0; i < n; i++) {
        pk_rect r = os.ui.g.changed[i];
        for (int y = r.y; y < r.y + r.h; y++)
            for (int x = r.x; x < r.x + r.w; x++) {
                uint32_t c = px[y * PK_SCREEN_W + x];
                uint8_t *to = shown + (y * PK_SCREEN_W + x) * 4;
                to[0] = (uint8_t)(c >> 16); to[1] = (uint8_t)(c >> 8); to[2] = (uint8_t)c; to[3] = 255;
            }
    }
    return n;
}

const pk_rect *OUT(web_rects)(void) { return os.ui.g.changed; }
const uint8_t *OUT(web_shown)(void) { return shown; }
void OUT(web_touch)(int down, int x, int y) { pk_ui_touch(&os.ui, down != 0, x, y); }
void OUT(web_key)(void) { pk_ui_key(&os.ui, (const char *)room); }             // its name is in web_room()
int OUT(web_sound)(void) { return os.set.sound ? pk_os_sound(&os) * 4 + os.set.sound : (pk_os_sound(&os), 0); }
int OUT(web_state)(void) { return os.m.state; }
double OUT(web_clock)(void) { return now + owed; }
float OUT(web_light)(void) { return os.ui.dim ? 0.3f : pk_clamp(0.3f + 0.9f * (float)os.set.bright / 100, 0, 1); }

void OUT(web_break)(int what, int where)
{
    block.t.broken = (pk_breakage)what;
    block.t.where = where;
    if (what == PK_WHOLE) block.t.fuse_gone = false;
}

// What is kept goes in and out as files, so that the page can keep it for the next time
uint8_t *OUT(web_room)(void) { return room; }
int OUT(web_written)(void) { return disk.written; }
int OUT(web_files)(void) { return PK_MEMORY_FILES; }
const char *OUT(web_file_name)(int i) { return disk.file[i].data ? disk.file[i].name : ""; }
const char *OUT(web_file_data)(int i) { return disk.file[i].data ? disk.file[i].data : ""; }
int OUT(web_put)(int n)                      // web_room(): the name, a 0, and n bytes
{
    const char *name = (const char *)room;
    size_t k = strlen(name) + 1;
    return k + (size_t)n < sizeof room && disk.f.write(&disk.f, name, name + k, (size_t)n);
}
