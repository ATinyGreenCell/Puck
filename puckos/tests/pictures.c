// Goes through all the screens as a person would, and takes a picture of each: ./build.sh pictures
#include "hands.h"

static hands *h;
static const char *where;

static void shot(const char *name)
{
    char file[400];
    static int n;
    rest(h, 0.7);
    snprintf(file, sizeof file, "%s/%02d-%s.png", where, ++n, name);
    if (!picture(h, file)) { perror(file); exit(1); }
}

#define DO(what) do { if (!(what)) { fprintf(stderr, "%s:%d: couldn't %s\n", __FILE__, __LINE__, #what); shot("couldnt"); exit(1); } } while (0)

int main(int n, char **v)
{
    where = n > 1 ? v[1] : ".";
    h = hands_new(&PK_SIMPLIAMP, 1798552920.0);            // Dec 29, 2026, 14:02
    rest(h, 1); shot("home-new");
    DO(tap(h, "Protocols")); shot("protocols");
    DO(tap(h, "Cloning")); shot("folder");
    DO(tap(h, "All") && tap(h, "Touchdown PCR")); shot("protocol");
    DO(tap(h, "Change")); shot("change");
    DO(tap(h, "Step 2.2") && tap(h, "From cycle to cycle")); shot("cycle-to-cycle");
    DO(tap(h, "OK") && tap(h, "Zones")); shot("zones");
    DO(tap(h, "Columns 1 to 4")); shot("number");
    DO(keys(h, "66.5") && tap(h, "OK") && tap(h, "OK")); shot("changed");
    DO(tap(h, "Time")); shot("time");
    DO(tap(h, "Cancel") && tap(h, "Back")); shot("keep-or-not");
    DO(tap(h, "Throw away") && tap(h, "This run is called")); shot("letters");
    DO(tap(h, "Cancel") && tap(h, "Back") && tap(h, "Back"));
    DO(tap(h, "Protocols") && tap(h, "Colony PCR") && tap(h, "Start")); pass(h, 20); shot("lid");
    pass(h, 80); shot("hot-start");
    pass(h, 1100); while (!(h->os.m.how.phase == PK_HOLD && h->os.m.how.at.step == 1)) pass(h, 1); shot("anneal");
    while (!(h->os.m.how.phase == PK_RAMP && h->os.m.how.at.step == 2)) pass(h, 0.2);
    shot("ramp");
    DO(tap(h, "Pause")); shot("paused");
    DO(tap(h, "Go on") && tap(h, "Back")); shot("home-running");
    DO(tap(h, "What runs"));
    dark(h, 200); hands_power(h); rest(h, 1); pass(h, 90); shot("after-a-short-cut");
    dark(h, 9000); hands_power(h); shot("after-a-long-cut");
    DO(tap(h, "Go on from there")); pass(h, 5000); shot("ready");
    DO(hold(h, "Take them out")); shot("home-used");
    DO(tap(h, "Runs")); shot("runs");
    DO(tap(h, "Run 1")); shot("one-run");
    DO(tap(h, "Back") && tap(h, "Back") && tap(h, "Hold a temperature")); shot("hold");
    DO(tap(h, "42 \xC2\xB0""C") && tap(h, "Start")); pass(h, 300); shot("holding");
    DO(hold(h, "Stop") && tap(h, "Settings")); shot("settings");
    DO(tap(h, "Puck")); shot("puck");
    DO(tap(h, "Back") && tap(h, "About")); shot("about");
    DO(tap(h, "Back") && tap(h, "Back") && tap(h, "Protocols") && tap(h, "Three annealing temperatures") && tap(h, "Start")); pass(h, 60);
    while (!(h->os.m.how.phase == PK_HOLD && h->os.m.how.at.stage == 1 && h->os.m.how.at.step == 1)) pass(h, 1);
    shot("three-temperatures");
    h->block.t.broken = PK_DEAD_HEATER; h->block.t.where = 1; pass(h, 300); shot("broken");
    hands_free(h);

    h = hands_beside(1798552920.0);                        // the same, with the controller it came with
    pass(h, 5); DO(tap(h, "Protocols") && tap(h, "Colony PCR") && tap(h, "Start")); pass(h, 400); shot("beside");
    for (int i = 0; i < 200; i++) { h->now += 1; pre_tick(&h->it, 1); }
    h->it.deaf = true; hands_power(h); pass(h, 20); shot("beside-looks"); h->it.deaf = false; pass(h, 20);
    pass(h, 6); shot("beside-went-on");
    h->it.deaf = true; pass(h, 30); shot("beside-no-answer"); DO(tap(h, "Back")); shot("beside-no-answer-home"); h->it.deaf = false; pass(h, 20);
    pk_copy(h->it.title, sizeof h->it.title, "Another one"); pk_copy(h->it.name, sizeof h->it.name, "theirs"); pass(h, 8); shot("beside-stopped-early");
    DO(tap(h, "OK")); shot("beside-something-else");
    h->it.wont_stop = true; DO(hold(h, "Stop it")); pass(h, 40); shot("beside-would-not-stop");
    hands_free(h);

    h = hands_new(&PK_SIMPLIAMP, 1798552920.0);            // a touch panel that doesn't say where a finger is on the screen
    pk_touch panel;
    pk_touch_begin(&panel, 0, 4095, 0, 4095, PK_SCREEN_W, PK_SCREEN_H);
    pk_os_panel(&h->os, &panel, false); pk_os_no_finger(&h->os, 1); rest(h, 1); shot("where-a-finger-lands");
    double t = 2;
    for (int k = 0; k < 24; k++, t += 0.05) pk_os_finger(&h->os, true, 400, 400, t);
    rest(h, 0.3); shot("the-first-of-them");
    for (int k = 0; k < 20; k++, t += 0.05) pk_os_finger(&h->os, false, 400, 400, t);
    rest(h, 0.3); shot("the-next");
    hands_free(h);
    return 0;
}
