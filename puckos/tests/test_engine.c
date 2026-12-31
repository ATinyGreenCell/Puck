#include "check.h"
#include "../src/engine.h"
#include "../src/guard.h"
#include "../src/thermal.h"

static const pk_profile *S = &PK_SIMPLIAMP;
#define DT 0.1f

typedef struct { pk_engine e; pk_guard g; pk_thermal t; pk_want want; pk_feel feel; } bench;

static void ready(bench *b, const pk_protocol *p)
{
    memset(b, 0, sizeof *b);
    pk_thermal_begin(&b->t, S, 23);
    pk_guard_begin(&b->g, S);
    if (p) pk_engine_start(&b->e, S, p);
}

static void tick(bench *b)
{
    pk_thermal_tick(&b->t, DT, &b->want, &b->feel);
    pk_engine_tick(&b->e, DT, &b->feel, &b->want);
    if (pk_guard_tick(&b->g, DT, &b->feel, &b->want)) { pk_engine_end(&b->e); memset(&b->want, 0, sizeof b->want); }
}

static double until_over(bench *b, double most)            // seconds
{
    double s = 0;
    while (pk_engine_on(&b->e) && b->e.phase != PK_WAIT && s < most) { tick(b); s += (double)DT; }
    return s;
}

static void ok(const bench *b)
{
    char w[PK_WORDS];
    pk_guard_words(&b->g, w, sizeof w);
    SAME(w, "");
}

static void a_whole_pcr(void)
{
    static bench b;
    pk_protocol p = pk_protocol_new(S, "x");
    ready(&b, &p);
    double guess = pk_protocol_seconds(&p, S, 23), took = 0, half_guess = 0, half_at = 0;
    int stage = -1, cycle = -1, step = -1, seen = 0;
    float over = 0, worst_hold = 0, coldest_anneal = 100;
    while (pk_engine_on(&b.e) && b.e.phase != PK_WAIT && took < 4 * guess) {
        tick(&b);
        took += (double)DT;
        if (b.e.phase == PK_WAIT || !pk_engine_on(&b.e)) break;
        const pk_place *at = &b.e.at;
        if (at->stage != stage || at->cycle != cycle || at->step != step) {
            // each comes after the one before it, and none is left out
            if (seen) CHECK(at->step == step + 1 || (at->step == 0 && at->cycle == cycle + 1) || (at->step == 0 && at->cycle == 0 && at->stage == stage + 1));
            stage = at->stage; cycle = at->cycle; step = at->step; seen++;
        }
        float to = pk_temp_at(pk_engine_step(&b.e), 0, cycle);
        for (int z = 0; z < 3; z++) {
            if (b.t.zone[z] - 95 > over) over = b.t.zone[z] - 95;
            if (b.e.phase == PK_HOLD && b.e.in_phase > 5 && pk_abs(b.t.zone[z] - to) > worst_hold) worst_hold = pk_abs(b.t.zone[z] - to);
            if (stage == 1 && step == 1 && b.t.zone[z] < coldest_anneal) coldest_anneal = b.t.zone[z];
        }
        if (stage == 1 && cycle == 15 && step == 1 && !half_at) { half_at = took; half_guess = pk_engine_left(&b.e); }
    }
    ok(&b);
    CHECK(seen == 1 + 90 + 1 + 1);
    CHECK(b.e.phase == PK_WAIT && pk_engine_keeping(&b.e));
    printf("a PCR: %.0f s, reckoned before it began %.0f s; half way %.0f s were left, reckoned %.0f s; over by %.2f °C, held within %.2f °C\n",
           took, guess, took - half_at, half_guess, (double)over, (double)worst_hold);
    NEAR(took - 60, guess, guess * 0.05);                  // (some 60 s of it are the lid's)
    NEAR(half_guess, took - half_at, (took - half_at) * 0.04);
    CHECK(over < 1.0f && worst_hold < 0.5f && coldest_anneal > 59.0f);
    for (int i = 0; i < 36000; i++) tick(&b);              // and an hour at 4 °C
    ok(&b);
    NEAR(b.t.zone[1], 4, 0.3);
    pk_engine_next(&b.e);
    CHECK(b.e.phase == PK_OVER && !pk_engine_on(&b.e));
    tick(&b);
    CHECK(!b.want.on && !b.want.lid_on);
}

static void a_step_lasts_as_long_as_it_says(void)
{
    static bench b;
    pk_protocol p = { .name = "x", .volume = 25, .lid = 0, .zones = 3, .n = 1 };
    p.stage[0] = (pk_stage){ 3, 1, { pk_step_of(S, 50, 60) } };
    p.stage[0].step[0].more_hold = 10;
    ready(&b, &p);
    double at_50 = 0, s = 0;
    while (pk_engine_on(&b.e) && s < 1000) { tick(&b); s += (double)DT; if (b.e.phase == PK_HOLD) at_50 += (double)DT; }
    NEAR(at_50, 60 + 70 + 80, 0.5);
}

static void zones_and_touchdown(void)
{
    static bench b;
    pk_protocol p = { .name = "x", .volume = 25, .lid = 105, .zones = 3, .n = 1 };
    pk_step low = pk_step_of(S, 60, 20);
    low.temp[0] = 580; low.temp[1] = 620; low.temp[2] = 660; low.more_temp = -100;
    p.stage[0] = (pk_stage){ 10, 2, { pk_step_of(S, 95, 10), low } };
    ready(&b, &p);
    double s = 0;
    float at[2][3] = { 0 };
    while (pk_engine_on(&b.e) && s < 5000) {
        tick(&b); s += (double)DT;
        if (b.e.phase == PK_HOLD && b.e.at.step == 1 && b.e.at.held > 18 && (b.e.at.cycle == 0 || b.e.at.cycle == 9))
            for (int z = 0; z < 3; z++) at[b.e.at.cycle != 0][z] = b.t.zone[z];
    }
    ok(&b);
    for (int z = 0; z < 3; z++) { NEAR(at[0][z], 58 + 4 * z, 0.4); NEAR(at[1][z], 49 + 4 * z, 0.4); }
}

static void paused_skipped_and_ended(void)
{
    static bench b;
    pk_protocol p = pk_protocol_new(S, "x");
    ready(&b, &p);
    while (!(b.e.phase == PK_HOLD && b.e.at.stage == 1)) tick(&b);
    float held = b.e.at.held;
    pk_engine_pause(&b.e, true);
    for (int i = 0; i < 3000; i++) tick(&b);
    ok(&b);
    CHECK(b.e.at.held == held && b.want.on);               // it stands, at its temperature
    NEAR(b.t.zone[0], 95, 0.4); NEAR(b.e.waited, 300, 1);
    pk_engine_pause(&b.e, false);
    for (int i = 0; i < 20; i++) tick(&b);
    CHECK(b.e.at.held > held);
    pk_place was = b.e.at;
    pk_engine_next(&b.e);
    CHECK(b.e.at.step == was.step + 1 && b.e.at.held == 0 && b.e.phase == PK_RAMP);
    pk_engine_pause(&b.e, true);
    pk_engine_next(&b.e);                                  // "skip" while it is paused also lets it go on
    CHECK(!b.e.paused && b.e.at.step == 2);
    pk_engine_end(&b.e);
    tick(&b);
    CHECK(!b.want.on && !b.want.lid_on && !pk_engine_on(&b.e) && !pk_engine_step(&b.e));
    pk_engine_next(&b.e); pk_engine_pause(&b.e, true);
    CHECK(!pk_engine_on(&b.e) && !b.e.paused);
}

static void on_from_where_the_power_went(void)
{
    static bench b;
    pk_protocol p = pk_protocol_new(S, "x");
    ready(&b, NULL);
    pk_engine_go_on_from(&b.e, S, &p, (pk_place){ 1, 28, 2, 40 });
    double s = 0;
    int cycles = 0, was = 28;
    while (pk_engine_on(&b.e) && b.e.phase != PK_WAIT && s < 5000) {
        tick(&b); s += (double)DT;
        if (b.e.at.stage == 1 && b.e.at.cycle != was) { cycles++; was = b.e.at.cycle; }
    }
    ok(&b);
    CHECK(cycles == 1 && b.e.phase == PK_WAIT);
    CHECK(s > 20 + 105 + 300 && s < 20 + 105 + 300 + 220);
    // a place that isn't in it, as from a file that is broken: from the start
    static const pk_place BAD[] = { { 9, 0, 0, 0 }, { 1, 30, 0, 0 }, { 1, 0, 3, 0 }, { -1, 0, 0, 0 }, { 1, -1, 0, 0 }, { 1, 1, 1, -5 }, { 0, 0, 0, NAN } };
    for (unsigned i = 0; i < sizeof BAD / sizeof *BAD; i++) {
        pk_engine_go_on_from(&b.e, S, &p, BAD[i]);
        CHECK(b.e.at.stage == 0 && b.e.at.cycle == 0 && b.e.at.step == 0 && b.e.at.held == 0 && b.e.phase == PK_LID);
    }
}

static pk_protocol some(unsigned *seed)                    // one that a SimpliAmp can run
{
    for (;;) {
        pk_protocol p = { .name = "x", .volume = (int16_t)(1 + rnd(seed) % 100), .lid = (int16_t)(rnd(seed) % 4 ? 105 : 0), .zones = 3,
                          .n = (uint8_t)(1 + rnd(seed) % 4) };
        for (int i = 0; i < p.n; i++) {
            pk_stage *g = &p.stage[i];
            g->repeat = (int16_t)(rnd(seed) % 2 ? 1 : 1 + rnd(seed) % 6);
            g->n = (uint8_t)(1 + rnd(seed) % 4);
            for (int j = 0; j < g->n; j++) {
                g->step[j] = pk_step_of(S, (float)(4 + rnd(seed) % 96), (int32_t)(rnd(seed) % 90));
                for (int z = 1; z < 3; z++) g->step[j].temp[z] = (int16_t)(g->step[j].temp[z - 1] + (int)(rnd(seed) % 3) * 50 - 50);
                if (rnd(seed) % 4 == 0) g->step[j].rate = (int16_t)(1 + rnd(seed) % 100);
                if (rnd(seed) % 4 == 0) g->step[j].more_temp = (int16_t)((int)(rnd(seed) % 200) - 100);
            }
        }
        pk_say why;
        if (pk_protocol_check(&p, S, &why) != PK_NOT) return p;
    }
}

static void a_sound_block_is_never_suspected(void)
{
    static bench b;
    unsigned seed = 99;
    double hours = 0;
    for (int i = 0; i < 400; i++) {
        pk_protocol p = some(&seed);
        float room = 15 + (float)(rnd(&seed) % 16);
        if (i % 3) { pk_guard g = b.g; pk_thermal t = b.t; ready(&b, &p); if (i > 1) { b.t = t; b.g = g; } }     // (on from the last, still warm)
        else { ready(&b, &p); b.t.room = b.t.lid = room; for (int z = 0; z < 3; z++) b.t.zone[z] = room; }
        double s = until_over(&b, 6 * 3600.0);
        hours += s / 3600;
        CHECK(!pk_engine_on(&b.e));
        if (b.g.fault || pk_engine_on(&b.e)) {
            char w[PK_WORDS];
            static char text[PK_PROTOCOL_TEXT];
            pk_guard_words(&b.g, w, sizeof w); pk_protocol_write(&p, text, sizeof text);
            fprintf(stderr, "FAILED %d in %s: %s after %.0f s, stage %d cycle %d step %d\n%s", i, test_now, w, s, b.e.at.stage, b.e.at.cycle, b.e.at.step, text);
            checks_failed++;
            return;
        }
        for (int k = 0; k < 600; k++) tick(&b);            // a minute with everything off
        ok(&b);
    }
    printf("%.0f hours of 400 protocols, and nothing suspected\n", hours);
}

static void a_day_of_nothing(void)
{
    // Off, under a lid that is still hot; then a room that gets warmer by 12 degrees; then a sensor that says the same
    // to the last digit for hours.
    static bench b;
    ready(&b, NULL);
    b.t.lid = 105; for (int z = 0; z < 3; z++) b.t.zone[z] = 95;
    for (int i = 0; i < 36000; i++) tick(&b);
    ok(&b);
    pk_want off = { 0 };
    pk_feel f = { .fresh = true, .zone = { 20, 20, 20 }, .lid = 20 };
    for (int i = 0; i < 8 * 36000; i++) {
        for (int z = 0; z < 3; z++) f.zone[z] = 20 + 12.0f * (float)i / (8 * 36000);
        f.lid = f.zone[0];
        pk_guard_tick(&b.g, DT, &f, &off);
    }
    ok(&b);
    pk_guard_begin(&b.g, S);
    f = (pk_feel){ .fresh = true, .zone = { 25, 25, 25 }, .lid = 104 };
    for (int i = 0; i < 9000; i++) {                       // the hot lid warms the block by 0.1 °C a second, for a while
        if (f.zone[0] < 45) for (int z = 0; z < 3; z++) f.zone[z] += 0.01f;
        f.lid -= 0.005f;
        pk_guard_tick(&b.g, DT, &f, &off);
    }
    ok(&b);
}

static void what_breaks_is_noticed(void)
{
    static const struct { pk_breakage what; pk_fault fault; double within; const char *words; } HOW[] = {
        { PK_DEAF, PK_SILENT, 3.5, "don't answer" },
        { PK_LOOSE, PK_NONSENSE, 0.2, "Zone 2: its sensor" },
        // (one that fails while the block cools down can't be told from a slow one until it is wanted to heat again; and
        // while the others heat up, that they leave it behind shows first)
        { PK_DEAD_HEATER, PK_NOT_HEATING, 200, "one" },
        { PK_STUCK_ON, PK_WONT_STOP, 60, "Zone 2" },
    };
    for (unsigned i = 0; i < sizeof HOW / sizeof *HOW; i++)
        for (int when = 0; when < 4; when++) {             // while it heats up, holds at 60, cools down, and with nothing on
            static bench b;
            pk_protocol p = pk_protocol_new(S, "x");
            ready(&b, when == 3 ? NULL : &p);
            if (when == 0) while (!(b.e.phase == PK_RAMP && b.t.zone[0] > 40)) tick(&b);
            if (when == 1) while (!(b.e.phase == PK_HOLD && b.e.at.stage == 1 && b.e.at.step == 1)) tick(&b);
            if (when == 2) while (!(b.e.phase == PK_RAMP && b.e.at.stage == 1 && b.e.at.step == 1 && b.t.zone[0] < 85)) tick(&b);
            if (when == 3) for (int k = 0; k < 100; k++) tick(&b);
            ok(&b);
            if (when == 3 && HOW[i].what == PK_DEAD_HEATER) continue;                // (nobody can know until it is asked to heat)
            b.t.broken = HOW[i].what;
            b.t.where = 1;
            double s = 0;
            float hottest = 0;
            while (!b.g.fault && s < 600) { tick(&b); s += (double)DT; if (b.t.zone[1] > hottest) hottest = b.t.zone[1]; }
            char w[PK_WORDS];
            pk_guard_words(&b.g, w, sizeof w);
            CHECK(b.g.fault != PK_SAFE);
            CHECK(s <= HOW[i].within);
            CHECK(strstr(w, HOW[i].words) != NULL && strlen(w) > 20);
            CHECK(hottest < 108);
            CHECK(!b.want.on && !b.want.lid_on && !pk_engine_on(&b.e));               // off, and it stays off
            pk_guard_tick(&b.g, DT, &b.feel, &b.want);
            CHECK(b.g.fault != PK_SAFE);
            printf("  broken %d while %d: \"%s\" after %.1f s, at most %.0f °C\n", HOW[i].what, when, w, s, (double)hottest);
        }
}

static void one_that_cannot_get_cold_is_left_on(void)
{
    static bench b;
    pk_protocol p = { .name = "x", .volume = 25, .lid = 105, .zones = 3, .n = 1 };
    p.stage[0] = (pk_stage){ 1, 1, { pk_step_of(S, 4, PK_FOREVER) } };
    ready(&b, &p);
    for (int i = 0; i < 12000; i++) {
        tick(&b);
        for (int z = 0; z < 3; z++) if (b.t.zone[z] < 9) b.t.zone[z] = 9;             // dust in its fins
    }
    ok(&b);
    CHECK(pk_engine_slow(&b.e) && pk_engine_keeping(&b.e) && b.want.on);
}

int main(void)
{
    TEST(a_whole_pcr); TEST(a_step_lasts_as_long_as_it_says); TEST(zones_and_touchdown); TEST(paused_skipped_and_ended);
    TEST(on_from_where_the_power_went); TEST(a_sound_block_is_never_suspected); TEST(a_day_of_nothing);
    TEST(what_breaks_is_noticed); TEST(one_that_cannot_get_cold_is_left_on);
    DONE();
}
