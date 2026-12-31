// The protocols that are kept on the instrument.
#pragma once

#include "files.h"
#include "protocol.h"

#define PK_KEPT_MOST 300

typedef struct {                 // what a list shows of one
    char name[PK_NAME], folder[PK_NAME], file[PK_FILE];
    int16_t cycles, volume;
    int32_t seconds;
    double used;                 // when it last ran, 0: never
    uint32_t is;                 // its text, as one number: another one means that it was changed
    uint8_t shape[24], shape_n;  // the temperatures of its first steps, °C, for a small picture of it,
    uint32_t shape_cuts;         //   and a bit where a stage begins
    bool bad;                    // its file can't be read: it is in the list all the same, so that nobody looks for it
    pk_say why;
} pk_kept;

typedef struct {
    const pk_profile *its;
    pk_files *files;
    pk_kept *kept;               // PK_KEPT_MOST of them
    int n;                       // by name
    bool more;                   // than PK_KEPT_MOST
} pk_library;

void pk_library_begin(pk_library *l, const pk_profile *its, pk_files *files, pk_kept *room);
void pk_library_look(pk_library *l);         // reads them all
int pk_library_find(const pk_library *l, const char *name);                    // or -1
uint32_t pk_library_mark(const pk_library *l);                                 // another one: something kept is new, changed, gone or has run
bool pk_library_open(pk_library *l, const char *name, pk_protocol *out, pk_say *why);
// Keeps it. `was`: the name it had, when it is one of them that was changed; NULL when it is new. A name that another one
// has is refused.
bool pk_library_keep(pk_library *l, const pk_protocol *p, const char *was, pk_say *why);
bool pk_library_forget(pk_library *l, const char *name);
void pk_library_used(pk_library *l, const char *name, double when);
int pk_library_latest(const pk_library *l, int *out, int most);                // the ones that ran last, the latest first
void pk_library_free_name(const pk_library *l, char *out, size_t size, const char *like);      // "Colony PCR 2"
void pk_library_fill(pk_library *l);         // a few to begin with, on an instrument that has none
