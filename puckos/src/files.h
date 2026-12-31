// Where PuckOS keeps things: small text files that a person can read, in one folder, with at most one folder in that.
// On an instrument they are on its disk; in a test, and in a browser, in memory.
#pragma once

#include "pk.h"

#define PK_FILE 160              // bytes of a file's name, its folder in front and its end included

typedef struct pk_files pk_files;
struct pk_files {
    int (*read)(pk_files *f, const char *name, char *out, size_t size);        // bytes, and a 0 behind them; -1: there is none, or no room
    bool (*write)(pk_files *f, const char *name, const char *data, size_t n);  // all of it or nothing, also when the power goes
    bool (*forget)(pk_files *f, const char *name);
    int (*list)(pk_files *f, const char *folder, void (*each)(void *with, const char *name), void *with);      // how many
};

// "protocols/Colony PCR": a name that any disk takes, out of what somebody called it
void pk_file_called(char *out, size_t size, const char *folder, const char *called);
bool pk_file_fine(const char *name);         // it can't lead out of the folder

#define PK_MEMORY_FILES 400
typedef struct {
    pk_files f;
    struct { char name[PK_FILE]; char *data; size_t n; } file[PK_MEMORY_FILES];
    bool full;                   // for a test: the disk takes no more
    int written;                 // how often
} pk_memory;
void pk_memory_begin(pk_memory *m);

typedef struct { pk_files f; char where[400]; } pk_disk;
bool pk_disk_begin(pk_disk *d, const char *where);         // makes the folder if it isn't there
