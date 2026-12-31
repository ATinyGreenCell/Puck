#include "check.h"
#include "../src/gfx.h"

#define W 800
#define H 600
static uint32_t px[W * H], other[W * H];
static uint8_t said[PK_SAID_MOST], said2[PK_SAID_MOST];
static pk_gfx g, all;

static void scene(pk_gfx *to, unsigned seed, int moved)
{
    pk_gfx_frame(to);
    for (int i = 0; i < 60; i++) {
        float x = (float)(rnd(&seed) % (W + 80)) - 40, y = (float)(rnd(&seed) % (H + 80)) - 40;
        uint32_t c = rnd(&seed) & 0xFFFFFF;
        if (i == moved) { x += 13; y -= 7; }
        switch (rnd(&seed) % 5) {
        case 0: pk_fill(to, pk_rect_of((int)x, (int)y, 90, 30), c, 90); break;
        case 1: pk_box(to, pk_rect_of((int)x, (int)y, 160, 60), &(pk_look){ .round = 20, .fill = c, .fill_a = 60, .edge = c, .edge_a = 200, .edge_w = 15, .glow = c, .glow_a = 90, .glow_w = 14 }); break;
        case 2: pk_dot(to, x, y, 2 + (float)(rnd(&seed) % 90) / 10, c, 0.9f, 1); break;
        case 3: pk_line(to, x, y, x + 60, y + 45, 3, c, 255); break;
        default: pk_text(to, (pk_font)(rnd(&seed) % PK_FONTS), (int)x, (int)y, PK_LEFT, c, "60.5 Q\xC3\xA9 \xFF");
        }
    }
}

static void only_what_changed_and_the_picture_is_the_same(void)
{
    // Drawn bit by bit, over 200 frames, the screen looks as if each had been drawn whole.
    CHECK(pk_gfx_begin(&g, px, W, H, said) && pk_gfx_begin(&all, other, W, H, said2));
    long part = 0;
    for (int i = 0; i < 200; i++) {
        unsigned seed = 5 + (unsigned)(i / 40);
        scene(&g, seed, i % 60); scene(&all, seed, i % 60);
        all.all = true;
        pk_gfx_show(&g); pk_gfx_show(&all);
        for (int k = 0; k < g.changed_n; k++) part += g.changed[k].w * g.changed[k].h;
        if (memcmp(px, other, sizeof px)) { CHECK(!"the two pictures differ"); break; }
    }
    CHECK(!g.too_much);
    printf("a frame with one thing moved draws %.0f%% of the screen\n", 100.0 * (double)part / 200 / (W * H));
    CHECK(part / 200 < W * H / 2);
    pk_gfx_show(&g);
    scene(&g, 9, 0); pk_gfx_show(&g);
    scene(&g, 9, 0); CHECK(pk_gfx_show(&g) == 0);          // nothing moved: nothing drawn
}

static void words_fit(void)
{
    char out[64];
    pk_text_fit(PK_BODY, out, sizeof out, "Colony PCR", 400); SAME(out, "Colony PCR");
    pk_text_fit(PK_BODY, out, sizeof out, "Colony PCR of the plates from Tuesday", 150);
    CHECK(strstr(out, "\xE2\x80\xA6") && pk_text_wide(PK_BODY, out) <= 150 && strlen(out) > 8);
    pk_text_fit(PK_BODY, out, sizeof out, "Colony", 1); SAME(out, "\xE2\x80\xA6");
    CHECK(pk_text_wide(PK_HUGE, "11.1") == pk_text_wide(PK_HUGE, "48.0"));      // figures don't jump about
    pk_gfx_frame(&g);
    CHECK(pk_text_lines(&g, PK_BODY, pk_rect_of(0, 0, 200, 100), 26, PK_LEFT, 1, "one two three four five six seven eight nine") >= 2);
    CHECK(pk_text_lines(&g, PK_BODY, pk_rect_of(0, 0, 40, 100), 26, PK_LEFT, 1, "Donaudampfschifffahrt x") >= 3);
    CHECK(pk_text_lines(&g, PK_BODY, pk_rect_of(0, 0, 300, 100), 26, PK_LEFT, 1, "one\ntwo") == 2);
    CHECK(pk_text_lines(&g, PK_BODY, pk_rect_of(0, 0, 300, 100), 26, PK_LEFT, 1, "") == 0);
}

static void light_adds_up(void)
{
    pk_gfx_frame(&g);
    pk_dot(&g, 110, 110, 10, 0x204060, 1, 0); pk_gfx_show(&g);
    CHECK(px[110 * W + 110] == 0x204060);
    pk_gfx_frame(&g);
    pk_dot(&g, 110, 110, 10, 0x204060, 1, 0); pk_dot(&g, 110, 110, 10, 0xF01020, 1, 0); pk_gfx_show(&g);
    CHECK(px[110 * W + 110] == 0xFF5080);
}

int main(void)
{
    TEST(only_what_changed_and_the_picture_is_the_same); TEST(words_fit); TEST(light_adds_up);
    DONE();
}
