// A whole instrument on the bench, and a finger for it: "tap Protocols", "hold Stop". For the tests, and for pictures.
#pragma once

#include "../src/os.h"
#include "../src/own.h"
#include "../src/png.h"
#include "../src/scpi.h"
#include "pretend.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct {
    pk_os os;
    pk_memory disk;
    pk_sim_block block;                                    // either PuckOS's own engine on such a block,
    pk_own own;
    bool beside;                                           // or the controller that the instrument came with
    pretend it;
    pre_wire eyes, hand;
    pk_scpi scpi;
    uint32_t px[PK_SCREEN_W * PK_SCREEN_H];
    double now;
    double owed;
} hands;

static inline void hands_power(hands *h)
{
    pk_own_begin(&h->own, h->own.its, &h->block.b);
    h->eyes = pre_wire_of(&h->it);
    h->hand = pre_wire_of(&h->it);
    pk_scpi_begin(&h->scpi, h->own.its, &h->eyes.w, &h->hand.w, "");
    h->scpi.d.up = h->it.up;
    pk_os_begin(&h->os, h->own.its, &h->disk.f, h->beside ? &h->scpi.d : &h->own.d, h->px, h->now);
}

static inline hands *hands_new(const pk_profile *its, double now)
{
    hands *h = calloc(1, sizeof *h);
    pk_memory_begin(&h->disk);
    pk_sim_block_begin(&h->block, its, 23);
    h->own.its = its;
    h->now = now;
    pre_start(&h->it, 5);
    hands_power(h);
    return h;
}

static inline hands *hands_beside(double now)
{
    hands *h = hands_new(&PK_SIMPLIAMP, now);
    h->beside = true;
    hands_power(h);
    return h;
}

static inline void hands_free(hands *h)
{
    for (int i = 0; i < PK_MEMORY_FILES; i++) free(h->disk.file[i].data);
    free(h);
}

static inline void hands_tick(hands *h)
{
    h->now += 0.1;
    if (h->beside) pre_tick(&h->it, 0.1);
    pk_os_tick(&h->os, 0.1f, h->now);
    pk_os_puck(&h->os, 0.1f);
}

static inline void frame(hands *h, float dt)               // as the platform does it
{
    h->owed += dt;
    while (h->owed >= 0.1) { h->owed -= 0.1; hands_tick(h); }
    pk_ui_draw(&h->os.ui, dt);
}

static inline void rest(hands *h, double seconds) { for (double s = 0; s < seconds; s += 0.05) frame(h, 0.05f); }

static inline void pass(hands *h, double seconds)          // time goes by, and nobody looks
{
    for (double s = 0; s < seconds; s += 0.1) hands_tick(h);
    rest(h, 0.2);
}

static inline void dark(hands *h, double seconds)          // without power: the block goes to where the room is
{
    pk_want off = { 0 };
    pk_feel f;
    for (double s = 0; s < seconds && s < 4000; s += 1) pk_thermal_tick(&h->block.t, 1, &off, &f);
    pre_power_cut(&h->it);
    h->now += seconds;
}

static inline bool press(hands *h, const char *words, double seconds)
{
    const pk_spot *s = pk_ui_find(&h->os.ui, words);
    if (!s || s->off) return false;
    rest(h, 0.36);                                         // PuckOS ignores a touch for 0.35 s after the page changes: let it settle, then land
    s = pk_ui_find(&h->os.ui, words);                      // (the spots were redrawn; find it again)
    if (!s || s->off) return false;
    pk_rect c = s->at;
    int x0 = c.x < 0 ? 0 : c.x, x1 = c.x + c.w > PK_SCREEN_W ? PK_SCREEN_W : c.x + c.w;            // (it may stick out)
    int y0 = c.y < 0 ? 0 : c.y, y1 = c.y + c.h > PK_SCREEN_H ? PK_SCREEN_H : c.y + c.h;
    pk_ui_touch(&h->os.ui, true, (x0 + x1) / 2, (y0 + y1) / 2);
    rest(h, seconds);
    pk_ui_touch(&h->os.ui, false, 0, 0);
    frame(h, 0.02f); frame(h, 0.02f);
    return true;
}

static inline bool tap(hands *h, const char *words) { return press(h, words, 0.06); }
static inline bool hold(hands *h, const char *words) { return press(h, words, 0.9); }

static inline bool keys(hands *h, const char *words)       // on the pad that is open, letter by letter
{
    for (const char *c = words; *c; c++) {
        char k[8] = { *c };
        if (*c == ' ') strcpy(k, "space");
        if (!tap(h, k)) {
            if (*c >= 'A' && *c <= 'Z') tap(h, "Abc");
            else if (*c >= 'a' && *c <= 'z') { if (!tap(h, "letters")) tap(h, "abc"); }
            else tap(h, "-_+/");
            if (!tap(h, k)) { fprintf(stderr, "no key %s\n", k); return false; }
        }
    }
    return true;
}

static inline bool picture(hands *h, const char *file)
{
    uint8_t *png = malloc(pk_png_size(PK_SCREEN_W, PK_SCREEN_H));
    size_t n = pk_png(h->px, PK_SCREEN_W, PK_SCREEN_H, png);
    FILE *f = fopen(file, "wb");
    bool good = f && fwrite(png, 1, n, f) == n;
    if (f) fclose(f);
    free(png);
    return good;
}
