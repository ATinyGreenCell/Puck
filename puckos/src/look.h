// How things look: Puck's colours, the plate, a protocol's shape, Puck itself. All out of glowing dots and thin lines.
#pragma once

#include "gfx.h"
#include "protocol.h"

#define PK_TEAL 0x5EF2D6
#define PK_MINT 0x8DF2CF
#define PK_AMBER 0xFFB547
#define PK_RED 0xFF4D5E
#define PK_VIOLET 0x9A5CFF
#define PK_CORAL 0xFF7D4F
#define PK_TEXT 0xF1FFFB
#define PK_DIM 0x9DB0AA
#define PK_FAINT 0x55625E

uint32_t pk_warmth(float temp);              // cold is violet, warm teal, hot amber, and hotter coral. Red is for what is wrong

void pk_card(pk_gfx *g, pk_rect r, uint32_t edge, int edge_a);

typedef struct {
    float temp[PK_ZONES];        // °C: what is in the wells
    float bright;                // 0 to 1
    int going;                   // 1: it heats, -1: it cools: waves outwards, or inwards
    bool letters;                // A to H, 1 to 12
} pk_plate_look;
void pk_plate(pk_gfx *g, pk_rect r, const pk_profile *its, const pk_plate_look *how, double t);

typedef struct {                 // where each step of a protocol is on the screen
    pk_rect in;
    float step_w;
    float wide;                  // all of it: more than in.w when it has to be moved about
} pk_graph;
typedef struct {
    float least_w;               // of a step, pixels
    float move;                  // how far it has been moved to the left
    int stage, step;             // lit up, -1: none
    float along;                 // 0 to 1: how far into it, from the step before (up to 0.5) and through its time
    double done_before;          // steps before that one are dimmed: 1, or not: 0
    bool words;                  // temperatures and times
} pk_graph_look;
pk_graph pk_graph_of(const pk_protocol *p, pk_rect r, float least_w);
pk_rect pk_graph_step(const pk_graph *gr, const pk_protocol *p, int stage, int step, float move);
void pk_graph_draw(pk_gfx *g, const pk_protocol *p, pk_rect r, const pk_graph_look *how);
void pk_shape(pk_gfx *g, pk_rect r, const uint8_t *temps, int n, uint32_t cuts);                // a small one, for a list

void pk_puck(pk_gfx *g, float x, float y, float size, uint32_t colour, double t, int dots);     // Puck, `size` high
void pk_puck_small(pk_gfx *g, float x, float y, float size, uint32_t colour, double t);         // in lines: for a corner
void pk_arrow(pk_gfx *g, float x, float y, float size, int way, uint32_t colour);                // way: 0 left, 1 right, 2 up, 3 down
void pk_count_words(char *out, size_t size, double seconds);                   // "0:22", "1:05:00"
void pk_temp_words(char *out, size_t size, float temp);                        // "95", "58.5"
