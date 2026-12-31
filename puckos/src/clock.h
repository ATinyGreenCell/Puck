// The time of day, as seconds since 1970 on the clock on the wall there: no zones, no summer time. 0: the clock isn't set.
#pragma once

#include "pk.h"

typedef struct { int year, month, day, hour, minute, second, weekday; } pk_date;       // month and day from 1, weekday 0: Sunday
pk_date pk_date_of(double t);
double pk_time_of(const pk_date *d);
bool pk_clock_set(double t);                 // a time that can be true
void pk_hour_words(char *out, size_t size, double t);                          // "16:42"
void pk_when_words(char *out, size_t size, double t, double now);              // "16:42", "yesterday at 16:42", "Dec 27, 16:42"
void pk_at_words(char *out, size_t size, double t, double now);                // the same after a verb: "at 16:42", "on Dec 27, 16:42"
