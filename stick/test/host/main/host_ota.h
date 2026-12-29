// The chip that main/update.c and main/restart.c have around them, on this computer (host_ota.c).
#pragma once
#include <stdbool.h>

void host_boot(void);                // the boot loader's part: which program runs
bool host_is(const char *fault);     // that program was made with it: "dies" before its first line, "crashes" at once,
                                     // "falls" over two seconds in, is "deaf" (never connects) or "blind" (to what is
                                     // plugged in), or "hangs"; or, once it has been kept, "sours" (crashes a second in),
                                     // "tires" (after WELL_S) or "strays" (loses its radio, a second in)
bool host_radio_gone(void);          // (the test says when: a file "radio" in STICK_FLASH)
bool host_on_trial(void);
int host_well_s(void);               // WELL_S: STICK_WELL, or 2
