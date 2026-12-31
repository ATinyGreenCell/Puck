// The protocol library: that a keep touches only the one that changed, that bad UTF-8 can't get into a name, and that a
// rename which changes only letter case isn't lost on a case-folding (FAT) disk.
#include "check.h"

#include "../src/library.h"
#include "../src/pk.h"

#include <stdlib.h>
#include <string.h>

static const pk_profile *S = &PK_SIMPLIAMP;

static void free_disk(pk_memory *m) { for (int i = 0; i < PK_MEMORY_FILES; i++) free(m->file[i].data); }

// ---- A name can't carry invalid UTF-8 ----

static void bad_utf8_is_stripped(void)
{
    char out[40];
    // three kinds of it: overlong "/", a surrogate, and one past U+10FFFF — each dropped, the letters kept
    CHECK(pk_clean_name(out, sizeof out, "A\xC0\xAF" "B")); SAME(out, "AB");
    CHECK(pk_clean_name(out, sizeof out, "A\xED\xA0\x80" "B")); SAME(out, "AB");
    CHECK(pk_clean_name(out, sizeof out, "A\xF4\x90\x80\x80" "B")); SAME(out, "AB");
    CHECK(pk_clean_name(out, sizeof out, "A\xF5" "B")); SAME(out, "AB");                  // F5..: no such lead byte
    // valid multibyte still passes, whole
    CHECK(pk_clean_name(out, sizeof out, "\xC2\xB5\xC2\xB0")); SAME(out, "\xC2\xB5\xC2\xB0");       // µ °
    CHECK(pk_clean_name(out, sizeof out, "72 \xC2\xB0""C hold")); SAME(out, "72 \xC2\xB0""C hold");
    // pk_utf8_ok agrees
    CHECK(pk_utf8_ok("\xC2\xB5\xC2\xB0") && pk_utf8_ok("plain"));
    CHECK(!pk_utf8_ok("\xC0\xAF") && !pk_utf8_ok("\xED\xA0\x80") && !pk_utf8_ok("\xF4\x90\x80\x80") && !pk_utf8_ok("\xE2\x80"));
}

// ---- A keep describes only the one that changed, and leaves the library whole and in step with a full re-read ----

static uint32_t id_of(const pk_library *l, const char *name)
{
    int i = pk_library_find(l, name);
    return i >= 0 ? l->kept[i].is : 0;
}

static void keep_touches_only_the_one(void)
{
    static pk_kept kept[PK_KEPT_MOST];
    pk_memory disk;
    pk_memory_begin(&disk);
    pk_library l;
    pk_library_begin(&l, S, &disk.f, kept);
    pk_library_fill(&l);
    int n0 = l.n;
    CHECK(n0 > 2 && pk_library_find(&l, "High fidelity PCR") >= 0);
    uint32_t other_was = id_of(&l, "High fidelity PCR");    // an unrelated one

    pk_protocol p;
    pk_say why;
    CHECK(pk_library_open(&l, "Colony PCR", &p, &why));
    p.volume = 33;
    CHECK(pk_library_keep(&l, &p, "Colony PCR", &why));
    CHECK(l.n == n0);                                       // nothing added or lost
    int i = pk_library_find(&l, "Colony PCR");
    CHECK(i >= 0 && kept[i].volume == 33);                  // the changed one shows the change
    CHECK(id_of(&l, "High fidelity PCR") == other_was);     // another one is untouched

    // the incremental description matches exactly what a full re-read of the disk computes (Puck leans on 'is' to spot edits)
    uint32_t is_inc = kept[i].is;
    pk_library_look(&l);
    i = pk_library_find(&l, "Colony PCR");
    CHECK(i >= 0 && kept[i].is == is_inc && kept[i].volume == 33);
    CHECK(id_of(&l, "High fidelity PCR") == other_was);

    // a brand new one is added, found and in order
    pk_protocol q = pk_protocol_new(S, "Zzz last");
    CHECK(pk_library_keep(&l, &q, NULL, &why) && l.n == n0 + 1);
    i = pk_library_find(&l, "Zzz last");
    CHECK(i == l.n - 1 && kept[i].volume == q.volume);      // sorts to the end by name
    free_disk(&disk);
}

// ---- a case-folding disk, as FAT is: "Colony PCR" and "Colony pcr" are one file ----

typedef struct { pk_files f; pk_memory *m; } folded;

static void lower(char *out, size_t size, const char *in)
{
    size_t i = 0;
    for (; in[i] && i + 1 < size; i++) out[i] = in[i] >= 'A' && in[i] <= 'Z' ? (char)(in[i] | 32) : in[i];
    out[i] = 0;
}
static int fr(pk_files *f, const char *name, char *out, size_t size)
{ folded *x = (folded *)f; char n[PK_FILE]; lower(n, sizeof n, name); return x->m->f.read(&x->m->f, n, out, size); }
static bool fw(pk_files *f, const char *name, const char *data, size_t n)
{ folded *x = (folded *)f; char k[PK_FILE]; lower(k, sizeof k, name); return x->m->f.write(&x->m->f, k, data, n); }
static bool fg(pk_files *f, const char *name)
{ folded *x = (folded *)f; char n[PK_FILE]; lower(n, sizeof n, name); return x->m->f.forget(&x->m->f, n); }
static int fl(pk_files *f, const char *folder, void (*each)(void *, const char *), void *with)
{ folded *x = (folded *)f; return x->m->f.list(&x->m->f, folder, each, with); }

static void case_only_rename_is_not_lost(void)
{
    static pk_kept kept[PK_KEPT_MOST];
    pk_memory disk;
    pk_memory_begin(&disk);
    folded fat = { { fr, fw, fg, fl }, &disk };
    pk_library l;
    pk_library_begin(&l, S, &fat.f, kept);
    pk_library_fill(&l);
    pk_protocol p;
    pk_say why;
    CHECK(pk_library_open(&l, "Colony PCR", &p, &why));
    pk_copy(p.name, sizeof p.name, "Colony pcr");          // rename, letter case only
    CHECK(pk_library_keep(&l, &p, "Colony PCR", &why));
    // on a folding disk the two names are one file: it must still be there to open, under the new name
    CHECK(pk_library_open(&l, "Colony pcr", &p, &why));
    pk_library_look(&l);                                   // and a fresh read from the disk agrees
    CHECK(pk_library_find(&l, "Colony pcr") >= 0);
    free_disk(&disk);
}

int main(void)
{
    TEST(bad_utf8_is_stripped);
    TEST(keep_touches_only_the_one);
    TEST(case_only_rename_is_not_lost);
    DONE();
}
