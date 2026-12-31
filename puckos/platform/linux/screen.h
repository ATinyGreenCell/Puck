// The screen: a Linux framebuffer of any size and kind, or a file that stands for one.
#pragma once

#include "../../src/gfx.h"

typedef struct {
    uint8_t *at;                 // its memory
    size_t size;
    int w, h, line, bits;        // line: bytes from one to the next
    int r, r_n, g, g_n, b, b_n;  // where each colour is in a pixel, and how many bits of it
    size_t shown;                // where in that memory the part begins that can be seen
    int turn;                    // quarter turns to the right that the screen is mounted by
    int left, top, wide, high;   // where the picture is on it, once it is turned back
    int from_w, from_h;          // and how large PuckOS draws it
    uint32_t *fit;               // the picture as large as it has to be, or NULL: it is already
    uint8_t *fewer;              // of 16 bits: what a colour becomes, for each way of rounding it
    int file, console;
    char light[300];             // the folder of its light, "": it can't be dimmed
    int light_most, light_was, light_now;
} screen;

// what: "/dev/fb0", or "file:PATH:800x480x16". False: why
bool screen_open(screen *s, const char *what, int degrees, int from_w, int from_h, pk_say *why);
void screen_show(screen *s, const uint32_t *px, const pk_rect *changed, int n);
void screen_light(screen *s, float how);                   // 0 to 1
void screen_close(screen *s, bool black);

// What is on it, and what it is set to: to be put back later. NULL: no memory
typedef struct screen_kept screen_kept;
screen_kept *screen_keep(const char *what);
void screen_keep_again(screen_kept *k);                    // take what is on it afresh, into the same memory: after the others have been stopped
void screen_put_back(const screen_kept *k);
