#include "check.h"
#include "../src/protocol.h"

static const pk_profile *S = &PK_SIMPLIAMP;

static const char *COLONY =
    "PuckOS protocol 1\n"
    "name: Colony PCR\n"
    "folder: Everyday\n"
    "volume: 25\n"
    "lid: 105\n"
    "\n"
    "stage x1\n"
    "  95 for 3m\n"
    "\n"
    "stage x30\n"
    "  95 for 15s\n"
    "  60 for 30s\n"
    "  72 for 1m\n"
    "\n"
    "stage x1\n"
    "  72 for 5m\n"
    "\n"
    "stage x1\n"
    "  4 forever\n";

static bool reads(const char *text, pk_protocol *p, pk_say *why) { return pk_protocol_read(text, S, p, why); }

static void what_is_written_reads_the_same(void)
{
    pk_protocol p, q;
    pk_say why;
    static char text[PK_PROTOCOL_TEXT];
    CHECK(reads(COLONY, &p, &why));
    SAME(why.words, "");
    CHECK(p.n == 4 && p.stage[1].repeat == 30 && p.stage[1].n == 3 && p.stage[1].step[1].temp[2] == 600);
    CHECK(pk_protocol_write(&p, text, sizeof text) == (int)strlen(COLONY));
    SAME(text, COLONY);
    pk_protocol made = pk_protocol_new(S, "Colony PCR");
    pk_copy(made.folder, sizeof made.folder, "Everyday");
    pk_protocol_write(&made, text, sizeof text);
    SAME(text, COLONY);

    const char *all = "PuckOS protocol 1\nname: Touchdown é\nvolume: 50\nlid: off\n\nstage x12\n"
                      "  98 for 10s, speed 50%\n  58.5/60/62.5 for 30s, -0.50C a cycle from 2\n"
                      "  72 for 1m30s, +5s a cycle from 11\n\nstage x1\n  4 forever\n";
    CHECK(reads(all, &q, &why));
    pk_protocol_write(&q, text, sizeof text);
    SAME(text, all);
    CHECK(q.stage[0].step[0].rate == 50 && q.stage[0].step[1].more_temp == -50 && q.stage[0].step[2].more_hold == 5);
}

static void more_each_cycle(void)
{
    pk_step s = pk_step_of(S, 65, 30);
    s.more_temp = -100; s.more_hold = 5; s.from = 3;
    NEAR(pk_temp_at(&s, 0, 0), 65, 1e-4); NEAR(pk_temp_at(&s, 0, 1), 65, 1e-4);
    NEAR(pk_temp_at(&s, 0, 2), 64, 1e-4); NEAR(pk_temp_at(&s, 0, 11), 55, 1e-4);
    CHECK(pk_hold_at(&s, 1) == 30 && pk_hold_at(&s, 2) == 35 && pk_hold_at(&s, 3) == 40);
}

static void refused(const char *text, const char *words)
{
    pk_protocol p;
    pk_say why;
    CHECK(!reads(text, &p, &why));
    if (!strstr(why.words, words)) { checks_failed++; fprintf(stderr, "FAILED in %s: said \"%s\", not \"%s\"\n", test_now, why.words, words); }
    checks_done++;
}

#define P "PuckOS protocol 1\nname: x\n"

static void what_the_block_cannot_do_is_refused(void)
{
    refused(P "stage x1\n 101 for 5s\n", "101.0 °C");
    refused(P "stage x1\n -1 for 5s\n", "goes from 0 to 100");
    refused(P "stage x30\n 60 for 5s, +2C a cycle from 2\n", "by cycle 30");
    refused(P "stage x1\n 50/61/62 for 5s\n", "side by side are 11.0");
    refused(P "stage x1\n 50/60/70.5 for 5s\n", "side by side are 10.5");
    refused(P "stage x100\n 50 for 5s\n", "1 to 99 cycles");
    refused(P "stage x1\n", "needs a step");
    refused(P, "needs a stage");
    refused(P "lid: 111\nstage x1\n 50 for 5s\n", "lid goes from 30 to 110");
    refused(P "volume: 101\nstage x1\n 50 for 5s\n", "volume goes from 1 to 100");
    refused(P "stage x30\n 60 for 20s, -1s a cycle from 2\n", "runs out");
    refused(P "stage x1\n 60 for 20s, speed 0%\n", "1 to 100%");
}

static void what_it_does_not_understand_it_says_where(void)
{
    refused("", "it is empty");
    refused("name: x\n", "Line 1: it doesn't begin");
    refused(P "  95 for 5s\n", "Line 3: a step before");
    refused(P "stage\n", "how many times");
    refused(P "stage x0\n", "how many times");
    refused(P "stage x1\n 95\n", "Line 4: how long");
    refused(P "stage x1\n 95 for 5\n", "how long");
    refused(P "stage x1\n 95 for 5s5m\n", "how long");
    refused(P "stage x1\n 95 for 5m5m\n", "how long");
    refused(P "stage x1\n 95.05 for 5s\n", "begins with its temperature");
    refused(P "stage x1\n 95/94 for 5s\n", "one for each zone");
    refused(P "stage x1\n 95/94/93/92 for 5s\n", "more temperatures");
    refused(P "stage x1\n 95 for 5s,\n", "after the comma");
    refused(P "stage x1\n 95 for 5s, +1C a cycle from 1\n", "from which cycle");
    refused(P "stage x9\n 60 for 5s, +1C a cycle from 2, +1s a cycle from 3\n", "one cycle from which");
    refused(P "stage x1\n 95 for 5s and then some\n", "end of it");
    refused(P "colour: red\n", "I don't know what this is");
    refused("PuckOS protocol 1\nname:   \n", "needs a name");
}

static void what_can_run_but(void)
{
    pk_protocol p = pk_protocol_new(S, "x");
    pk_say why;
    CHECK(pk_protocol_check(&p, S, &why) == PK_FINE);
    p.lid = 0;
    CHECK(pk_protocol_check(&p, S, &why) == PK_MIND && strstr(why.words, "lid stays off"));
    p.lid = 60;
    CHECK(pk_protocol_check(&p, S, &why) == PK_MIND && strstr(why.words, "cooler than the block"));
    p.lid = 105; p.volume = 5;
    CHECK(pk_protocol_check(&p, S, &why) == PK_MIND && strstr(why.words, "Below 10"));
    p.volume = 25;
    p.stage[1].step[1].temp[0] = 540;
    CHECK(pk_protocol_check(&p, S, &why) == PK_MIND && strstr(why.words, "less exactly"));
    p.stage[1].step[1].temp[0] = 550;
    CHECK(pk_protocol_check(&p, S, &why) == PK_FINE);
    p.stage[1].step[1].hold = PK_FOREVER;
    CHECK(pk_protocol_check(&p, S, &why) == PK_MIND && strstr(why.words, "each of its 30"));
}

static void how_long_it_takes(void)
{
    pk_protocol p = pk_protocol_new(S, "x");
    double s = pk_protocol_seconds(&p, S, 25);
    // 180 + 30 x 105 + 300 of holding, and a ramp for each step
    CHECK(s > 180 + 3150 + 300 && s < (180 + 3150 + 300) * 1.4);
    p.stage[1].repeat = 1;
    CHECK(pk_protocol_seconds(&p, S, 25) < s / 4);
    char w[32];
    pk_span(w, sizeof w, 45); SAME(w, "45 s");
    pk_span(w, sizeof w, 725); SAME(w, "12 min");
    pk_span(w, sizeof w, 3900); SAME(w, "1 h 05 min");
}

static void what_steps_are_for(void)
{
    pk_protocol p = pk_protocol_new(S, "x");
    SAME(pk_step_called(&p, 0, 0), "Hot start");
    SAME(pk_step_called(&p, 1, 0), "Denature"); SAME(pk_step_called(&p, 1, 1), "Anneal"); SAME(pk_step_called(&p, 1, 2), "Extend");
    SAME(pk_step_called(&p, 2, 0), "Last extension"); SAME(pk_step_called(&p, 3, 0), "Keep cold");
    CHECK(pk_ends_holding(&p) && pk_cycles(&p) == 30);
    // Golden Gate goes round too, and is no PCR
    p.stage[1] = (pk_stage){ 30, 2, { pk_step_of(S, 37, 300), pk_step_of(S, 16, 300) } };
    SAME(pk_step_called(&p, 1, 0), ""); SAME(pk_step_called(&p, 1, 1), "");
    SAME(pk_step_called(&p, 9, 9), "");
}

static void names(void)
{
    char out[PK_NAME];
    CHECK(pk_clean_name(out, sizeof out, "  Colony \t PCR\r\n 3 ")); SAME(out, "Colony PCR 3");
    CHECK(!pk_clean_name(out, sizeof out, " \n\t\x01 ")); SAME(out, "");
    CHECK(pk_clean_name(out, sizeof out, "caf\xC3\xA9 \xC3 x\xFF")); SAME(out, "caf\xC3\xA9 x");
    char longer[80];
    memset(longer, 'a', 79); longer[79] = 0; longer[38] = '\xC3'; longer[39] = '\xA9';
    CHECK(pk_clean_name(out, sizeof out, longer)); CHECK(strlen(out) == 38);       // the é didn't fit, so it isn't there in half
}

static void any_text_at_all(void)
{
    // Whatever comes in: no crash, no reading past an end (ASan looks on), and what is taken can be written and read again.
    unsigned seed = 7;
    static const char BITS[] = "0123456789 ./,-+x:%\nCsmhforever stage name lid volume speed a cycle from";
    int taken = 0;
    for (int i = 0; i < 60000; i++) {
        char t[600];
        size_t n = strlen(COLONY);
        memcpy(t, COLONY, n + 1);
        int changes = 1 + (int)(rnd(&seed) % 4);
        while (changes--) {
            size_t at = rnd(&seed) % n;
            switch (rnd(&seed) % 4) {
            case 0: t[at] = BITS[rnd(&seed) % (sizeof BITS - 1)]; break;
            case 1: memmove(t + at, t + at + 1, n - at); n--; break;
            case 2: if (n + 2 < sizeof t) { memmove(t + at + 1, t + at, n - at + 1); t[at] = BITS[rnd(&seed) % (sizeof BITS - 1)]; n++; } break;
            default: t[at] = (char)(rnd(&seed) % 255 + 1);
            }
        }
        pk_protocol p, q;
        pk_say why;
        if (!reads(t, &p, &why)) { CHECK(why.words[0]); continue; }
        taken++;
        static char again[PK_PROTOCOL_TEXT], twice[PK_PROTOCOL_TEXT];
        CHECK(pk_protocol_write(&p, again, sizeof again) > 0);
        bool ok = reads(again, &q, &why);
        CHECK(ok);
        if (!ok) { fprintf(stderr, "%s\n%s\n", why.words, again); break; }
        pk_protocol_write(&q, twice, sizeof twice);
        SAME(twice, again);
        if (checks_failed) break;
    }
    CHECK(taken > 3000);
}

static void the_longest_there_can_be_has_room(void)
{
    pk_protocol p = { .volume = 100, .lid = 110, .zones = PK_ZONES, .n = PK_STAGES };
    memset(p.name, 'n', PK_NAME - 1); memset(p.folder, 'f', PK_NAME - 1);
    for (int i = 0; i < PK_STAGES; i++) {
        p.stage[i] = (pk_stage){ .repeat = 99, .n = PK_STEPS };
        for (int j = 0; j < PK_STEPS; j++)
            p.stage[i].step[j] = (pk_step){ .temp = { 505, 515, 525, 505, 515, 525 }, .hold = 98 * 3600 + 59 * 60 + 59, .rate = 99,
                                            .more_temp = -13, .more_hold = -11, .from = 99 };
    }
    static char text[PK_PROTOCOL_TEXT];
    int n = pk_protocol_write(&p, text, sizeof text);
    printf("the longest protocol's text is %d bytes\n", n);
    CHECK(n > 0);
    CHECK(pk_protocol_write(&p, text, 500) == 0);
}

int main(void)
{
    TEST(what_is_written_reads_the_same); TEST(more_each_cycle); TEST(what_the_block_cannot_do_is_refused);
    TEST(what_it_does_not_understand_it_says_where); TEST(what_can_run_but); TEST(how_long_it_takes);
    TEST(what_steps_are_for); TEST(names); TEST(any_text_at_all); TEST(the_longest_there_can_be_has_room);
    DONE();
}
