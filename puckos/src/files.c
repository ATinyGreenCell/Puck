#include "files.h"

#include <stdlib.h>
#include <string.h>

static bool plain(unsigned char c)
{
    return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == ' ' || c == '-' || c == '_' ||
           c == '+' || c == '(' || c == ')' || c == ',';
}

void pk_file_called(char *out, size_t size, const char *folder, const char *called)
{
    size_t n = (size_t)pk_format(out, size, "%s/", folder);
    for (const unsigned char *s = (const unsigned char *)called; *s; s++) {
        if (n + 4 > size) break;
        if (plain(*s)) out[n++] = (char)*s;
        else n += (size_t)pk_format(out + n, size - n, "%%%02X", *s);          // (a "." too: there is no ".." then)
    }
    out[n] = 0;
}

bool pk_file_fine(const char *name)
{
    int folders = 0;
    size_t n = strlen(name);
    if (!n || n >= PK_FILE || name[0] == '/' || name[n - 1] == '/') return false;
    for (const char *s = name; *s; s++) {
        if (*s == '/' && (++folders > 1 || s[1] == '/')) return false;
        if (*s != '/' && *s != '%' && !plain((unsigned char)*s)) return false;
    }
    return true;
}

// ---- in memory ----

static int find(pk_memory *m, const char *name)
{
    for (int i = 0; i < PK_MEMORY_FILES; i++)
        if (m->file[i].data && !strcmp(m->file[i].name, name)) return i;
    return -1;
}

static int memory_read(pk_files *f, const char *name, char *out, size_t size)
{
    pk_memory *m = (pk_memory *)f;
    int i = find(m, name);
    if (i < 0 || m->file[i].n >= size) return -1;
    memcpy(out, m->file[i].data, m->file[i].n);
    out[m->file[i].n] = 0;
    return (int)m->file[i].n;
}

static bool memory_write(pk_files *f, const char *name, const char *data, size_t n)
{
    pk_memory *m = (pk_memory *)f;
    if (m->full || !pk_file_fine(name)) return false;
    int i = find(m, name);
    if (i < 0)
        for (i = 0; i < PK_MEMORY_FILES && m->file[i].data; i++) {}
    char *copy = i < PK_MEMORY_FILES ? malloc(n + 1) : NULL;
    if (!copy) return false;
    memcpy(copy, data, n);
    copy[n] = 0;
    free(m->file[i].data);
    m->file[i].data = copy;
    m->file[i].n = n;
    pk_copy(m->file[i].name, sizeof m->file[i].name, name);
    m->written++;
    return true;
}

static bool memory_forget(pk_files *f, const char *name)
{
    pk_memory *m = (pk_memory *)f;
    int i = find(m, name);
    if (i < 0) return false;
    free(m->file[i].data);
    m->file[i].data = NULL;
    return true;
}

static int memory_list(pk_files *f, const char *folder, void (*each)(void *with, const char *name), void *with)
{
    pk_memory *m = (pk_memory *)f;
    size_t n = strlen(folder);
    int count = 0;
    for (int i = 0; i < PK_MEMORY_FILES; i++)
        if (m->file[i].data && !strncmp(m->file[i].name, folder, n) && m->file[i].name[n] == '/') { each(with, m->file[i].name); count++; }
    return count;
}

void pk_memory_begin(pk_memory *m)
{
    memset(m, 0, sizeof *m);
    m->f = (pk_files){ memory_read, memory_write, memory_forget, memory_list };
}
