// As much JSON as the line to Puck needs (link.h). To read: one object, whose values are looked up by their names. What
// isn't whole and right is nothing at all.
#pragma once

#include "pk.h"

#define PK_JSON_DEEP 8

typedef struct {                 // to write into: `full` when it didn't all fit, and then none of it is good
    char *out;
    size_t size, n;
    bool full, more;
} pk_json;

void pk_json_begin(pk_json *j, char *out, size_t size);
// name: "" within a list, and for the first of all
void pk_json_open(pk_json *j, const char *name, char how);                     // '{' or '['
void pk_json_close(pk_json *j, char how);                  // '}' or ']'
void pk_json_text(pk_json *j, const char *name, const char *value);
void pk_json_number(pk_json *j, const char *name, double value, int places);
void pk_json_yes(pk_json *j, const char *name, bool value);

bool pk_json_good(const char *text);         // all of it is one object, and nothing else
// Of one that is good. False: it has no such name, or what stands there is something else.
bool pk_json_get_text(const char *text, const char *name, char *out, size_t size);             // false, too, when it doesn't fit
bool pk_json_get_number(const char *text, const char *name, double *out);
bool pk_json_get_yes(const char *text, const char *name, bool *out);
const char *pk_json_get_object(const char *text, const char *name);           // where it begins: to be asked for its own
