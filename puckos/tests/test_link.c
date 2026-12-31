// The line to Puck (link.h), and what is said on it (tells.h).
#include "caller.h"
#include "hands.h"

#include "../src/clock.h"
#include "../src/tells.h"

#define NOON 1798545600.0
#define KEY "K7QF-2M9T-XW4B-H8DR-6NCP"

static unsigned dice_seed = 9;
static bool dice(void *to, size_t n) { for (size_t i = 0; i < n; i++) ((uint8_t *)to)[i] = (uint8_t)(rnd(&dice_seed) >> 7); return true; }
static bool no_dice(void *to, size_t n) { (void)to; (void)n; return false; }

// ---- the line ----

static int asked_n;
static void echo(void *with, const char *asked, pk_json *out)
{
    char words[30000];
    (void)with;
    asked_n++;
    pk_json_yes(out, "ok", true);
    if (pk_json_get_text(asked, "say", words, sizeof words)) pk_json_text(out, "said", words);
}

static pk_link *link_new(void)
{
    static pk_link l;
    for (int i = 0; i < PK_LINK_LINES; i++) if (l.line[i].w) l.line[i].w = NULL;
    pk_link_begin(&l, dice, echo, NULL);
    pk_link_let(&l, KEY);
    asked_n = 0;
    return &l;
}

static void the_key(void)
{
    char k[PK_KEY], again[PK_KEY];
    CHECK(pk_key_new(k, dice) && strlen(k) == 24 && k[4] == '-' && k[19] == '-' && strspn(k, "0123456789ABCDEFGHJKMNPQRSTVWXYZ-") == 24);
    CHECK(pk_key_new(again, dice) && strcmp(k, again));
    CHECK(!pk_key_new(k, no_dice) && !k[0]);
    CHECK(pk_key_read(k, "k7qf 2m9t xw4b h8dr 6ncp")); SAME(k, KEY);
    CHECK(pk_key_read(k, "K7QF2M9TXW4BH8DR6NCP")); SAME(k, KEY);
    CHECK(pk_key_read(k, "oOiI-lL22-3333-4444-5555")); SAME(k, "0011-1122-3333-4444-5555");
    CHECK(!pk_key_read(k, "") && !pk_key_read(k, "K7QF-2M9T-XW4B-H8DR-6NC") && !pk_key_read(k, "K7QF-2M9T-XW4B-H8DR-6NCPP") && !pk_key_read(k, "U7QF-2M9T-XW4B-H8DR-6NCP") && !pk_key_read(k, "K7QF-2M9T-XW4B-H8DR-6NC\xC3\x9F"));
}

static void who_has_the_key(void)
{
    for (int chop = 0; chop < 4; chop++) {
        pk_link *l = link_new();
        caller *c = caller_new(chop);
        CHECK(l->met < 0 && pk_link_take(l, &c->w));
        CHECK(caller_greets(c, l, KEY) && l->met >= 0 && !c->hung);
        const char *a = caller_asks(c, l, "\"say\":\"a \\\"quoted\\\" \xC2\xB0""C\\nand more\"}");
        char said[100] = "";
        CHECK(a && pk_json_get_text(a, "said", said, sizeof said)); SAME(said, "a \"quoted\" \xC2\xB0""C\nand more");
        for (int i = 0; i < 50; i++) CHECK(caller_asks(c, l, "\"ask\":\"x\"}"));
        CHECK(asked_n == 51 && !c->hung);
        free(c);
    }
}

static void who_has_not(void)
{
    static const char *KEYS[] = { "K7QF-2M9T-XW4B-H8DR-6NCQ", "0000-0000-0000-0000-0000" };
    for (int i = 0; i < 2; i++) {
        pk_link *l = link_new();
        caller *c = caller_new(0);
        pk_link_take(l, &c->w);
        CHECK(!caller_greets(c, l, KEYS[i]));
        char why[100] = "";
        CHECK(pk_json_get_text(c->line, "why", why, sizeof why)); SAME(why, "that isn't the key on its screen");
        pk_link_tick(l, 0.1f);
        CHECK(c->hung && l->met < 0 && !l->line[0].w);
        free(c);
    }
    // nobody is let in at all
    pk_link *l = link_new();
    caller *c = caller_new(0);
    pk_link_let(l, "");
    CHECK(!pk_link_take(l, &c->w));
    // no chance to make a number that nobody can guess: no call
    l = link_new();
    l->dice = no_dice;
    CHECK(!pk_link_take(l, &c->w));
    free(c);
    // what isn't Puck at all
    static const char *THINGS[] = { "GET / HTTP/1.1\r\nHost: x\r\n\r\n", "\n", "{}\n", "{\"type\":\"hello\"}\n", "{\"type\":\"hello\",\"v\":1,\"cnonce\":\"zz\",\"mac\":\"00\"}\n",
        "{\"type\":\"hello\",\"v\":1,\"cnonce\":\"0123456789ABCDEF0123456789ABCDEF\",\"mac\":\"\"}\n", "{\"type\":\"hello\",\"v\":1,\"cnonce\":\"0123456789abcdef0123456789abcdef\"}\n",
        "{\"type\":\"welcome\"}\n", "{\"type\":\"hello\",\"v\":1\n", "\x16\x03\x01\x02\n" };
    for (size_t i = 0; i < sizeof THINGS / sizeof *THINGS; i++) {
        l = link_new();
        c = caller_new((int)i % 3);
        pk_link_take(l, &c->w);
        CHECK(caller_line(c, l) && !strstr(c->line, "SimpliAmp"));             // (it says nothing of what it is before it knows who asks)
        caller_say(c, THINGS[i]);
        CHECK(!caller_line(c, l) && c->hung && asked_n == 0);
        free(c);
    }
    // an older or a newer Puck is told
    l = link_new();
    c = caller_new(0);
    pk_link_take(l, &c->w);
    CHECK(caller_line(c, l));
    caller_say(c, "{\"type\":\"hello\",\"v\":2,\"cnonce\":\"0123456789abcdef0123456789abcdef\",\"mac\":\"0\"}\n");
    CHECK(caller_line(c, l) && strstr(c->line, "version 1") && !caller_line(c, l) && c->hung);
    free(c);
    // one that says nothing, one that never ends its line
    l = link_new();
    c = caller_new(0);
    pk_link_take(l, &c->w);
    for (int i = 0; i < 95; i++) pk_link_tick(l, 0.1f);
    CHECK(!c->hung);
    for (int i = 0; i < 10; i++) pk_link_tick(l, 0.1f);
    CHECK(c->hung);
    free(c);
    l = link_new();
    c = caller_new(0);
    pk_link_take(l, &c->w);
    for (int i = 0; i < 100 && !c->hung; i++) { caller_say(c, "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"); pk_link_tick(l, 0.001f); }
    CHECK(c->hung);
    free(c);
}

// Somebody sits between the two, hears it all, and changes it
static void what_was_changed_on_the_way(void)
{
    enum { ALTERED, AGAIN, SKIPPED, MIRRORED, NO_MAC, SHORT, NUL, NOT_JSON, NO_SEQ, OTHERS, WAYS };
    for (int way = 0; way < WAYS; way++) {
        pk_link *l = link_new();
        caller *c = caller_new(0), *other = caller_new(0);
        char line[400], mirror[60000];
        pk_link_take(l, &c->w);
        CHECK(caller_greets(c, l, KEY));
        CHECK(caller_asks(c, l, "\"say\":\"x\"}"));
        pk_format(mirror, sizeof mirror, "%s\n", c->line);
        caller_sealed(c, line, sizeof line, way == SKIPPED ? "{\"seq\":3}" : way == NOT_JSON ? "seq 2" : way == NO_SEQ ? "{\"say\":\"x\"}" : "{\"seq\":2,\"say\":\"stop\"}");
        if (way == ALTERED) *strstr(line, "stop") = 'S';
        if (way == AGAIN) { caller_say(c, line); CHECK(caller_line(c, l) && asked_n == 2); }
        if (way == MIRRORED) strcpy(line, mirror);
        if (way == NO_MAC) strcpy(line, "{\"seq\":2,\"say\":\"stop\"}\n");
        if (way == SHORT) strcpy(line, "\n");
        if (way == OTHERS) { pk_link_take(l, &other->w); CHECK(caller_greets(other, l, KEY)); caller_sealed(other, line, sizeof line, "{\"seq\":2,\"say\":\"stop\"}"); }
        caller_say(c, line);
        if (way == NUL) c->to[c->to_n - 3] = 0;
        int before = asked_n;
        CHECK(!caller_line(c, l) && c->hung && asked_n == before);
        free(c); free(other);
    }
}

static void several_at_once(void)
{
    pk_link *l = link_new();
    caller *c[8];
    for (int i = 0; i < 8; i++) c[i] = caller_new(0);
    for (int i = 0; i < PK_LINK_LINES; i++) { CHECK(pk_link_take(l, &c[i]->w)); pk_link_tick(l, 0.5f); }
    // no room: whoever has been there longest without saying who it is, goes
    CHECK(caller_greets(c[0], l, KEY));
    CHECK(pk_link_take(l, &c[3]->w) && c[1]->hung && !c[0]->hung && !c[2]->hung);
    CHECK(caller_greets(c[2], l, KEY) && caller_greets(c[3], l, KEY));
    // all of them are Puck: another one has to wait, unless one of them has been silent for long
    CHECK(!pk_link_take(l, &c[4]->w));
    CHECK(caller_asks(c[0], l, "\"say\":\"a\"}") && caller_asks(c[3], l, "\"say\":\"b\"}") && caller_asks(c[2], l, "\"say\":\"c\"}") && caller_asks(c[0], l, "\"say\":\"d\"}"));
    for (int i = 0; i < 31; i++) { pk_link_tick(l, 1); if (i == 20) CHECK(caller_asks(c[0], l, "\"say\":\"a\"}") && caller_asks(c[3], l, "\"say\":\"b\"}")); }
    CHECK(pk_link_take(l, &c[4]->w) && c[2]->hung && !c[0]->hung && !c[3]->hung);
    CHECK(caller_greets(c[4], l, KEY) && caller_asks(c[4], l, "\"say\":\"e\"}"));
    // the line breaks, and one that has nothing more to say is hung up on
    c[0]->gone = true;
    pk_link_tick(l, 0.1f);
    CHECK(c[0]->hung);
    for (int i = 0; i < 160; i++) pk_link_tick(l, 1);
    CHECK(c[3]->hung && c[4]->hung && l->met > 100);
    for (int i = 0; i < 8; i++) free(c[i]);
}

static void one_that_takes_nothing(void)                   // it asks and asks, and never listens
{
    pk_link *l = link_new();
    caller *c = caller_new(0);
    char line[400], json[60];
    pk_link_take(l, &c->w);
    CHECK(caller_greets(c, l, KEY));
    c->stuck = true;
    for (int i = 1; i <= 100; i++) { pk_format(json, sizeof json, "{\"seq\":%d}", i); caller_sealed(c, line, sizeof line, json); caller_say(c, line); }
    for (int i = 0; i < 100; i++) pk_link_tick(l, 0.1f);
    CHECK(asked_n == 1 && !c->hung);
    c->stuck = false;
    for (int i = 1; i <= 100; i++) CHECK(caller_line(c, l));
    CHECK(asked_n == 100);
    // a hundred at once don't all have to be answered at once
    int before = asked_n;
    for (int i = 101; i <= 200; i++) { pk_format(json, sizeof json, "{\"seq\":%d}", i); caller_sealed(c, line, sizeof line, json); caller_say(c, line); }
    pk_link_tick(l, 0.1f);
    CHECK(asked_n > before && asked_n <= before + 8);
    free(c);
}

static void more_than_fits(void)
{
    pk_link *l = link_new();
    caller *c = caller_new(0);
    static char words[60000];
    pk_link_take(l, &c->w);
    CHECK(caller_greets(c, l, KEY));
    // an answer that is too long says so
    int n = pk_format(words, sizeof words, "\"say\":\"");
    for (int i = 0; i < 9000; i++) n += pk_format(words + n, sizeof words - (size_t)n, "\\\"");
    pk_format(words + n, sizeof words - (size_t)n, "\"}");
    const char *a = caller_asks(c, l, words);
    CHECK(a && !strstr(a, "too much"));
    n = pk_format(words, sizeof words, "\"say\":\"");
    memset(words + n, 1, 1); n = pk_format(words, sizeof words, "\"say\":\"");
    for (int i = 0; i < 3200; i++) n += pk_format(words + n, sizeof words - (size_t)n, "\\u0001");
    pk_format(words + n, sizeof words - (size_t)n, "\"}");
    CHECK((a = caller_asks(c, l, words)) != NULL);
    // a question that is too long is the end of it
    n = pk_format(words, sizeof words, "\"say\":\"");
    memset(words + n, 'a', PK_LINK_IN); pk_format(words + n + PK_LINK_IN, 10, "\"}");
    CHECK(!caller_asks(c, l, words) && c->hung);
    free(c);
}

// ---- what is said ----

static caller *puck_calls(hands *h)
{
    caller *c = caller_new(0);
    h->os.set.puck = true;                                 // (it isn't let in before somebody says so on the screen)
    if (!h->os.dice) pk_os_net(&h->os, dice, "192.0.2.7");
    pass(h, 0.2);
    CHECK(pk_os_take(&h->os, &c->w) && caller_greets(c, &h->os.link, h->os.ui.link.key));
    return c;
}

static void later(hands *h, caller *c, double seconds)      // and Puck looks now and then, so that the line stays
{
    for (; seconds > 0; seconds -= 100) { pass(h, seconds < 100 ? seconds : 100); CHECK(caller_asks(c, &h->os.link, "\"ask\":\"how\"}")); }
}

static char said_why[PK_WORDS];
static bool does(hands *h, caller *c, const char *what, const char *with)      // and what it said, or why it doesn't
{
    char words[400];
    bool ok = false;
    pk_format(words, sizeof words, "\"ask\":\"do\",\"what\":\"%s\",\"with\":%s}", what, with);
    const char *a = caller_asks(c, &h->os.link, words);
    CHECK(a);
    said_why[0] = 0;
    if (!a || !pk_json_get_yes(a, "ok", &ok)) return false;
    CHECK(pk_json_get_text(a, ok ? "said" : "why", said_why, sizeof said_why) && said_why[0]);
    return ok;
}

static const char *state(hands *h, caller *c)              // its state, and in said_why what it says of itself
{
    static char words[20];
    const char *a = caller_asks(c, &h->os.link, "\"ask\":\"how\"}");
    CHECK(a && pk_json_get_text(a, "state", words, sizeof words) && pk_json_get_text(a, "says", said_why, sizeof said_why));
    return a ? words : "";
}

static bool can(caller *c, const char *what)               // as the last answer to "how" has it
{
    char name[30];
    const char *list = strstr(c->line, "\"can\":["), *end = list ? strchr(list, ']') : NULL, *at;
    pk_format(name, sizeof name, "\"%s\"", what);
    return end && (at = strstr(list, name)) && at < end;
}

static void a_run_from_afar(bool beside)
{
    hands *h = beside ? hands_beside(NOON) : hands_new(&PK_SIMPLIAMP, NOON);
    caller *c = puck_calls(h);
    char words[200];
    pass(h, 5);
    SAME(state(h, c), "idle"); CHECK(strstr(said_why, "is idle, with the block at 2"));
    CHECK(can(c, "run") && can(c, "hold") && !can(c, "stop") && !can(c, "pause") && !can(c, "seen"));
    CHECK(!does(h, c, "pause", "{}")); SAME(said_why, "Nothing is running.");
    CHECK(!does(h, c, "stop", "{}") && !does(h, c, "skip", "{}") && !does(h, c, "carry_on", "{}") && !does(h, c, "nonsense", "{}"));
    CHECK(!does(h, c, "run", "{}")); SAME(said_why, "Which protocol?");
    CHECK(!does(h, c, "run", "{\"protocol\":\"Nothing\"}"));
    CHECK(!does(h, c, "run", "{\"protocol\":\"Colony PCR\",\"volume\":\"a lot\"}")); SAME(said_why, "The volume is from 1 to 100 \xC2\xB5L.");
    CHECK(!does(h, c, "run", "{\"protocol\":\"Colony PCR\",\"volume\":\"300\"}") && !does(h, c, "run", "{\"protocol\":\"Colony PCR\",\"volume\":\"25 mL\"}") && !does(h, c, "run", "{\"protocol\":\"Colony PCR\",\"volume\":-1}"));
    CHECK(h->os.m.state == PK_IDLE);
    CHECK(does(h, c, "run", "{\"protocol\":\"Colony PCR\",\"called\":\"  plate 3 \",\"volume\":\"25 \xC2\xB5L\"}"));
    CHECK(strstr(said_why, "has begun plate 3, with Colony PCR, and takes about 1 hour"));
    CHECK(h->os.m.state == PK_RUNS && h->os.m.p.volume == 25 && !strcmp(h->os.m.called, "plate 3"));
    CHECK(!strcmp(h->os.ui.toast, "Puck: Run a protocol"));
    double percent, left;                                  // (asked in the same breath it said "99 percent, 0 seconds to go")
    SAME(state(h, c), "runs");
    CHECK(pk_json_get_number(c->line + 65, "percent", &percent) && percent < 2 && pk_json_get_number(c->line + 65, "left_s", &left) && left > 3000);
    CHECK(!does(h, c, "run", "{\"protocol\":\"Colony PCR\"}")); SAME(said_why, "It is at work already.");
    CHECK(!does(h, c, "hold", "{\"temp\":37}"));
    pass(h, 2);
    SAME(state(h, c), "runs"); CHECK(strstr(said_why, "plate 3") && strstr(said_why, "about 1 hour"));
    later(h, c, 500);
    SAME(state(h, c), "runs"); CHECK(strstr(said_why, "is running plate 3, at cycle "));
    CHECK(can(c, "pause") && can(c, "skip") && can(c, "stop") && !can(c, "run") && !can(c, "resume") && !can(c, "proceed"));
    CHECK(pk_json_get_number(c->line + 65, "percent", &percent) && percent > 5 && percent < 50 && pk_json_get_number(c->line + 65, "left_s", &left) && left > 1000);
    CHECK(does(h, c, "pause", "{}")); pass(h, 8);
    SAME(state(h, c), "paused"); CHECK(can(c, "resume") && !can(c, "pause") && !can(c, "skip"));
    CHECK(does(h, c, "resume", "{}")); pass(h, 8);
    SAME(state(h, c), "runs");
    pk_place was = h->os.m.how.at;
    CHECK(does(h, c, "skip", "{}")); pass(h, 6);
    CHECK(h->os.m.how.at.step != was.step || h->os.m.how.at.cycle != was.cycle);
    CHECK(does(h, c, "stop", "{}")); pass(h, 30);
    SAME(state(h, c), "idle"); CHECK(strstr(c->line, "\"last\":{\"called\":\"plate 3\",\"well\":false,\"end\":\"stopped by Puck, at "));
    // its record says who it was
    const char *a = caller_asks(c, &h->os.link, "\"ask\":\"runs\"}");
    CHECK(a && strstr(a, "\"called\":\"plate 3\"") && strstr(a, "\"protocol\":\"Colony PCR\"") && strstr(a, "stopped by Puck") && strstr(a, "\"began\":\"2026-12-29T"));
    pk_format(words, sizeof words, "\"ask\":\"run\",\"file\":\"%s\"}", "runs/none");
    CHECK((a = caller_asks(c, &h->os.link, words)) && strstr(a, "\"ok\":false"));
    a = caller_asks(c, &h->os.link, "\"ask\":\"runs\"}");
    char file[PK_FILE] = "";
    const char *at = a ? strstr(a, "\"file\":\"") : NULL;
    if (at) { at += 8; pk_format(file, sizeof file, "%.*s", (int)strcspn(at, "\""), at); }
    pk_format(words, sizeof words, "\"ask\":\"run\",\"file\":\"%s\"}", file);
    CHECK((a = caller_asks(c, &h->os.link, words)) && strstr(a, "begun by Puck") && strstr(a, "Colony PCR"));
    CHECK((a = caller_asks(c, &h->os.link, "\"ask\":\"run\",\"file\":\"puck\"}")) && strstr(a, "\"ok\":false"));               // (the key is in there)
    CHECK((a = caller_asks(c, &h->os.link, "\"ask\":\"run\",\"file\":\"runs/../puck\"}")) && strstr(a, "\"ok\":false"));
    CHECK((a = caller_asks(c, &h->os.link, "\"ask\":\"run\",\"file\":\"/etc/passwd\"}")) && strstr(a, "\"ok\":false"));
    free(c);
    hands_free(h);
}

static void on_its_own_engine(void) { a_run_from_afar(false); }
static void beside_the_original(void) { a_run_from_afar(true); }

static void a_temperature_from_afar(void)
{
    hands *h = hands_new(&PK_SIMPLIAMP, NOON);
    caller *c = puck_calls(h);
    CHECK(!does(h, c, "hold", "{}")); SAME(said_why, "Which temperature?");
    CHECK(!does(h, c, "hold", "{\"temp\":1e9}") && !does(h, c, "hold", "{\"temp\":130}") && !does(h, c, "hold", "{\"temp\":37,\"lid\":900}") && !does(h, c, "hold", "{\"temp\":37,\"minutes\":-5}") && !does(h, c, "hold", "{\"temp\":37,\"minutes\":1e12}"));
    CHECK(h->os.m.state == PK_IDLE);
    CHECK(does(h, c, "hold", "{\"temp\":37,\"lid\":0,\"minutes\":2}")); SAME(said_why, "goes to 37 degrees, for 2 minutes");
    pass(h, 30);
    SAME(state(h, c), "holds"); SAME(said_why, "holds 37 degrees, with 2 minutes to go"); CHECK(strstr(c->line, "\"job\":\"the hold at 37 degrees\"") && strstr(c->line, "\"left_s\":")); CHECK(can(c, "hold") && can(c, "stop") && can(c, "pause") && !can(c, "run"));
    CHECK(does(h, c, "hold", "{\"temp\":42.5,\"lid\":50}")); SAME(said_why, "goes to 42.5 degrees, and stays there until you stop it");
    later(h, c, 300);
    SAME(state(h, c), "holds"); SAME(said_why, "holds 42.5 degrees"); CHECK(!strstr(c->line, "\"job\"") && !strstr(c->line, "\"left_s\"")); NEAR(h->os.m.how.zone[1], 42.5, 0.3);
    CHECK(does(h, c, "stop", "{}")); pass(h, 1);
    SAME(state(h, c), "idle"); CHECK(strstr(c->line, "\"last\":{\"called\":\"the hold at 42.5 degrees\",\"well\":false,\"end\":\"stopped by Puck\"}"));
    // one that comes to its end
    CHECK(does(h, c, "hold", "{\"temp\":37,\"minutes\":1}")); pass(h, 90);
    SAME(state(h, c), "ready"); SAME(said_why, "has finished the hold at 37 degrees"); CHECK(!strstr(c->line, "\"last\""));
    CHECK(does(h, c, "seen", "{}"));
    SAME(state(h, c), "idle"); CHECK(strstr(c->line, "\"well\":true"));
    free(c);
    hands_free(h);
}

static void when_somebody_is_needed(void)                  // it waits, it is through, the power was out, there is a fault
{
    hands *h = hands_new(&PK_SIMPLIAMP, NOON);
    caller *c = puck_calls(h);
    const char *a = caller_asks(c, &h->os.link, "\"ask\":\"keep\",\"text\":\"PuckOS protocol 1\\nname: Add it\\nvolume: 20\\nlid: 0\\n\\nstage x1\\n  60 for 5s\\n  40 forever\\n  50 for 5s\\n\"}");
    char why[PK_WORDS] = "";
    if (a && !strstr(a, "\"ok\":true")) pk_json_get_text(a, "why", why, sizeof why);
    SAME(why, "");
    CHECK(does(h, c, "run", "{\"protocol\":\"Add it\"}")); CHECK(strstr(said_why, "has begun Add it, and takes about"));
    pass(h, 60);
    SAME(state(h, c), "waits"); CHECK(strstr(said_why, "waits for you in the middle of Add it") && can(c, "proceed") && !can(c, "skip") && !can(c, "pause") && can(c, "stop"));
    CHECK(!does(h, c, "pause", "{}")); SAME(said_why, "Not at this moment.");
    CHECK(does(h, c, "proceed", "{}")); pass(h, 60);
    SAME(state(h, c), "ready"); SAME(said_why, "has finished Add it"); CHECK(can(c, "seen") && can(c, "run") && !can(c, "stop"));
    CHECK(does(h, c, "seen", "{}")); SAME(state(h, c), "idle"); CHECK(strstr(c->line, "\"last\":{\"called\":\"Add it\",\"well\":true,\"end\":\"finished\"}"));
    // the power goes
    CHECK(does(h, c, "run", "{\"protocol\":\"Colony PCR\"}")); later(h, c, 700);
    dark(h, 4000);
    free(c);
    char key[PK_KEY];
    pk_copy(key, sizeof key, h->os.ui.link.key);
    hands_power(h);
    c = puck_calls(h);
    SAME(h->os.ui.link.key, key);                          // (the same one: nobody has to type it again)
    SAME(state(h, c), "cut"); CHECK(strstr(said_why, "waits for you: the power was out during Colony PCR, at cycle"));
    CHECK(can(c, "carry_on") && can(c, "end") && !can(c, "run") && strstr(c->line, "\"cannot\":{\"run\":\"A run waits for an answer"));
    CHECK(does(h, c, "carry_on", "{}")); CHECK(strstr(said_why, "goes on with Colony PCR")); later(h, c, 100);
    SAME(state(h, c), "runs");
    // a fault: only who stands there can say that it was seen
    h->block.t.broken = PK_LOOSE; h->block.t.where = 2;
    pass(h, 60);
    SAME(state(h, c), "fault"); CHECK(!can(c, "seen") && !can(c, "run"));
    CHECK(!does(h, c, "seen", "{}")); CHECK(strstr(said_why, "Somebody has to look at it first."));
    CHECK(!does(h, c, "run", "{\"protocol\":\"Colony PCR\"}") && !does(h, c, "hold", "{\"temp\":37}"));
    free(c);
    hands_free(h);
}

static void its_word(const char *in, const char *name, const char *key, char *out, size_t size)          // of the protocol by this name in a list
{
    char want[80];
    pk_format(want, sizeof want, "\"name\":\"%s\"", name);
    const char *at = in ? strstr(in, want) : NULL;
    pk_format(want, sizeof want, "\"%s\":\"", key);
    at = at ? strstr(at, want) : NULL;
    pk_format(out, size, "%.*s", at ? (int)strcspn(at + strlen(want), "\"") : 0, at ? at + strlen(want) : "");
}

static void what_was_described_is_what_runs(void)
{
    hands *h = hands_new(&PK_SIMPLIAMP, NOON);
    caller *c = puck_calls(h);
    char was[20], is[20], other[20], ask[200], mark[4][20];
    its_word(caller_asks(c, &h->os.link, "\"ask\":\"protocols\"}"), "Colony PCR", "is", was, sizeof was);
    its_word(c->line, "Touchdown PCR", "is", other, sizeof other);
    CHECK(strlen(was) == 8 && strcmp(was, other));
    state(h, c); CHECK(pk_json_get_text(c->line + 65, "kept", mark[0], sizeof mark[0]));
    state(h, c); CHECK(pk_json_get_text(c->line + 65, "kept", mark[1], sizeof mark[1])); SAME(mark[0], mark[1]);
    CHECK(caller_asks(c, &h->os.link, "\"ask\":\"keep\",\"instead\":true,\"text\":\"PuckOS protocol 1\\nname: Colony PCR\\nvolume: 20\\nlid: 0\\n\\nstage x1\\n  60 for 5s\\n\"}") && strstr(c->line, "\"ok\":true"));
    state(h, c); CHECK(pk_json_get_text(c->line + 65, "kept", mark[2], sizeof mark[2]) && strcmp(mark[2], mark[1]));
    its_word(caller_asks(c, &h->os.link, "\"ask\":\"protocols\"}"), "Colony PCR", "is", is, sizeof is);
    CHECK(strlen(is) == 8 && strcmp(is, was));
    pk_format(ask, sizeof ask, "{\"protocol\":\"Colony PCR\",\"is\":\"%s\"}", was);
    CHECK(!does(h, c, "run", ask)); SAME(said_why, "Colony PCR was changed a moment ago."); CHECK(h->os.m.state == PK_IDLE);
    pk_format(ask, sizeof ask, "{\"protocol\":\"Colony PCR\",\"is\":\"%s\"}", is);
    CHECK(does(h, c, "run", ask) && h->os.m.state == PK_RUNS);
    state(h, c); CHECK(pk_json_get_text(c->line + 65, "kept", mark[3], sizeof mark[3]) && strcmp(mark[3], mark[2]));        // (when it ran last)
    free(c);
    hands_free(h);
}

static void what_is_kept(void)
{
    hands *h = hands_new(&PK_SIMPLIAMP, NOON);
    caller *c = puck_calls(h);
    char words[400], name[PK_NAME], why[PK_WORDS];
    static char text[PK_PROTOCOL_TEXT], ask[40000];
    const char *a = caller_asks(c, &h->os.link, "\"ask\":\"about\"}");
    CHECK(a && strstr(a, "\"model\":\"SimpliAmp\"") && strstr(a, "\"puckos\":\"" PK_VERSION "\"") && strstr(a, "\"id\":\"carry_on\""));
    a = caller_asks(c, &h->os.link, "\"ask\":\"protocols\"}");
    CHECK(a && strstr(a, "\"name\":\"Colony PCR\"") && !strstr(a, "\"next\""));
    a = caller_asks(c, &h->os.link, "\"ask\":\"protocol\",\"name\":\"colony pcr\"}");
    CHECK(a && pk_json_get_text(a, "text", text, sizeof text) && strstr(text, "PuckOS protocol 1\nname: Colony PCR\n") == text);
    CHECK((a = caller_asks(c, &h->os.link, "\"ask\":\"protocol\",\"name\":\"puck\"}")) && strstr(a, "\"ok\":false"));
    // one that is there already isn't written over, unless that is meant
    pk_json j;
    for (int instead = 0; instead < 2; instead++) {
        pk_json_begin(&j, ask, sizeof ask);
        pk_json_text(&j, "ask", "keep");
        pk_json_text(&j, "text", text);
        pk_json_yes(&j, "instead", instead);
        pk_json_close(&j, '}');
        a = caller_asks(c, &h->os.link, ask);
        why[0] = 0;
        CHECK(a && pk_json_get_text(a, "why", why, sizeof why) == !instead && strstr(a, instead ? "\"ok\":true" : "\"ok\":false"));
    }
    CHECK((a = caller_asks(c, &h->os.link, "\"ask\":\"keep\",\"text\":\"rubbish\"}")) && strstr(a, "\"ok\":false"));
    CHECK((a = caller_asks(c, &h->os.link, "\"ask\":\"keep\"}")) && strstr(a, "\"ok\":false"));
    // the longest there can be goes there and back
    pk_protocol p = pk_protocol_new(&PK_SIMPLIAMP, "The \"longest\" of them all, 0123456789 ab"), back;
    p.n = PK_STAGES;
    for (int s = 0; s < PK_STAGES; s++) {
        p.stage[s] = (pk_stage){ .repeat = 60, .n = PK_STEPS };
        for (int t = 0; t < PK_STEPS; t++) {
            p.stage[s].step[t] = pk_step_of(&PK_SIMPLIAMP, 60.5f, 3725);
            for (int z = 0; z < p.zones; z++) p.stage[s].step[t].temp[z] = (int16_t)(605 + z * 21);
            p.stage[s].step[t].rate = 55; p.stage[s].step[t].more_temp = -25; p.stage[s].step[t].more_hold = -11; p.stage[s].step[t].from = 12;
        }
    }
    CHECK(pk_protocol_write(&p, text, sizeof text) > 0);
    pk_json_begin(&j, ask, sizeof ask);
    pk_json_text(&j, "ask", "keep");
    pk_json_text(&j, "text", text);
    pk_json_close(&j, '}');
    CHECK((a = caller_asks(c, &h->os.link, ask)) && strstr(a, "\"ok\":true") && pk_json_get_text(a, "name", name, sizeof name));
    pk_json_begin(&j, ask, sizeof ask);
    pk_json_text(&j, "ask", "protocol");
    pk_json_text(&j, "name", name);
    pk_json_close(&j, '}');
    CHECK((a = caller_asks(c, &h->os.link, ask)) && pk_json_get_text(a, "text", text, sizeof text));
    pk_say w;
    CHECK(pk_protocol_read(text, &PK_SIMPLIAMP, &back, &w) && back.n == PK_STAGES && back.stage[15].step[7].temp[2] == 647);
    // as many as there can be, with names full of what has to be written in two letters each: some at a time, and none left out
    for (int i = 0; h->os.lib.n < PK_KEPT_MOST; i++) {
        pk_protocol q = pk_protocol_new(&PK_SIMPLIAMP, "x");
        pk_format(q.name, sizeof q.name, "%03d\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"", i);
        pk_format(q.folder, sizeof q.folder, "\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"");
        if (!pk_library_keep(&h->os.lib, &q, NULL, &w)) break;
    }
    for (int i = 0; i < h->os.lib.n; i++) if (i % 3 == 0) { h->os.lib.kept[i].bad = true; memset(h->os.lib.kept[i].why.words, '"', PK_WORDS - 1); }
    int seen = 0, turns = 0;
    for (double from = 0; turns < 100; turns++) {
        pk_format(words, sizeof words, "\"ask\":\"protocols\",\"from\":%.0f}", from);
        a = caller_asks(c, &h->os.link, words);
        CHECK(a && strstr(a, "\"ok\":true"));
        if (!a) break;
        for (const char *s = a; (s = strstr(s, "\"name\":")); s++) seen++;
        if (!pk_json_get_number(a, "next", &from)) break;
    }
    CHECK(h->os.lib.n > 200 && seen == h->os.lib.n && turns < 20);
    CHECK((a = caller_asks(c, &h->os.link, "\"ask\":\"protocols\",\"from\":-3}")) && strstr(a, "\"ok\":true"));
    CHECK((a = caller_asks(c, &h->os.link, "\"ask\":\"protocols\",\"from\":1e300}")) && strstr(a, "\"ok\":true"));
    free(c);
    hands_free(h);
}

static void many_runs(void)
{
    hands *h = hands_new(&PK_SIMPLIAMP, NOON);
    caller *c = puck_calls(h);
    char file[PK_FILE], text[1200], words[100];
    for (int i = 0; i < 90; i++) {
        pk_format(file, sizeof file, "runs/202612%02d-1200%02d", i / 60 + 1, i % 60);
        int n = pk_format(text, sizeof text, "PuckOS run 1\ncalled: \"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\nprotocol: \"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\"\nend: ");
        memset(text + n, '"', PK_WORDS - 2); text[n + PK_WORDS - 2] = '\n';
        h->disk.f.write(&h->disk.f, file, text, (size_t)n + PK_WORDS - 1);
    }
    int seen = 0, turns = 0;
    const char *a;
    for (double from = 0; turns < 100; turns++) {
        pk_format(words, sizeof words, "\"ask\":\"runs\",\"from\":%.0f}", from);
        CHECK((a = caller_asks(c, &h->os.link, words)) && strstr(a, "\"ok\":true"));
        if (!a) break;
        for (const char *s = a; (s = strstr(s, "\"file\":")); s++) seen++;
        if (!pk_json_get_number(a, "next", &from)) break;
    }
    CHECK(seen == 64 || seen == 90);
    CHECK(turns < 6);
    free(c);
    hands_free(h);
}

static void puck_is_let_in_and_kept_out(void)
{
    hands *h = hands_new(&PK_SIMPLIAMP, NOON);
    char key[PK_KEY], text[200];
    caller *c = caller_new(0);
    pk_os_net(&h->os, dice, "192.0.2.7");
    pass(h, 1);
    CHECK(!pk_os_take(&h->os, &c->w) && !h->os.ui.link.key[0]);                // (as it comes)
    free(c);
    c = puck_calls(h);
    pk_copy(key, sizeof key, h->os.ui.link.key);
    CHECK(strlen(key) == 24 && h->disk.f.read(&h->disk.f, "puck", text, sizeof text) > 0 && strstr(text, key));
    pass(h, 1);
    CHECK(h->os.ui.link.met);
    CHECK(tap(h, "Settings") && tap(h, "Puck") && hold(h, "Keep Puck out"));
    pass(h, 1);
    CHECK(c->hung && !h->os.ui.link.key[0] && h->disk.f.read(&h->disk.f, "puck", text, sizeof text) < 0);
    caller *again = caller_new(0);
    CHECK(!pk_os_take(&h->os, &again->w));
    CHECK(tap(h, "Let Puck in"));
    pass(h, 1);
    CHECK(strlen(h->os.ui.link.key) == 24 && strcmp(h->os.ui.link.key, key));  // who had the old one has nothing any more
    CHECK(pk_os_take(&h->os, &again->w) && !caller_greets(again, &h->os.link, key));
    free(again);
    again = caller_new(0);
    CHECK(pk_os_take(&h->os, &again->w) && caller_greets(again, &h->os.link, h->os.ui.link.key));
    free(c); free(again);
    hands_free(h);
}

static void an_instrument_without_a_clock(void)
{
    hands *h = hands_new(&PK_SIMPLIAMP, 50);               // (1970: its battery is empty)
    caller *c = puck_calls(h);
    CHECK(!pk_clock_set(h->os.now));
    CHECK(caller_asks(c, &h->os.link, "\"ask\":\"how\",\"clock\":1798545600}"));
    NEAR(h->os.now, NOON, 1);
    CHECK(does(h, c, "run", "{\"protocol\":\"Colony PCR\"}"));
    later(h, c, 100);
    NEAR(h->os.m.now, NOON + 100, 2); NEAR(h->os.m.began, NOON, 2);
    CHECK(caller_asks(c, &h->os.link, "\"ask\":\"how\",\"clock\":1898545600}"));   // it has one now, and nobody changes it any more
    NEAR(h->os.m.now, NOON + 100, 2);
    free(c);
    hands_free(h);
}

static void any_rubbish(unsigned seed)                     // from somebody who has the key: it always answers, and never breaks
{
    static const char *PIECES[] = { "\"ask\":", "\"do\"", "\"how\"", "\"about\"", "\"runs\"", "\"run\"", "\"keep\"", "\"protocols\"", "\"protocol\"", "\"what\":", "\"with\":", "{", "}", ",", ":",
        "\"protocol\":", "\"Colony PCR\"", "\"temp\":", "37", "-1e9", "1e300", "0", "\"\"", "null", "true", "false", "[", "]", "\"hold\"", "\"pause\"", "\"stop\"", "\"seen\"", "\"text\":",
        "\"PuckOS protocol 1\\nname: x\\n\"", "\"\\u0000\"", "\"\\ud83d\\ude00\"", "\"file\":", "\"runs/1\"", "\"from\":", "\"clock\":", "\"minutes\":", "\"lid\":", "\"volume\":", "\"\xFF\"" };
    static const char *WHOLE[] = { "\"ask\":\"do\",\"what\":\"hold\",\"with\":{\"temp\":%d,\"lid\":%d,\"minutes\":%d}}", "\"ask\":\"do\",\"what\":\"run\",\"with\":{\"protocol\":\"Colony PCR\",\"volume\":%d}}",
        "\"ask\":\"do\",\"what\":\"pause\"}", "\"ask\":\"do\",\"what\":\"resume\"}", "\"ask\":\"do\",\"what\":\"skip\"}", "\"ask\":\"do\",\"what\":\"stop\"}", "\"ask\":\"do\",\"what\":\"seen\"}", "\"ask\":\"how\"}",
        "\"ask\":\"runs\",\"from\":%d}", "\"ask\":\"protocols\",\"from\":%d}" };
    hands *h = hands_new(&PK_SIMPLIAMP, NOON);
    caller *c = puck_calls(h);
    char words[600];
    int answered = 0;
    for (int i = 0; i < 1500; i++) {
        int n = 0;
        if (rnd(&seed) % 2) pk_format(words, sizeof words, WHOLE[rnd(&seed) % (sizeof WHOLE / sizeof *WHOLE)], (int)(rnd(&seed) % 130) - 10, (int)(rnd(&seed) % 130), (int)(rnd(&seed) % 9));
        else {
            for (int k = (int)(rnd(&seed) % 12); k >= 0; k--) n += pk_format(words + n, sizeof words - (size_t)n, "%s", PIECES[rnd(&seed) % (sizeof PIECES / sizeof *PIECES)]);
            if (rnd(&seed) % 3) n += pk_format(words + n, sizeof words - (size_t)n, "}");
        }
        const char *a = caller_asks(c, &h->os.link, words);
        if (a) answered++;
        else { CHECK(c->hung); free(c); c = puck_calls(h); }                   // (it wasn't JSON)
        if (rnd(&seed) % 4 == 0) for (unsigned t = rnd(&seed) % 400; t; t--) hands_tick(h);
    }
    CHECK(answered > 700);
    free(c);
    hands_free(h);
}

int main(int argc, char **argv)
{
    if (argc > 1) {
        dice_seed = (unsigned)atoi(argv[1]) * 77 + 1;
        any_rubbish((unsigned)atoi(argv[1]) * 1009 + 7);
        DONE();
    }
    TEST(the_key);
    TEST(who_has_the_key);
    TEST(who_has_not);
    TEST(what_was_changed_on_the_way);
    TEST(several_at_once);
    TEST(one_that_takes_nothing);
    TEST(more_than_fits);
    TEST(on_its_own_engine);
    TEST(beside_the_original);
    TEST(a_temperature_from_afar);
    TEST(when_somebody_is_needed);
    TEST(what_was_described_is_what_runs);
    TEST(what_is_kept);
    TEST(many_runs);
    TEST(puck_is_let_in_and_kept_out);
    TEST(an_instrument_without_a_clock);
    DONE();
}
