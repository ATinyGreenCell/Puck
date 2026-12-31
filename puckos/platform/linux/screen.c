#define _DEFAULT_SOURCE
#include "screen.h"

#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/fb.h>
#include <linux/kd.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>

#define LIGHTS "/sys/class/backlight"

static int whole_number(const char *folder, const char *name)
{
    char at[400], text[32] = "";
    pk_format(at, sizeof at, "%s/%s", folder, name);
    int f = open(at, O_RDONLY | O_CLOEXEC);
    if (f < 0) return -1;
    ssize_t n = read(f, text, sizeof text - 1);
    close(f);
    return n > 0 ? atoi(text) : -1;
}

static void set_number(const char *folder, const char *name, int v)
{
    char at[400], text[32];
    pk_format(at, sizeof at, "%s/%s", folder, name);
    int f = open(at, O_WRONLY | O_CLOEXEC);
    if (f < 0) return;
    int n = pk_format(text, sizeof text, "%d\n", v);
    if (write(f, text, (size_t)n) < 0) { /* (then it stays as bright as it is) */ }
    close(f);
}

static void find_light(char *out, size_t size)
{
    out[0] = 0;
    const char *lights = getenv("PUCKOS_LIGHTS") ? getenv("PUCKOS_LIGHTS") : LIGHTS;         // (another place, for a test)
    DIR *all = opendir(lights);
    if (!all) return;
    for (const struct dirent *e; !out[0] && (e = readdir(all));) {
        if (e->d_name[0] == '.') continue;
        pk_format(out, size, "%s/%s", lights, e->d_name);
        if (whole_number(out, "max_brightness") < 1) out[0] = 0;
    }
    closedir(all);
}

static bool a_file(screen *s, const char *what, pk_say *why)
{
    char path[300];
    const char *size = strrchr(what, ':');
    if (!size || sscanf(size, ":%dx%dx%d", &s->w, &s->h, &s->bits) != 3 || s->w < 100 || s->h < 100 || s->w > 4096 || s->h > 4096 || (s->bits != 16 && s->bits != 24 && s->bits != 32)) {
        pk_copy(why->words, sizeof why->words, "a file as a screen is said like this: file:PATH:800x480x16");
        return false;
    }
    pk_format(path, sizeof path, "%.*s", (int)(size - what), what);
    s->line = s->w * s->bits / 8;
    s->size = (size_t)s->line * (size_t)s->h;
    if (s->bits == 16) { s->r = 11; s->r_n = 5; s->g = 5; s->g_n = 6; s->b = 0; s->b_n = 5; }
    else { s->r = 16; s->g = 8; s->b = 0; s->r_n = s->g_n = s->b_n = 8; }
    s->file = open(path, O_RDWR | O_CREAT | O_CLOEXEC, 0600);
    if (s->file < 0 || ftruncate(s->file, (off_t)s->size)) { pk_format(why->words, sizeof why->words, "%s: %s", path, strerror(errno)); return false; }
    return true;
}

static bool a_framebuffer(screen *s, const char *what, pk_say *why)
{
    struct fb_var_screeninfo v;
    struct fb_fix_screeninfo f;
    s->file = open(what, O_RDWR | O_CLOEXEC);
    if (s->file < 0 || ioctl(s->file, FBIOGET_VSCREENINFO, &v) || ioctl(s->file, FBIOGET_FSCREENINFO, &f)) {
        pk_format(why->words, sizeof why->words, "%s: %s", what, strerror(errno));
        return false;
    }
    s->w = (int)v.xres; s->h = (int)v.yres; s->bits = (int)v.bits_per_pixel; s->line = (int)f.line_length;
    s->r = (int)v.red.offset; s->r_n = (int)v.red.length; s->g = (int)v.green.offset; s->g_n = (int)v.green.length; s->b = (int)v.blue.offset; s->b_n = (int)v.blue.length;
    s->size = f.smem_len;
    if (s->line <= 0) s->line = (int)v.xres_virtual * s->bits / 8;
    s->shown = (size_t)v.yoffset * (size_t)s->line + (size_t)v.xoffset * (size_t)s->bits / 8;
    if ((s->bits != 16 && s->bits != 24 && s->bits != 32) || s->r_n < 1 || s->r_n > 8 || s->g_n < 1 || s->g_n > 8 || s->b_n < 1 || s->b_n > 8 ||
        s->shown + (size_t)s->line * (size_t)(s->h - 1) + (size_t)(s->w * s->bits / 8) > s->size) {
        pk_format(why->words, sizeof why->words, "%s is a screen that this can't draw on: %d x %d, %d bits", what, s->w, s->h, s->bits);
        return false;
    }
    ioctl(s->file, FBIOBLANK, FB_BLANK_UNBLANK);
    s->console = open("/dev/tty0", O_RDWR | O_CLOEXEC);    // the text console keeps its letters, and its blinking, to itself
    if (s->console >= 0) ioctl(s->console, KDSETMODE, KD_GRAPHICS);
    return true;
}

bool screen_open(screen *s, const char *what, int degrees, int from_w, int from_h, pk_say *why)
{
    memset(s, 0, sizeof *s);
    s->file = s->console = -1;
    s->turn = ((degrees / 90) % 4 + 4) % 4;
    s->from_w = from_w; s->from_h = from_h;
    if (!strncmp(what, "file:", 5) ? !a_file(s, what + 5, why) : !a_framebuffer(s, what, why)) { screen_close(s, false); return false; }
    s->at = mmap(NULL, s->size, PROT_READ | PROT_WRITE, MAP_SHARED, s->file, 0);
    if (s->at == MAP_FAILED) { s->at = NULL; pk_format(why->words, sizeof why->words, "%s: %s", what, strerror(errno)); screen_close(s, false); return false; }
    int w = s->turn % 2 ? s->h : s->w, h = s->turn % 2 ? s->w : s->h;
    double k = (double)w / from_w < (double)h / from_h ? (double)w / from_w : (double)h / from_h;
    if (k >= 1 && k < 1.2) k = 1;                          // (letters are sharper so, and a dark edge doesn't show)
    s->wide = (int)(from_w * k + 0.5); s->high = (int)(from_h * k + 0.5);
    s->left = (w - s->wide) / 2; s->top = (h - s->high) / 2;
    if (k != 1 && !(s->fit = calloc((size_t)s->wide * (size_t)s->high, 4))) { pk_copy(why->words, sizeof why->words, "there is no memory left"); screen_close(s, false); return false; }
    if (s->bits == 16) {
        if (!(s->fewer = malloc(16 * 768))) { pk_copy(why->words, sizeof why->words, "there is no memory left"); screen_close(s, false); return false; }
        int most[3] = { (1 << s->r_n) - 1, (1 << s->g_n) - 1, (1 << s->b_n) - 1 };
        for (int up = 0; up < 16; up++) for (int c = 0; c < 3; c++) for (int v = 0; v < 256; v++) s->fewer[up * 768 + c * 256 + v] = (uint8_t)((v * most[c] * 32 + (2 * up + 1) * 255) / (255 * 32));
    }
    for (int y = 0; y < s->h; y++) memset(s->at + s->shown + (size_t)y * (size_t)s->line, 0, (size_t)(s->w * s->bits / 8));
    find_light(s->light, sizeof s->light);
    if (s->light[0]) { s->light_most = whole_number(s->light, "max_brightness"); s->light_was = s->light_now = whole_number(s->light, "brightness"); }
    return true;
}

void screen_light(screen *s, float how)
{
    if (!s->light[0]) return;
    int v = pk_clampi((int)(pk_clamp(how, 0, 1) * (float)s->light_most + 0.5f), 1, s->light_most);             // (never quite dark: it is on)
    if (v == s->light_now) return;
    s->light_now = v;
    set_number(s->light, "brightness", v);
}

// ---- pixels ----

static void put_line(const screen *s, uint8_t *to, long step, const uint32_t *from, int n, int x, int y)
{
    if (s->bits != 16) {
        bool plain = s->r_n == 8 && s->g_n == 8 && s->b_n == 8 && s->r == 16 && s->g == 8 && s->b == 0;
        if (plain && s->bits == 32 && step == 4) { memcpy(to, from, (size_t)n * 4); return; }
        for (; n--; from++, to += step) {
            uint32_t c = *from, v = plain ? c : (c >> 16 & 255) >> (8 - s->r_n) << s->r | (c >> 8 & 255) >> (8 - s->g_n) << s->g | (c & 255) >> (8 - s->b_n) << s->b;
            if (s->bits == 32) memcpy(to, &v, 4);
            else { to[0] = (uint8_t)v; to[1] = (uint8_t)(v >> 8); to[2] = (uint8_t)(v >> 16); }
        }
        return;
    }
    // 5 or 6 bits of a colour show as rings around every glow: a pixel is rounded up or down by where it is, and they are gone
    static const uint8_t ROUND[4][4] = { { 0, 8, 2, 10 }, { 12, 4, 14, 6 }, { 3, 11, 1, 9 }, { 15, 7, 13, 5 } };
    for (; n--; from++, to += step, x++) {
        const uint8_t *few = s->fewer + ROUND[y & 3][x & 3] * 768;
        uint16_t v = (uint16_t)(few[*from >> 16 & 255] << s->r | few[256 + (*from >> 8 & 255)] << s->g | few[512 + (*from & 255)] << s->b);
        memcpy(to, &v, 2);
    }
}

static void put(const screen *s, const uint32_t *px, int across, pk_rect r)    // r: of the picture as large as it is there
{
    long bytes = s->bits / 8, line = s->line, step = s->turn == 0 ? bytes : s->turn == 1 ? line : s->turn == 2 ? -bytes : -line;
    for (int y = r.y; y < r.y + r.h; y++) {
        long x = s->left + r.x, v = s->top + y;
        long X = s->turn == 0 ? x : s->turn == 1 ? s->w - 1 - v : s->turn == 2 ? s->w - 1 - x : v;
        long Y = s->turn == 0 ? v : s->turn == 1 ? x : s->turn == 2 ? s->h - 1 - v : s->h - 1 - x;
        put_line(s, s->at + s->shown + Y * line + X * bytes, step, px + (long)y * across + r.x, r.w, r.x, y);
    }
}

// Each pixel of the larger or smaller picture is what lies under it in the one that was drawn: sharp when it grows, and with
// nothing left out when it shrinks. In 256ths of a pixel.
static void make_fit(screen *s, const uint32_t *px, pk_rect r)
{
    for (int y = r.y; y < r.y + r.h; y++) {
        int y0 = (int)((int64_t)y * 256 * s->from_h / s->high), y1 = (int)((int64_t)(y + 1) * 256 * s->from_h / s->high);
        for (int x = r.x; x < r.x + r.w; x++) {
            int x0 = (int)((int64_t)x * 256 * s->from_w / s->wide), x1 = (int)((int64_t)(x + 1) * 256 * s->from_w / s->wide);
            uint64_t sum[3] = { 0 }, all = 0;
            for (int v = y0; v < y1; v = (v | 255) + 1) {
                int vh = ((v | 255) + 1 < y1 ? (v | 255) + 1 : y1) - v;
                for (int u = x0; u < x1; u = (u | 255) + 1) {
                    uint64_t a = (uint64_t)(((u | 255) + 1 < x1 ? (u | 255) + 1 : x1) - u) * (uint64_t)vh;
                    uint32_t c = px[(v >> 8) * s->from_w + (u >> 8)];
                    sum[0] += a * (c >> 16 & 255); sum[1] += a * (c >> 8 & 255); sum[2] += a * (c & 255);
                    all += a;
                }
            }
            s->fit[y * s->wide + x] = (uint32_t)((sum[0] + all / 2) / all) << 16 | (uint32_t)((sum[1] + all / 2) / all) << 8 | (uint32_t)((sum[2] + all / 2) / all);
        }
    }
}

void screen_show(screen *s, const uint32_t *px, const pk_rect *changed, int n)
{
    for (int i = 0; i < n; i++) {
        pk_rect r = changed[i];
        if (!s->fit) { put(s, px, s->from_w, r); continue; }
        int x0 = r.x * s->wide / s->from_w, y0 = r.y * s->high / s->from_h;
        int x1 = ((r.x + r.w) * s->wide + s->from_w - 1) / s->from_w, y1 = ((r.y + r.h) * s->high + s->from_h - 1) / s->from_h;
        r = pk_rect_of(x0, y0, (x1 > s->wide ? s->wide : x1) - x0, (y1 > s->high ? s->high : y1) - y0);
        make_fit(s, px, r);
        put(s, s->fit, s->wide, r);
    }
}

void screen_close(screen *s, bool black)
{
    if (s->at) {
        if (black) for (int y = 0; y < s->h; y++) memset(s->at + s->shown + (size_t)y * (size_t)s->line, 0, (size_t)(s->w * s->bits / 8));
        munmap(s->at, s->size);
    }
    if (s->light[0] && s->light_was >= 0 && s->light_was != s->light_now) set_number(s->light, "brightness", s->light_was);
    if (s->console >= 0) { ioctl(s->console, KDSETMODE, KD_TEXT); close(s->console); }
    if (s->file >= 0) close(s->file);
    free(s->fit);
    free(s->fewer);
    memset(s, 0, sizeof *s);
    s->file = s->console = -1;
}

// ---- what was on it ----

struct screen_kept { char what[300], light[300]; int light_was; bool real; struct fb_var_screeninfo v; int mode; size_t size; uint8_t at[]; };

static int open_kept(const char *what, size_t *size, struct fb_var_screeninfo *v, bool *real)
{
    char path[300];
    struct fb_fix_screeninfo f;
    struct stat is;
    *real = strncmp(what, "file:", 5) != 0;
    pk_copy(path, sizeof path, *real ? what : what + 5);
    if (!*real) { char *end = strrchr(path, ':'); if (end) *end = 0; }
    int file = open(path, O_RDWR | O_CLOEXEC);
    if (file < 0) return -1;
    if (*real ? ioctl(file, FBIOGET_VSCREENINFO, v) || ioctl(file, FBIOGET_FSCREENINFO, &f) : fstat(file, &is)) { close(file); return -1; }
    *size = *real ? f.smem_len : (size_t)is.st_size;
    return file;
}

screen_kept *screen_keep(const char *what)
{
    struct fb_var_screeninfo v = { 0 };
    size_t size = 0;
    bool real;
    int file = open_kept(what, &size, &v, &real);
    screen_kept *k = file < 0 ? NULL : mmap(NULL, sizeof *k + size, PROT_READ | PROT_WRITE, MAP_SHARED | MAP_ANONYMOUS, -1, 0);   // (shared, so a child that stops the others and takes it afresh is seen by whoever puts it back)
    if (k == MAP_FAILED) k = NULL;
    uint8_t *at = k && size ? mmap(NULL, size, PROT_READ, MAP_SHARED, file, 0) : MAP_FAILED;
    if (k) {
        memset(k, 0, sizeof *k);
        pk_copy(k->what, sizeof k->what, what);
        k->real = real;
        k->v = v;
        k->size = at == MAP_FAILED ? 0 : size;
        k->mode = -1;
        if (k->size) { memcpy(k->at, at, size); munmap(at, size); }
        find_light(k->light, sizeof k->light);
        k->light_was = k->light[0] ? whole_number(k->light, "brightness") : -1;
        int console = real ? open("/dev/tty0", O_RDWR | O_CLOEXEC) : -1;
        if (console >= 0) { ioctl(console, KDGETMODE, &k->mode); close(console); }
    }
    if (file >= 0) close(file);
    return k;
}

// Read what is on it now into the memory that screen_keep gave: the others may have drawn before they were stopped
void screen_keep_again(screen_kept *k)
{
    struct fb_var_screeninfo v = { 0 };
    size_t size;
    bool real;
    int file = k ? open_kept(k->what, &size, &v, &real) : -1;
    if (file < 0) return;
    uint8_t *at = k->size && size >= k->size ? mmap(NULL, k->size, PROT_READ, MAP_SHARED, file, 0) : MAP_FAILED;
    if (at != MAP_FAILED) { memcpy(k->at, at, k->size); munmap(at, k->size); k->v = v; }
    close(file);
}

void screen_put_back(const screen_kept *k)
{
    struct fb_var_screeninfo v;
    size_t size;
    bool real;
    if (!k) return;
    int console = k->mode >= 0 ? open("/dev/tty0", O_RDWR | O_CLOEXEC) : -1, file = open_kept(k->what, &size, &v, &real);
    if (console >= 0) { ioctl(console, KDSETMODE, k->mode); close(console); }
    if (file >= 0) {
        if (k->real) { v = k->v; v.activate = FB_ACTIVATE_NOW; ioctl(file, FBIOPUT_VSCREENINFO, &v); }
        if (k->size && size >= k->size) {
            uint8_t *at = mmap(NULL, k->size, PROT_READ | PROT_WRITE, MAP_SHARED, file, 0);
            if (at != MAP_FAILED) { memcpy(at, k->at, k->size); munmap(at, k->size); }
        }
        close(file);
    }
    if (k->light_was >= 0) set_number(k->light, "brightness", k->light_was);
}
