// What somebody has set on the instrument, and small texts of "name: value" lines, which everything is kept as.
#pragma once

#include "files.h"

typedef enum { PK_CUT_ASK, PK_CUT_SHORT, PK_CUT_GO_ON } pk_after_cut;
#define PK_CUT_SHORT_S 600.0     // a power cut this short is a short one

typedef struct {
    char name[PK_NAME];          // what this instrument is called
    int16_t bright;              // of the screen, 10 to 100 %
    int16_t sound;               // 0: none, to 3: loud
    int16_t cut;                 // pk_after_cut
    int16_t volume;              // what a new protocol begins with
    bool puck;                   // Puck may look, and may ask for things
} pk_settings;

void pk_settings_read(pk_settings *s, pk_files *files, const char *name);      // name: the one it has until it gets another
bool pk_settings_write(const pk_settings *s, pk_files *files);

// The next line of a text, `size` bytes at the most of it; false: there is none
bool pk_next_line(const char **text, char *out, size_t size);
const char *pk_value(const char *line, const char *name);  // what stands behind "name: " in it, or NULL
bool pk_whole(const char *words, long low, long high, long *out);
