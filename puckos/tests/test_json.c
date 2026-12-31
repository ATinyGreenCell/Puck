#include "../src/json.h"
#include "check.h"

static void written_and_read(void)
{
    char out[400], words[60];
    double n;
    bool yes;
    pk_json j;
    pk_json_begin(&j, out, sizeof out);
    pk_json_open(&j, "", '{');
    pk_json_text(&j, "called", "a \"b\" \\ \n\x01 µ");
    pk_json_number(&j, "left", 12.345, 1); pk_json_number(&j, "none", NAN, 1); pk_json_number(&j, "less", -3, 0);
    pk_json_yes(&j, "on", true);
    pk_json_open(&j, "zones", '['); for (int i = 0; i < 3; i++) pk_json_number(&j, "", i, 0); pk_json_close(&j, ']');
    pk_json_open(&j, "empty", '['); pk_json_close(&j, ']');
    pk_json_open(&j, "values", '{'); pk_json_text(&j, "called", "inside"); pk_json_close(&j, '}');
    pk_json_close(&j, '}');
    SAME(out, "{\"called\":\"a \\\"b\\\" \\\\ \\n\\u0001 µ\",\"left\":12.3,\"none\":null,\"less\":-3,\"on\":true,\"zones\":[0,1,2],\"empty\":[],\"values\":{\"called\":\"inside\"}}");
    CHECK(!j.full && pk_json_good(out));
    CHECK(pk_json_get_text(out, "called", words, sizeof words)); SAME(words, "a \"b\" \\ \n\x01 µ");
    CHECK(pk_json_get_number(out, "left", &n) && fabs(n - 12.3) < 1e-9); CHECK(pk_json_get_number(out, "less", &n) && n == -3);
    CHECK(!pk_json_get_number(out, "none", &n) && !pk_json_get_number(out, "called", &n) && !pk_json_get_number(out, "nowhere", &n));
    CHECK(pk_json_get_yes(out, "on", &yes) && yes && !pk_json_get_yes(out, "left", &yes));
    const char *in = pk_json_get_object(out, "values"); CHECK(in && pk_json_get_text(in, "called", words, sizeof words)); SAME(words, "inside");
    CHECK(!pk_json_get_object(out, "zones") && !pk_json_get_text(out, "left", words, sizeof words));
    CHECK(!pk_json_get_text(out, "called", words, 5));     // no room for all of it: not half of it
    size_t need = 0;
    for (size_t size = sizeof out; size--;) {              // with less and less room: all of it, or it says so
        char few[400];
        pk_json_begin(&j, few, size); pk_json_open(&j, "", '{'); pk_json_text(&j, "called", "a \"b\" \\ \n\x01 µ"); pk_json_number(&j, "left", 12.345, 1);
        pk_json_close(&j, '}');
        if (!need) need = strlen(few) + 1;
        CHECK(j.full == (size < need) && (j.full || strlen(few) + 1 == need));
    }
}

static void only_whole_ones(void)
{
    static const char *GOOD[] = { "{}", " { } ", "{\"a\":1}", "{\"a\":-0.5e3,\"b\":[1,{\"c\":null}]}", "{\"a\":\"\\u00b5\\ud83d\\ude00\"}", "{\"a\":[[[[[[]]]]]]}" };
    static const char *BAD[] = { "", "1", "[]", "{", "}", "{\"a\"}", "{\"a\":}", "{\"a\":1,}", "{,}", "{\"a\":01}", "{\"a\":1.}", "{\"a\":.5}", "{\"a\":+1}", "{\"a\":1e}",
        "{\"a\":\"\n\"}", "{\"a\":\"\\x\"}", "{\"a\":\"\\u12\"}", "{\"a\":\"\\u0000\"}", "{\"a\":\"\\ud800\"}", "{\"a\":\"\\udc00\"}", "{\"a\":tru}", "{\"a\":1} x", "{'a':1}",
        "{\"a\":[1 2]}", "{\"a\":nan}", "{\"a\":[[[[[[[[[[1]]]]]]]]]]}", "{\"a\":\"", "{\"a\":\"\\", "{\"a\":\"\\u", "{\"a\" 1}", "{a:1}" };
    char words[20];
    for (size_t i = 0; i < sizeof GOOD / sizeof *GOOD; i++) { checks_done++; if (!pk_json_good(GOOD[i])) { checks_failed++; printf("FAILED: %s is good\n", GOOD[i]); } }
    for (size_t i = 0; i < sizeof BAD / sizeof *BAD; i++) { checks_done++; if (pk_json_good(BAD[i])) { checks_failed++; printf("FAILED: %s is not good\n", BAD[i]); } }
    CHECK(pk_json_get_text(GOOD[4], "a", words, sizeof words)); SAME(words, "µ😀");
}

static void anything_at_all(void)                          // whatever comes, it stays within what came (the compiler's checks look)
{
    static const char *PARTS[] = { "{", "}", "[", "]", "\"", "\\", ":", ",", "a", "1", "-", ".", "e", "true", "null", "\\u", "00b5", "\"a\":", " ", "\\ud83d\\ude00", "{\"a\":1}" };
    unsigned seed = 7;
    int good = 0;
    for (int i = 0; i < 200000; i++) {
        char text[200] = "", *exact, words[16];
        double n; bool yes;
        for (int k = (int)(rnd(&seed) % 12); k >= 0; k--) strcat(text, PARTS[rnd(&seed) % (sizeof PARTS / sizeof *PARTS)]);
        exact = malloc(strlen(text) + 1); strcpy(exact, text);
        good += pk_json_good(exact);
        pk_json_get_text(exact, "a", words, sizeof words); pk_json_get_number(exact, "a", &n); pk_json_get_yes(exact, "a", &yes); pk_json_get_object(exact, "a");
        free(exact);
    }
    CHECK(good > 100);
}

int main(void) { TEST(written_and_read); TEST(only_whole_ones); TEST(anything_at_all); DONE(); }
