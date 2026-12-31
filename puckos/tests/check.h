// The smallest test harness that says what went wrong and where. Each test file is one program.
#pragma once

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int checks_done __attribute__((unused)), checks_failed __attribute__((unused));
static const char *test_now __attribute__((unused)) = "";

#define CHECK(what) do { checks_done++; if (!(what)) { checks_failed++; \
    fprintf(stderr, "FAILED %s:%d in %s: %s\n", __FILE__, __LINE__, test_now, #what); } } while (0)
#define SAME(a, b) do { const char *a_ = (a), *b_ = (b); checks_done++; if (strcmp(a_, b_)) { checks_failed++; \
    fprintf(stderr, "FAILED %s:%d in %s:\n  got  \"%s\"\n  want \"%s\"\n", __FILE__, __LINE__, test_now, a_, b_); } } while (0)
#define NEAR(a, b, by) do { double a_ = (a), b_ = (b); checks_done++; if (!(fabs(a_ - b_) <= (by))) { checks_failed++; \
    fprintf(stderr, "FAILED %s:%d in %s: %s is %g, not %g (within %g)\n", __FILE__, __LINE__, test_now, #a, a_, b_, (double)(by)); } } while (0)
#define TEST(name) do { test_now = #name; name(); } while (0)
#define DONE() do { printf("%s: %d checks, %d failed\n", __FILE__, checks_done, checks_failed); return checks_failed ? 1 : 0; } while (0)

static inline unsigned rnd(unsigned *seed)                 // the same numbers every time
{
    *seed ^= *seed << 13; *seed ^= *seed >> 17; *seed ^= *seed << 5;
    return *seed;
}
