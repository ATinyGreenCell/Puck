#include "clock.h"

#include <math.h>

pk_date pk_date_of(double t)
{
    int64_t s = (int64_t)floor(t), days = s / 86400, rest = s % 86400;
    if (rest < 0) { rest += 86400; days--; }
    pk_date d = { .hour = (int)(rest / 3600), .minute = (int)(rest / 60 % 60), .second = (int)(rest % 60),
                  .weekday = (int)(((days + 4) % 7 + 7) % 7) };
    // (a year that begins in March: the odd day is its last)
    int64_t z = days + 719468, era = (z >= 0 ? z : z - 146096) / 146097, of_era = z - era * 146097;
    int64_t y = (of_era - of_era / 1460 + of_era / 36524 - of_era / 146096) / 365, of_year = of_era - (365 * y + y / 4 - y / 100);
    int64_t m = (5 * of_year + 2) / 153;
    d.day = (int)(of_year - (153 * m + 2) / 5 + 1);
    d.month = (int)(m < 10 ? m + 3 : m - 9);
    d.year = (int)(y + era * 400 + (d.month <= 2));
    return d;
}

double pk_time_of(const pk_date *d)
{
    int64_t y = d->year - (d->month <= 2), era = (y >= 0 ? y : y - 399) / 400, of_era = y - era * 400;
    int64_t of_year = (153 * (d->month + (d->month > 2 ? -3 : 9)) + 2) / 5 + d->day - 1;
    int64_t days = era * 146097 + of_era * 365 + of_era / 4 - of_era / 100 + of_year - 719468;
    return (double)(days * 86400 + d->hour * 3600 + d->minute * 60 + d->second);
}

bool pk_clock_set(double t) { return t > 1735689600.0 && t < 4102444800.0; }   // 2025 to 2100

void pk_hour_words(char *out, size_t size, double t)
{
    pk_date d = pk_date_of(t);
    pk_format(out, size, "%02d:%02d", d.hour, d.minute);
}

void pk_when_words(char *out, size_t size, double t, double now)
{
    static const char *MONTH[] = { "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec" };
    pk_date d = pk_date_of(t);
    double days = floor(now / 86400) - floor(t / 86400);
    if (days == 0) pk_format(out, size, "%02d:%02d", d.hour, d.minute);
    else if (days == 1) pk_format(out, size, "yesterday at %02d:%02d", d.hour, d.minute);
    else if (days == -1) pk_format(out, size, "tomorrow at %02d:%02d", d.hour, d.minute);
    else if (days > -180 && days < 180) pk_format(out, size, "%s %d, %02d:%02d", MONTH[d.month - 1], d.day, d.hour, d.minute);
    else pk_format(out, size, "%s %d, %d", MONTH[d.month - 1], d.day, d.year);
}

void pk_at_words(char *out, size_t size, double t, double now)
{
    char when[48];
    pk_when_words(when, sizeof when, t, now);
    const char *before = when[0] >= '0' && when[0] <= '9' ? "at " : when[0] >= 'A' && when[0] <= 'Z' ? "on " : "";
    pk_format(out, size, "%s%s", before, when);
}
