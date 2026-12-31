// What PuckOS tells Puck, and what Puck may ask of it. It is the same for every instrument that PuckOS runs on: each says
// itself what it is, how it is, and what can be asked of it, so that Puck needs to know none of them.
//
//   {"ask":"about"}        what it is, and all that can ever be asked of it ("controls", with their settings)
//   {"ask":"how"}          how it is: "state" (idle, runs, paused, waits, ready, stopped, holds, cut, fault, busy), the same said
//                          about it ("says": it goes behind its name), "job", "percent", "left_s", what the last one came to while it
//                          is idle ("last": "called", "well", "end"), what can be asked now ("can") or
//                          can't, and why ("cannot"), and what a page shows of it ("chips", "facts")
//   {"ask":"do","what":"run","with":{"protocol":"Colony PCR","called":"plate 3"}}
//                          with its "is" (from the list) as well: only while it is what it was then
//   {"ask":"protocols","from":0}       what is kept on it, some at a time: "next" says from where on there are more. "kept", in how
//                                      it is, is another one once this list is
//   {"ask":"protocol","name":"..."}    one, as the text it is kept as
//   {"ask":"keep","text":"PuckOS protocol 1\n...","instead":false}
//   {"ask":"runs","from":0}, {"ask":"run","file":"..."}                what ran on it
//
// Each may have a "clock": Puck's own, as seconds on the clock on the wall (clock.h), for an instrument that lost the time.
// An answer has "ok"; without it a "why", as it would stand on the screen.
#pragma once

#include "json.h"
#include "os.h"

void pk_tell(pk_os *o, const char *asked, pk_json *out);
