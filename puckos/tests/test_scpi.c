#include "../src/machine.h"
#include "../src/scpi.h"
#include "pretend.h"

#define S (&PK_SIMPLIAMP)
#define NOON 1798545600.0

typedef struct {                                           // PuckOS, beside such a controller
    pretend it;
    pre_wire eyes, hand;
    pk_scpi s;
    pk_machine m;
    pk_memory disk;
    pk_settings set;
    double now;
    bool knows_up;                                         // PuckOS runs on the same computer, and knows how long that is on
} beside;

static void puckos_starts(beside *b, const char *secret)
{
    b->eyes = pre_wire_of(&b->it);
    b->hand = pre_wire_of(&b->it);
    pk_scpi_begin(&b->s, S, &b->eyes.w, &b->hand.w, secret);
    b->s.d.up = b->knows_up ? b->it.up : -1;
    pk_machine_begin(&b->m, S, &b->disk.f, &b->s.d, &b->set, b->now);
}

static void begin(beside *b, unsigned seed)
{
    for (int i = 0; i < PK_MEMORY_FILES; i++) free(b->disk.file[i].data);
    memset(b, 0, sizeof *b);
    pre_start(&b->it, seed);
    pk_memory_begin(&b->disk);
    pk_settings_read(&b->set, &b->disk.f, "SimpliAmp");
    b->now = NOON;
    b->knows_up = true;
    puckos_starts(b, "");
}

static void pass(beside *b, double seconds)
{
    for (double t = 0; t < seconds - 0.05; t += 0.1) { b->now += 0.1; pre_tick(&b->it, 0.1); pk_machine_tick(&b->m, 0.1f, b->now); }
}

static void alone(beside *b, double seconds)               // PuckOS is off, the instrument isn't
{
    for (double t = 0; t < seconds; t += 0.5) { b->now += 0.5; pre_tick(&b->it, 0.5); }
}

static void dark(beside *b, double seconds) { pre_power_cut(&b->it); b->now += seconds; }      // both of them

static pk_protocol short_one(void)                         // 95; 3 x (95, 60 and 0.5 less each time, 72 and 5 s more); 4 for ever
{
    pk_protocol p = pk_protocol_new(S, "Short one");
    p.stage[0].step[0].hold = 20;
    p.stage[1].repeat = 3;
    p.stage[1].step[1].more_temp = -50; p.stage[1].step[1].from = 2;
    p.stage[1].step[2].hold = 10; p.stage[1].step[2].more_hold = 5; p.stage[1].step[2].from = 3;
    p.stage[2].step[0].hold = 15;
    return p;
}

static void the_text(void)
{
    static char text[PK_SCPI_TEXT];
    pk_part part[PK_SCPI_PARTS];
    int parts;
    pk_protocol p = short_one();
    for (int z = 0; z < 3; z++) p.stage[2].step[0].temp[z] = (int16_t)(600 + 50 * z);
    CHECK(pk_scpi_text(&p, (pk_place){ 0 }, text, sizeof text, part, &parts) > 0 && parts == 4);
    SAME(text,
        "STAGe -repeat=1 1 stage_1 <multiline.stage1>\n STEP 1 <multiline.step1_1>\n  RAMP -Rate=100 95.00\n  HOLD 20\n </multiline.step1_1>\n</multiline.stage1>\n"
        "STAGe -repeat=3 2 stage_2 <multiline.stage2>\n STEP 1 <multiline.step2_1>\n  RAMP -Rate=100 95.00\n  HOLD 15\n </multiline.step2_1>\n"
        " STEP 2 <multiline.step2_2>\n  RAMP -Rate=100 -Increment=-0.50 -IncrementCycle=2 60.00\n  HOLD 30\n </multiline.step2_2>\n"
        " STEP 3 <multiline.step2_3>\n  RAMP -Rate=100 72.00\n  HOLD 10 5 3\n </multiline.step2_3>\n</multiline.stage2>\n"
        "STAGe -repeat=1 3 stage_3 <multiline.stage3>\n STEP 1 <multiline.step3_1>\n  RAMP -Rate=100 60.00 65.00 70.00\n  HOLD 15\n </multiline.step3_1>\n</multiline.stage3>\n"
        "STAGe -repeat=1 4 stage_4 <multiline.stage4>\n STEP 1 <multiline.step4_1>\n  RAMP -Rate=100 4.00\n  HOLD\n </multiline.step4_1>\n</multiline.stage4>\n</multiline.outer>\r\n");
    CHECK(pk_scpi_text(&p, (pk_place){ 1, 1, 2, 4 }, text, sizeof text, part, &parts) > 0 && parts == 4);      // the last 6 s of a step, and what comes after
    CHECK(part[0].stage == 1 && part[0].cycle == 1 && part[0].step == 2 && part[1].cycle == 2 && part[1].step == 0 && part[2].stage == 2);
    CHECK(strstr(text, "STAGe -repeat=1 1 stage_1 <multiline.stage1>\n STEP 1 <multiline.step1_1>\n  RAMP -Rate=100 72.00\n  HOLD 6\n"));
    CHECK(strstr(text, "RAMP -Rate=100 59.00\n") && strstr(text, "HOLD 15\n"));
    CHECK(pk_scpi_text(&p, (pk_place){ 1, 2, 2, 60 }, text, sizeof text, part, &parts) > 0 && parts == 3 && strstr(text, "HOLD 0\n"));
}

static pk_protocol any(unsigned *seed)
{
    pk_protocol p = { .name = "Any", .volume = (int16_t)(1 + rnd(seed) % 100), .lid = (int16_t)(rnd(seed) % 4 ? 105 : 0), .zones = 3, .n = (uint8_t)(1 + rnd(seed) % PK_STAGES) };
    for (int i = 0; i < p.n; i++) {
        pk_stage *g = &p.stage[i];
        g->repeat = (int16_t)(rnd(seed) % 2 ? 1 : 1 + rnd(seed) % 99);
        g->n = (uint8_t)(1 + rnd(seed) % PK_STEPS);
        for (int j = 0; j < g->n; j++) {
            pk_step *s = &g->step[j];
            int t = 200 + (int)(rnd(seed) % 600), apart = rnd(seed) % 3 ? 0 : (int)(rnd(seed) % 90);
            for (int z = 0; z < 3; z++) s->temp[z] = (int16_t)(t + z * apart);
            s->hold = rnd(seed) % 12 ? (int32_t)(rnd(seed) % 400) : PK_FOREVER;
            s->rate = (int16_t)(1 + rnd(seed) % 100);
            s->more_temp = (int16_t)(rnd(seed) % 3 ? 0 : (int)(rnd(seed) % 31) - 15);
            s->more_hold = (int16_t)(rnd(seed) % 3 ? 0 : rnd(seed) % 9);
            s->from = (int16_t)(2 + rnd(seed) % 12);
        }
    }
    return p;
}

// Whatever the protocol and wherever it goes on from: the controller goes through the same steps as PuckOS means
static void says_what_it_means(void)
{
    static char text[PK_SCPI_TEXT];
    static pretend it;
    unsigned seed = 11;
    size_t longest = 0;
    for (int k = 0; k < 3000; k++) {
        pk_protocol p = any(&seed);
        pk_say why;
        pk_part part[PK_SCPI_PARTS];
        int parts, bad = 0;
        if (pk_protocol_check(&p, S, &why) == PK_NOT) continue;
        pk_place from = { 0 };
        if (k % 3) {
            from.stage = (int16_t)(rnd(&seed) % p.n); from.cycle = (int16_t)(rnd(&seed) % (unsigned)p.stage[from.stage].repeat);
            from.step = (int16_t)(rnd(&seed) % p.stage[from.stage].n); from.held = k % 5 ? (float)(rnd(&seed) % 300) : 0;
        }
        CHECK(pk_scpi_text(&p, from, text, sizeof text, part, &parts) > 0);
        if (strlen(text) > longest) longest = strlen(text);
        *strstr(text, "</multiline.outer>") = 0;
        CHECK(pre_read(&it, text) && it.stages == parts);
        pk_place at = from;
        for (int i = 0; i < it.stages && !bad; i++)
            for (int c = 0; c < it.stage[i].repeat && !bad; c++)
                for (int j = 0; j < it.stage[i].n && !bad; j++) {
                    const pre_step *got = &it.stage[i].step[j];
                    bad += part[i].stage != at.stage || part[i].cycle + c != at.cycle || part[i].step + j != at.step;
                    const pk_step *want = &p.stage[at.stage].step[at.step];
                    double hold = pk_hold_at(want, at.cycle);
                    if (at.stage == from.stage && at.cycle == from.cycle && at.step == from.step && hold >= 0) hold = hold > (double)from.held ? hold - (double)from.held : 0;
                    for (int z = 0; z < 3; z++) bad += fabs((double)got->temp[z] + pre_inc(got, c + 1) - (double)pk_temp_at(want, z, at.cycle)) > 0.006;
                    bad += pre_hold(got, c + 1) != hold || got->rate != want->rate;
                    if (++at.step >= p.stage[at.stage].n) { at.step = 0; if (++at.cycle >= p.stage[at.stage].repeat) { at.cycle = 0; at.stage++; } }
                }
        CHECK(!bad && at.stage == p.n);
    }
    printf("  the longest protocol took %zu bytes of %d\n", longest, PK_SCPI_TEXT);
    pk_protocol p = any(&seed);                            // the longest there can be
    p.n = PK_STAGES;
    for (int i = 0; i < p.n; i++) {
        p.stage[i].repeat = 99; p.stage[i].n = PK_STEPS;
        for (int j = 0; j < PK_STEPS; j++) p.stage[i].step[j] = (pk_step){ .temp = { 1000, 900, 800 }, .hold = PK_HOLD_MOST, .rate = 100, .more_temp = -1234, .more_hold = -999, .from = 100 };
    }
    pk_part part[PK_SCPI_PARTS];
    int parts, n = pk_scpi_text(&p, (pk_place){ 0, 1, 1, 0 }, text, sizeof text, part, &parts);
    CHECK(n > 0 && n < PK_SCPI_TEXT - 500 && parts == PK_STAGES + 1);
    CHECK(pk_scpi_text(&p, (pk_place){ 0 }, text, 5000, part, &parts) == 0);                   // no room: nothing
}

static void a_run(void)
{
    static beside b;
    pk_say why;
    begin(&b, 3);
    pk_protocol p = short_one();
    CHECK(!pk_machine_run(&b.m, &p, "x", "here", &why)); SAME(why.words, "The instrument's own controller doesn't answer.");       // it hasn't been heard yet
    CHECK(b.m.state == PK_IDLE);
    pass(&b, 4);
    CHECK(b.m.how.heard && fabsf(b.m.how.zone[1] - 23) < 0.1f && !b.m.how.on && !b.m.how.note.words[0]);
    CHECK(pk_machine_run(&b.m, &p, "PLATE 42 \xC2\xB5", "here", &why));
    CHECK(b.m.state == PK_RUNS && b.m.how.phase == PK_LID);
    pass(&b, 6);
    CHECK(b.it.runs_begun == 1 && b.it.phase == PRE_LID && b.m.how.phase == PK_LID && b.m.how.lid_on && b.it.lid_to == 105);
    CHECK(!strncmp(b.it.title, "PLATE_42_20261229_12000", 23) && strlen(b.it.title) == 24);
    CHECK(b.hand.is == PK_GONE);                           // it has done what it came for, and is gone
    int most_cycle = 0, seen = 0;
    for (int i = 0; i < 900 && b.m.state == PK_RUNS; i++) {
        pass(&b, 1);
        const pk_how *h = &b.m.how;
        if (h->at.stage == 1 && h->at.cycle > most_cycle) most_cycle = h->at.cycle;
        if (h->phase == PK_HOLD) { CHECK(fabsf(h->sample[0] - h->zone_to[0]) < 2.5f && h->step_left >= 0); seen |= 1 << h->at.stage; }
        if (h->at.stage == 1 && h->at.cycle == 2 && h->at.step == 1 && h->phase == PK_HOLD) NEAR(h->zone_to[0], 59, 0.01);
    }
    CHECK(most_cycle == 2 && seen == 7);
    CHECK(b.m.state == PK_KEEPS && b.m.news == PK_FINISHED && b.m.how.keeping); SAME(b.m.end, "finished");
    pass(&b, 300);
    CHECK(b.m.state == PK_KEEPS && fabsf(b.m.how.zone[0] - 4) < 0.5f);
    CHECK(pk_machine_stop(&b.m, "here", &why) && b.m.state == PK_IDLE);
    pass(&b, 4); CHECK(b.it.aborts == 1 && !b.it.on && !b.it.lid_on);
    pass(&b, 30); CHECK(b.it.phase == PRE_IDLE && b.m.state == PK_IDLE && !b.m.how.on && !b.m.how.fault.words[0] && !b.m.how.note.words[0]);
    CHECK(!b.it.strange);
    // to be paused, sent on, and to end by itself
    p.n = 3;
    CHECK(pk_machine_run(&b.m, &p, NULL, "here", &why)); pass(&b, 90);
    CHECK(b.m.how.phase == PK_HOLD || b.m.how.phase == PK_RAMP);
    CHECK(pk_machine_pause(&b.m, true, "here", &why)); pass(&b, 3); CHECK(b.it.paused && b.m.how.paused);
    pass(&b, 60); CHECK(b.it.paused && b.m.how.paused);
    CHECK(pk_machine_pause(&b.m, false, "here", &why)); pass(&b, 3); CHECK(!b.it.paused && !b.m.how.paused);
    pk_place was = b.m.how.at;
    CHECK(pk_machine_next(&b.m, "here", &why)); pass(&b, 4); CHECK(b.m.how.at.step != was.step || b.m.how.at.cycle != was.cycle || b.m.how.at.stage != was.stage);
    pass(&b, 900);
    CHECK(b.m.state == PK_DONE && b.it.runs_begun == 2 && b.it.aborts == 1); SAME(b.m.end, "finished");
    CHECK(pk_machine_seen(&b.m, &why) && !b.it.strange);
}

static void a_temperature(void)                            // held, changed, and changed again
{
    static beside b;
    pk_say why;
    begin(&b, 5); pass(&b, 3);
    CHECK(pk_machine_hold(&b.m, 37, 0, PK_FOREVER, "here", &why)); pass(&b, 40);
    CHECK(b.m.state == PK_HOLDS && b.it.on && !b.it.lid_on && fabsf(b.it.block[0] - 37) < 0.1f && b.m.how.phase == PK_WAIT);
    CHECK(pk_machine_hold(&b.m, 65, 105, PK_FOREVER, "here", &why)); CHECK(!pk_machine_hold(&b.m, 70, 105, PK_FOREVER, "here", &why));      // one thing after another
    pass(&b, 120); CHECK(b.m.state == PK_HOLDS && b.it.runs_begun == 2 && b.it.aborts == 1 && b.it.lid_on && fabsf(b.it.block[0] - 65) < 0.1f);
    CHECK(pk_machine_hold(&b.m, 42, 105, PK_FOREVER, "here", &why));
    pass(&b, 1); CHECK(pk_machine_stop(&b.m, "here", &why));                   // before it has got round to it
    pass(&b, 60); CHECK(b.m.state == PK_IDLE && !b.it.on && !b.it.lid_on && b.it.phase == PRE_IDLE && b.it.runs_begun == 2 && !b.it.strange);
    CHECK(pk_machine_hold(&b.m, 50, 0, PK_FOREVER, "here", &why));
    pass(&b, 2); CHECK(pk_machine_stop(&b.m, "here", &why)); pass(&b, 1); pk_machine_hold(&b.m, 60, 0, PK_FOREVER, "here", &why);
    pass(&b, 90); CHECK(b.m.state == (b.it.phase ? PK_HOLDS : PK_IDLE) && !b.m.how.fault.words[0]);
}

static void puckos_starts_again(void)                      // while the run goes on
{
    static beside b;
    pk_say why;
    begin(&b, 9); pass(&b, 3);
    pk_protocol p = short_one();
    CHECK(pk_machine_run(&b.m, &p, "again", "here", &why)); pass(&b, 100);
    CHECK(b.m.state == PK_RUNS && b.it.phase == PRE_STEPS);
    alone(&b, 50);
    puckos_starts(&b, "");
    CHECK(b.m.state == PK_CUT && b.m.cut_looks && !pk_machine_answer(&b.m, true, "here", &why));
    pass(&b, 5);
    CHECK(b.m.state == PK_RUNS && b.it.runs_begun == 1 && b.it.aborts == 0); SAME(b.m.since_cut.words, "It went on while PuckOS was off.");
    CHECK(b.m.how.at.stage == b.it.at_stage && b.m.how.at.cycle == b.it.at_cycle && b.m.how.at.step == b.it.at_step);
    pass(&b, 600);
    CHECK(b.m.state == PK_KEEPS && b.it.runs_begun == 1);
    double ended = b.m.ended;
    alone(&b, 5000); puckos_starts(&b, ""); pass(&b, 5);   // it is kept cold, and stays so, and was ready when it was ready
    CHECK(b.m.state == PK_KEEPS && fabs(b.m.ended - ended) < 1 && b.it.runs_begun == 1); SAME(b.m.end, "finished");
    CHECK(pk_machine_stop(&b.m, "here", &why)); pass(&b, 30); CHECK(!b.it.on && b.it.phase == PRE_IDLE && !b.it.strange);
    // paused, meanwhile
    CHECK(pk_machine_run(&b.m, &p, "again", "here", &why)); pass(&b, 100); CHECK(pk_machine_pause(&b.m, true, "here", &why)); pass(&b, 4);
    alone(&b, 20); puckos_starts(&b, ""); pass(&b, 6); CHECK(b.m.state == PK_RUNS && b.m.how.paused && b.it.paused);
    CHECK(pk_machine_pause(&b.m, false, "here", &why)); pass(&b, 20); CHECK(!b.m.how.paused && !b.it.paused);
    // and it can be ended before anything is clear
    puckos_starts(&b, ""); CHECK(b.m.cut_looks && pk_machine_stop(&b.m, "here", &why) && b.m.state == PK_IDLE); pass(&b, 20);
    CHECK(b.it.aborts == 2 && b.it.phase != PRE_STEPS && !b.it.on); pass(&b, 30); CHECK(b.m.state == PK_IDLE && !b.m.how.fault.words[0] && !b.it.strange);
}

static void after_the_power_was_out(void)                  // for both of them, in the middle of a cycle
{
    static beside b;
    pk_say why;
    begin(&b, 10); pass(&b, 3);
    pk_protocol p = short_one();
    CHECK(pk_machine_run(&b.m, &p, "cut", "here", &why)); pass(&b, 160);
    pk_place at = b.m.how.at;
    CHECK(b.m.state == PK_RUNS && at.stage == 1);
    dark(&b, 120); puckos_starts(&b, "");
    pass(&b, 40); CHECK(b.m.state == PK_CUT && b.m.cut_looks && b.it.runs_begun == 1);         // the instrument may take it up by itself: it gets time for that
    pass(&b, 15);
    CHECK(b.m.state == PK_RUNS && b.it.runs_begun == 2); SAME(b.m.since_cut.words, "PuckOS was off for 2 min.");
    CHECK(b.m.how.at.stage == at.stage && b.m.how.at.cycle == at.cycle && b.m.how.at.step == at.step);
    pass(&b, 60); puckos_starts(&b, ""); pass(&b, 6);      // and PuckOS alone, in what is a run of the rest
    CHECK(b.m.state == PK_RUNS && b.it.runs_begun == 2 && b.m.how.at.stage >= 1);
    CHECK(b.m.how.at.stage == b.s.part[b.it.at_stage].stage && b.m.how.at.cycle == b.s.part[b.it.at_stage].cycle + b.it.at_cycle);
    pass(&b, 700); CHECK(b.m.state == PK_KEEPS && b.m.how.at.stage == 3 && b.it.at_stage < 4 && !b.it.strange);
    // what is kept cold is kept cold again
    dark(&b, 9000); puckos_starts(&b, ""); pass(&b, 100); CHECK(b.m.state == PK_KEEPS && b.it.runs_begun == 3 && b.it.on); SAME(b.m.end, "finished");
    // it had been paused: it goes back to there, and stands
    CHECK(pk_machine_stop(&b.m, "here", &why)); pass(&b, 30);
    CHECK(pk_machine_run(&b.m, &p, "paused", "here", &why)); pass(&b, 160); CHECK(pk_machine_pause(&b.m, true, "here", &why)); pass(&b, 30);
    dark(&b, 60); puckos_starts(&b, ""); pass(&b, 60); CHECK(b.m.state == PK_RUNS && b.m.how.paused && b.it.paused && b.it.runs_begun == 5);
    // the instrument does take it up by itself
    CHECK(pk_machine_stop(&b.m, "here", &why)); pass(&b, 30);
    CHECK(pk_machine_run(&b.m, &p, "by itself", "here", &why)); pass(&b, 160);
    { static pretend was; was = b.it; dark(&b, 100); double up = b.it.up; b.it = was; b.it.up = up; }
    puckos_starts(&b, ""); pass(&b, 6); CHECK(b.m.state == PK_RUNS && b.it.runs_begun == 6);
    // a long one: somebody is asked
    CHECK(pk_machine_stop(&b.m, "here", &why)); pass(&b, 30);
    CHECK(pk_machine_run(&b.m, &p, "long", "here", &why)); pass(&b, 160); dark(&b, 9000);
    puckos_starts(&b, ""); pass(&b, 60);
    CHECK(b.m.state == PK_CUT && !b.m.cut_looks && b.it.runs_begun == 7 && !strstr(b.m.trouble.words, "nobody knows"));
    CHECK(pk_machine_answer(&b.m, false, "here", &why) && b.m.state == PK_IDLE); pass(&b, 10);
    CHECK(b.it.runs_begun == 7 && !b.it.on && !b.it.lid_on && !b.m.how.fault.words[0] && !b.it.strange);
    // a clock that lost the time
    CHECK(pk_machine_run(&b.m, &p, "clock", "here", &why)); pass(&b, 160); dark(&b, 0); b.now = 100;
    puckos_starts(&b, ""); pass(&b, 60); CHECK(b.m.state == PK_CUT && !b.m.cut_looks && b.it.runs_begun == 8); CHECK(!strncmp(b.m.trouble.words, "PuckOS was off for some time, at cycle ", 39));
}

static void through_meanwhile(void)                        // the run came to its end while PuckOS was off. It is never to begin again by itself
{
    static beside b;
    pk_say why;
    pk_protocol p = short_one();
    p.n = 3;                                               // (nothing for ever at its end)
    for (int policy = 0; policy < 3; policy++) {
        begin(&b, 40); b.set.cut = (pk_after_cut[]){ PK_CUT_SHORT, PK_CUT_GO_ON, PK_CUT_ASK }[policy]; pass(&b, 3);
        CHECK(pk_machine_run(&b.m, &p, "through", "here", &why)); pass(&b, 160); CHECK(b.m.state == PK_RUNS && b.m.how.at.stage == 1);
        double ended = 0;
        for (int i = 0; i < 1200; i++) { alone(&b, 1); if (b.it.phase == PRE_AFTER && !ended) ended = b.now; }
        CHECK(b.it.phase == PRE_IDLE && ended > 0);
        puckos_starts(&b, ""); pass(&b, 10);
        CHECK(b.m.state == PK_DONE && !b.m.early && b.it.runs_begun == 1); SAME(b.m.end, "finished, while PuckOS was off");
        CHECK(fabs(b.m.ended - ended) < 90);
        pass(&b, 200); CHECK(b.it.runs_begun == 1 && b.m.news == PK_FINISHED);
        CHECK(pk_machine_seen(&b.m, &why));
        // somebody stopped it at the instrument
        CHECK(pk_machine_run(&b.m, &p, "stopped", "here", &why)); pass(&b, 160); pre_off(&b.it); alone(&b, 40); puckos_starts(&b, ""); pass(&b, 10);
        CHECK(b.m.state == PK_DONE && b.m.early && b.it.runs_begun == 2 && b.m.news == PK_WAITS); SAME(b.m.end, "it stopped, while PuckOS was off");
        CHECK(pk_machine_seen(&b.m, &why));
        // the instrument is far away, and nobody knows since when it is on: somebody is asked, whatever the settings say
        b.knows_up = false;
        CHECK(pk_machine_run(&b.m, &p, "who knows", "here", &why)); pass(&b, 160); alone(&b, 20); pre_off(&b.it); puckos_starts(&b, ""); pass(&b, 60);
        CHECK(b.m.state == PK_CUT && !b.m.cut_looks && b.it.runs_begun == 3 && strstr(b.m.trouble.words, "Whether it came to its end since, nobody knows."));
        CHECK(pk_machine_answer(&b.m, true, "here", &why)); pass(&b, 12); CHECK(b.m.state == PK_RUNS && b.it.runs_begun == 4 && !b.it.strange);
    }
}

static void somebody_elses(void)                           // a run that was begun at the instrument, or by Puck
{
    static beside b;
    pk_say why;
    pk_protocol p = short_one();
    begin(&b, 50); pass(&b, 3);
    CHECK(pk_machine_run(&b.m, &p, "mine", "here", &why)); pass(&b, 60);
    pk_copy(b.it.title, sizeof b.it.title, "Another one"); pk_copy(b.it.name, sizeof b.it.name, "theirs"); pass(&b, 6);
    CHECK(b.m.state == PK_DONE && b.m.early && b.m.how.other && b.it.phase == PRE_STEPS); SAME(b.m.how.note.words, "The instrument is at something that wasn't begun here.");
    CHECK(pk_machine_seen(&b.m, &why) && !pk_machine_run(&b.m, &p, "mine", "here", &why)); SAME(why.words, "The instrument is busy with something that wasn't begun here.");
    CHECK(b.m.state == PK_IDLE); pass(&b, 30); CHECK(b.it.phase == PRE_STEPS && b.it.aborts == 0);
    CHECK(pk_machine_stop(&b.m, "here", &why)); pass(&b, 5); CHECK(b.it.aborts == 1 && b.it.phase == PRE_AFTER); pass(&b, 20); CHECK(!b.m.how.other && !b.m.how.note.words[0]);
    // PuckOS was off meanwhile: theirs stays, also when the old one is ended
    CHECK(pk_machine_run(&b.m, &p, "mine", "here", &why)); pass(&b, 60);
    pk_copy(b.it.title, sizeof b.it.title, "Another one"); pk_copy(b.it.name, sizeof b.it.name, "theirs");
    puckos_starts(&b, ""); CHECK(pk_machine_answer(&b.m, false, "here", &why)); pass(&b, 30); CHECK(b.it.phase == PRE_STEPS && b.it.aborts == 1 && b.m.state == PK_IDLE && !b.m.how.fault.words[0] && b.m.how.other);
    CHECK(!b.it.strange);
}

static void when_it_says_no(void)
{
    static beside b;
    pk_say why;
    pk_protocol p = short_one();
    begin(&b, 21); pass(&b, 3);
    b.it.says_no = true;
    CHECK(pk_machine_run(&b.m, &p, "no", "here", &why)); pass(&b, 6);
    CHECK(b.m.state == PK_BROKEN && !b.m.how.not_off); SAME(b.m.trouble.words, "The instrument's own controller won't begin it: The cover is <open>, and that won't do");
    CHECK(pk_machine_seen(&b.m, &why)); b.it.says_no = false; pass(&b, 3);
    CHECK(b.m.state == PK_IDLE && pk_machine_run(&b.m, &p, "yes", "here", &why)); pass(&b, 90); CHECK(b.m.state == PK_RUNS);
    // it won't stop, and that is said, and not that all is off
    b.it.wont_stop = true;
    CHECK(pk_machine_stop(&b.m, "here", &why)); pass(&b, 60);
    CHECK(b.m.state == PK_BROKEN && b.m.how.not_off && strstr(b.m.trouble.words, "It would not stop: can't") && strstr(b.m.trouble.words, "Switch the instrument off"));
    CHECK(pk_machine_seen(&b.m, &why)); pass(&b, 3); CHECK(!b.m.how.not_off);
    b.it.wont_stop = false; pre_off(&b.it); pass(&b, 3);
    // it can't be reached to be told
    CHECK(pk_machine_run(&b.m, &p, "yes", "here", &why)); pass(&b, 90); CHECK(b.m.state == PK_RUNS);
    b.it.gone = true; pass(&b, 5); CHECK(b.m.state == PK_RUNS);
    pass(&b, 20); CHECK(b.m.state == PK_RUNS && !b.m.how.heard); SAME(b.m.how.note.words, "The instrument's own controller doesn't answer. What is on goes on.");
    CHECK(pk_machine_stop(&b.m, "here", &why)); pass(&b, 60); CHECK(b.m.state == PK_BROKEN && b.m.how.not_off);
    CHECK(pk_machine_seen(&b.m, &why)); b.it.gone = false; pass(&b, 6);
    CHECK(b.it.phase == PRE_STEPS && b.m.state == PK_IDLE); pass(&b, 40); CHECK(b.it.phase == PRE_IDLE && !b.it.on);         // it is told as soon as it can be
    // somebody ends it at the instrument
    CHECK(pk_machine_run(&b.m, &p, "yes", "here", &why)); pass(&b, 90); pre_off(&b.it); pass(&b, 5);
    CHECK(b.m.state == PK_DONE && b.m.early && !b.it.on); SAME(b.m.end, "it stopped by itself");
    // it says nothing at all any more
    CHECK(pk_machine_run(&b.m, &p, "yes", "here", &why)); pass(&b, 90); b.it.deaf = true; pass(&b, 40); CHECK(!b.m.how.heard && b.m.state == PK_RUNS && b.m.how.note.words[0]);
    b.it.deaf = false; pass(&b, 25); CHECK(b.m.how.heard && b.m.state == PK_RUNS && !b.m.how.note.words[0]);
    CHECK(!b.it.strange);
}

static void a_refused_order_keeps_the_place(void)          // a hold the controller won't take must not become what a power cut resumes
{
    static beside b;
    pk_say why;
    begin(&b, 31); pass(&b, 3);
    CHECK(pk_machine_hold(&b.m, 60, 0, PK_FOREVER, "here", &why));             // accepted, and being started
    CHECK(!pk_machine_hold(&b.m, 95, 0, PK_FOREVER, "here", &why));            // refused: still busy with the last
    NEAR(pk_temp_at(&b.m.p.stage[0].step[0], 0, 0), 60, 0.01);                 // the refused 95 didn't replace what is on
    pass(&b, 120);
    CHECK(b.m.state == PK_HOLDS && b.it.runs_begun == 1 && fabsf(b.it.block[0] - 60) < 0.5f);
    // the power goes, for both; PuckOS comes back and reads what it kept: it must be the 60, never the refused 95
    b.set.cut = PK_CUT_GO_ON;
    dark(&b, 30); puckos_starts(&b, ""); pass(&b, 6);
    NEAR(pk_temp_at(&b.m.p.stage[0].step[0], 0, 0), 60, 0.01);
    pass(&b, 120); CHECK(fabsf(b.it.to[0] - 60) < 0.5f && b.it.to[0] < 90 && !b.it.strange);
}

static void a_brief_timeout_keeps_the_run(void)            // a few seconds of errored looks must not end or abort a healthy run
{
    static beside b;
    pk_say why;
    pk_protocol p = short_one();
    begin(&b, 33); pass(&b, 4);
    CHECK(pk_machine_run(&b.m, &p, "yes", "here", &why)); pass(&b, 120);
    CHECK(b.m.state == PK_RUNS && b.it.phase == PRE_STEPS && b.it.runs_begun == 1);
    int begun = b.it.runs_begun, aborts = b.it.aborts;
    b.it.err_doing = true; pass(&b, 4); b.it.err_doing = false;               // the controller times out on "what are you doing"
    pass(&b, 10);
    CHECK(b.m.state == PK_RUNS);                                              // not declared over, not somebody else's
    CHECK(b.it.runs_begun == begun && b.it.aborts == aborts && !b.it.strange);         // never re-begun, never aborted
    pass(&b, 900); CHECK((b.m.state == PK_KEEPS || b.m.state == PK_RUNS) && b.it.aborts == aborts);
}

static void who_gets_in(void)
{
    static beside b;
    pk_say why;
    pk_protocol p = short_one();
    begin(&b, 33);
    b.it.secret = "a pretend secret";
    puckos_starts(&b, "a pretend secret"); pass(&b, 4); CHECK(b.m.how.heard && pk_machine_run(&b.m, &p, "in", "here", &why)); pass(&b, 10); CHECK(b.it.runs_begun == 1);
    pre_off(&b.it);
    static const char *WRONG[] = { "another one", "" };
    for (int i = 0; i < 2; i++) {
        begin(&b, 34); b.it.secret = "a pretend secret"; puckos_starts(&b, WRONG[i]); pass(&b, 30);
        CHECK(!b.m.how.heard); SAME(b.m.how.note.words, "The instrument's own controller doesn't let PuckOS in.");
        CHECK(!pk_machine_run(&b.m, &p, "in", "here", &why)); SAME(why.words, "The instrument's own controller doesn't let PuckOS in.");
    }
}

// A line that breaks, stutters and says odd things, somebody who asks for this and that, and PuckOS that is started again
// in between. As soon as the line is a good one, the two of them are at the same.
static void a_bad_line(unsigned seed)
{
    static beside b;
    pk_say why;
    unsigned dice = seed * 2654435761u | 1;
    int runs = 0, faults = 0;
    begin(&b, seed + 1);
    b.set.cut = PK_CUT_GO_ON;
    for (int round = 0; round < 40; round++) {
        b.it.chop = rnd(&dice) % 2 ? 1 + (int)(rnd(&dice) % 40) : 0;
        b.it.drops = rnd(&dice) % 2 ? (int)(rnd(&dice) % 3000) : 0;
        b.it.bad_words = rnd(&dice) % 3 == 0;
        b.knows_up = rnd(&dice) % 4 != 0;
        for (int i = 0; i < 6; i++) {
            pk_protocol p = short_one();
            if (rnd(&dice) % 2) p.n = 3;
            pass(&b, rnd(&dice) % 60);
            switch (rnd(&dice) % 9) {
            case 0: case 1: pk_machine_run(&b.m, &p, "bad line", "here", &why); break;
            case 2: pk_machine_stop(&b.m, "here", &why); break;
            case 3: pk_machine_hold(&b.m, 37, 0, PK_FOREVER, "here", &why); break;
            case 4: pk_machine_pause(&b.m, rnd(&dice) % 2, "here", &why); break;
            case 5: pk_machine_next(&b.m, "here", &why); break;
            case 6: alone(&b, rnd(&dice) % 200); puckos_starts(&b, ""); break;
            case 7: if (rnd(&dice) % 4 == 0) { dark(&b, rnd(&dice) % 1000); puckos_starts(&b, ""); } break;
            default: pass(&b, 100);
            }
        }
        b.it.chop = b.it.drops = 0; b.it.bad_words = false;                    // now it is a good one
        pass(&b, 90);
        if (b.m.state == PK_CUT) { pk_machine_answer(&b.m, false, "here", &why); pass(&b, 30); }
        int waited = 0;
        while (!at_the_same(&b.it, &b.m, &b.s) && waited < 60) { pass(&b, 1); waited++; }
        CHECK(waited < 60);
        if (waited == 60) printf("  seed %u, round %d: PuckOS is in state %d, phase %d, at %d/%d/%d%s, \"%s\" \"%s\". The instrument: phase %d, at %d/%d/%d%s, %s\n", seed, round,
            b.m.state, b.m.how.phase, b.m.how.at.stage, b.m.how.at.cycle, b.m.how.at.step, b.m.how.paused ? " paused" : "", b.m.how.note.words, b.m.how.fault.words,
            b.it.phase, b.it.at_stage, b.it.at_cycle, b.it.at_step, b.it.paused ? " paused" : "", b.it.title);
        runs += pk_machine_on(&b.m); faults += b.m.state == PK_BROKEN;
        if (b.m.state == PK_BROKEN || b.m.state == PK_DONE) pk_machine_seen(&b.m, &why);
        if (b.it.strange) { CHECK(!b.it.strange); printf("  it was told \"%s\"\n", b.it.last_strange); break; }
    }
    CHECK(runs > 3 && faults < 12);
}

int main(int argc, char **argv)
{
    if (argc > 1) { test_now = "a_bad_line"; for (unsigned i = 0; i < 12; i++) a_bad_line((unsigned)atoi(argv[1]) * 100 + i); DONE(); }
    TEST(the_text); TEST(says_what_it_means); TEST(a_run); TEST(a_temperature); TEST(puckos_starts_again); TEST(after_the_power_was_out);
    TEST(through_meanwhile); TEST(somebody_elses); TEST(when_it_says_no);
    TEST(a_refused_order_keeps_the_place); TEST(a_brief_timeout_keeps_the_run); TEST(who_gets_in);
    DONE();
}
