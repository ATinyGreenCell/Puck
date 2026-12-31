#include "protocol.h"

#include <math.h>
#include <string.h>

pk_step pk_step_of(const pk_profile *its, float temp, int32_t hold)
{
    pk_step s = { .hold = hold, .rate = 100, .from = 2 };
    for (int z = 0; z < its->zones; z++) s.temp[z] = (int16_t)(temp * 10 + (temp < 0 ? -0.5f : 0.5f));
    return s;
}

pk_protocol pk_protocol_new(const pk_profile *its, const char *name)
{
    pk_protocol p = { .volume = 25, .lid = (int16_t)its->lid_usual, .zones = (uint8_t)its->zones, .n = 4 };
    pk_copy(p.name, sizeof p.name, name);
    p.stage[0] = (pk_stage){ 1, 1, { pk_step_of(its, 95, 180) } };
    p.stage[1] = (pk_stage){ 30, 3, { pk_step_of(its, 95, 15), pk_step_of(its, 60, 30), pk_step_of(its, 72, 60) } };
    p.stage[2] = (pk_stage){ 1, 1, { pk_step_of(its, 72, 300) } };
    p.stage[3] = (pk_stage){ 1, 1, { pk_step_of(its, 4, PK_FOREVER) } };
    if (its->coldest > 4) p.n = 3;                         // (a block that only heats)
    return p;
}

static int more_times(const pk_step *s, int cycle)         // how often `more` has been added by this cycle (from 0)
{
    int from = s->from < 2 ? 2 : s->from;
    return cycle + 1 >= from ? cycle + 2 - from : 0;
}

float pk_temp_at(const pk_step *s, int zone, int cycle)
{
    return (float)(s->temp[zone] * 10 + s->more_temp * more_times(s, cycle)) / 100.0f;
}

int32_t pk_hold_at(const pk_step *s, int cycle)
{
    if (s->hold == PK_FOREVER) return PK_FOREVER;
    int32_t t = s->hold + (int32_t)s->more_hold * more_times(s, cycle);
    return t < 0 ? 0 : t;
}

static bool zones_differ(const pk_step *s, int zones)
{
    for (int z = 1; z < zones; z++)
        if (s->temp[z] != s->temp[0]) return true;
    return false;
}

bool pk_zones_differ(const pk_protocol *p)
{
    for (int i = 0; i < p->n; i++)
        for (int j = 0; j < p->stage[i].n; j++)
            if (zones_differ(&p->stage[i].step[j], p->zones)) return true;
    return false;
}

bool pk_ends_holding(const pk_protocol *p)
{
    if (!p->n || !p->stage[p->n - 1].n) return false;
    const pk_stage *last = &p->stage[p->n - 1];
    return last->repeat == 1 && last->step[last->n - 1].hold == PK_FOREVER;
}

int pk_cycles(const pk_protocol *p)
{
    int all = 0;
    for (int i = 0; i < p->n; i++)
        if (p->stage[i].repeat > 1) all += p->stage[i].repeat;
    return all;
}

// ---- can it run? ----

static pk_verdict no(pk_say *why, const char *how, ...) __attribute__((format(printf, 2, 3)));
static pk_verdict no(pk_say *why, const char *how, ...)
{
    va_list more;
    va_start(more, how);
    pk_vformat(why->words, sizeof why->words, how, more);
    va_end(more);
    return PK_NOT;
}

static void mind(pk_say *why, pk_verdict *so_far, const char *words)
{
    if (*so_far != PK_FINE) return;                        // (the first is told, not the last)
    *so_far = PK_MIND;
    pk_copy(why->words, sizeof why->words, words);
}

static pk_verdict check_step(const pk_protocol *p, const pk_profile *its, int i, int j, pk_say *why, pk_verdict *so_far)
{
    const pk_stage *g = &p->stage[i];
    const pk_step *s = &g->step[j];
    int last = g->repeat - 1;
    for (int z = 0; z < its->zones; z++) {
        for (int c = 0; c <= last; c += last ? last : 1) {
            float t = pk_temp_at(s, z, c);
            if (t < its->coldest || t > its->hottest) {
                if (c) return no(why, "Stage %d, step %d gets to %.1f °C by cycle %d. The block goes from %.0f to %.0f.",
                                 i + 1, j + 1, (double)t, c + 1, (double)its->coldest, (double)its->hottest);
                return no(why, "Stage %d, step %d: %.1f °C. The block goes from %.0f to %.0f.", i + 1, j + 1, (double)t,
                          (double)its->coldest, (double)its->hottest);
            }
        }
    }
    int low = s->temp[0], high = s->temp[0], apart = 0;
    for (int z = 1; z < its->zones; z++) {
        int d = s->temp[z] - s->temp[z - 1];
        if (d < 0) d = -d;
        if (d > apart) apart = d;
        if (s->temp[z] < low) low = s->temp[z];
        if (s->temp[z] > high) high = s->temp[z];
    }
    if (apart > (int)(its->apart_most * 10))
        return no(why, "Stage %d, step %d: two zones side by side are %.1f °C apart. %.0f is the most.", i + 1, j + 1,
                  apart / 10.0, (double)its->apart_most);
    if (high - low > (int)(its->spread_most * 10))
        return no(why, "Stage %d, step %d: the zones are %.1f °C apart. %.0f is the most.", i + 1, j + 1, (high - low) / 10.0,
                  (double)its->spread_most);
    if (s->hold != PK_FOREVER && (s->hold < 0 || s->hold > PK_HOLD_MOST || pk_hold_at(s, last) > PK_HOLD_MOST))
        return no(why, "Stage %d, step %d: a step holds for 99 hours at the most, or for ever.", i + 1, j + 1);
    if (s->hold != PK_FOREVER && s->hold + (long)s->more_hold * more_times(s, last) < 0)
        return no(why, "Stage %d, step %d: its time runs out before the last cycle.", i + 1, j + 1);
    if (s->rate < 1 || s->rate > 100) return no(why, "Stage %d, step %d: its speed is 1 to 100%%.", i + 1, j + 1);

    char words[PK_WORDS];
    if (s->hold == PK_FOREVER && g->repeat > 1) {
        pk_format(words, sizeof words, "Stage %d waits for you in each of its %d cycles.", i + 1, g->repeat);
        mind(why, so_far, words);
    }
    if (apart > (int)(its->apart_good * 10) || high - low > (int)(its->spread_good * 10)) {
        pk_format(words, sizeof words, "Zones more than %.0f °C apart are held less exactly: ±0.5 °C.", (double)its->apart_good);
        mind(why, so_far, words);
    }
    return PK_FINE;
}

pk_verdict pk_protocol_check(const pk_protocol *p, const pk_profile *its, pk_say *why)
{
    pk_verdict so_far = PK_FINE;
    why->words[0] = 0;
    if (!p->name[0]) return no(why, "It needs a name.");
    if (p->zones != its->zones) return no(why, "It is for a block with %d zones. This one has %d.", p->zones, its->zones);
    if (p->n < 1 || p->n > PK_STAGES) return no(why, "It needs a stage.");
    if (p->lid && !(its->lid_high > 0)) return no(why, "This block has no lid that heats.");
    if (p->lid && (p->lid < its->lid_low || p->lid > its->lid_high))
        return no(why, "The lid goes from %.0f to %.0f °C, or off.", (double)its->lid_low, (double)its->lid_high);
    if (p->volume < its->volume_low || p->volume > its->volume_high)
        return no(why, "The volume goes from %d to %d µL.", its->volume_low, its->volume_high);
    float hottest = -100;
    for (int i = 0; i < p->n; i++) {
        const pk_stage *g = &p->stage[i];
        if (g->n < 1 || g->n > PK_STEPS) return no(why, "Stage %d needs a step.", i + 1);
        if (g->repeat < 1 || g->repeat > its->cycles_most)
            return no(why, "Stage %d: 1 to %d cycles.", i + 1, its->cycles_most);
        for (int j = 0; j < g->n; j++) {
            if (check_step(p, its, i, j, why, &so_far) == PK_NOT) return PK_NOT;
            for (int z = 0; z < its->zones; z++) {
                float t = pk_temp_at(&g->step[j], z, 0);
                if (t > hottest) hottest = t;
            }
        }
    }
    if (!(its->lid_high > 0)) {}
    else if (!p->lid) mind(why, &so_far, "The lid stays off: water will collect under it.");
    else if (p->lid < hottest) mind(why, &so_far, "The lid is cooler than the block gets: water will collect under it.");
    if (p->volume < its->volume_good) {
        char words[PK_WORDS];
        pk_format(words, sizeof words, "Below %d µL the block's figures aren't promised any more.", its->volume_good);
        mind(why, &so_far, words);
    }
    return so_far;
}

// ---- how long it takes ----

// Water in a thin plastic well: some 2.5 s behind the block for 10 µL, 4 s for 50. From what such wells are known to do,
// and not measured on this instrument.
float pk_sample_lag(int volume) { return 1.0f + 0.45f * sqrtf((float)(volume > 0 ? volume : 1)); }

double pk_ramp_seconds(const pk_profile *its, float from, float to, int rate, int volume)
{
    float d = pk_abs(to - from), speed = (to > from ? its->heats : its->cools) * (float)rate / 100.0f, lag = pk_sample_lag(volume);
    if (d <= PK_THERE) return 0;
    // when the block has got there, they are behind by lag x speed; and from there on they come closer as e^(-t/lag)
    float behind = lag * speed * (1 - expf(-d / speed / lag));
    return d / speed + (behind > PK_THERE ? lag * logf(behind / PK_THERE) : 0);
}

double pk_protocol_seconds(const pk_protocol *p, const pk_profile *its, float from)
{
    double s = 0;
    float at = from;
    for (int i = 0; i < p->n; i++)
        for (int c = 0; c < p->stage[i].repeat; c++)
            for (int j = 0; j < p->stage[i].n; j++) {
                const pk_step *step = &p->stage[i].step[j];
                double longest = 0;
                for (int z = 0; z < p->zones; z++) {       // (they set off from about the same place, and the last one counts)
                    double r = pk_ramp_seconds(its, at, pk_temp_at(step, z, c), step->rate, p->volume);
                    if (r > longest) longest = r;
                }
                at = pk_temp_at(step, p->zones / 2, c);
                s += longest;
                int32_t hold = pk_hold_at(step, c);
                if (hold == PK_FOREVER) return s;
                s += hold;
            }
    return s;
}

// ---- what a step is for ----

static bool within(const pk_step *s, float low, float high) { return s->temp[0] >= low * 10 && s->temp[0] <= high * 10; }

const char *pk_step_called(const pk_protocol *p, int stage, int step)
{
    if (stage < 0 || stage >= p->n || step < 0 || step >= p->stage[stage].n) return "";
    const pk_stage *g = &p->stage[stage];
    const pk_step *s = &g->step[step];
    if (g->repeat > 1) {
        if (g->n == 3 && within(&g->step[0], 90, 100) && within(&g->step[1], 40, 72) && within(&g->step[2], 60, 76))
            return step == 0 ? "Denature" : step == 1 ? "Anneal" : "Extend";
        if (g->n == 2 && within(&g->step[0], 90, 100) && within(&g->step[1], 40, 76))
            return step == 0 ? "Denature" : "Anneal, extend";
        return "";
    }
    bool cycled = false;
    for (int i = 0; i < stage; i++) cycled = cycled || p->stage[i].repeat > 1;
    if (s->hold == PK_FOREVER && within(s, 0, 15)) return "Keep cold";
    if (!cycled && within(s, 90, 100)) return "Hot start";
    if (cycled && within(s, 60, 76)) return "Last extension";
    return "";
}

// ---- as text ----

void pk_hold_words(char *out, size_t size, int32_t t)
{
    if (t == PK_FOREVER) { pk_copy(out, size, "forever"); return; }
    int h = (int)(t / 3600), m = (int)(t / 60 % 60), s = (int)(t % 60), n = 0;
    out[0] = 0;
    if (h) n += pk_format(out + n, size - (size_t)n, "%dh", h);
    if (m) n += pk_format(out + n, size - (size_t)n, "%dm", m);
    if (s || !n) pk_format(out + n, size - (size_t)n, "%ds", s);
}

static bool digit(char c) { return c >= '0' && c <= '9'; }

// A number with at most `places` behind its point, as so many of the last place: "-0.5", 2 -> -50
static bool number(const char **at, int places, long most, long *out)
{
    const char *s = *at;
    long v = 0;
    bool minus = *s == '-';
    if (*s == '-' || *s == '+') s++;
    if (!digit(*s)) return false;
    for (; digit(*s); s++)
        if ((v = v * 10 + (*s - '0')) > most) return false;
    if (*s == '.') {
        s++;
        if (!digit(*s)) return false;
        for (; digit(*s); s++) {
            if (places-- <= 0) { if (*s != '0') return false; continue; }
            v = v * 10 + (*s - '0');
        }
    }
    while (places-- > 0) v *= 10;
    *out = minus ? -v : v;
    *at = s;
    return true;
}

static void spaces(const char **at) { while (**at == ' ' || **at == '\t') (*at)++; }

static bool word(const char **at, const char *want)        // "for", and then something that doesn't go on with it
{
    size_t n = strlen(want);
    if (strncmp(*at, want, n) || (((*at)[n] | 32) >= 'a' && ((*at)[n] | 32) <= 'z')) return false;
    *at += n;
    spaces(at);
    return true;
}

static bool hold_words(const char **at, int32_t *out)
{
    long all = 0, v;
    bool any = false;
    int before = 4;                                        // h, m, s: each once, in this order
    const char *s = *at;
    while (digit(*s)) {
        if (!number(&s, 0, 1000000, &v)) return false;
        int unit = *s == 'h' ? 3 : *s == 'm' ? 2 : *s == 's' ? 1 : 0;
        if (!unit || unit >= before) return false;
        before = unit;
        s++;
        all += v * (unit == 3 ? 3600 : unit == 2 ? 60 : 1);
        any = true;
    }
    if (!any || all > PK_HOLD_MOST) return false;
    *out = (int32_t)all;
    *at = s;
    return true;
}

bool pk_hold_read(const char *words, int32_t *out)
{
    if (!strcmp(words, "forever")) { *out = PK_FOREVER; return true; }
    return hold_words(&words, out) && !*words;
}

static int put_tenths(char *out, size_t size, int t)
{
    const char *minus = t < 0 ? "-" : "";
    if (t < 0) t = -t;
    return t % 10 ? pk_format(out, size, "%s%d.%d", minus, t / 10, t % 10) : pk_format(out, size, "%s%d", minus, t / 10);
}

int pk_protocol_write(const pk_protocol *p, char *out, size_t size)
{
    size_t n = 0;
#define PUT(...) do { n += (size_t)pk_format(out + n, size - n, __VA_ARGS__); if (n + 1 >= size) return 0; } while (0)
    PUT("PuckOS protocol 1\nname: %s\n", p->name);
    if (p->folder[0]) PUT("folder: %s\n", p->folder);
    PUT("volume: %d\nlid: ", p->volume);
    if (p->lid) PUT("%d\n", p->lid);
    else PUT("off\n");
    for (int i = 0; i < p->n; i++) {
        PUT("\nstage x%d\n", p->stage[i].repeat);
        for (int j = 0; j < p->stage[i].n; j++) {
            const pk_step *s = &p->stage[i].step[j];
            PUT("  ");
            for (int z = 0; z < (zones_differ(s, p->zones) ? p->zones : 1); z++) {
                if (z) PUT("/");
                n += (size_t)put_tenths(out + n, size - n, s->temp[z]);
                if (n + 1 >= size) return 0;
            }
            char hold[24];
            pk_hold_words(hold, sizeof hold, s->hold);
            PUT(s->hold == PK_FOREVER ? " %s" : " for %s", hold);
            if (s->rate != 100) PUT(", speed %d%%", s->rate);
            if (s->more_temp) {
                int t = s->more_temp < 0 ? -s->more_temp : s->more_temp;
                PUT(", %c%d.%02dC a cycle from %d", s->more_temp < 0 ? '-' : '+', t / 100, t % 100, s->from);
            }
            if (s->more_hold) PUT(", %+ds a cycle from %d", s->more_hold, s->from);
            PUT("\n");
        }
    }
#undef PUT
    return (int)n;
}

static bool wrong(pk_say *why, int line, const char *what)
{
    pk_format(why->words, sizeof why->words, "Line %d: %s", line, what);
    return false;
}

static bool read_step(const char *s, const pk_profile *its, pk_step *out, pk_say *why, int line)
{
    *out = (pk_step){ .rate = 100, .from = 2 };
    long v;
    int z = 0;
    for (;; z++) {
        if (!number(&s, 1, 2000, &v)) return wrong(why, line, "a step begins with its temperature, like 95 or 58.5");
        if (z >= its->zones) return wrong(why, line, "more temperatures than this block has zones");
        out->temp[z] = (int16_t)v;
        if (*s != '/') break;
        s++;
    }
    if (z && z + 1 != its->zones) return wrong(why, line, "one temperature, or one for each zone");
    if (!z)
        for (int k = 1; k < its->zones; k++) out->temp[k] = out->temp[0];
    spaces(&s);
    if (word(&s, "forever")) out->hold = PK_FOREVER;
    else if (!word(&s, "for") || !hold_words(&s, &out->hold)) return wrong(why, line, "how long? \"for 30s\", \"for 1m30s\", or \"forever\"");
    spaces(&s);
    int from = 0;
    while (*s == ',') {
        s++;
        spaces(&s);
        if (word(&s, "speed")) {
            if (!number(&s, 0, 1000, &v) || *s != '%') return wrong(why, line, "a speed is in percent, like \"speed 50%\"");
            s++;
            out->rate = (int16_t)v;
        } else {
            if (!number(&s, 2, 100000, &v)) return wrong(why, line, "I don't know what comes after the comma");
            if ((*s == 'C' && (v < -10000 || v > 10000)) || v < -3000000 || v > 3000000) return wrong(why, line, "that is more each cycle than there can be");
            if (*s == 'C') out->more_temp = (int16_t)v;
            else if (*s == 's' && v % 100 == 0) out->more_hold = (int16_t)(v / 100);
            else return wrong(why, line, "more each cycle is in C or in s, like \"-0.5C a cycle from 2\"");
            s++;
            spaces(&s);
            if (!word(&s, "a") || !word(&s, "cycle") || !word(&s, "from") || !number(&s, 0, 1000, &v) || v < 2)
                return wrong(why, line, "from which cycle? \"a cycle from 2\"");
            if (from && from != (int)v) return wrong(why, line, "a step has one cycle from which it changes");
            from = (int)v;
            out->from = (int16_t)v;
        }
        spaces(&s);
    }
    return *s ? wrong(why, line, "I don't understand the end of it") : true;
}

bool pk_protocol_read(const char *text, const pk_profile *its, pk_protocol *out, pk_say *why)
{
    pk_protocol p = { .volume = 25, .lid = (int16_t)its->lid_usual, .zones = (uint8_t)its->zones };
    bool begun = false;
    why->words[0] = 0;
    for (int line = 1; *text; line++) {
        char row[200];
        size_t n = strcspn(text, "\n"), k = n;
        const char *next = text + n + (text[n] ? 1 : 0);
        while (k && (text[k - 1] == ' ' || text[k - 1] == '\t' || text[k - 1] == '\r')) k--;
        if (k >= sizeof row) return wrong(why, line, "it is too long");
        memcpy(row, text, k);
        row[k] = 0;
        text = next;
        const char *s = row;
        spaces(&s);
        if (!*s || *s == '#') continue;
        long v;
        if (!begun) {
            if (strcmp(s, "PuckOS protocol 1")) return wrong(why, line, "it doesn't begin with \"PuckOS protocol 1\"");
            begun = true;
        } else if (!strncmp(s, "name:", 5)) {
            if (!pk_clean_name(p.name, sizeof p.name, s + 5)) return wrong(why, line, "it needs a name");
        } else if (!strncmp(s, "folder:", 7)) {
            pk_clean_name(p.folder, sizeof p.folder, s + 7);
        } else if (!strncmp(s, "volume:", 7)) {
            s += 7;
            spaces(&s);
            if (!number(&s, 0, 10000, &v) || *s) return wrong(why, line, "a volume is a number of µL");
            p.volume = (int16_t)v;
        } else if (!strncmp(s, "lid:", 4)) {
            s += 4;
            spaces(&s);
            if (word(&s, "off")) v = 0;
            else if (!number(&s, 0, 1000, &v)) return wrong(why, line, "the lid is a temperature, or off");
            if (*s) return wrong(why, line, "the lid is a temperature, or off");
            p.lid = (int16_t)v;
        } else if (!strncmp(s, "stage", 5) && (s[5] == ' ' || !s[5])) {
            s += 5;
            spaces(&s);
            if (*s != 'x') return wrong(why, line, "how many times? \"stage x30\"");
            s++;
            if (!number(&s, 0, 10000, &v) || *s || v < 1) return wrong(why, line, "how many times? \"stage x30\"");
            if (p.n >= PK_STAGES) return wrong(why, line, "more stages than PuckOS keeps (16)");
            p.stage[p.n++].repeat = (int16_t)v;
        } else if (digit(*s) || *s == '-') {
            if (!p.n) return wrong(why, line, "a step before the first stage");
            pk_stage *g = &p.stage[p.n - 1];
            if (g->n >= PK_STEPS) return wrong(why, line, "more steps in a stage than PuckOS keeps (8)");
            if (!read_step(s, its, &g->step[g->n], why, line)) return false;
            g->n++;
        } else return wrong(why, line, "I don't know what this is");
    }
    if (!begun) return wrong(why, 1, "it is empty");
    if (pk_protocol_check(&p, its, why) == PK_NOT) return false;
    *out = p;
    return true;
}
