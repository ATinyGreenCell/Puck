#include "os.h"

#include <stdlib.h>
#include <string.h>

#include "clock.h"
#include "tells.h"

static void answer(void *with, const char *asked, pk_json *out) { pk_tell(with, asked, out); }

void pk_os_begin(pk_os *o, const pk_profile *its, pk_files *files, pk_doer *doer, uint32_t *px, double now)
{
    memset(o, 0, sizeof *o);
    o->its = its;
    o->files = files;
    o->doer = doer;
    pk_settings_read(&o->set, files, its->name);
    pk_library_begin(&o->lib, its, files, o->kept);
    char text[8];
    if (files->read(files, "begun", text, sizeof text) < 0) {                  // (once: who deletes them all wants none)
        pk_library_fill(&o->lib);
        files->write(files, "begun", "1\n", 2);
    }
    pk_machine_begin(&o->m, its, files, doer, &o->set, now);
    pk_ui_begin(&o->ui, its, &o->m, &o->lib, &o->set, files, px, o->said);
    pk_link_begin(&o->link, NULL, answer, o);
    o->now = now;
}

void pk_os_net(pk_os *o, pk_dice dice, const char *address)
{
    o->dice = o->link.dice = dice;
    o->ui.link.on = *address != 0;
    pk_copy(o->ui.link.address, sizeof o->ui.link.address, address);
}

bool pk_os_take(pk_os *o, pk_wire *w) { return pk_link_take(&o->link, w); }

void pk_os_puck(pk_os *o, float dt)
{
    char text[120] = "", line[80], key[PK_KEY];
    if (!o->set.puck) {                                    // who is let in again gets a new key
        if (o->link.key[0]) pk_link_let(&o->link, "");
        if (!o->key_gone) o->files->forget(o->files, "puck");
        o->key_gone = true;
        o->ui.link.key[0] = 0;
    } else if (!o->link.key[0] && o->dice) {
        const char *v = NULL, *at = text;
        if (!o->key_gone && o->files->read(o->files, "puck", text, sizeof text) > 0)
            while (!v && pk_next_line(&at, line, sizeof line)) v = pk_value(line, "key");
        if (!v || !pk_key_read(key, v)) {
            if (!pk_key_new(key, o->dice)) return;
            int n = pk_format(text, sizeof text, "PuckOS key 1\nkey: %s\n", key);
            o->files->write(o->files, "puck", text, (size_t)n);
        }
        o->key_gone = false;
        pk_link_let(&o->link, key);
        pk_copy(o->ui.link.key, sizeof o->ui.link.key, key);
    }
    pk_link_tick(&o->link, dt);
    o->ui.link.met = o->link.met >= 0 && o->link.met < 60;
}

void pk_os_tick(pk_os *o, float dt, double now)
{
    if (o->clock_off != 0 && pk_clock_set(now)) o->clock_off = 0;              // (it has been set, meanwhile)
    o->now = now + o->clock_off;
    pk_machine_tick(&o->m, dt, o->now);
}

// ---- the finger ----

#define CROSS_S 25.0             // nobody touches a cross: it stays as it was
#define STUCK_S 10.0             // a finger that stays: somebody who can't reach anything, as the screen is wrong about where it is

static void show_cross(pk_os *o)
{
    pk_cross_look *c = &o->ui.cross;
    *c = (pk_cross_look){ .which = o->touch.cross, .of = PK_CROSSES, .again = o->touch.failed, .down = o->touch.down };
    if (c->which) pk_touch_cross(&o->touch, c->which, &c->x, &c->y);
}

static void crosses(pk_os *o, bool on, double t)
{
    pk_touch_crosses(&o->touch, on);
    o->still_t = t;
    show_cross(o);
}

void pk_os_panel(pk_os *o, const pk_touch *as_it_came, bool known)
{
    char text[200];
    o->touch = *as_it_came;
    o->panel = true;
    if (o->files->read(o->files, "touch", text, sizeof text) > 0 && pk_touch_read(&o->touch, text)) known = true;
    crosses(o, !known, 0);
}

static void finger(pk_os *o, double t)
{
    pk_touch *f = &o->touch;
    bool changed = pk_touch_tick(f, t);
    o->touch_t = t;
    if (o->still_t == 0) o->still_t = t;
    if (!f->down || abs(f->at_x - o->still_x) > 40 || abs(f->at_y - o->still_y) > 40) {
        if (f->down || !f->cross) o->still_t = t;
        o->still_x = f->at_x; o->still_y = f->at_y;
    }
    if (o->ui.wants_calibration || (f->down && !f->cross && t - o->still_t > STUCK_S)) {
        o->ui.wants_calibration = false;
        pk_ui_touch(&o->ui, false, 0, 0);
        crosses(o, true, t);
    }
    if (f->cross) {
        char text[200];
        pk_crossed how = pk_touch_learn(f);
        if (how != PK_CROSS_NONE) o->still_t = t;
        if (how == PK_CROSS_DONE) {
            int n = pk_touch_write(f, text, sizeof text);
            pk_ui_say(&o->ui, o->files->write(o->files, "touch", text, (size_t)n) ? "It knows where your finger is now." : "Its disk is full or broken: it will have forgotten this when it starts again.");
        } else if (t - o->still_t > CROSS_S) {
            crosses(o, false, t);
            pk_ui_say(&o->ui, "The touch screen is as it was.");
        }
    } else if (changed) pk_ui_touch(&o->ui, f->down, f->at_x, f->at_y);
    show_cross(o);
}

void pk_os_finger(pk_os *o, bool pressed, int x, int y, double t)
{
    if (!o->panel) return;
    finger(o, t);                                          // (it may have been away long enough before this one)
    pk_touch_raw(&o->touch, pressed, x, y, t);
    finger(o, t);
}

void pk_os_no_finger(pk_os *o, double t)
{
    if (o->panel) finger(o, t);
    else if (o->ui.wants_calibration) { o->ui.wants_calibration = false; pk_ui_say(&o->ui, "This screen knows by itself where your finger is."); }
}

pk_sound pk_os_sound(pk_os *o)
{
    if (o->news_heard != o->m.news_n) {
        o->news_heard = o->m.news_n;
        o->taps_heard = o->ui.taps;
        return o->m.news == PK_FINISHED ? PK_CHIME : o->m.news == PK_ALARM ? PK_SIREN : PK_CALL;
    }
    if (o->taps_heard == o->ui.taps) return PK_NO_SOUND;
    o->taps_heard = o->ui.taps;
    return PK_TICK;
}
