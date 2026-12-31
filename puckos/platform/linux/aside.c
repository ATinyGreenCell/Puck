#define _DEFAULT_SOURCE
#include "aside.h"

#include <ctype.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/prctl.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#define HANGS_S 15.0
#define MOST 32

static struct { pid_t pid; unsigned long long born; } them[MOST];
static int count;
static screen_kept *was;

static double t_now(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return (double)t.tv_sec + (double)t.tv_nsec / 1e9; }

// The name of a process, when it began, and its state letter: two that have the same number aren't the same one
static bool who_is(pid_t pid, char *name, size_t size, unsigned long long *born, char *state)
{
    char at[64], text[600];
    pk_format(at, sizeof at, "/proc/%d/stat", (int)pid);
    int f = open(at, O_RDONLY | O_CLOEXEC);
    if (f < 0) return false;
    ssize_t n = read(f, text, sizeof text - 1);
    close(f);
    if (n <= 0) return false;
    text[n] = 0;
    char *from = strchr(text, '('), *to = strrchr(text, ')');
    if (!from || !to || to < from) return false;
    pk_format(name, size, "%.*s", (int)(to - from - 1), from + 1);
    *state = to[1] ? to[2] : 0;                            // ") S ...": the space, then the state letter ('T': stopped)
    char *s = to + 1;                                      // (its 22nd word is when it began, and this is the 2nd)
    for (int i = 0; i < 20 && s; i++) s = strchr(s + 1, ' ');
    if (!s) return false;
    *born = strtoull(s, NULL, 10);
    return true;
}

static bool is_named(const char *names, const char *name)
{
    size_t n = strlen(name);
    for (const char *s = names; s && *s; s = strchr(s, ',') ? strchr(s, ',') + 1 : NULL) if (n && !strncmp(s, name, n) && (s[n] == ',' || !s[n])) return true;
    return false;
}

static bool find_them(const char *names)                   // false: one of them is stopped already, by whoever that was
{
    bool good = true;
    DIR *all = opendir("/proc");
    if (!all) return false;
    for (const struct dirent *e; (e = readdir(all));) {
        char name[64], state;
        unsigned long long born;
        if (!isdigit((unsigned char)e->d_name[0])) continue;
        pid_t pid = (pid_t)atoi(e->d_name);
        if (pid <= 1 || pid == getpid() || pid == getppid() || count == MOST) continue;
        if (!who_is(pid, name, sizeof name, &born, &state) || !is_named(names, name)) continue;
        if (state == 'T' || state == 't') good = false;    // already stopped: do not draw over one that somebody else holds
        them[count].pid = pid; them[count++].born = born;
    }
    closedir(all);
    return good;
}

static void tell_them(int what)
{
    for (int i = 0; i < count; i++) {
        char name[64], state;
        unsigned long long born;
        if (!who_is(them[i].pid, name, sizeof name, &born, &state) || born != them[i].born || kill(them[i].pid, what) || what != SIGSTOP) continue;
        for (int k = 0; k < 200 && who_is(them[i].pid, name, sizeof name, &born, &state) && state != 'T'; k++) nanosleep(&(struct timespec){ 0, 1000000 }, NULL);   // (SIGSTOP takes a moment to land; wait so the picture is taken after it has)
    }
}

// Is there one of that name that wasn't among the ones stopped at the start (started anew by a supervisor, or a second copy)?
static bool others(const char *names)
{
    bool fresh = false;
    DIR *all = opendir("/proc");
    if (!all) return false;
    for (const struct dirent *e; (e = readdir(all)) && !fresh;) {
        char name[64], state;
        unsigned long long born;
        if (!isdigit((unsigned char)e->d_name[0])) continue;
        pid_t pid = (pid_t)atoi(e->d_name);
        if (!who_is(pid, name, sizeof name, &born, &state) || !is_named(names, name)) continue;
        fresh = true;
        for (int i = 0; i < count; i++) if (them[i].pid == pid && them[i].born == born) fresh = false;
    }
    closedir(all);
    return fresh;
}

static void put_back(void) { screen_put_back(was); tell_them(SIGCONT); }

static volatile sig_atomic_t enough;
static void on_enough(int s) { (void)s; enough = 1; }

static void wait_a_moment(void) { struct timespec t = { 0, 50000000 }; nanosleep(&t, NULL); }

int aside_run(const aside *a, int (*puckos)(void *with, int beat), void *with, bool *stopped)
{
    int beat[2], status = 0;
    *stopped = false;
    count = 0;
    if (!find_them(a->names) && count) { fprintf(stderr, "puckos: %s is stopped already, by somebody or by another PuckOS. Nothing was changed.\n", a->names); *stopped = true; return 1; }
    if (!count) return 1;
    was = screen_keep(a->screen);
    if (pipe(beat)) return 1;
    fcntl(beat[0], F_SETFL, O_NONBLOCK);
    fcntl(beat[1], F_SETFL, O_NONBLOCK);
    struct sigaction s = { .sa_handler = on_enough };
    sigaction(SIGTERM, &s, NULL); sigaction(SIGINT, &s, NULL); sigaction(SIGHUP, &s, NULL); sigaction(SIGQUIT, &s, NULL);
    s.sa_handler = SIG_IGN;
    sigaction(SIGTSTP, &s, NULL); sigaction(SIGTTIN, &s, NULL); sigaction(SIGTTOU, &s, NULL);   // Ctrl-Z and the like: the guard must stay up, to put it all back
    sigaction(SIGPIPE, &s, NULL);
    pid_t guard = getpid(), child = fork();
    if (child < 0) return 1;
    *stopped = true;
    if (!child) {                                          // PuckOS. If the one that looks after it is gone, it puts all back itself
        close(beat[0]);
        prctl(PR_SET_PDEATHSIG, SIGTERM);
        tell_them(SIGSTOP);
        screen_keep_again(was);                            // (now they are stopped: they may have drawn between the keep and the stop)
        int gave = getppid() == guard ? puckos(with, beat[1]) : 1;
        if (getppid() != guard) put_back();
        _exit(gave);
    }
    close(beat[1]);
    double began = t_now(), last = began, looked = began;
    bool gone = false;
    const char *said = NULL;
    while (!gone) {
        struct pollfd f = { .fd = beat[0], .events = POLLIN };
        char some[64];
        poll(&f, 1, 200);
        if (read(beat[0], some, sizeof some) > 0) last = t_now();
        else if (f.revents & POLLHUP) wait_a_moment();     // (it has closed it: it is about to end)
        pid_t who = waitpid(child, &status, WNOHANG);
        gone = who == child || (who < 0 && errno == ECHILD);
        if (gone) break;
        const char *why = looked + 2 < t_now() && (looked = t_now(), others(a->names)) ? "the program that was set aside has been started anew" :
            enough ? "it was told to end" : t_now() - began > a->minutes * 60 ? "the time is over" : t_now() - last > HANGS_S ? "it hangs" : NULL;
        if (!why) continue;
        kill(child, SIGTERM);
        kill(child, SIGCONT);                              // (one that somebody has stopped doesn't hear the other)
        for (double t = t_now(); !gone && t_now() - t < 3; wait_a_moment()) gone = waitpid(child, &status, WNOHANG) == child;
        if (!gone) { kill(child, SIGKILL); waitpid(child, &status, 0); gone = true; }
        said = why;
    }
    put_back();
    if (said) fprintf(stderr, "puckos: %s\n", said);       // (only now the screen is back: a full pipe here must not keep it from being put back)
    if (WIFSIGNALED(status)) { fprintf(stderr, "puckos: it broke off (signal %d)\n", WTERMSIG(status)); return 1; }
    return WIFEXITED(status) ? WEXITSTATUS(status) : 1;
}
