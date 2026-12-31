#include "library.h"

#include <stdlib.h>
#include <string.h>

#include "settings.h"

static char room[PK_PROTOCOL_TEXT];

void pk_library_begin(pk_library *l, const pk_profile *its, pk_files *files, pk_kept *kept)
{
    *l = (pk_library){ .its = its, .files = files, .kept = kept };
    pk_library_look(l);
}

static void describe(pk_library *l, pk_kept *k, const pk_protocol *p)
{
    pk_copy(k->name, sizeof k->name, p->name);
    pk_copy(k->folder, sizeof k->folder, p->folder);
    k->cycles = (int16_t)pk_cycles(p);
    k->volume = p->volume;
    k->seconds = (int32_t)pk_protocol_seconds(p, l->its, 25);
    k->shape_n = 0;
    k->shape_cuts = 0;
    for (int i = 0; i < p->n; i++)
        for (int j = 0; j < p->stage[i].n && k->shape_n < sizeof k->shape; j++) {
            if (!j) k->shape_cuts |= 1u << k->shape_n;
            k->shape[k->shape_n++] = (uint8_t)pk_clampi(p->stage[i].step[j].temp[p->zones / 2] / 10, 0, 100);
        }
}

static uint32_t mixed(uint32_t h, const void *data, size_t n)                 // (FNV-1a)
{
    for (const uint8_t *p = data; n; n--) h = (h ^ *p++) * 16777619u;
    return h;
}

uint32_t pk_library_mark(const pk_library *l)
{
    uint32_t h = 2166136261u;
    for (int i = 0; i < l->n; i++) {
        h = mixed(h, &l->kept[i].is, sizeof l->kept[i].is);
        h = mixed(h, &l->kept[i].used, sizeof l->kept[i].used);
    }
    return h;
}

static void one(void *with, const char *file)
{
    pk_library *l = with;
    if (l->n >= PK_KEPT_MOST) { l->more = true; return; }
    pk_kept *k = &l->kept[l->n];
    memset(k, 0, sizeof *k);
    pk_copy(k->file, sizeof k->file, file);
    pk_protocol p;
    int n = l->files->read(l->files, file, room, sizeof room);
    if (n < 0) pk_copy(k->why.words, sizeof k->why.words, "Its file can't be read.");
    k->is = mixed(2166136261u, room, n > 0 ? strlen(room) : 0);
    if (n >= 0 && pk_protocol_read(room, l->its, &p, &k->why)) {
        describe(l, k, &p);
    } else {
        k->bad = true;
        const char *at = room, *v = NULL;
        char line[200];
        while (n >= 0 && !v && pk_next_line(&at, line, sizeof line)) v = pk_value(line, "name");
        if (!v || !pk_clean_name(k->name, sizeof k->name, v)) pk_copy(k->name, sizeof k->name, strchr(file, '/') + 1);
    }
    l->n++;
}

static int by_name(const void *a, const void *b)
{
    const char *x = ((const pk_kept *)a)->name, *y = ((const pk_kept *)b)->name;
    for (;; x++, y++) {                                    // "PCR 2" before "PCR 10", and capitals don't count
        if (*x >= '0' && *x <= '9' && *y >= '0' && *y <= '9') {
            char *ex, *ey;
            unsigned long i = strtoul(x, &ex, 10), j = strtoul(y, &ey, 10);
            if (i != j) return i < j ? -1 : 1;
            x = ex; y = ey;
        }
        int c = *x >= 'A' && *x <= 'Z' ? *x | 32 : (unsigned char)*x, d = *y >= 'A' && *y <= 'Z' ? *y | 32 : (unsigned char)*y;
        if (c != d) return c < d ? -1 : 1;
        if (!c) return strcmp(((const pk_kept *)a)->name, ((const pk_kept *)b)->name);
    }
}

static void read_used(pk_library *l)
{
    char line[200];
    if (l->files->read(l->files, "used", room, sizeof room) < 0) return;
    for (const char *at = room; pk_next_line(&at, line, sizeof line);) {
        char *name;
        double when = strtod(line, &name);
        while (*name == ' ') name++;
        int i = pk_library_find(l, name);
        if (i >= 0 && when > 0) l->kept[i].used = when;
    }
}

void pk_library_look(pk_library *l)
{
    l->n = 0;
    l->more = false;
    l->files->list(l->files, "protocols", one, l);
    qsort(l->kept, (size_t)l->n, sizeof *l->kept, by_name);
    read_used(l);
}

int pk_library_find(const pk_library *l, const char *name)
{
    for (int i = 0; i < l->n; i++)
        if (pk_same(l->kept[i].name, name)) return i;
    return -1;
}

bool pk_library_open(pk_library *l, const char *name, pk_protocol *out, pk_say *why)
{
    int i = pk_library_find(l, name);
    why->words[0] = 0;
    if (i < 0 || l->files->read(l->files, l->kept[i].file, room, sizeof room) < 0) {
        pk_format(why->words, sizeof why->words, "There is no protocol called %s.", name);
        return false;
    }
    return pk_protocol_read(room, l->its, out, why);
}

bool pk_library_keep(pk_library *l, const pk_protocol *it, const char *was, pk_say *why)
{
    char file[PK_FILE], old[PK_FILE] = "";
    pk_protocol p = *it;
    pk_clean_name(p.name, sizeof p.name, it->name);
    pk_clean_name(p.folder, sizeof p.folder, it->folder);
    if (pk_protocol_check(&p, l->its, why) == PK_NOT) return false;
    int other = pk_library_find(l, p.name), mine = was ? pk_library_find(l, was) : -1;
    double used = mine >= 0 ? l->kept[mine].used : 0;
    if (mine >= 0) pk_copy(old, sizeof old, l->kept[mine].file);
    if (other >= 0 && other != mine) {
        pk_format(why->words, sizeof why->words, "There is one called %s already.", l->kept[other].name);
        return false;
    }
    if (mine < 0 && l->n >= PK_KEPT_MOST) {
        pk_format(why->words, sizeof why->words, "%d protocols are the most that can be kept.", PK_KEPT_MOST);
        return false;
    }
    int n = pk_protocol_write(&p, room, sizeof room);
    pk_file_called(file, sizeof file, "protocols", p.name);
    if (!n || !l->files->write(l->files, file, room, (size_t)n)) {
        pk_copy(why->words, sizeof why->words, "It couldn't be kept: the disk doesn't take it.");
        return false;
    }
    // (the new one is there before the old one goes; a rename that changes only letter case is the same file on a
    //  case-folding disk, as FAT is — forgetting it then would throw the protocol away.)
    if (old[0] && strcmp(old, file) && !pk_same(old, file)) l->files->forget(l->files, old);
    // Describe only the one that changed, in place, rather than reading the whole library again (300 large ones block ~100 ms).
    int slot = mine >= 0 ? mine : l->n++;
    pk_kept *k = &l->kept[slot];
    memset(k, 0, sizeof *k);
    pk_copy(k->file, sizeof k->file, file);
    k->is = mixed(2166136261u, room, (size_t)n);           // (as one() hashes the file's text; n is its length)
    describe(l, k, &p);
    k->used = used;
    qsort(l->kept, (size_t)l->n, sizeof *l->kept, by_name);
    if (used > 0) pk_library_used(l, p.name, used);         // (keeps the "used" file in step, with the new name)
    return true;
}

bool pk_library_forget(pk_library *l, const char *name)
{
    int i = pk_library_find(l, name);
    if (i < 0) return false;
    bool gone = l->files->forget(l->files, l->kept[i].file);
    pk_library_look(l);
    return gone;
}

void pk_library_used(pk_library *l, const char *name, double when)
{
    int i = pk_library_find(l, name), latest[24];
    if (i < 0) return;
    l->kept[i].used = when;
    int n = pk_library_latest(l, latest, 24), at = 0;
    for (int k = 0; k < n; k++)
        at += pk_format(room + at, sizeof room - (size_t)at, "%.0f %s\n", l->kept[latest[k]].used, l->kept[latest[k]].name);
    l->files->write(l->files, "used", room, (size_t)at);
}

int pk_library_latest(const pk_library *l, int *out, int most)
{
    int n = 0;
    for (int i = 0; i < l->n; i++) {
        if (!(l->kept[i].used > 0) || l->kept[i].bad) continue;
        int at = n < most ? n++ : most;
        while (at > 0 && l->kept[out[at - 1]].used < l->kept[i].used) { if (at < most) out[at] = out[at - 1]; at--; }
        if (at < most) out[at] = i;
    }
    return n;
}

void pk_library_free_name(const pk_library *l, char *out, size_t size, const char *like)
{
    char base[PK_NAME];
    pk_copy(base, sizeof base, like);
    pk_copy(out, size, base);
    size_t n = strlen(base);
    size_t k = n;
    while (k && base[k - 1] >= '0' && base[k - 1] <= '9') k--;
    if (k && k < n && base[k - 1] == ' ') base[k - 1] = 0;                     // ("Colony PCR 2" makes "Colony PCR 3")
    for (int i = 2; pk_library_find(l, out) >= 0 && i < 10000; i++) {
        char behind[8], front[PK_NAME];
        int b = pk_format(behind, sizeof behind, " %d", i);
        pk_copy(front, sizeof front - (size_t)b, base);
        pk_format(out, size, "%s%s", front, behind);
    }
}

void pk_library_fill(pk_library *l)
{
    // Textbook ones. What is right for somebody's enzyme and primers stands on their tube.
    static const char *FIRST[] = {
        "PuckOS protocol 1\nname: Colony PCR\nfolder: Everyday\nvolume: 25\nlid: 105\nstage x1\n95 for 3m\nstage x30\n95 for 15s\n"
        "58 for 15s\n72 for 1m\nstage x1\n72 for 5m\nstage x1\n4 forever\n",
        "PuckOS protocol 1\nname: High fidelity PCR\nfolder: Everyday\nvolume: 50\nlid: 105\nstage x1\n98 for 30s\nstage x32\n98 for 10s\n"
        "62 for 20s\n72 for 45s\nstage x1\n72 for 2m\nstage x1\n4 forever\n",
        "PuckOS protocol 1\nname: Touchdown PCR\nfolder: Finding conditions\nvolume: 25\nlid: 105\nstage x1\n95 for 3m\nstage x10\n95 for 15s\n"
        "68 for 20s, -1C a cycle from 2\n72 for 1m\nstage x25\n95 for 15s\n58 for 20s\n72 for 1m\nstage x1\n72 for 5m\nstage x1\n4 forever\n",
        "PuckOS protocol 1\nname: Three annealing temperatures\nfolder: Finding conditions\nvolume: 25\nlid: 105\nstage x1\n95 for 3m\nstage x32\n"
        "95 for 15s\n55/60/65 for 20s\n72 for 1m\nstage x1\n72 for 5m\nstage x1\n4 forever\n",
        "PuckOS protocol 1\nname: Golden Gate, BsaI\nfolder: Cloning\nvolume: 20\nlid: 105\nstage x30\n37 for 5m\n16 for 5m\nstage x1\n60 for 5m\n"
        "stage x1\n4 forever\n",
        "PuckOS protocol 1\nname: Ligation overnight\nfolder: Cloning\nvolume: 20\nlid: 75\nstage x1\n16 for 14h\n65 for 20m\nstage x1\n4 forever\n",
        "PuckOS protocol 1\nname: Digest and heat kill\nfolder: Cloning\nvolume: 50\nlid: 105\nstage x1\n37 for 1h\n80 for 20m\nstage x1\n4 forever\n",
        "PuckOS protocol 1\nname: Annealing oligos\nfolder: Cloning\nvolume: 50\nlid: 105\nstage x1\n95 for 2m\nstage x70\n95 for 30s, -1C a cycle from 2\n"
        "stage x1\n4 forever\n",
    };
    if (l->n) return;
    static const char COLD[] = "stage x1\n4 forever\n";
    for (size_t i = 0; i < sizeof FIRST / sizeof *FIRST; i++) {
        pk_protocol p;
        pk_say why;
        char text[600];
        pk_copy(text, sizeof text, FIRST[i]);
        size_t n = strlen(text), k = sizeof COLD - 1;
        if (l->its->coldest > 4 && n > k && !strcmp(text + n - k, COLD)) text[n - k] = 0;          // (a block that only heats)
        char *lid = l->its->lid_high > 0 ? NULL : strstr(text, "lid: ");
        if (lid) { lid += 5; while (*lid && *lid != '\n') memmove(lid, lid + 1, strlen(lid)); memmove(lid + 3, lid, strlen(lid) + 1); memcpy(lid, "off", 3); }
        if (pk_protocol_read(text, l->its, &p, &why)) pk_library_keep(l, &p, NULL, &why);          // (one this block can't do is left out)
    }
}
