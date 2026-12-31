// The screens, and the finger on them.
//
// Every frame says all that is on it (gfx.h), and what of that can be touched, and whether it just was: there is no state
// to a button. What can be touched has a name, so that a test, or a program, can use the instrument as a person does.
#pragma once

#include "gfx.h"
#include "library.h"
#include "machine.h"

#define PK_SCREEN_W 800
#define PK_SCREEN_H 600

typedef enum { PK_HOME, PK_LIST, PK_SHOW, PK_EDIT, PK_LIVE, PK_HOLD_PAGE, PK_HISTORY, PK_ONE_RUN, PK_SETTINGS, PK_PUCK_PAGE, PK_ABOUT, PK_PAGES } pk_page;

typedef enum { PK_PLAIN, PK_STRONG, PK_WAIT_STYLE, PK_STOP_STYLE, PK_QUIET } pk_style;

typedef enum { PK_NO_PAD, PK_NUMBER_PAD, PK_TIME_PAD, PK_WORDS_PAD, PK_ASK_PAD } pk_pad_kind;
typedef enum { PK_NO_SHEET, PK_MORE_SHEET, PK_ZONES_SHEET } pk_sheet;       // a small page on top of one, under a pad

typedef struct { pk_rect at; char words[56]; bool off, held; } pk_spot;        // can be touched; held: for 0.7 s

typedef struct {
    pk_pad_kind kind;
    int what;                    // which value it is for (ui.c)
    char title[64], typed[64], unit[8];
    double low, high;
    int places;                  // behind the point
    bool forever;                // PK_TIME_PAD: "until I stop it" is an answer too
    bool minus;                  // a number below 0 is one too
    bool fresh;                  // nothing typed yet: the first key replaces what is there
    int shift;                   // 1: the next letter is a capital, 2: figures and signs
    char words[PK_WORDS];        // PK_ASK_PAD
    char yes[24], no[24];
} pk_pad;

typedef struct { float x, y, dx, dy, t; uint32_t colour; } pk_spark;

typedef struct {                 // what the link (link.h) has to say, for the page about Puck
    bool on, met;                // there is a link; Puck was heard on it within the last minute
    char address[64], key[40];
} pk_link_look;

typedef struct { int which, of, x, y; bool again, down; } pk_cross_look;       // which: 0: there is none to be touched

typedef struct {
    pk_gfx g;
    const pk_profile *its;
    pk_machine *m;
    pk_library *lib;
    pk_settings *set;
    pk_files *files;
    pk_link_look link;

    struct { bool down, key; int16_t x, y; } queue[32];       // key: a keyboard or barcode reader made this touch
    int queued;
    bool down, landed, lifted, dragging, deaf;
    bool keying;                 // pk_ui_key is making a touch just now
    bool landed_key;             // the landing in hand came from a key
    int x, y, x0, y0;
    uint32_t held;               // what the finger came down on
    double held_t, touched;      // when; and when the screen was last touched at all
    double t;                    // seconds since it began
    // A touch that lands just after a change mustn't act on what only came up. A machine change (state/wait/pause/news)
    // holds off any landing for 0.35 s; a navigation (page/pad/sheet) holds off only a landing back on the same spot (a double-tap).
    double hard_t, soft_t;       // when a machine change, or a navigation, last happened
    uint32_t was_hard, was_soft; // what they were then
    int soft_x, soft_y;          // where the finger was for the navigation (a double-tap comes down there again)
    pk_spot spot[96];
    int spots;
    pk_spark spark[24];
    int sparks;

    pk_page page, back[8];
    int backs;
    pk_pad pad;
    pk_sheet sheet;
    float list_y, list_v, graph_x;           // how far a list, and a wide protocol, have been moved
    char folder[PK_NAME];        // "": all of them
    pk_protocol p, before;       // the one that is looked at; and as it was, to throw a change away
    char was[PK_NAME];           // its name in the library, "": it isn't in there yet
    char called[PK_NAME];        // what this run is to be called
    int stage, step;             // that is being changed
    bool named;                  // somebody has given the new one a name
    float hold_temp;             // PK_HOLD_PAGE
    int hold_lid;
    int32_t hold_for;
    pk_record record[6];         // the runs on this page of the list, and the one that is open
    int records, records_all, first_record, open_record;
    char record_text[PK_RECORD_TEXT];

    char toast[PK_WORDS];        // a sentence at the bottom, for a few seconds
    double toast_t;
    unsigned news_seen;
    bool dim;                    // nobody has touched it for long: the light can be turned down
    unsigned taps;               // how many there have been: the platform makes a small sound for each
    bool wants_calibration;      // of the touch screen (os.h, touch.h)
    pk_cross_look cross;         // and then there is nothing but this
} pk_ui;

void pk_ui_begin(pk_ui *u, const pk_profile *its, pk_machine *m, pk_library *lib, pk_settings *set, pk_files *files, uint32_t *px, uint8_t *said);
void pk_ui_touch(pk_ui *u, bool down, int x, int y);       // whenever the finger lands, moves or lifts
// A key of a keyboard, if one is plugged in: a letter, "Enter", "Backspace" or "Escape". (A barcode reader is one, too)
void pk_ui_key(pk_ui *u, const char *key);
int pk_ui_draw(pk_ui *u, float dt);          // the next frame: how many rectangles changed (u->g.changed)
double pk_ui_wants(const pk_ui *u);          // in so many seconds
void pk_ui_say(pk_ui *u, const char *words);
const pk_spot *pk_ui_find(const pk_ui *u, const char *words);                  // or NULL

// ---- for the pages (ui.c), out of ui_parts.c ----
bool pk_tap(pk_ui *u, pk_rect r, const char *words, bool off, bool *pressed);
bool pk_button(pk_ui *u, pk_rect r, const char *words, pk_style style, bool off);
bool pk_hold_button(pk_ui *u, pk_rect r, const char *words, pk_style style);   // has to be held for a moment
bool pk_field(pk_ui *u, pk_rect r, const char *name, const char *value, bool off);
bool pk_scroll(pk_ui *u, pk_rect r, float all, float *at, float *speed, bool sideways);
void pk_pad_number(pk_ui *u, int what, const char *title, double value, double low, double high, int places, const char *unit);
void pk_pad_time(pk_ui *u, int what, const char *title, int32_t value, bool forever);
void pk_pad_words(pk_ui *u, int what, const char *title, const char *value);
void pk_pad_ask(pk_ui *u, int what, const char *title, const char *words, const char *yes, const char *no);
// The pad that is open: draws it. True: an answer. The number, the seconds or the text of it are in u->pad and *value.
typedef enum { PK_OPEN, PK_ANSWER, PK_LEFT_IT } pk_pad_end;
pk_pad_end pk_pad_draw(pk_ui *u, double *value);
