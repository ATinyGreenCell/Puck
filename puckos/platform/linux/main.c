// PuckOS as a Linux program: for an instrument's own processor, and for any other Linux that has a screen, or none.
//
//   puckos keep=/data/puckos block=scpi:127.0.0.1:7000 screen=/dev/fb0
//
#define _DEFAULT_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

#include "../../src/clock.h"
#include "../../src/os.h"
#include "../../src/own.h"
#include "../../src/png.h"
#include "../../src/scpi.h"
#include "aside.h"
#include "input.h"
#include "net.h"

static const char HELP[] =
    "PuckOS " PK_VERSION ", an instrument's own program. What it is told, as name=value:\n"
    "  keep=DIR            where it keeps its protocols, its runs and its settings (it has to be said)\n"
    "  block=sim           a block that isn't there, to try it (this is what it does when nothing is said)\n"
    "  block=scpi:IP:PORT  through the controller that the instrument came with\n"
    "  secret=FILE         what that controller wants to be told: the first line of that file. Never on the command line\n"
    "  screen=/dev/fb0     or file:PATH:800x480x16, or none (this is what it does when nothing is said)\n"
    "  turn=90             the screen is mounted on its side: 90, 180 or 270 degrees\n"
    "  input=/dev/input    where the touch panel, a keyboard and a barcode reader are. none: there are none, as without a screen\n"
    "  port=7825           where Puck calls. 0: nowhere\n"
    "  puck=yes            Puck is let in from the beginning (else somebody says so on the screen). It says the key\n"
    "  name=NAME           what this instrument is called, from the beginning\n"
    "  aside=NAMES         only to try it: the programs of these names, with commas, are stopped for as long, and then go on\n"
    "  minutes=30          ...for so long at the most\n"
    "  speed=1             block=sim: its time goes so many times as fast\n"
    "  hand=FIFO           for its tests: \"tap Protocols\", \"hold Stop\", \"key 5\", \"shot FILE.png\", \"quit\"\n";

typedef struct {
    const char *keep, *block, *secret, *screen, *input, *aside, *hand, *name;
    int turn, port;
    bool puck;
    double minutes, speed;
} told;

static pk_os os;                                           // (large: not for a stack)
static uint32_t px[PK_SCREEN_W * PK_SCREEN_H];
static volatile sig_atomic_t leave;
static void on_leave(int s) { (void)s; leave = 1; }

static double steady(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return (double)t.tv_sec + (double)t.tv_nsec / 1e9; }

static double wall(void)                                   // the clock on the wall, in this place
{
    static double off, asked = -1e9;
    struct timespec t;
    clock_gettime(CLOCK_REALTIME, &t);
    if (steady() - asked > 60) {
        struct tm here;
        time_t s = t.tv_sec;
        asked = steady();
        if (localtime_r(&s, &here)) {
            pk_date d = { .year = here.tm_year + 1900, .month = here.tm_mon + 1, .day = here.tm_mday, .hour = here.tm_hour, .minute = here.tm_min, .second = here.tm_sec };
            off = pk_time_of(&d) - (double)s;
        }
    }
    return (double)t.tv_sec + (double)t.tv_nsec / 1e9 + off;
}

static double running_for(void)                            // seconds since it was switched on. -1: it doesn't say
{
    char text[64] = "";
    int f = open("/proc/uptime", O_RDONLY | O_CLOEXEC);
    if (f < 0) return -1;
    ssize_t n = read(f, text, sizeof text - 1);
    close(f);
    return n > 0 ? atof(text) : -1;
}

static bool dice(void *to, size_t n)
{
    static int f = -1;
    if (f < 0) f = open("/dev/urandom", O_RDONLY | O_CLOEXEC);
    for (uint8_t *at = to; n;) {
        ssize_t k = f < 0 ? -1 : read(f, at, n);
        if (k < 0 && errno == EINTR && f >= 0) continue;
        if (k <= 0) return false;
        at += k;
        n -= (size_t)k;
    }
    return true;
}

static bool first_line(const char *file, char *out, size_t size)
{
    int f = open(file, O_RDONLY | O_CLOEXEC);
    if (f < 0) return false;
    ssize_t n = read(f, out, size - 1);
    close(f);
    if (n < 0) return false;
    out[n] = 0;
    out[strcspn(out, "\r\n")] = 0;
    return true;
}

// ---- the block ----

typedef struct { pk_doer *d; pk_sim_block sim; pk_own own; pk_scpi scpi; plug eyes, hand; plug *plug[2]; int plugs; } block;

static bool block_begin(block *b, const told *t, pk_say *why)
{
    static char secret[80];
    if (!strcmp(t->block, "sim")) {
        pk_sim_block_begin(&b->sim, &PK_SIMPLIAMP, 23);
        pk_own_begin(&b->own, &PK_SIMPLIAMP, &b->sim.b);
        b->d = &b->own.d;
        return true;
    }
    if (strncmp(t->block, "scpi:", 5)) { pk_format(why->words, sizeof why->words, "block=%s: it is sim, or scpi:IP:PORT", t->block); return false; }
    if (!net_to(&b->eyes, t->block + 5, why) || !net_to(&b->hand, t->block + 5, why)) return false;
    if (t->secret && !first_line(t->secret, secret, sizeof secret)) { pk_format(why->words, sizeof why->words, "%s: %s", t->secret, strerror(errno)); return false; }
    pk_scpi_begin(&b->scpi, &PK_SIMPLIAMP, &b->eyes.w, &b->hand.w, secret);
    b->scpi.d.up = running_for();
    b->d = &b->scpi.d;
    b->plug[0] = &b->eyes; b->plug[1] = &b->hand; b->plugs = 2;
    return true;
}

static void block_end(block *b) { for (int i = 0; i < b->plugs; i++) b->plug[i]->w.hang_up(&b->plug[i]->w); }

// Before anything is set aside: is it idle? A run that is on has to be left to whoever began it
static bool is_idle(const told *t, pk_say *why)
{
    static block b;
    static net none;
    pk_how how = { 0 };
    if (!block_begin(&b, t, why) || !net_open(&none, 0, why)) return false;
    double from = steady(), last = from;
    while ((!how.heard || how.settling) && steady() - from < 20 && !leave) {
        struct pollfd fd[4];
        poll(fd, (nfds_t)net_wait(&none, b.plug, b.plugs, fd, 4), 100);
        double now = steady();
        b.d->now = wall();
        b.d->tick(b.d, (float)(now - last), &how);
        last = now;
    }
    block_end(&b);
    if (!how.heard || how.settling) pk_format(why->words, sizeof why->words, "the instrument's controller can't be heard. %.100s", how.note.words);
    else if (how.other || how.phase != PK_NOTHING) pk_copy(why->words, sizeof why->words, "the instrument is at work. Try it again when it is idle");
    else return true;
    return false;
}

// ---- a hand for its tests ----

typedef struct { int fd; char in[600]; int n; double lift; bool pressed; unsigned seen; } hand;
static unsigned frames;                                    // that have been drawn

static void hand_does(hand *h, char *line, double t)
{
    char *with = strchr(line, ' ');
    if (with) *with++ = 0; else with = line + strlen(line);
    bool good = true;
    int x, y;
    if (!strcmp(line, "tap") || !strcmp(line, "hold")) {
        const pk_spot *s = pk_ui_find(&os.ui, with);
        good = s && !s->off;
        if (good) {
            x = (pk_clampi(s->at.x, 0, PK_SCREEN_W) + pk_clampi(s->at.x + s->at.w, 0, PK_SCREEN_W)) / 2;
            y = (pk_clampi(s->at.y, 0, PK_SCREEN_H) + pk_clampi(s->at.y + s->at.h, 0, PK_SCREEN_H)) / 2;
            pk_ui_touch(&os.ui, true, x, y);
            h->pressed = true;
            h->lift = t + (line[0] == 't' ? 0.1 : 1);
        }
    } else if (!strcmp(line, "touch") && sscanf(with, "%d %d", &x, &y) == 2) { pk_ui_touch(&os.ui, true, x, y); h->pressed = true; h->lift = t + 0.1; }
    else if (!strcmp(line, "key")) pk_ui_key(&os.ui, with);
    else if (!strcmp(line, "find")) good = pk_ui_find(&os.ui, with) != NULL;
    else if (!strcmp(line, "shot")) {
        uint8_t *png = malloc(pk_png_size(PK_SCREEN_W, PK_SCREEN_H));
        FILE *f = png ? fopen(with, "wb") : NULL;
        size_t n = f ? pk_png(px, PK_SCREEN_W, PK_SCREEN_H, png) : 0;
        good = f && fwrite(png, 1, n, f) == n;
        if (f) good = fclose(f) == 0 && good;
        free(png);
    } else if (!strcmp(line, "quit")) leave = 1;
    else good = false;
    printf("%s %s %s\n", good ? "ok" : "no", line, with);
    fflush(stdout);
}

static void hand_moves(hand *h, double t)                  // one thing after the other: what a finger did has to be drawn first,
{                                                          // and the next page has to be there before anything on it is found
    if (h->fd < 0 || t < h->lift || frames - h->seen < 3) return;
    if (h->pressed) {
        pk_ui_touch(&os.ui, false, 0, 0);
        h->pressed = false;
        h->seen = frames;
        return;
    }
    int room = (int)sizeof h->in - 1 - pk_clampi(h->n, 0, (int)sizeof h->in - 1);
    ssize_t k = room ? read(h->fd, h->in + h->n, (size_t)room) : 0;
    if (k > 0) h->n += (int)k;
    char *end = memchr(h->in, '\n', (size_t)h->n);
    if (!end) { if (h->n == (int)sizeof h->in - 1) h->n = 0; return; }
    *end = 0;
    int n = (int)(end - h->in) + 1;
    hand_does(h, h->in, t);
    if (h->pressed) h->seen = frames;
    h->n -= n;
    memmove(h->in, h->in + n, (size_t)h->n);
}

// ---- all of it ----

static int puckos(void *with, int beat)
{
    const told *t = with;
    static pk_disk disk;
    static block b;
    static net n;
    static input in;
    static screen s;
    pk_say why = { "" };
    char address[64] = "", now_at[64], pointercal[200] = "";
    bool has_screen = strcmp(t->screen, "none") != 0;
    hand finger = { .fd = -1 };

    if (!pk_disk_begin(&disk, t->keep)) { fprintf(stderr, "puckos: %s: %s\n", t->keep, strerror(errno)); return 1; }
    if (!block_begin(&b, t, &why) || !net_open(&n, t->port, &why) || (has_screen && !screen_open(&s, t->screen, t->turn, PK_SCREEN_W, PK_SCREEN_H, &why))) {
        fprintf(stderr, "puckos: %s\n", why.words);
        net_close(&n);
        return 1;
    }
    struct sigaction act = { .sa_handler = on_leave };
    sigaction(SIGTERM, &act, NULL); sigaction(SIGINT, &act, NULL); sigaction(SIGHUP, &act, NULL); sigaction(SIGQUIT, &act, NULL);
    act.sa_handler = SIG_IGN;
    sigaction(SIGPIPE, &act, NULL);
    if (t->hand) finger.fd = open(t->hand, O_RDWR | O_NONBLOCK | O_CLOEXEC);   // (so that it has no end when nobody writes)

    bool sped = t->speed != 1;
    double began = steady(), last = began, drawn = began - 1, looked = began - 100, beaten = began - 100, wall_began = wall(), passed = 0, owed = 0;
    pk_os_begin(&os, &PK_SIMPLIAMP, &disk.f, b.d, px, wall_began);
    if (t->puck && !os.set.puck) { os.set.puck = true; pk_settings_write(&os.set, &disk.f); }
    if (t->name && !strcmp(os.set.name, PK_SIMPLIAMP.name) && pk_clean_name(os.set.name, sizeof os.set.name, t->name)) pk_settings_write(&os.set, &disk.f);
    input_begin(&in, strcmp(t->input, "none") ? t->input : "");
    first_line("/etc/pointercal", pointercal, sizeof pointercal);
    bool told_key = false;

    while (!leave) {
        double at = steady(), dt = at - last;
        last = at;
        if (at - looked > 5) {                             // what is there may change: a cable, a keyboard
            looked = at;
            input_look(&in, &os, has_screen ? &s : NULL, pointercal[0] ? pointercal : NULL);
            net_address(now_at, sizeof now_at);
            if (strcmp(now_at, address) || !os.dice) {
                pk_copy(address, sizeof address, now_at);
                char shown[80];
                pk_format(shown, sizeof shown, t->port == PK_LINK_PORT || !address[0] ? "%s" : "%s:%d", address, t->port);
                pk_os_net(&os, t->port ? dice : NULL, t->port ? shown : "");
            }
        }
        for (plug *p; (p = net_caller(&n));) if (!pk_os_take(&os, &p->w)) p->w.hang_up(&p->w);
        input_read(&in, &os, at);
        hand_moves(&finger, at);

        owed += dt * t->speed;
        if (sped) for (int i = 0; owed >= 0.1 && i < 20000; i++) { owed -= 0.1; passed += 0.1; pk_os_tick(&os, 0.1f, wall_began + passed); }
        else { pk_os_tick(&os, (float)owed, wall()); owed = 0; }
        pk_os_puck(&os, (float)dt);
        if (t->puck && !told_key && os.ui.link.key[0]) { told_key = true; printf("key %s\n", os.ui.link.key); fflush(stdout); }

        input_sound(&in, pk_os_sound(&os), os.set.sound, at);
        double wants = pk_ui_wants(&os.ui);
        if (has_screen || t->hand) {
            if (at - drawn >= wants * 0.9 || os.ui.queued) {
                int changed = pk_ui_draw(&os.ui, (float)pk_clamp((float)(at - drawn), 0, 0.2f));
                drawn = at;
                frames++;
                if (has_screen) screen_show(&s, px, os.ui.g.changed, changed);
            }
            float light = os.ui.dim ? 0.25f : 0.1f + 0.9f * (float)os.set.bright / 100;
            if (has_screen) screen_light(&s, light);
        }
        if (beat >= 0 && at - beaten > 1) { beaten = at; if (write(beat, "", 1) < 0) { /* (full: whoever listens is slow) */ } }

        struct pollfd fd[DEVICES + CALLERS + 4];
        int k = net_wait(&n, b.plug, b.plugs, fd, CALLERS + 3);
        k += input_wait(&in, fd + k, DEVICES);
        double until = drawn + wants, rest = 0.1;
        if ((has_screen || t->hand) && until - steady() < rest) rest = until - steady();
        if (input_wants(&in) < rest) rest = input_wants(&in);
        if (finger.fd >= 0 && rest > 0.03) rest = 0.03;
        poll(fd, (nfds_t)k, rest > 0 ? (int)(rest * 1000) + 1 : 0);
    }
    if (has_screen) screen_close(&s, true);
    input_close(&in);
    net_close(&n);
    block_end(&b);
    if (finger.fd >= 0) close(finger.fd);
    return 0;
}

int main(int argc, char **argv)
{
    told t = { .block = "sim", .screen = "none", .input = "/dev/input", .port = PK_LINK_PORT, .minutes = 30, .speed = 1 };
    for (int i = 1; i < argc; i++) {
        char *v = strchr(argv[i], '=');
        size_t n = v ? (size_t)(v++ - argv[i]) : 0;
#define IS(name) (n == sizeof name - 1 && !strncmp(argv[i], name, n))
        if (IS("keep")) t.keep = v;
        else if (IS("block")) t.block = v;
        else if (IS("secret")) t.secret = v;
        else if (IS("screen")) t.screen = v;
        else if (IS("input")) t.input = v;
        else if (IS("aside")) t.aside = v;
        else if (IS("hand")) t.hand = v;
        else if (IS("name")) t.name = v;
        else if (IS("puck")) t.puck = !strcmp(v, "yes");
        else if (IS("turn")) t.turn = atoi(v);
        else if (IS("port")) t.port = pk_clampi(atoi(v), 0, 65535);
        else if (IS("minutes")) t.minutes = atof(v);
        else if (IS("speed")) t.speed = atof(v);
        else { fputs(HELP, stderr); return 2; }
    }
    if (!t.keep || !(t.speed > 0 && t.speed <= 10000) || !(t.minutes > 0) || (t.speed != 1 && strcmp(t.block, "sim"))) { fputs(HELP, stderr); return 2; }
    umask(077);
    if (!t.aside) return puckos(&t, -1);

    pk_say why = { "" };
    bool stopped;
    if (!strcmp(t.screen, "none")) { fputs("puckos: aside= is for one that has a screen\n", stderr); return 2; }
    if (!is_idle(&t, &why)) { fprintf(stderr, "puckos: %s. Nothing was changed.\n", why.words); return 1; }
    int gave = aside_run(&(aside){ .names = t.aside, .minutes = t.minutes, .screen = t.screen }, puckos, &t, &stopped);
    if (!stopped) {
        bool long_name = false;                            // a name of more than 15 letters can never match: Linux keeps only that many
        for (const char *s = t.aside; s && *s; s = strchr(s, ',') ? strchr(s, ',') + 1 : NULL) if (strcspn(s, ",") > 15) long_name = true;
        fprintf(stderr, "puckos: no program of that name runs here: %s. Nothing was changed.%s\n", t.aside,
                long_name ? " (A name is matched by its first 15 letters, which is all Linux keeps of it.)" : "");
    }
    return gave;
}
