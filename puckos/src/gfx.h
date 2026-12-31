// Drawing, with nothing but a piece of memory to draw into: glowing dots, soft boxes, words. 0x00RRGGBB.
//
// Each frame, the screens (ui.c) say everything that is on them, from nothing. What they say is kept as a list; the
// screen is a grid of cells, each with a sum over all that touches it, and only the cells whose sum has changed since
// the last frame are drawn again. So a screen on which nothing moves costs next to nothing, on a slow processor too.
#pragma once

#include "pk.h"

typedef struct { int16_t x, y, w, h; } pk_rect;

typedef enum { PK_TINY, PK_SMALL, PK_BODY, PK_BOLD, PK_TITLE, PK_BIG, PK_HUGE, PK_FONTS } pk_font;
typedef enum { PK_LEFT, PK_CENTRE, PK_RIGHT } pk_side;

#define PK_CELL 40
#define PK_CELLS_X 32            // up to 1280 x 960
#define PK_CELLS_Y 24
#define PK_SAID_MOST (256 * 1024)

typedef struct {
    uint32_t *px;
    int w, h;
    pk_rect clip;
    uint8_t *said;               // the list: PK_SAID_MOST bytes
    size_t said_n;
    bool too_much;               // it didn't all fit
    uint32_t sums[2][PK_CELLS_X * PK_CELLS_Y];
    int now;
    bool all;                    // draw everything, whatever the sums say
    bool dry;                    // draw nothing: for a test that only wants to know what would be there
    pk_rect changed[PK_CELLS_Y * 8];
    int changed_n;
} pk_gfx;

bool pk_gfx_begin(pk_gfx *g, uint32_t *px, int w, int h, uint8_t *said);       // once. px: w x h, said: PK_SAID_MOST
void pk_gfx_frame(pk_gfx *g);                // a new frame: nothing on it yet
int pk_gfx_show(pk_gfx *g);                  // draws what changed; how many rectangles (g->changed) that was

pk_rect pk_rect_of(int x, int y, int w, int h);
pk_rect pk_inset(pk_rect r, int by);
bool pk_in(pk_rect r, int x, int y);
uint32_t pk_mix(uint32_t a, uint32_t b, float t);          // a at 0, b at 1

pk_rect pk_clip(pk_gfx *g, pk_rect r);       // only what is inside is drawn from here on. Gives what it was
void pk_fill(pk_gfx *g, pk_rect r, uint32_t colour, int alpha);                 // alpha: 0 to 255

typedef struct {
    int round;                   // of the corners
    uint32_t fill; int fill_a;
    uint32_t edge; int edge_a, edge_w;       // edge_w: tenths of a pixel
    uint32_t glow; int glow_a, glow_w;       // light around it, so many pixels wide
} pk_look;
void pk_box(pk_gfx *g, pk_rect r, const pk_look *look);

void pk_dot(pk_gfx *g, float x, float y, float r, uint32_t colour, float bright, float halo);  // light adds up
void pk_line(pk_gfx *g, float x0, float y0, float x1, float y1, float w, uint32_t colour, int alpha);

// y: where the letters stand (their baseline). Gives how wide it is.
int pk_text(pk_gfx *g, pk_font f, int x, int y, pk_side side, uint32_t colour, const char *words);
int pk_text_wide(pk_font f, const char *words);
int pk_text_high(pk_font f);                 // of a capital
// Words over as many lines as they need, `apart` pixels from one to the next. Gives how many there were.
int pk_text_lines(pk_gfx *g, pk_font f, pk_rect in, int apart, pk_side side, uint32_t colour, const char *words);
// As much of it as goes into so many pixels, with "…" behind it when that isn't all
void pk_text_fit(pk_font f, char *out, size_t size, const char *words, int wide);
