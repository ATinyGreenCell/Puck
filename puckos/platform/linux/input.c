#define _DEFAULT_SOURCE
#include "input.h"

#include <errno.h>
#include <fcntl.h>
#include <linux/input.h>
#include <stdio.h>
#include <string.h>
#include <sys/ioctl.h>
#include <time.h>
#include <unistd.h>

#define FEED_S 0.01              // a finger that keeps still is told of so often

// As the kernel writes it: its time is as wide as its own words are, whatever this program was built with
typedef struct { unsigned long s, us; uint16_t type, code; int32_t value; } event;

#define HAS(bits, n) ((bits)[(n) / 8] >> ((n) % 8) & 1)

void input_begin(input *in, const char *folder)
{
    memset(in, 0, sizeof *in);
    for (int i = 0; i < DEVICES; i++) in->d[i].fd = -1;
    pk_copy(in->folder, sizeof in->folder, folder);
}

static void part_of(struct input_absinfo *a, int from, int size, int all)
{
    double k = (double)(a->maximum - a->minimum) / all;
    int low = a->minimum + (int)(from * k);
    a->maximum = a->minimum + (int)((from + size) * k);
    a->minimum = low;
}

static void a_panel(device *d, pk_os *o, const uint8_t *axes, const screen *under, const char *pointercal)
{
    struct input_absinfo x = { 0 }, y = { 0 };
    pk_touch t;
    d->multi = !HAS(axes, ABS_X);
    ioctl(d->fd, EVIOCGABS(d->multi ? ABS_MT_POSITION_X : ABS_X), &x);
    ioctl(d->fd, EVIOCGABS(d->multi ? ABS_MT_POSITION_Y : ABS_Y), &y);
    d->x = x.value; d->y = y.value;
    bool plain = under && under->at && !under->turn;       // (else somebody has to touch the crosses)
    if (plain) { part_of(&x, under->left, under->wide, under->w); part_of(&y, under->top, under->high, under->h); }
    pk_touch_begin(&t, x.minimum, x.maximum, y.minimum, y.maximum, PK_SCREEN_W, PK_SCREEN_H);
    bool known = plain && pointercal && pk_touch_pointercal(&t, pointercal, under->left, under->top, under->wide, under->high);
    pk_os_panel(o, &t, known);
}

void input_look(input *in, pk_os *o, const screen *under, const char *pointercal)
{
    if (!in->folder[0]) return;
    for (int number = 0; number < 32; number++) {
        device *d = NULL;
        bool here = false;
        for (int i = 0; i < DEVICES; i++) {
            if (in->d[i].fd >= 0 && in->d[i].number == number) here = true;
            if (in->d[i].fd < 0 && !d) d = &in->d[i];
        }
        if (here || !d) continue;
        char path[260];
        pk_format(path, sizeof path, "%s/event%d", in->folder, number);
        int fd = open(path, O_RDWR | O_NONBLOCK | O_CLOEXEC);
        if (fd < 0) fd = open(path, O_RDONLY | O_NONBLOCK | O_CLOEXEC);
        if (fd < 0) continue;
        uint8_t kinds[EV_MAX / 8 + 1] = { 0 }, axes[ABS_MAX / 8 + 1] = { 0 }, keys[KEY_MAX / 8 + 1] = { 0 };
        if (ioctl(fd, EVIOCGBIT(0, sizeof kinds), kinds) < 0) { close(fd); continue; }
        if (HAS(kinds, EV_ABS)) ioctl(fd, EVIOCGBIT(EV_ABS, sizeof axes), axes);
        if (HAS(kinds, EV_KEY)) ioctl(fd, EVIOCGBIT(EV_KEY, sizeof keys), keys);
        *d = (device){ .fd = fd, .number = number, .has_button = HAS(keys, BTN_TOUCH) };
        bool places = (HAS(axes, ABS_X) && HAS(axes, ABS_Y)) || (HAS(axes, ABS_MT_POSITION_X) && HAS(axes, ABS_MT_POSITION_Y));
        // (without a screen nobody can see what they are doing, and it may be a keyboard for something else: only the beeper, then)
        d->touch = under && !in->panel && places && (d->has_button || HAS(axes, ABS_PRESSURE) || HAS(axes, ABS_MT_POSITION_X));
        d->keys = under && HAS(keys, KEY_A) && HAS(keys, KEY_1) && HAS(keys, KEY_ENTER);
        d->sound = HAS(kinds, EV_SND);
        if (d->touch) { in->panel = true; a_panel(d, o, axes, under, pointercal); }
        if (!d->touch && !d->keys && !d->sound) { close(fd); d->fd = -1; }
        else if (d->touch || d->keys) ioctl(fd, EVIOCGRAB, 1);         // take it for ourselves: a program that was set aside must not get what was done on PuckOS when it goes on
    }
}

int input_wait(const input *in, struct pollfd *fd, int most)
{
    int n = 0;
    for (int i = 0; i < DEVICES && n < most; i++) if (in->d[i].fd >= 0) fd[n++] = (struct pollfd){ .fd = in->d[i].fd, .events = POLLIN };
    return n;
}

double input_wants(const input *in)
{
    for (int i = 0; i < DEVICES; i++) if (in->d[i].fd >= 0 && in->d[i].touch && in->d[i].pressed) return FEED_S;
    return in->beep ? 0.02 : 10;
}

// ---- a keyboard: the letters of an American one, which is what every barcode reader pretends to be ----

static const char PLAIN[] = "\0\0" "1234567890-=\0\0" "qwertyuiop[]\0\0" "asdfghjkl;'`\0\\" "zxcvbnm,./\0*\0 ";
static const char SHIFTED[] = "\0\0" "!@#$%^&*()_+\0\0" "QWERTYUIOP{}\0\0" "ASDFGHJKL:\"~\0|" "ZXCVBNM<>?\0*\0 ";
static const char NUMBERS[] = "789-456+1230.";             // from KEY_KP7 on

static void a_key(device *d, pk_os *o, int code, int value)                    // value: 0 up, 1 down, 2 again as it is still down
{
    char word[2] = "";
    if (code == KEY_LEFTSHIFT || code == KEY_RIGHTSHIFT) { d->shift = value != 0; return; }
    if (!value) return;
    if (code == KEY_CAPSLOCK) { if (value == 1) d->caps = !d->caps; return; }
    if (code == KEY_ENTER || code == KEY_KPENTER) pk_ui_key(&o->ui, "Enter");
    else if (code == KEY_BACKSPACE) pk_ui_key(&o->ui, "Backspace");
    else if (code == KEY_ESC) pk_ui_key(&o->ui, "Escape");
    else {
        if (code >= KEY_KP7 && code < KEY_KP7 + (int)sizeof NUMBERS - 1) word[0] = NUMBERS[code - KEY_KP7];
        else if (code < (int)sizeof PLAIN - 1) {
            bool letter = PLAIN[code] >= 'a' && PLAIN[code] <= 'z';
            word[0] = (d->shift != (letter && d->caps) ? SHIFTED : PLAIN)[code];
        }
        if (word[0]) pk_ui_key(&o->ui, word);
    }
}

// ---- a panel ----

static void feed(device *d, pk_os *o, double until)        // the finger was there all this time, where it was
{
    if (!d->pressed) return;
    if (until - d->fed > 0.5) d->fed = until - 0.5;
    while (d->fed + FEED_S <= until) { d->fed += FEED_S; pk_os_finger(o, true, d->x, d->y, d->fed); }
}

static void a_reading(device *d, pk_os *o, bool pressed, double t)
{
    feed(d, o, t);
    pk_os_finger(o, pressed, d->x, d->y, t);
    d->pressed = pressed;
    d->fed = t;
}

static double real_now(void) { struct timespec t; clock_gettime(CLOCK_REALTIME, &t); return (double)t.tv_sec + (double)t.tv_nsec / 1e9; }

void input_read(input *in, pk_os *o, double t)
{
    double ahead = real_now() - t;                         // (its events are told by the clock on the wall, that somebody may set)
    for (int i = 0; i < DEVICES; i++) {
        device *d = &in->d[i];
        event e[32];
        if (d->fd < 0) continue;
        bool touches = d->pressed;
        for (;;) {
            ssize_t n = read(d->fd, e, sizeof e);
            if (n < 0 && errno == EINTR) continue;
            if (n <= 0) {
                if (n == 0 || (errno != EAGAIN && errno != EWOULDBLOCK)) {     // unplugged
                    if (d->touch) { in->panel = false; if (d->pressed) pk_os_finger(o, false, 0, 0, t); }
                    close(d->fd);
                    *d = (device){ .fd = -1 };
                }
                break;
            }
            for (size_t k = 0; k < (size_t)n / sizeof *e; k++) {
                if (e[k].type == EV_SYN && e[k].code == SYN_DROPPED) { d->dropped = true; continue; }   // overflowed: the rest of this batch can't be trusted
                bool ended = e[k].type == EV_SYN && e[k].code == SYN_REPORT;
                bool was_dropped = d->dropped;
                if (ended) d->dropped = false;             // a whole report again: what comes after it can be trusted
                if (was_dropped && !ended) continue;       // drop everything from the overrun, up to and including its report
                if (d->keys && e[k].type == EV_KEY) a_key(d, o, e[k].code, e[k].value);
                if (!d->touch) continue;
                double at = (double)e[k].s + (double)e[k].us / 1e6 - ahead;
                if (!(at > d->fed && at <= t)) at = at > t || d->fed == 0 || at < t - 5 ? t : d->fed;           // (or that clock was just set)
                if (e[k].type == EV_KEY && e[k].code == BTN_TOUCH) touches = e[k].value != 0;
                else if (e[k].type == EV_ABS) {
                    if (e[k].code == (d->multi ? ABS_MT_POSITION_X : ABS_X)) { feed(d, o, at); d->x = e[k].value; d->points++; }
                    else if (e[k].code == (d->multi ? ABS_MT_POSITION_Y : ABS_Y)) { feed(d, o, at); d->y = e[k].value; }
                    else if (e[k].code == ABS_PRESSURE && !d->has_button) touches = e[k].value > 0;
                    else if (e[k].code == ABS_MT_TRACKING_ID && d->multi && !d->has_button) touches = e[k].value >= 0;
                } else if (e[k].type == EV_SYN && e[k].code == SYN_MT_REPORT && d->multi && !d->has_button) touches = d->points > 0;
                else if (ended) {
                    if (was_dropped) touches = false;      // the lost batch may have held the finger-up: let it up, so a tap isn't stuck as a hold
                    if (touches || d->pressed) a_reading(d, o, touches, at);
                    d->points = 0;
                }
            }
        }
        if (d->fd >= 0 && d->touch && !d->dropped) feed(d, o, t);
    }
    pk_os_no_finger(o, t);
}

// ---- what there is to hear ----

static const int TICK[] = { 2400, 12, 0 }, CHIME[] = { 1319, 130, 1568, 130, 2093, 260, 0 }, CALL[] = { 1760, 160, 0x10000, 90, 1760, 160, 0x10000, 90, 2349, 220, 0 },
    SIREN[] = { 2093, 220, 1480, 220, 2093, 220, 1480, 220, 2093, 220, 1480, 220, 2093, 220, 1480, 420, 0 };                  // Hz, ms. 65536: a rest

static void tone(input *in, int hz)
{
    event e[2] = { { .type = EV_SND, .code = SND_TONE, .value = hz }, { .type = EV_SYN, .code = SYN_REPORT } };
    for (int i = 0; i < DEVICES; i++) if (in->d[i].fd >= 0 && in->d[i].sound && write(in->d[i].fd, e, sizeof e) < 0) { /* (then it is silent) */ }
}

void input_sound(input *in, pk_sound s, int loud, double t)
{
    if (s == PK_SIREN || (loud > 0 && (s == PK_CHIME || s == PK_CALL)) || (loud > 1 && s == PK_TICK && !in->beep)) {               // (what is dangerous is always heard)
        in->beep = s == PK_TICK ? TICK : s == PK_CHIME ? CHIME : s == PK_CALL ? CALL : SIREN;
        in->beep_at = -2;
        in->beep_until = t;
    }
    if (!in->beep || t < in->beep_until) return;
    in->beep_at += 2;
    int hz = in->beep[in->beep_at];
    tone(in, hz == 0x10000 ? 0 : hz);
    if (hz) in->beep_until = t + in->beep[in->beep_at + 1] / 1000.0;
    else in->beep = NULL;
}

void input_close(input *in)
{
    tone(in, 0);
    for (int i = 0; i < DEVICES; i++) if (in->d[i].fd >= 0) close(in->d[i].fd);
    input_begin(in, "");
}
