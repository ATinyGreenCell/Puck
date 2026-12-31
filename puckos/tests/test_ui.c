#include "check.h"
#include "hands.h"

#include "../src/tells.h"

static const pk_profile *S = &PK_SIMPLIAMP;

static const char *tell(hands *h, char *buf, size_t n, const char *asked)   // what PuckOS answers Puck
{
    pk_json j;
    pk_json_begin(&j, buf, n);
    pk_tell(&h->os, asked, &j);
    return buf;
}
#define NOON 1798545600.0
// Another instrument altogether: a small dry bath with one zone and no lid. Nothing on the screens is made for one block only.
static const pk_profile BATH = {
    .id = "bath", .name = "Dry bath", .kind = "heating block", .zones = 1, .columns = 6, .rows = 4, .coldest = 25, .hottest = 99, .lid_low = 0,
    .lid_high = 0, .lid_usual = 0, .heats = 0.5f, .cools = 0.2f, .apart_good = 0, .apart_most = 0, .spread_good = 0, .spread_most = 0,
    .volume_low = 1, .volume_good = 1, .volume_high = 2000, .cycles_most = 99,
};

static bool on_screen(const hands *h, const char *words) { return pk_ui_find(&h->os.ui, words) != NULL; }

static void what_can_be_touched_is_large_and_has_one_name(const hands *h)
{
    const pk_ui *u = &h->os.ui;
    CHECK(!u->g.too_much && u->spots < 96);
    for (int i = 0; i < u->spots; i++) {
        const pk_spot *a = &u->spot[i];
        bool good = a->at.w >= 40 && a->at.h >= 40 && a->words[0];
        for (int k = 0; k < i; k++) good = good && strcmp(a->words, u->spot[k].words);
        if (!good) { fprintf(stderr, "page %d: \"%s\" %d x %d\n", u->page, a->words, a->at.w, a->at.h); CHECK(!"it is too small, or its name is there twice"); }
    }
}

static void start_and_stop(void)
{
    hands *h = hands_new(S, NOON);
    rest(h, 0.5);
    CHECK(tap(h, "Protocols") && tap(h, "Colony PCR") && tap(h, "Start"));
    CHECK(h->os.m.state == PK_RUNS && h->os.ui.page == PK_LIVE);
    pass(h, 300);
    CHECK(tap(h, "Stop")); CHECK(h->os.m.state == PK_RUNS && strstr(h->os.ui.toast, "Hold it"));                // only touched
    CHECK(press(h, "Stop", 0.5)); CHECK(h->os.m.state == PK_RUNS);                                            // let go too early
    CHECK(tap(h, "Pause") && h->os.m.how.paused); rest(h, 1);
    CHECK(tap(h, "Go on") && !h->os.m.how.paused); rest(h, 1);
    h->os.ui.toast[0] = 0;                                                                         // (so the next check sees only what Skip itself says)
    CHECK(tap(h, "Skip") && h->os.m.state == PK_RUNS && strstr(h->os.ui.toast, "Hold it"));        // a short touch can't skip now: it can't be undone
    CHECK(hold(h, "Skip"));
    CHECK(hold(h, "Stop")); CHECK(h->os.m.state == PK_IDLE && h->os.ui.page == PK_HOME);
    rest(h, 0.3); CHECK(on_screen(h, "Again: Colony PCR"));
    hands_free(h);
}

static void a_finger_that_slips_off(void)
{
    hands *h = hands_new(S, NOON);
    rest(h, 0.3);
    pk_rect r = pk_ui_find(&h->os.ui, "Protocols")->at;
    pk_ui_touch(&h->os.ui, true, r.x + 40, r.y + 40); rest(h, 0.1);
    pk_ui_touch(&h->os.ui, true, r.x - 200, r.y + 300); rest(h, 0.1);
    pk_ui_touch(&h->os.ui, false, 0, 0); rest(h, 0.2);
    CHECK(h->os.ui.page == PK_HOME);
    // down and up between two frames: it still counts
    pk_ui_touch(&h->os.ui, true, r.x + 40, r.y + 40); pk_ui_touch(&h->os.ui, false, 0, 0); rest(h, 0.2);
    CHECK(h->os.ui.page == PK_LIST);
    hands_free(h);
}

static void writing_a_protocol(void)
{
    hands *h = hands_new(S, NOON);
    pk_protocol p;
    pk_say why;
    rest(h, 0.3);
    CHECK(tap(h, "New protocol") && h->os.ui.page == PK_EDIT);
    CHECK(tap(h, "Temperature") && keys(h, "57.5") && tap(h, "OK"));
    CHECK(tap(h, "Time") && keys(h, "45") && tap(h, "OK"));
    CHECK(tap(h, "Cycles of this stage") && keys(h, "35") && tap(h, "OK"));
    CHECK(tap(h, "Step 2.3") && tap(h, "Time") && keys(h, "130") && tap(h, "OK"));
    CHECK(tap(h, "+ Step") && tap(h, "Temperature") && keys(h, "80") && tap(h, "OK") && tap(h, "Speed") && keys(h, "20") && tap(h, "OK"));
    CHECK(tap(h, "Delete step"));
    CHECK(tap(h, "Step 2.2") && tap(h, "From cycle to cycle") && tap(h, "Temperature, each time") && keys(h, "0.5") && tap(h, "+ / \xE2\x80\x93") && tap(h, "OK") && tap(h, "OK"));
    CHECK(tap(h, "Zones") && tap(h, "Columns 9 to 12") && keys(h, "61") && tap(h, "OK") && tap(h, "OK"));
    CHECK(tap(h, "Temperature") && keys(h, "200")); CHECK(pk_ui_find(&h->os.ui, "OK")->off);             // the block can't do that
    CHECK(tap(h, "Cancel"));
    CHECK(tap(h, "Keep") && keys(h, "Primers of Tue-3") && tap(h, "OK"));
    CHECK(h->os.ui.page == PK_SHOW);
    CHECK(pk_library_open(&h->os.lib, "Primers of Tue-3", &p, &why));
    CHECK(p.stage[1].repeat == 35 && p.stage[1].n == 3 && p.stage[1].step[1].temp[0] == 575 && p.stage[1].step[1].temp[2] == 610 &&
          p.stage[1].step[1].hold == 45 && p.stage[1].step[1].more_temp == -50 && p.stage[1].step[2].hold == 90 && p.stage[1].step[2].rate == 100);
    // changed, and thrown away
    CHECK(tap(h, "Change") && tap(h, "Lid") && keys(h, "0") && tap(h, "OK") && tap(h, "Back") && tap(h, "Throw away"));
    CHECK(pk_library_open(&h->os.lib, "Primers of Tue-3", &p, &why) && p.lid == 105);
    // set for one run only: the protocol stays as it is
    CHECK(tap(h, "Volume") && keys(h, "50") && tap(h, "OK") && tap(h, "Start"));
    CHECK(h->os.m.p.volume == 50 && pk_library_open(&h->os.lib, "Primers of Tue-3", &p, &why) && p.volume == 25);
    hands_free(h);
}

static void names_that_are_taken(void)
{
    hands *h = hands_new(S, NOON);
    rest(h, 0.3);
    CHECK(tap(h, "New protocol") && tap(h, "Keep") && keys(h, "Colony PCR") && tap(h, "OK"));
    CHECK(h->os.ui.page == PK_EDIT && strstr(h->os.ui.toast, "There is one called Colony PCR already."));
    CHECK(tap(h, "Name") && keys(h, " b") && tap(h, "OK") && tap(h, "Keep")); CHECK(h->os.ui.page == PK_SHOW);
    CHECK(pk_library_find(&h->os.lib, "Colony PCR b") >= 0);
    CHECK(tap(h, "Copy")); CHECK(pk_library_find(&h->os.lib, "Colony PCR b 2") >= 0);
    CHECK(hold(h, "Delete")); CHECK(pk_library_find(&h->os.lib, "Colony PCR b 2") < 0 && pk_library_find(&h->os.lib, "Colony PCR b") >= 0);
    hands_free(h);
}

static void a_keyboard(void)
{
    hands *h = hands_new(S, NOON);
    pk_ui *u = &h->os.ui;
    rest(h, 0.3);
    CHECK(tap(h, "Protocols") && tap(h, "Colony PCR") && tap(h, "This run is called"));
    for (int i = 0; i < 12; i++) { pk_ui_key(u, "Backspace"); frame(h, 0.02f); }
    for (const char *c = "PLATE-0042\x01"; *c; c++) { char k[2] = { *c }; pk_ui_key(u, k); frame(h, 0.02f); }      // as a barcode reader types it
    pk_ui_key(u, "Enter"); rest(h, 0.3);
    SAME(u->called, "PLATE-0042");
    CHECK(tap(h, "Volume")); for (const char *c = "x427"; *c; c++) { char k[2] = { *c }; pk_ui_key(u, k); }                  // all between two frames
    pk_ui_key(u, "Backspace"); pk_ui_key(u, "Enter"); rest(h, 0.6); CHECK(u->pad.kind == PK_NO_PAD && u->p.volume == 42);   // (a key is two frames)
    CHECK(tap(h, "Lid")); pk_ui_key(u, "7"); pk_ui_key(u, "Escape"); rest(h, 0.3); CHECK(u->pad.kind == PK_NO_PAD && u->p.lid == 105);
    pk_ui_key(u, "Escape"); rest(h, 0.1); CHECK(u->page == PK_LIST);
    hands_free(h);
}

static void one_temperature(void)
{
    hands *h = hands_new(S, NOON);
    rest(h, 0.3);
    CHECK(tap(h, "Hold a temperature") && tap(h, "65 \xC2\xB0""C") && tap(h, "+") && tap(h, "How long") && keys(h, "1000") && tap(h, "OK") && tap(h, "Start"));
    CHECK(h->os.m.state == PK_HOLDS); pass(h, 200); NEAR(h->os.m.how.zone[0], 66, 0.3);
    CHECK(tap(h, "Change") && tap(h, "4 \xC2\xB0""C") && tap(h, "Change it")); pass(h, 200); NEAR(h->os.m.how.zone[0], 4, 0.4);
    pass(h, 700); CHECK(h->os.m.state == PK_DONE && h->os.ui.page == PK_LIVE);
    CHECK(tap(h, "OK")); CHECK(h->os.m.state == PK_IDLE);
    hands_free(h);
}

static void it_comes_back_to_what_runs(void)
{
    hands *h = hands_new(S, NOON);
    rest(h, 0.3);
    CHECK(tap(h, "Protocols") && tap(h, "Colony PCR") && tap(h, "Start") && tap(h, "Back") && tap(h, "Settings"));
    rest(h, 100); CHECK(h->os.ui.page == PK_LIVE);         // nobody touched it for a while
    CHECK(tap(h, "Back") && tap(h, "New protocol") && tap(h, "Temperature") && keys(h, "61"));
    pass(h, 6000); rest(h, 1);
    CHECK(h->os.m.state == PK_KEEPS && h->os.ui.page == PK_EDIT && h->os.ui.pad.kind == PK_NUMBER_PAD);          // who is writing isn't torn out of it
    CHECK(strstr(h->os.ui.toast, "ready"));
    CHECK(pk_os_sound(&h->os) == PK_CHIME && pk_os_sound(&h->os) == PK_NO_SOUND);
    h->block.t.broken = PK_LOOSE; pass(h, 2); rest(h, 0.2);
    CHECK(h->os.ui.page == PK_LIVE && h->os.m.state == PK_BROKEN && pk_os_sound(&h->os) == PK_SIREN);           // but for this
    h->block.t.broken = PK_WHOLE; CHECK(hold(h, "I have seen it")); CHECK(h->os.m.state == PK_IDLE);
    hands_free(h);
}

static void a_dark_screen_wakes_and_does_nothing_else(void)
{
    hands *h = hands_new(S, NOON);
    rest(h, 0.3);
    for (int i = 0; i < 700; i++) frame(h, 1);
    CHECK(h->os.ui.dim);
    CHECK(tap(h, "Protocols")); CHECK(!h->os.ui.dim && h->os.ui.page == PK_HOME);
    CHECK(tap(h, "Protocols")); CHECK(h->os.ui.page == PK_LIST);
    hands_free(h);
}

static void anybody_at_all(const pk_profile *its, bool beside, unsigned seed, int touches)
{
    // A finger that knows nothing touches what it likes; now and then the power goes, or a part breaks.
    hands *h = beside ? hands_beside(NOON) : hands_new(its, NOON);
    int seen[PK_PAGES] = { 0 }, runs = 0;
    pk_state was = PK_IDLE;
    rest(h, 0.3);
    for (int i = 0; i < touches; i++) {
        pk_ui *u = &h->os.ui;
        what_can_be_touched_is_large_and_has_one_name(h);
        seen[u->page]++;
        u->g.dry = i % 8 != 0;                             // (to draw it all takes most of the time)
        unsigned dice = rnd(&seed) % 100;
        if (dice < 82 && u->spots) {
            const pk_spot *s = &u->spot[rnd(&seed) % (unsigned)u->spots];
            char words[56];
            pk_copy(words, sizeof words, s->words);
            press(h, words, s->held && rnd(&seed) % 3 == 0 ? 0.9 : 0.05);
        } else if (dice < 88) {                            // drags
            int x = (int)(rnd(&seed) % 800), y = (int)(rnd(&seed) % 600);
            pk_ui_touch(u, true, x, y); frame(h, 0.03f);
            for (int k = 0; k < 6; k++) { x += (int)(rnd(&seed) % 81) - 40; y += (int)(rnd(&seed) % 161) - 80; pk_ui_touch(u, true, x, y); frame(h, 0.03f); }
            pk_ui_touch(u, false, 0, 0); rest(h, 0.1);
        } else if (dice < 96) pass(h, 1 + rnd(&seed) % 400);
        else if (dice == 96) { dark(h, 1 + rnd(&seed) % 2000); hands_power(h); rest(h, 0.1); }
        else if (dice == 96u + (beside && rnd(&seed) % 2)) { for (unsigned s = rnd(&seed) % 900; s; s--) { h->now += 1; pre_tick(&h->it, 1); } hands_power(h); rest(h, 0.1); }        // PuckOS alone
        else if (dice == 97 && beside) {
            pretend *it = &h->it;
            it->gone = rnd(&seed) % 8 == 0; it->deaf = rnd(&seed) % 8 == 0; it->says_no = rnd(&seed) % 6 == 0; it->wont_stop = rnd(&seed) % 6 == 0; it->bad_words = rnd(&seed) % 2;
            it->chop = rnd(&seed) % 2 ? 30 : 0; it->drops = rnd(&seed) % 2 ? 900 : 0;
            if (rnd(&seed) % 4 == 0) { pk_copy(it->title, sizeof it->title, "theirs"); pk_copy(it->name, sizeof it->name, "theirs"); }
        } else if (dice == 98 && beside) { h->it.gone = h->it.deaf = h->it.says_no = h->it.wont_stop = h->it.bad_words = false; h->it.chop = h->it.drops = 0; }
        else if (dice == 97) { h->block.t.broken = (pk_breakage)(rnd(&seed) % 5); h->block.t.where = (int)(rnd(&seed) % (unsigned)its->zones); }
        else if (dice == 98) { h->block.t.broken = PK_WHOLE; h->block.t.fuse_gone = false; }
        else h->disk.full = rnd(&seed) % 4 == 0;
        if (h->os.m.state == PK_RUNS && was != PK_RUNS) runs++;
        was = h->os.m.state;
        for (int z = 0; z < its->zones; z++) CHECK(h->block.t.zone[z] < its->hottest + 12);                     // whatever anybody does
        if (checks_failed) { fprintf(stderr, "after %d touches\n", i); break; }
    }
    int pages = 0;
    for (int i = 0; i < PK_PAGES; i++) pages += seen[i] > 0;
    printf("  %d touches on a %s: %d of %d pages, %d runs, %d protocols\n", touches, its->name, pages, PK_PAGES, runs, h->os.lib.n);
    CHECK(pages >= PK_PAGES - 1 && runs > 0);
    if (beside) {                                          // and with all of it mended, PuckOS and the instrument are at the same
        h->it.gone = h->it.deaf = h->it.says_no = h->it.wont_stop = h->it.bad_words = false; h->it.chop = h->it.drops = 0;
        pass(h, 120);
        if (h->os.m.state == PK_CUT) { hold(h, "End it"); pass(h, 30); }
        int waited = 0;
        while (!at_the_same(&h->it, &h->os.m, &h->scpi) && waited < 60) { pass(h, 1); waited++; }
        CHECK(waited < 60 && !h->it.strange);
        printf("  the instrument began %d runs, and was told %d times to stop one\n", h->it.runs_begun, h->it.aborts);
    }
    hands_free(h);
}

static void another_instrument(void)
{
    hands *h = hands_new(&BATH, NOON);
    rest(h, 0.3);
    printf("  a dry bath begins with %d protocols\n", h->os.lib.n);
    CHECK(h->os.lib.n > 1);
    CHECK(tap(h, "Hold a temperature") && tap(h, "37 \xC2\xB0""C"));
    CHECK(tap(h, "Start")); pass(h, 120); CHECK(h->os.m.state == PK_HOLDS); NEAR(h->os.m.how.zone[0], 37, 0.4);
    hands_free(h);
}

static void the_picture_file(void)
{
    hands *h = hands_new(S, NOON);
    rest(h, 0.3);
    uint8_t *png = malloc(pk_png_size(PK_SCREEN_W, PK_SCREEN_H));
    size_t n = pk_png(h->px, PK_SCREEN_W, PK_SCREEN_H, png);
    printf("  a picture of the screen is %zu KB\n", n / 1024);
    CHECK(n < pk_png_size(PK_SCREEN_W, PK_SCREEN_H) && n < 400000);
    unsigned seed = 1;                                     // and the worst there is: noise
    for (int i = 0; i < PK_SCREEN_W * PK_SCREEN_H; i++) h->px[i] = rnd(&seed) & 0xFFFFFF;
    CHECK(pk_png(h->px, PK_SCREEN_W, PK_SCREEN_H, png) < pk_png_size(PK_SCREEN_W, PK_SCREEN_H));
    free(png);
    hands_free(h);
}

static void a_second_tap_lands_on_what_came_up(void)
{
    hands *h = hands_new(S, NOON);
    pk_ui *u = &h->os.ui;
    rest(h, 0.3);
    CHECK(tap(h, "Protocols") && tap(h, "Colony PCR") && tap(h, "Start"));
    CHECK(hold(h, "Stop") && u->page == PK_HOME);
    rest(h, 0.4);
    const pk_spot *card = pk_ui_find(u, "Again: Colony PCR");
    CHECK(card);
    int x = card->at.x + card->at.w / 2, y = card->at.y + card->at.h / 2;
    // a fast double-tap on one spot: the first opens the protocol; the second, 0.08 s later, must not press Start under it
    pk_ui_touch(u, true, x, y); rest(h, 0.06); pk_ui_touch(u, false, 0, 0); rest(h, 0.08);
    CHECK(u->page == PK_SHOW);
    pk_ui_touch(u, true, x, y); rest(h, 0.06); pk_ui_touch(u, false, 0, 0); rest(h, 0.1);
    CHECK(u->page == PK_SHOW && h->os.m.state == PK_IDLE);  // it did not start a run
    // but a tap somewhere else straight after a change is fine (not a double-tap): Change opens the editor
    CHECK(tap(h, "Change") && u->page == PK_EDIT);
    hands_free(h);
}

static void a_forever_step_stays_forever(void)
{
    hands *h = hands_new(S, NOON);
    rest(h, 0.3);
    CHECK(tap(h, "Protocols") && tap(h, "Colony PCR") && tap(h, "Change") && h->os.ui.page == PK_EDIT);
    CHECK(tap(h, "Step 4.1"));                              // the "4 forever" step
    CHECK(h->os.ui.p.stage[3].step[0].hold == PK_FOREVER);
    CHECK(tap(h, "Time") && tap(h, "OK"));                  // OK with nothing typed
    CHECK(h->os.ui.p.stage[3].step[0].hold == PK_FOREVER); // still forever, not turned off (0 s)
    hands_free(h);
}

static void changing_a_hold_carries_its_time(void)
{
    hands *h = hands_new(S, NOON);
    pk_ui *u = &h->os.ui;
    rest(h, 0.3);
    CHECK(tap(h, "Hold a temperature") && tap(h, "Start"));
    CHECK(h->os.m.state == PK_HOLDS && u->page == PK_LIVE);
    u->hold_for = 600;                                     // a stale duration from an earlier screen
    CHECK(tap(h, "Change") && u->page == PK_HOLD_PAGE);
    CHECK(u->hold_for == PK_FOREVER);                      // it carried the hold's own time, not the stale one
    hands_free(h);
}

static void a_failed_copy_keeps_the_original(void)
{
    hands *h = hands_new(S, NOON);
    pk_ui *u = &h->os.ui;
    rest(h, 0.3);
    CHECK(tap(h, "Protocols") && tap(h, "Colony PCR") && u->page == PK_SHOW);
    h->disk.full = true;
    CHECK(tap(h, "Copy"));                                 // the disk won't take it
    SAME(u->p.name, u->was);                               // the page is the original again, not the phantom "Colony PCR 2"
    CHECK(pk_library_find(&h->os.lib, "Colony PCR 2") < 0);
    h->disk.full = false;
    hold(h, "Delete");                                     // delete what is shown: the original
    CHECK(pk_library_find(&h->os.lib, "Colony PCR") < 0 && strstr(u->toast, "gone"));
    hands_free(h);
}

static void puck_run_wont_take_a_bad_field(void)
{
    char out[4000];
    hands *h = hands_new(S, NOON);
    rest(h, 1);
    // "0x10" is hex 16: it must not slip through as a volume of 16 µL
    tell(h, out, sizeof out, "{\"ask\":\"do\",\"what\":\"run\",\"with\":{\"protocol\":\"Colony PCR\",\"volume\":\"0x10\"}}");
    CHECK(strstr(out, "\"ok\":false") && h->os.m.state == PK_IDLE);
    // a plain decimal volume is taken
    tell(h, out, sizeof out, "{\"ask\":\"do\",\"what\":\"run\",\"with\":{\"protocol\":\"Colony PCR\",\"volume\":\"30\"}}");
    CHECK(strstr(out, "\"ok\":true") && h->os.m.state == PK_RUNS && h->os.m.p.volume == 30);
    hands_free(h);
    // a spoken run name longer than a name field is cut to fit, not dropped (which would name the run after the protocol)
    hands *h2 = hands_new(S, NOON);
    rest(h2, 1);
    tell(h2, out, sizeof out, "{\"ask\":\"do\",\"what\":\"run\",\"with\":{\"protocol\":\"Colony PCR\",\"called\":\"the name of a run that is longer than the field it has to fit in\"}}");
    CHECK(strstr(out, "\"ok\":true") && h2->os.m.called[0] == 't' && strcmp(h2->os.m.called, "Colony PCR") != 0);
    hands_free(h2);
}

static void a_paused_hold_resumes_at_the_screen(void)
{
    hands *h = hands_new(S, NOON);
    pk_say why;
    rest(h, 0.3);
    CHECK(tap(h, "Hold a temperature") && tap(h, "Start") && h->os.m.state == PK_HOLDS);
    CHECK(pk_machine_pause(&h->os.m, true, "by Puck", &why) && h->os.m.how.paused);   // as Puck would
    rest(h, 0.5);
    CHECK(on_screen(h, "Go on"));                          // the screen offers to resume it
    CHECK(tap(h, "Go on") && !h->os.m.how.paused);         // and it does
    hands_free(h);
}

static void a_protocol_named_like_a_button(void)
{
    hands *h = hands_new(S, NOON);
    pk_protocol p = pk_protocol_new(S, "Back");
    pk_say why;
    CHECK(pk_library_keep(&h->os.lib, &p, NULL, &why));
    rest(h, 0.3);
    CHECK(tap(h, "Protocols"));
    CHECK(tap(h, "Back") && h->os.ui.page == PK_SHOW && !strcmp(h->os.ui.p.name, "Back"));  // the chip, not the Back button, wins its tap
    hands_free(h);
}

static void escape_twice_keeps_the_changes(void)
{
    hands *h = hands_new(S, NOON);
    pk_ui *u = &h->os.ui;
    rest(h, 0.3);
    CHECK(tap(h, "Protocols") && tap(h, "Colony PCR") && tap(h, "Change") && u->page == PK_EDIT);
    CHECK(tap(h, "Temperature") && keys(h, "61") && tap(h, "OK"));
    CHECK(u->p.stage[1].step[0].temp[0] == 610);
    pk_ui_key(u, "Escape"); rest(h, 0.2);                  // asks "Keep the changes?"
    CHECK(u->pad.kind == PK_ASK_PAD);
    pk_ui_key(u, "Escape"); rest(h, 0.2);                  // Escape closes the question; it doesn't throw the changes away
    CHECK(u->pad.kind == PK_NO_PAD && u->page == PK_EDIT && u->p.stage[1].step[0].temp[0] == 610);
    hands_free(h);
}

int main(int n, char **v)
{
    if (n > 1) {                                           // "monkey 3": build.sh runs several of them side by side
        test_now = "a_finger_that_knows_nothing";
        unsigned which = (unsigned)atoi(v[1]);
        anybody_at_all(which % 5 == 4 ? &BATH : S, which >= 10, 11 + which * 1000, which < 10 ? 3000 : 2000);
        DONE();
    }
    TEST(start_and_stop); TEST(a_finger_that_slips_off); TEST(writing_a_protocol); TEST(names_that_are_taken); TEST(a_keyboard); TEST(one_temperature);
    TEST(it_comes_back_to_what_runs); TEST(a_dark_screen_wakes_and_does_nothing_else); TEST(another_instrument);
    TEST(the_picture_file);
    TEST(a_second_tap_lands_on_what_came_up); TEST(a_forever_step_stays_forever); TEST(changing_a_hold_carries_its_time);
    TEST(a_failed_copy_keeps_the_original); TEST(a_protocol_named_like_a_button); TEST(escape_twice_keeps_the_changes);
    TEST(a_paused_hold_resumes_at_the_screen); TEST(puck_run_wont_take_a_bad_field);
    DONE();
}
