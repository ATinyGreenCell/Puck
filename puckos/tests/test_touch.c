// A touch panel under a film: it jitters, its first and last readings are wild, and it knows nothing of the screen.
#include "check.h"
#include "hands.h"

#define NOON 1798545600.0

typedef struct { double x[3], y[3]; int jitter, wild; unsigned seed; double t; } panel;        // raw X = x[0] * sx + x[1] * sy + x[2]

static const panel UPRIGHT = { { 4.2, 0.05, 300 }, { -0.04, 5.6, 350 }, 14, 1, 5, 100 };
static const panel TURNED = { { -0.1, -5.4, 3800 }, { 4.3, 0.12, 280 }, 18, 1, 6, 100 };        // on its side, and mirrored
static const panel CLEAN = { { 1, 0, 0 }, { 0, 1, 0 }, 0, 0, 7, 100 };                         // one that knows

static int away;                                           // how far from the finger a place was that the screens were told, at the most

static void reading(hands *h, panel *p, double sx, double sy, bool wild)
{
    int j = p->jitter ? (int)(rnd(&p->seed) % (unsigned)(2 * p->jitter + 1)) - p->jitter : 0, k = p->jitter ? (int)(rnd(&p->seed) % (unsigned)(2 * p->jitter + 1)) - p->jitter : 0;
    double X = p->x[0] * sx + p->x[1] * sy + p->x[2] + j, Y = p->y[0] * sx + p->y[1] * sy + p->y[2] + k;
    if (wild) { X += (int)(rnd(&p->seed) % 1600) - 800; Y += (int)(rnd(&p->seed) % 1600) - 800; }
    p->t += 0.01;
    pk_os_finger(&h->os, true, (int)lround(X), (int)lround(Y), p->t);
    if (h->os.touch.down && !h->os.touch.cross) {
        int d = (int)hypot(h->os.touch.at_x - sx, h->os.touch.at_y - sy);
        if (d > away) away = d;
    }
}

static void lift(hands *h, panel *p, double seconds)
{
    p->t += 0.01;
    pk_os_finger(&h->os, false, 0, 0, p->t);
    for (double s = 0; s < seconds; s += 0.02) { p->t += 0.02; pk_os_no_finger(&h->os, p->t); }
}

static void touch_at(hands *h, panel *p, double sx, double sy, int readings)
{
    for (int i = 0; i < p->wild; i++) reading(h, p, sx, sy, true);
    for (int i = 0; i < readings; i++) reading(h, p, sx, sy, false);
    for (int i = 0; i < p->wild; i++) reading(h, p, sx, sy, true);
    lift(h, p, 0.1);
}

static void show_it_the_crosses(hands *h, panel *p, double off)
{
    for (int i = 0; i < PK_CROSSES; i++) {
        int x, y;
        CHECK(h->os.touch.cross == i + 1);
        frame(h, 0.02f);
        CHECK(h->os.ui.cross.which == i + 1 && h->os.ui.spots == 0);           // nothing else can be touched meanwhile
        pk_touch_cross(&h->os.touch, i + 1, &x, &y);
        touch_at(h, p, x + (i == 2 ? off : 0), y, 40);
    }
}

static bool finger_on(hands *h, panel *p, const char *words)                   // as somebody would do it
{
    frame(h, 0.02f);
    const pk_spot *s = pk_ui_find(&h->os.ui, words);
    if (!s) return false;
    double x = s->at.x + s->at.w / 2.0, y = s->at.y + s->at.h / 2.0;
    for (int i = 0; i < p->wild; i++) reading(h, p, x, y, true);
    for (int i = 0; i < 8; i++) { reading(h, p, x, y, false); frame(h, 0.01f); }
    for (int i = 0; i < p->wild; i++) reading(h, p, x, y, true);
    lift(h, p, 0.1);
    frame(h, 0.02f); frame(h, 0.02f);
    return true;
}

static hands *with_panel(const panel *p, bool known)
{
    hands *h = hands_new(&PK_SIMPLIAMP, NOON);
    pk_touch t;
    if (p->jitter) pk_touch_begin(&t, 0, 4095, 0, 4095, PK_SCREEN_W, PK_SCREEN_H);
    else pk_touch_begin(&t, 0, PK_SCREEN_W - 1, 0, PK_SCREEN_H - 1, PK_SCREEN_W, PK_SCREEN_H);
    pk_os_panel(&h->os, &t, known);
    rest(h, 0.1);
    away = 0;
    return h;
}

static void five_crosses(const panel *like)
{
    panel p = *like;
    hands *h = with_panel(&p, false);
    show_it_the_crosses(h, &p, 0);
    CHECK(h->os.touch.cross == 0);
    rest(h, 0.1);
    SAME(h->os.ui.toast, "It knows where your finger is now.");
    // all over the screen, a finger is where it is: the jitter is gone, and so are the wild ones
    for (int x = 10; x < 800; x += 130) for (int y = 10; y < 600; y += 96) {
        h->os.ui.queued = 0;
        touch_at(h, &p, x, y, 12);
    }
    printf("  the finger was at most %d pixels away\n", away);
    CHECK(away <= 12);
    // and it opens what it is on
    CHECK(finger_on(h, &p, "Protocols") && h->os.ui.page == PK_LIST);
    CHECK(finger_on(h, &p, "Colony PCR") && h->os.ui.page == PK_SHOW);
    // it is still known when it is switched on again
    hands_power(h);
    pk_touch t;
    pk_touch_begin(&t, 0, 4095, 0, 4095, PK_SCREEN_W, PK_SCREEN_H);
    pk_os_panel(&h->os, &t, false);
    CHECK(h->os.touch.cross == 0);
    rest(h, 0.1);
    CHECK(finger_on(h, &p, "Settings") && h->os.ui.page == PK_SETTINGS);
    // and can be set again from there. Somebody who then doesn't touch anything: it stays as it was
    CHECK(finger_on(h, &p, "Touch screen"));
    lift(h, &p, 0.1);
    CHECK(h->os.touch.cross == 1);
    lift(h, &p, 24);
    CHECK(h->os.touch.cross == 1);
    lift(h, &p, 2);
    CHECK(h->os.touch.cross == 0); SAME(h->os.ui.toast, "The touch screen is as it was.");
    CHECK(finger_on(h, &p, "Puck") && h->os.ui.page == PK_PUCK_PAGE);
    hands_free(h);
}

static void upright(void) { five_crosses(&UPRIGHT); }
static void on_its_side(void) { five_crosses(&TURNED); }

static void one_that_knows(void)
{
    panel p = CLEAN;
    hands *h = with_panel(&p, true);
    CHECK(h->os.touch.cross == 0);
    CHECK(finger_on(h, &p, "Protocols") && h->os.ui.page == PK_LIST);
    CHECK(away == 0);
    // moving a list: where the finger goes, it goes
    for (int i = 0; i < 20; i++) { reading(h, &p, 400, 500 - i * 12, false); frame(h, 0.01f); }
    CHECK(h->os.touch.at_y <= 300 && h->os.touch.at_y >= 272);
    lift(h, &p, 0.1);
    // for a moment there was no finger: there was, all the time
    int page = h->os.ui.page;
    for (int i = 0; i < 3; i++) reading(h, &p, 700, 30, false);
    CHECK(h->os.touch.down);
    p.t += 0.01; pk_os_finger(&h->os, false, 0, 0, p.t);
    p.t += 0.01; pk_os_no_finger(&h->os, p.t);
    CHECK(h->os.touch.down);
    reading(h, &p, 700, 30, false);
    CHECK(h->os.touch.down);
    lift(h, &p, 0.1);
    CHECK(!h->os.touch.down && (int)h->os.ui.page == page);
    // two readings alone are no finger
    reading(h, &p, 100, 100, false); reading(h, &p, 100, 100, false); CHECK(!h->os.touch.down);
    lift(h, &p, 0.1);
    CHECK(!h->os.touch.down);
    // the program was busy for a moment, and two touches come at once: they are two
    frame(h, 0.02f);
    h->os.ui.queued = 0;
    for (int k = 0; k < 2; k++) {
        for (int i = 0; i < 4; i++) reading(h, &p, 100 + 300 * k, 300, false);
        p.t += 0.01; pk_os_finger(&h->os, false, 0, 0, p.t);
        p.t += 0.2;
    }
    pk_os_no_finger(&h->os, p.t);
    int downs = 0, ups = 0;
    for (int i = 0; i < h->os.ui.queued; i++) { bool d = h->os.ui.queue[i].down; if (d && (!i || !h->os.ui.queue[i - 1].down)) downs++; if (!d) ups++; }
    CHECK(downs == 2 && ups == 2);
    hands_free(h);
}

static void one_of_them_was_missed(void)
{
    panel p = UPRIGHT;
    hands *h = with_panel(&p, false);
    touch_at(h, &p, 200, 200, 5);                          // only brushed
    CHECK(h->os.touch.cross == 1);
    show_it_the_crosses(h, &p, 90);
    CHECK(h->os.touch.cross == 1 && h->os.ui.cross.again);
    show_it_the_crosses(h, &p, 0);
    CHECK(h->os.touch.cross == 0 && !h->os.touch.failed);
    // always the same place, or all in one line: that isn't a screen
    for (int way = 0; way < 2; way++) {
        frame(h, 0.02f);
        h->os.ui.wants_calibration = true;
        lift(h, &p, 0.1);
        pk_touch was = h->os.touch;
        for (int i = 0; i < PK_CROSSES; i++) touch_at(h, &p, 300 + way * i * 50, 300 + way * i * 50, 40);
        CHECK(h->os.touch.cross == 1 && h->os.touch.failed && !memcmp(was.x, h->os.touch.x, sizeof was.x));
        lift(h, &p, 26);
        CHECK(h->os.touch.cross == 0);
    }
    hands_free(h);
}

static void who_can_reach_nothing(void)                    // it is so wrong that no button can be hit: a finger that stays brings the crosses
{
    panel p = TURNED;
    hands *h = with_panel(&p, true);
    CHECK(h->os.touch.cross == 0);
    for (int i = 0; i < 950; i++) { reading(h, &p, 420, 330, false); if (i % 5 == 0) frame(h, 0.05f); }
    CHECK(h->os.touch.cross == 0);
    for (int i = 0; i < 100; i++) { reading(h, &p, 420, 330, false); if (i % 5 == 0) frame(h, 0.05f); }
    CHECK(h->os.touch.cross == 1);
    lift(h, &p, 0.2);
    CHECK(h->os.touch.cross == 1);                         // (that finger isn't the first cross)
    show_it_the_crosses(h, &p, 0);
    CHECK(h->os.touch.cross == 0);
    CHECK(finger_on(h, &p, "Home") || finger_on(h, &p, "Protocols"));
    hands_free(h);
}

static void what_is_kept_of_it(void)
{
    pk_touch t, back;
    char text[300];
    pk_touch_begin(&t, 0, 4095, 0, 4095, 800, 600);
    back = t;
    t.x[0] = 0.0013456789; t.x[1] = -0.201234; t.x[2] = 812.25; t.y[0] = 0.151; t.y[1] = 1e-5; t.y[2] = -33;
    CHECK(pk_touch_write(&t, text, sizeof text) > 0 && pk_touch_read(&back, text));
    for (int i = 0; i < 3; i++) { NEAR(back.x[i], t.x[i], 1e-6 * fabs(t.x[i])); NEAR(back.y[i], t.y[i], 1e-6 * fabs(t.y[i])); }
    static const char *BAD[] = { "", "PuckOS touch 1\n", "x: 1 0 0\n", "x: 1 0 0\ny: 1 0 0\n", "x: 0 0 0\ny: 0 0 0\n", "x: nan 0 0\ny: 0 1 0\n", "x: 1 0 1e99\ny: 0 1 0\n", "x: 1 0\ny: 0 1 0\n", "x: 1 0 0 0\ny: 0 1 0\n", "\xFF\xFE" };
    for (size_t i = 0; i < sizeof BAD / sizeof *BAD; i++) CHECK(!pk_touch_read(&back, BAD[i]));
    // what a Linux has it in: a * X + b * Y + c, and so on, all of it 65536 times
    pk_touch_begin(&t, 0, 4095, 0, 4095, 800, 600);
    CHECK(pk_touch_pointercal(&t, "10240 0 0 0 7680 0 65536", 0, 0, 640, 480));
    NEAR(t.x[0] * 4096 + t.x[2], 800, 0.01); NEAR(t.y[1] * 4096 + t.y[2], 600, 0.01);
    pk_touch_begin(&t, 0, 4095, 0, 4095, 800, 600);
    CHECK(pk_touch_pointercal(&t, "16384 0 0 0 11520 0 65536 1024 720 0", 112, 60, 800, 600));                // the picture in the middle of a larger screen
    NEAR(t.x[0] * 2048 + t.x[2], 400, 0.01); NEAR(t.y[1] * 2048 + t.y[2], 300, 0.01);
    pk_touch was = t;
    CHECK(!pk_touch_pointercal(&t, "1 2 3", 0, 0, 800, 600) && !pk_touch_pointercal(&t, "1 0 0 0 1 0 0", 0, 0, 800, 600) && !pk_touch_pointercal(&t, "0 0 0 0 0 0 1", 0, 0, 800, 600));
    CHECK(!memcmp(&was, &t, sizeof t));
}

static void no_panel(void)                                 // in a browser, say
{
    hands *h = hands_new(&PK_SIMPLIAMP, NOON);
    h->os.ui.wants_calibration = true;
    pk_os_no_finger(&h->os, 1);
    CHECK(!h->os.ui.wants_calibration && strstr(h->os.ui.toast, "knows by itself"));
    pk_os_finger(&h->os, true, 100, 100, 1); pk_os_finger(&h->os, true, 100, 100, 1.1);
    CHECK(!h->os.ui.queued);
    hands_free(h);
}

int main(void)
{
    TEST(upright);
    TEST(on_its_side);
    TEST(one_that_knows);
    TEST(one_of_them_was_missed);
    TEST(who_can_reach_nothing);
    TEST(what_is_kept_of_it);
    TEST(no_panel);
    DONE();
}
