#include "settings.h"

#include <stdlib.h>
#include <string.h>

bool pk_next_line(const char **text, char *out, size_t size)
{
    if (!**text) return false;
    size_t n = strcspn(*text, "\n"), k = n < size - 1 ? n : size - 1;
    memcpy(out, *text, k);
    out[k] = 0;
    if (k && out[k - 1] == '\r') out[k - 1] = 0;
    *text += n + ((*text)[n] ? 1 : 0);
    return true;
}

const char *pk_value(const char *line, const char *name)
{
    size_t n = strlen(name);
    if (strncmp(line, name, n) || line[n] != ':') return NULL;
    line += n + 1;
    while (*line == ' ') line++;
    return line;
}

bool pk_whole(const char *words, long low, long high, long *out)
{
    char *end;
    if (!*words) return false;
    long v = strtol(words, &end, 10);
    if (*end || v < low || v > high) return false;
    *out = v;
    return true;
}

void pk_settings_read(pk_settings *s, pk_files *files, const char *name)
{
    char text[1200], line[200];
    *s = (pk_settings){ .bright = 80, .sound = 2, .cut = PK_CUT_SHORT, .volume = 25, .puck = false };
    pk_copy(s->name, sizeof s->name, name);
    if (files->read(files, "settings", text, sizeof text) < 0) return;
    for (const char *at = text; pk_next_line(&at, line, sizeof line);) {            // (what can't be read stays as it was)
        const char *v;
        long n;
        if ((v = pk_value(line, "name"))) { char clean[PK_NAME]; if (pk_clean_name(clean, sizeof clean, v)) pk_copy(s->name, sizeof s->name, clean); }
        else if ((v = pk_value(line, "bright"))) { if (pk_whole(v, 10, 100, &n)) s->bright = (int16_t)n; }
        else if ((v = pk_value(line, "sound"))) { if (pk_whole(v, 0, 3, &n)) s->sound = (int16_t)n; }
        else if ((v = pk_value(line, "after a power cut"))) {
            s->cut = !strcmp(v, "ask") ? PK_CUT_ASK : !strcmp(v, "go on") ? PK_CUT_GO_ON : !strcmp(v, "go on if it was short") ? PK_CUT_SHORT : PK_CUT_ASK;
        } else if ((v = pk_value(line, "volume"))) { if (pk_whole(v, 1, 1000, &n)) s->volume = (int16_t)n; }
        else if ((v = pk_value(line, "puck"))) s->puck = !strcmp(v, "yes");
    }
}

bool pk_settings_write(const pk_settings *s, pk_files *files)
{
    static const char *CUT[] = { "ask", "go on if it was short", "go on" };
    char text[600];
    int n = pk_format(text, sizeof text, "PuckOS settings 1\nname: %s\nbright: %d\nsound: %d\nafter a power cut: %s\nvolume: %d\npuck: %s\n",
                      s->name, s->bright, s->sound, CUT[pk_clampi(s->cut, 0, 2)], s->volume, s->puck ? "yes" : "no");
    return files->write(files, "settings", text, (size_t)n);
}
