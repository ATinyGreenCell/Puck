// (POSIX: the instrument's Linux, and a laptop)
#define _POSIX_C_SOURCE 200809L
#include "files.h"

#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

static bool path(const pk_disk *d, const char *name, char *out, size_t size)
{
    if (!pk_file_fine(name)) return false;
    return (size_t)pk_format(out, size, "%s/%s", d->where, name) == strlen(d->where) + 1 + strlen(name);
}

static int disk_read(pk_files *f, const char *name, char *out, size_t size)
{
    char at[640];
    if (!size || !path((pk_disk *)f, name, at, sizeof at)) return -1;
    int file = open(at, O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
    if (file < 0) return -1;
    size_t n = 0;
    while (n < size) {
        ssize_t k = read(file, out + n, size - n);
        if (k < 0 && errno == EINTR) continue;
        if (k < 0) { close(file); return -1; }
        if (!k) break;
        n += (size_t)k;
    }
    close(file);
    if (n >= size) return -1;
    out[n] = 0;
    return (int)n;
}

static void settle(const char *at)                         // the folder's own list of what is in it goes to the disk too
{
    char folder[640];
    pk_copy(folder, sizeof folder, at);
    char *end = strrchr(folder, '/');
    if (!end) return;
    *end = 0;
    int file = open(folder, O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    if (file < 0) return;
    fsync(file);
    close(file);
}

static bool disk_write(pk_files *f, const char *name, const char *data, size_t n)
{
    char at[640], next[660];
    if (!path((pk_disk *)f, name, at, sizeof at)) return false;
    pk_format(next, sizeof next, "%s.new", at);
    char *slash = strrchr(next, '/');
    if (strchr(name, '/')) { *slash = 0; mkdir(next, 0755); *slash = '/'; }
    int file = open(next, O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC | O_NOFOLLOW, 0600);
    if (file < 0) return false;
    bool good = true;
    for (size_t done = 0; good && done < n;) {
        ssize_t k = write(file, data + done, n - done);
        if (k < 0 && errno == EINTR) continue;
        if (k <= 0) good = false;
        else done += (size_t)k;
    }
    good = fsync(file) == 0 && good;                       // first what is in it, then its name: never half of it
    good = close(file) == 0 && good;
    good = good && rename(next, at) == 0;
    if (!good) unlink(next);
    else settle(at);
    return good;
}

static bool disk_forget(pk_files *f, const char *name)
{
    char at[640];
    if (!path((pk_disk *)f, name, at, sizeof at) || unlink(at)) return false;  // (unlink: one file, never a folder)
    settle(at);
    return true;
}

static int disk_list(pk_files *f, const char *folder, void (*each)(void *with, const char *name), void *with)
{
    char at[640], name[PK_FILE];
    if (!path((pk_disk *)f, folder, at, sizeof at)) return 0;
    DIR *all = opendir(at);
    if (!all) return 0;
    int count = 0;
    for (const struct dirent *e; (e = readdir(all));) {
        size_t n = strlen(folder) + 1 + strlen(e->d_name);
        if ((size_t)pk_format(name, sizeof name, "%s/%s", folder, e->d_name) != n || !pk_file_fine(name)) continue;   // (".", "..", "x.new")
        each(with, name);
        count++;
    }
    closedir(all);
    return count;
}

bool pk_disk_begin(pk_disk *d, const char *where)
{
    memset(d, 0, sizeof *d);
    d->f = (pk_files){ disk_read, disk_write, disk_forget, disk_list };
    pk_copy(d->where, sizeof d->where, where);
    struct stat is;
    if (mkdir(d->where, 0700) && errno != EEXIST) return false;
    return !stat(d->where, &is) && S_ISDIR(is.st_mode);
}
