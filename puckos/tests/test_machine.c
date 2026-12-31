#define _POSIX_C_SOURCE 200809L
#include "check.h"
#include "../src/clock.h"
#include "../src/library.h"
#include "../src/machine.h"
#include "../src/own.h"

#include <sys/stat.h>
#include <unistd.h>

static const pk_profile *S = &PK_SIMPLIAMP;
#define NOON 1798545600.0        // Dec 29, 2026, 12:00

typedef struct { pk_memory disk; pk_sim_block block; pk_own own; pk_settings set; pk_machine m; double now; } instrument;

static void on(instrument *i)                // the power comes back, or it is switched on
{
    pk_own_begin(&i->own, S, &i->block.b);
    pk_settings_read(&i->set, &i->disk.f, "SimpliAmp");
    pk_machine_begin(&i->m, S, &i->disk.f, &i->own.d, &i->set, i->now);
}

static void fresh(instrument *i)
{
    for (int k = 0; k < PK_MEMORY_FILES; k++) free(i->disk.file[k].data);
    memset(i, 0, sizeof *i);
    pk_memory_begin(&i->disk);
    pk_sim_block_begin(&i->block, S, 23);
    i->now = NOON;
    on(i);
}

static void go(instrument *i, double seconds)
{
    for (double s = 0; s < seconds - 1e-6; s += 0.5) { i->now += 0.5; pk_machine_tick(&i->m, 0.5f, i->now); }
}

static void dark(instrument *i, double seconds)            // no power: the block goes to where the room is
{
    pk_want off = { 0 };
    pk_feel f;
    for (double s = 0; s < seconds && s < 4000; s += 1) pk_thermal_tick(&i->block.t, 1, &off, &f);
    i->now += seconds;
}

static const char *file(instrument *i, const char *name)
{
    static char text[PK_PROTOCOL_TEXT + PK_RECORD_TEXT];
    return i->disk.f.read(&i->disk.f, name, text, sizeof text) < 0 ? NULL : text;
}

static const char *last_record(instrument *i)
{
    pk_record r;
    return pk_records(&i->disk.f, &r, 1, 0, NULL) ? file(i, r.file) : "";
}

static void a_run_and_its_record(void)
{
    static instrument i;
    pk_say why;
    fresh(&i);
    CHECK(i.m.state == PK_IDLE && i.m.news_n == 0 && !i.m.trouble.words[0]);
    pk_protocol p = pk_protocol_new(S, "Colony PCR");
    CHECK(pk_machine_run(&i.m, &p, "  plate 3\t", "here", &why));
    SAME(i.m.called, "plate 3");
    CHECK(!pk_machine_run(&i.m, &p, "another", "here", &why)); SAME(why.words, "It is at work already.");
    CHECK(!pk_machine_hold(&i.m, 37, 0, 60, "here", &why));
    CHECK(file(&i, "now") != NULL);
    go(&i, 600);
    CHECK(i.m.state == PK_RUNS && i.m.how.at.stage == 1 && i.m.how.left > 3000);
    CHECK(pk_machine_pause(&i.m, true, "here", &why) && pk_machine_pause(&i.m, true, "here", &why)); go(&i, 120);
    CHECK(pk_machine_pause(&i.m, false, "by Puck", &why)); go(&i, 5);
    CHECK(pk_machine_next(&i.m, "here", &why));
    go(&i, 6000);
    CHECK(i.m.state == PK_KEEPS && i.m.news == PK_FINISHED && i.m.news_n == 1);
    CHECK(!pk_machine_next(&i.m, "here", &why) && !pk_machine_pause(&i.m, true, "here", &why));
    go(&i, 3600);
    CHECK(pk_machine_stop(&i.m, "here", &why));
    CHECK(i.m.state == PK_IDLE && !file(&i, "now"));
    go(&i, 5);
    CHECK(!i.m.how.on && !i.m.how.lid_on);
    const char *r = last_record(&i);
    printf("%s\n", r);
    CHECK(strstr(r, "called: plate 3\nprotocol: Colony PCR\nvolume: 25\nlid: 105\nbegan: 2026-12-29 12:00:00\n") != NULL);
    CHECK(strstr(r, "end: finished\n") && strstr(r, "- 12:10 paused here, at cycle 3 of 30\n- 12:12 on again by Puck, after 2 min\n") &&
          strstr(r, "a step skipped here, at cycle 3 of 30") && strstr(r, "taken out here: until then it was kept at 4"));
    pk_record rec;
    CHECK(pk_record_read(r, &rec)); SAME(rec.called, "plate 3"); SAME(rec.end, "finished");
    NEAR(rec.began, NOON, 0.5); CHECK(rec.ended > NOON + 4000 && rec.ended < NOON + 6500);
    CHECK(!pk_machine_stop(&i.m, "here", &why));
}

static void one_that_does_not_end_cold(void)
{
    static instrument i;
    pk_say why;
    fresh(&i);
    pk_protocol p = { .name = "Heat kill", .volume = 25, .lid = 105, .zones = 3, .n = 1 };
    p.stage[0] = (pk_stage){ 1, 1, { pk_step_of(S, 80, 60) } };
    CHECK(pk_machine_run(&i.m, &p, NULL, "here", &why)); SAME(i.m.called, "Heat kill");
    go(&i, 400);
    CHECK(i.m.state == PK_DONE && !file(&i, "now") && !i.m.how.on && i.m.news == PK_FINISHED);
    on(&i);                                                // off and on again: nothing goes on
    CHECK(i.m.state == PK_IDLE && i.m.news_n == 0);
    CHECK(pk_machine_run(&i.m, &p, NULL, "here", &why)); go(&i, 400);
    CHECK(i.m.state == PK_DONE && pk_machine_seen(&i.m, &why) && i.m.state == PK_IDLE);
    CHECK(pk_records(&i.disk.f, &(pk_record){ 0 }, 1, 0, NULL) == 1);
}

static void a_step_that_waits(void)
{
    static instrument i;
    pk_say why;
    fresh(&i);
    pk_protocol p = { .name = "Add the enzyme", .volume = 25, .lid = 105, .zones = 3, .n = 1 };
    p.stage[0] = (pk_stage){ 1, 2, { pk_step_of(S, 80, PK_FOREVER), pk_step_of(S, 72, 60) } };
    CHECK(pk_machine_run(&i.m, &p, NULL, "here", &why)); go(&i, 900);
    CHECK(i.m.state == PK_RUNS && i.m.how.phase == PK_WAIT && i.m.news == PK_WAITS && i.m.news_n == 1);
    CHECK(pk_machine_next(&i.m, "here", &why)); go(&i, 20);
    CHECK(!pk_machine_next(&i.m, "here", &why));           // its last step
    go(&i, 200);
    CHECK(i.m.state == PK_DONE && strstr(last_record(&i), "sent on here"));
}

static void holding(void)
{
    static instrument i;
    pk_say why;
    fresh(&i);
    CHECK(!pk_machine_hold(&i.m, 130, 0, PK_FOREVER, "here", &why)); CHECK(strstr(why.words, "The block goes from 0 to 100"));
    CHECK(pk_machine_hold(&i.m, 37, 0, PK_FOREVER, "here", &why)); go(&i, 300);
    CHECK(i.m.state == PK_HOLDS && i.m.news_n == 0); NEAR(i.m.how.zone[0], 37, 0.3);
    double began = i.m.began;
    CHECK(pk_machine_hold(&i.m, 42, 0, PK_FOREVER, "here", &why)); go(&i, 60);           // another temperature, meanwhile
    NEAR(i.m.how.zone[0], 42, 0.3); CHECK(i.m.began == began);
    dark(&i, 60); on(&i);
    CHECK(i.m.state == PK_HOLDS);
    CHECK(pk_machine_stop(&i.m, "here", &why) && i.m.state == PK_IDLE);
    CHECK(pk_records(&i.disk.f, &(pk_record){ 0 }, 1, 0, NULL) == 0);            // (nobody needs a record of that)
    CHECK(pk_machine_hold(&i.m, 37, 0, 120, "here", &why)); go(&i, 400);
    CHECK(i.m.state == PK_DONE && i.m.news == PK_FINISHED);
}

static void the_power_goes(void)
{
    // Anywhere in a run, for a short while: it goes on, nothing is left out, and no step gets less than its time but for
    // what the last look at it was old.
    static instrument i;
    unsigned seed = 7;
    pk_say why;
    pk_protocol p = { .name = "Short", .volume = 25, .lid = 105, .zones = 3, .n = 3 };
    p.stage[0] = (pk_stage){ 1, 1, { pk_step_of(S, 95, 60) } };
    p.stage[1] = (pk_stage){ 6, 2, { pk_step_of(S, 95, 20), pk_step_of(S, 60, 40) } };
    p.stage[2] = (pk_stage){ 1, 1, { pk_step_of(S, 4, PK_FOREVER) } };
    for (int k = 0; k < 60; k++) {
        fresh(&i);
        CHECK(pk_machine_run(&i.m, &p, NULL, "here", &why));
        double held[3][6][2] = { 0 };
        int cuts = 0;
        for (int t = 0; t < 40000 && i.m.state == PK_RUNS; t++) {
            go(&i, 0.5);
            pk_place at = i.m.how.at;
            if (i.m.how.phase == PK_HOLD && at.stage < 2) held[at.stage][at.cycle][at.step] += 0.5;
            if (rnd(&seed) % 700 == 0 && cuts < 5) {
                cuts++;
                dark(&i, 1 + rnd(&seed) % 500); on(&i);
                CHECK(i.m.state == PK_RUNS && strstr(i.m.trouble.words, "The power was out for"));
            }
        }
        CHECK(i.m.state == PK_KEEPS);
        CHECK(held[0][0][0] >= 60 - 1 && held[0][0][0] <= 60 + 16 * cuts + 1);
        for (int c = 0; c < 6; c++) {
            CHECK(held[1][c][0] >= 19 && held[1][c][0] <= 21 + 16 * cuts);
            CHECK(held[1][c][1] >= 39 && held[1][c][1] <= 41 + 16 * cuts);
        }
        int noted = 0;
        for (const char *s = last_record(&i); (s = strstr(s, "the power was out")); s++) noted++;
        CHECK(noted == cuts);
    }
}

static void for_long(void)
{
    static instrument i;
    pk_say why;
    pk_protocol p = pk_protocol_new(S, "Colony PCR");
    fresh(&i);
    CHECK(pk_machine_run(&i.m, &p, NULL, "here", &why)); go(&i, 900);
    dark(&i, 3 * 3600); on(&i);
    CHECK(i.m.state == PK_CUT && i.m.news == PK_WAITS); go(&i, 60);
    CHECK(i.m.state == PK_CUT && !i.m.how.on);
    SAME(i.m.trouble.words, "The power was out for 3 h 00 min, at cycle 5 of 30.");
    CHECK(!pk_machine_run(&i.m, &p, NULL, "here", &why) && !pk_machine_hold(&i.m, 37, 0, 60, "here", &why));
    dark(&i, 30); on(&i);                                  // and again, before anybody has said anything: it is all still there
    CHECK(i.m.state == PK_CUT || i.m.state == PK_RUNS);
    if (i.m.state == PK_CUT) CHECK(pk_machine_answer(&i.m, true, "here", &why));
    go(&i, 6000);
    CHECK(i.m.state == PK_KEEPS);
    double ended = i.m.ended;
    dark(&i, 20 * 3600); on(&i);
    CHECK(i.m.state == PK_KEEPS && fabs(i.m.ended - ended) < 1); SAME(i.m.end, "finished");    // what is kept cold is kept cold again,
    go(&i, 1); CHECK(i.m.how.zone[0] > 15); go(&i, 120); CHECK(i.m.state == PK_KEEPS && fabsf(i.m.how.zone[0] - 4) < 0.5f && fabs(i.m.ended - ended) < 1);
    CHECK(!strncmp(i.m.since_cut.words, "The power was out for 20 h 0", 28));  // and it says that it wasn't, for so long
    CHECK(pk_machine_stop(&i.m, "here", &why)); dark(&i, 5); on(&i); CHECK(i.m.state == PK_IDLE);

    fresh(&i);                                             // "no"
    CHECK(pk_machine_run(&i.m, &p, NULL, "here", &why)); go(&i, 900); dark(&i, 9000); on(&i);
    CHECK(pk_machine_answer(&i.m, false, "by Puck", &why) && i.m.state == PK_IDLE && !file(&i, "now"));
    CHECK(strstr(last_record(&i), "end: ended by Puck after a power cut, at cycle 5 of 30\n"));

    i.set.cut = PK_CUT_GO_ON; pk_settings_write(&i.set, &i.disk.f);
    CHECK(pk_machine_run(&i.m, &p, NULL, "here", &why)); go(&i, 900); dark(&i, 90000); on(&i); CHECK(i.m.state == PK_RUNS);
    i.set.cut = PK_CUT_ASK; pk_settings_write(&i.set, &i.disk.f);
    go(&i, 5); dark(&i, 2); on(&i); CHECK(i.m.state == PK_CUT);
    CHECK(pk_machine_stop(&i.m, "here", &why) && i.m.state == PK_IDLE);

    // a clock that lost the time: nobody knows how long
    i.set.cut = PK_CUT_SHORT; pk_settings_write(&i.set, &i.disk.f);
    CHECK(pk_machine_run(&i.m, &p, NULL, "here", &why)); go(&i, 900); i.now = 100; on(&i);
    CHECK(i.m.state == PK_CUT && strstr(i.m.trouble.words, "for some time"));
}

static void paused_when_the_power_went(void)
{
    static instrument i;
    pk_say why;
    pk_protocol p = pk_protocol_new(S, "Colony PCR");
    fresh(&i);
    CHECK(pk_machine_run(&i.m, &p, NULL, "here", &why)); go(&i, 900);
    CHECK(pk_machine_pause(&i.m, true, "here", &why)); go(&i, 30);
    pk_place at = i.m.how.at;
    dark(&i, 60); on(&i); go(&i, 600);
    CHECK(i.m.state == PK_RUNS && i.m.how.paused && i.m.how.at.cycle == at.cycle && i.m.how.at.step == at.step);
    CHECK(pk_machine_pause(&i.m, false, "here", &why)); go(&i, 300);
    CHECK(i.m.how.at.cycle > at.cycle);
}

static void stopped_is_stopped(void)
{
    static instrument i;
    pk_say why;
    pk_protocol p = pk_protocol_new(S, "Colony PCR");
    fresh(&i);
    CHECK(pk_machine_run(&i.m, &p, NULL, "here", &why)); go(&i, 900);
    CHECK(pk_machine_stop(&i.m, "by Puck", &why));
    CHECK(strstr(last_record(&i), "end: stopped by Puck, at cycle 5 of 30\n"));
    dark(&i, 1); on(&i); go(&i, 60);
    CHECK(i.m.state == PK_IDLE && !i.m.how.on && i.m.how.zone[0] < 80);
}

static void a_fault(void)
{
    static instrument i;
    pk_say why;
    pk_protocol p = pk_protocol_new(S, "Colony PCR");
    fresh(&i);
    CHECK(pk_machine_run(&i.m, &p, NULL, "here", &why)); go(&i, 900);
    i.block.t.broken = PK_LOOSE; i.block.t.where = 2; go(&i, 2);
    CHECK(i.m.state == PK_BROKEN && i.m.news == PK_ALARM && !i.m.how.on);
    CHECK(strstr(i.m.trouble.words, "Zone 3: its sensor"));
    CHECK(strstr(last_record(&i), "end: broken off at cycle 5 of 30. Zone 3") && !file(&i, "now"));
    CHECK(!pk_machine_run(&i.m, &p, NULL, "here", &why) && !pk_machine_hold(&i.m, 37, 0, 60, "here", &why));
    go(&i, 60); CHECK(i.m.news_n == 1);                    // said once
    CHECK(pk_machine_seen(&i.m, &why)); go(&i, 1);
    CHECK(i.m.state == PK_BROKEN);                         // seen, but not mended: it is there again
    i.block.t.broken = PK_WHOLE;
    CHECK(pk_machine_seen(&i.m, &why)); go(&i, 5);
    CHECK(i.m.state == PK_IDLE && pk_machine_run(&i.m, &p, NULL, "here", &why));
}

static void a_disk_that_takes_nothing(void)
{
    static instrument i;
    pk_say why;
    pk_protocol p = pk_protocol_new(S, "Colony PCR");
    fresh(&i);
    i.disk.full = true;
    CHECK(pk_machine_run(&i.m, &p, NULL, "here", &why)); go(&i, 900);
    CHECK(i.m.state == PK_RUNS && i.m.cannot_keep);        // the run is worth more than its record
    CHECK(strstr(i.m.notes, "its place couldn't be kept"));
    i.disk.full = false; go(&i, 60);
    CHECK(!i.m.cannot_keep && file(&i, "now"));
}

static void what_was_kept_is_broken(void)
{
    // Whatever stands in the file, it doesn't fall over, and it doesn't heat up something that no one asked for.
    static instrument i;
    static char good[PK_PROTOCOL_TEXT], bad[PK_PROTOCOL_TEXT];
    unsigned seed = 3;
    pk_say why;
    pk_protocol p = pk_protocol_new(S, "Colony PCR");
    fresh(&i);
    CHECK(pk_machine_run(&i.m, &p, NULL, "here", &why)); go(&i, 900);
    pk_copy(good, sizeof good, file(&i, "now"));
    int went_on = 0, asked = 0, lost = 0;
    for (int k = 0; k < 3000; k++) {
        size_t n = strlen(good);
        memcpy(bad, good, n + 1);
        for (int c = 0; c < 1 + (int)(rnd(&seed) % 3); c++) {
            size_t at = rnd(&seed) % n;
            switch (rnd(&seed) % 3) {
            case 0: bad[at] = (char)(1 + rnd(&seed) % 126); break;
            case 1: bad[at] = 0; n = at ? at : 1; break;
            default: memmove(bad + at, bad + at + 1, strlen(bad + at)); n = strlen(bad) ? strlen(bad) : 1;
            }
        }
        fresh(&i);
        i.now += 905;
        i.disk.f.write(&i.disk.f, "now", bad, strlen(bad));
        on(&i); go(&i, 3);
        CHECK(i.m.state == PK_RUNS || i.m.state == PK_HOLDS || i.m.state == PK_CUT || i.m.state == PK_IDLE || i.m.state == PK_DONE || i.m.state == PK_KEEPS);
        if (i.m.state == PK_RUNS) { went_on++; CHECK(pk_protocol_check(&i.m.p, S, &why) != PK_NOT); }
        else if (i.m.state == PK_CUT) asked++;
        else if (i.m.state == PK_IDLE) { lost++; CHECK(strstr(i.m.trouble.words, "its place is lost") && i.m.news == PK_WAITS && !file(&i, "now")); }
    }
    printf("3000 broken files: %d went on, %d asked, %d lost\n", went_on, asked, lost);
    CHECK(went_on > 300 && lost > 500);
}

static void the_library(void)
{
    static pk_memory disk;
    static pk_kept kept[PK_KEPT_MOST];
    pk_library l;
    pk_say why;
    pk_protocol p, q;
    char name[PK_NAME];
    pk_memory_begin(&disk);
    pk_library_begin(&l, S, &disk.f, kept);
    CHECK(l.n == 0);
    pk_library_fill(&l);
    CHECK(l.n == 8);
    for (int i = 0; i < l.n; i++) {
        CHECK(pk_library_open(&l, l.kept[i].name, &p, &why) && !l.kept[i].bad && l.kept[i].seconds > 60);
        CHECK(pk_protocol_check(&p, S, &why) == PK_FINE);  // none of them with a warning
        printf("  %-30s %-20s %3d cycles %6d s %s\n", l.kept[i].name, l.kept[i].folder, l.kept[i].cycles, l.kept[i].seconds, why.words);
    }
    CHECK(pk_library_open(&l, "colony pcr", &p, &why));
    CHECK(!pk_library_keep(&l, &p, NULL, &why)); SAME(why.words, "There is one called Colony PCR already.");
    pk_library_free_name(&l, name, sizeof name, "Colony PCR"); SAME(name, "Colony PCR 2");
    pk_copy(p.name, sizeof p.name, name); CHECK(pk_library_keep(&l, &p, NULL, &why));
    pk_library_free_name(&l, name, sizeof name, "Colony PCR 2"); SAME(name, "Colony PCR 3");
    pk_copy(p.name, sizeof p.name, "Colony PCR 10"); CHECK(pk_library_keep(&l, &p, NULL, &why));
    CHECK(pk_library_find(&l, "Colony PCR 10") == pk_library_find(&l, "Colony PCR 2") + 1);
    pk_library_used(&l, "Colony PCR 2", 200); pk_library_used(&l, "Touchdown PCR", 300); pk_library_used(&l, "Colony PCR", 100);
    int latest[2];
    CHECK(pk_library_latest(&l, latest, 2) == 2); SAME(kept[latest[0]].name, "Touchdown PCR"); SAME(kept[latest[1]].name, "Colony PCR 2");
    // another name, for one that is there: the old one goes, and when it was used stays with it
    CHECK(pk_library_open(&l, "Colony PCR 2", &p, &why)); pk_copy(p.name, sizeof p.name, "../../etc/passwd. \xC3\xA9\x02");
    int n = l.n;
    CHECK(pk_library_keep(&l, &p, "Colony PCR 2", &why) && l.n == n && pk_library_find(&l, "Colony PCR 2") < 0);
    int i = pk_library_find(&l, "../../etc/passwd. \xC3\xA9");
    CHECK(i >= 0 && kept[i].used == 200 && pk_library_open(&l, kept[i].name, &q, &why)); SAME(q.name, "../../etc/passwd. \xC3\xA9");
    pk_copy(p.name, sizeof p.name, "colony pcr"); CHECK(!pk_library_keep(&l, &p, "Touchdown PCR", &why));         // onto one that is there
    CHECK(pk_library_forget(&l, "Colony PCR 10") && pk_library_find(&l, "Colony PCR 10") < 0 && !pk_library_forget(&l, "nothing"));
    disk.f.write(&disk.f, "protocols/Broken", "PuckOS protocol 1\nname: Broken one\nstage x3\n95 for ages\n", 56);
    pk_library_look(&l);
    i = pk_library_find(&l, "Broken one");
    CHECK(i >= 0 && kept[i].bad && strstr(kept[i].why.words, "Line 4"));
    disk.full = true; pk_copy(p.name, sizeof p.name, "New"); CHECK(!pk_library_keep(&l, &p, NULL, &why)); SAME(why.words, "It couldn't be kept: the disk doesn't take it.");
}

static void a_name_stays_in_its_folder(void)
{
    static const char *BAD[] = { "", "/etc/passwd", "..", "../x", "a/../b", "a/b/c", "a//b", "a/", "protocols/x.new", "a\nb", "protocols/..", "." };
    char out[PK_FILE];
    for (unsigned i = 0; i < sizeof BAD / sizeof *BAD; i++) {
        CHECK(!pk_file_fine(BAD[i]));
        pk_file_called(out, sizeof out, "protocols", BAD[i]);
        if (*BAD[i]) CHECK(pk_file_fine(out));
        CHECK(!strstr(out, "..") && !strchr(out + 10, '/'));
    }
}

static void count_names(void *with, const char *name) { (void)name; ++*(int *)with; }

static void a_real_disk(void)
{
    static pk_disk d;
    char where[300], text[64], at[400];
    const char *tmp = getenv("PK_TEST_DISK");
    if (!tmp) { printf("(no PK_TEST_DISK: not tried on a real disk)\n"); return; }
    pk_format(where, sizeof where, "%s/puckos", tmp);
    CHECK(pk_disk_begin(&d, where));
    const char *left[] = { "key", "protocols/x", "protocols/y.new", "protocols/link" };                         // by the last time
    for (size_t i = 0; i < sizeof left / sizeof *left; i++) { pk_format(at, sizeof at, "%s/%s", where, left[i]); unlink(at); }
    CHECK(d.f.read(&d.f, "protocols/x", text, sizeof text) == -1);
    CHECK(d.f.write(&d.f, "protocols/x", "one", 3) && d.f.write(&d.f, "protocols/x", "two!", 4));
    CHECK(d.f.read(&d.f, "protocols/x", text, sizeof text) == 4); SAME(text, "two!");
    CHECK(d.f.read(&d.f, "protocols/x", text, 4) == -1);   // no room for all of it: not half of it
    pk_format(at, sizeof at, "%s/protocols/y.new", where);
    FILE *half = fopen(at, "w"); CHECK(half != NULL); if (half) fclose(half);    // left over from a power cut
    int n = 0;
    CHECK(d.f.list(&d.f, "protocols", count_names, &n) == 1 && n == 1);
    CHECK(!d.f.write(&d.f, "../x", "no", 2) && !d.f.forget(&d.f, "..") && !d.f.forget(&d.f, "protocols"));       // a folder never goes
    pk_format(at, sizeof at, "%s/protocols/link", where);
    CHECK(!symlink("/etc/hostname", at)); CHECK(d.f.read(&d.f, "protocols/link", text, sizeof text) == -1);
    CHECK(d.f.forget(&d.f, "protocols/x") && !d.f.forget(&d.f, "protocols/x"));
    struct stat is;
    CHECK(d.f.write(&d.f, "key", "k", 1)); pk_format(at, sizeof at, "%s/key", where); CHECK(!stat(at, &is) && (is.st_mode & 0777) == 0600);
}

static void the_clock(void)
{
    char w[40];
    pk_date d = pk_date_of(NOON);
    CHECK(d.year == 2026 && d.month == 12 && d.day == 29 && d.hour == 12 && d.weekday == 2);
    for (double t = 0; t < 4e9; t += 86400 * 7 + 12345) { d = pk_date_of(t); CHECK(pk_time_of(&d) == t); }
    pk_when_words(w, sizeof w, NOON, NOON + 3600); SAME(w, "12:00");
    pk_when_words(w, sizeof w, NOON, NOON + 80000); SAME(w, "yesterday at 12:00");
    pk_when_words(w, sizeof w, NOON + 80000, NOON); SAME(w, "tomorrow at 10:13");
    pk_when_words(w, sizeof w, NOON, NOON + 864000); SAME(w, "Dec 29, 12:00");
    pk_at_words(w, sizeof w, NOON, NOON + 864000); SAME(w, "on Dec 29, 12:00");
    pk_at_words(w, sizeof w, NOON, NOON); SAME(w, "at 12:00"); pk_at_words(w, sizeof w, NOON + 80000, NOON); SAME(w, "tomorrow at 10:13");
    pk_when_words(w, sizeof w, NOON, NOON + 86400.0 * 400); SAME(w, "Dec 29, 2026");
}

static void many_records(void)
{
    static instrument i;
    pk_say why;
    pk_record r[5];
    int all;
    fresh(&i);
    pk_protocol p = { .name = "Kill", .volume = 25, .lid = 0, .zones = 3, .n = 1 };
    p.stage[0] = (pk_stage){ 1, 1, { pk_step_of(S, 30, 1) } };
    for (int k = 0; k < 12; k++) {
        char called[20];
        pk_format(called, sizeof called, "run %d", k);
        CHECK(pk_machine_run(&i.m, &p, called, "here", &why)); go(&i, 60); CHECK(i.m.state == PK_DONE);
    }
    CHECK(pk_records(&i.disk.f, r, 5, 0, &all) == 5 && all == 12); SAME(r[0].called, "run 11"); SAME(r[4].called, "run 7");
    CHECK(pk_records(&i.disk.f, r, 5, 10, &all) == 2); SAME(r[1].called, "run 0");
}

int main(void)
{
    TEST(a_run_and_its_record); TEST(one_that_does_not_end_cold); TEST(a_step_that_waits); TEST(holding); TEST(the_power_goes);
    TEST(for_long); TEST(paused_when_the_power_went); TEST(stopped_is_stopped); TEST(a_fault); TEST(a_disk_that_takes_nothing);
    TEST(what_was_kept_is_broken); TEST(the_library); TEST(a_name_stays_in_its_folder); TEST(a_real_disk); TEST(the_clock); TEST(many_records);
    DONE();
}
