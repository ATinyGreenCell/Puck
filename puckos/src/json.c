#include "json.h"

#include <math.h>
#include <string.h>

// ---- to write ----

static void put(pk_json *j, const char *s, size_t n)
{
    if (j->full || j->n + n + 1 > j->size) { j->full = true; return; }
    memcpy(j->out + j->n, s, n);
    j->n += n;
    j->out[j->n] = 0;
}

static void put_text(pk_json *j, const char *s)
{
    put(j, "\"", 1);
    for (; *s; s++) {
        char code[8];
        if (*s == '"' || *s == '\\') { code[0] = '\\'; code[1] = *s; put(j, code, 2); }
        else if (*s == '\n') put(j, "\\n", 2);
        else if ((unsigned char)*s < 32) put(j, code, (size_t)pk_format(code, sizeof code, "\\u%04x", *s));
        else put(j, s, 1);
    }
    put(j, "\"", 1);
}

static void begin_value(pk_json *j, const char *name)
{
    if (j->more) put(j, ",", 1);
    if (*name) { put_text(j, name); put(j, ":", 1); }
    j->more = true;
}

void pk_json_begin(pk_json *j, char *out, size_t size)
{
    *j = (pk_json){ .out = out, .size = size, .full = size == 0 };
    if (size) out[0] = 0;
}

void pk_json_open(pk_json *j, const char *name, char how) { begin_value(j, name); put(j, &how, 1); j->more = false; }
void pk_json_close(pk_json *j, char how) { put(j, &how, 1); j->more = true; }
void pk_json_text(pk_json *j, const char *name, const char *value) { begin_value(j, name); put_text(j, value); }
void pk_json_yes(pk_json *j, const char *name, bool value) { begin_value(j, name); put(j, value ? "true" : "false", value ? 4 : 5); }

void pk_json_number(pk_json *j, const char *name, double value, int places)
{
    char words[40];
    begin_value(j, name);
    if (!isfinite(value) || value > 1e15 || value < -1e15) put(j, "null", 4);  // (JSON has no word for those)
    else put(j, words, (size_t)pk_format(words, sizeof words, "%.*f", pk_clampi(places, 0, 9), value));
}

// ---- to read ----

static const char *blank(const char *s) { while (*s == ' ' || *s == '\t' || *s == '\n' || *s == '\r') s++; return s; }
static bool digit(char c) { return c >= '0' && c <= '9'; }

static int hex4(const char *s)
{
    int v = 0;
    for (int i = 0; i < 4; i++) {
        int c = s[i], d = digit((char)c) ? c - '0' : c >= 'a' && c <= 'f' ? c - 'a' + 10 : c >= 'A' && c <= 'F' ? c - 'A' + 10 : -1;
        if (d < 0) return -1;
        v = v * 16 + d;
    }
    return v;
}

// The text that begins at s, up to behind its end; NULL when it is none. Into out, if there is one; *n: its bytes.
static const char *text_at(const char *s, char *out, size_t size, size_t *n)
{
    size_t k = 0;
    if (*s++ != '"') return NULL;
    while (*s != '"') {
        char bytes[4];
        size_t many = 1;
        if ((unsigned char)*s < 32) return NULL;           // (its end too)
        bytes[0] = *s;
        if (*s++ == '\\') {
            static const char FROM[] = "\"\\/bfnrt", TO[] = "\"\\/\b\f\n\r\t";
            const char *which = *s ? strchr(FROM, *s) : NULL;
            if (which) { bytes[0] = TO[which - FROM]; s++; }
            else if (*s == 'u') {
                int32_t c = hex4(++s);
                if (c <= 0) return NULL;                   // (a 0 would end the text for everybody here)
                s += 4;
                if (c >= 0xD800 && c < 0xDC00) {
                    int32_t low = s[0] == '\\' && s[1] == 'u' ? hex4(s + 2) : -1;
                    if (low < 0xDC00 || low > 0xDFFF) return NULL;
                    c = 0x10000 + ((c - 0xD800) << 10) + (low - 0xDC00);
                    s += 6;
                } else if (c >= 0xDC00 && c < 0xE000) return NULL;
                if (c < 0x80) bytes[0] = (char)c;
                else if (c < 0x800) { many = 2; bytes[0] = (char)(0xC0 | c >> 6); bytes[1] = (char)(0x80 | (c & 63)); }
                else if (c < 0x10000) { many = 3; bytes[0] = (char)(0xE0 | c >> 12); bytes[1] = (char)(0x80 | (c >> 6 & 63)); bytes[2] = (char)(0x80 | (c & 63)); }
                else { many = 4; bytes[0] = (char)(0xF0 | c >> 18); bytes[1] = (char)(0x80 | (c >> 12 & 63)); bytes[2] = (char)(0x80 | (c >> 6 & 63)); bytes[3] = (char)(0x80 | (c & 63)); }
            } else return NULL;
        }
        if (out && k + many < size) memcpy(out + k, bytes, many);
        k += many;
    }
    if (out && size) out[k < size ? k : size - 1] = 0;
    if (n) *n = k;
    return s + 1;
}

static const char *number_at(const char *s, double *out)   // (strtod takes more than JSON has, and goes by the country)
{
    double v = 0, part = 0.1;
    bool less = *s == '-';
    if (less) s++;
    if (!digit(*s) || (*s == '0' && digit(s[1]))) return NULL;
    while (digit(*s)) v = v * 10 + (*s++ - '0');
    if (*s == '.') {
        if (!digit(*++s)) return NULL;
        for (; digit(*s); part /= 10) v += (*s++ - '0') * part;
    }
    if (*s == 'e' || *s == 'E') {
        int e = 0;
        bool down = *++s == '-';
        if (*s == '-' || *s == '+') s++;
        if (!digit(*s)) return NULL;
        while (digit(*s)) { if (e < 400) e = e * 10 + (*s - '0'); s++; }
        v = down ? v / pow(10, e) : v * pow(10, e);
    }
    if (out) *out = less ? -v : v;
    return s;
}

static const char *value_at(const char *s, int deep)       // behind the value that begins at s, or NULL
{
    if (*s == '"') return text_at(s, NULL, 0, NULL);
    if (*s == '-' || digit(*s)) return number_at(s, NULL);
    if (!strncmp(s, "true", 4)) return s + 4;
    if (!strncmp(s, "false", 5)) return s + 5;
    if (!strncmp(s, "null", 4)) return s + 4;
    if ((*s != '{' && *s != '[') || deep >= PK_JSON_DEEP) return NULL;
    char end = *s == '{' ? '}' : ']';
    s = blank(s + 1);
    if (*s == end) return s + 1;
    for (;;) {
        if (end == '}') {
            if (!(s = text_at(s, NULL, 0, NULL))) return NULL;
            s = blank(s);
            if (*s != ':') return NULL;
            s = blank(s + 1);
        }
        if (!(s = value_at(s, deep + 1))) return NULL;
        s = blank(s);
        if (*s == end) return s + 1;
        if (*s != ',') return NULL;
        s = blank(s + 1);
    }
}

bool pk_json_good(const char *text)
{
    const char *s = blank(text);
    if (*s != '{') return false;
    s = value_at(s, 0);
    return s && !*blank(s) && pk_utf8_ok(text);           // valid UTF-8 throughout: one bad byte would have Puck refuse the whole answer
}

static const char *find(const char *text, const char *name)                    // where its value begins. The first of that name
{
    const char *s = blank(text);
    size_t want = strlen(name), n;
    if (*s != '{') return NULL;
    s = blank(s + 1);
    while (*s == '"') {
        char here[40];
        s = text_at(s, here, sizeof here, &n);
        if (!s) return NULL;
        s = blank(s);
        if (*s != ':') return NULL;
        s = blank(s + 1);
        if (n == want && n < sizeof here && !memcmp(here, name, n)) return s;
        if (!(s = value_at(s, 1))) return NULL;
        s = blank(s);
        if (*s != ',') return NULL;
        s = blank(s + 1);
    }
    return NULL;
}

bool pk_json_get_text(const char *text, const char *name, char *out, size_t size)
{
    const char *s = find(text, name);
    size_t n;
    if (size) out[0] = 0;
    if (!s || !text_at(s, NULL, 0, &n) || n >= size) return false;
    text_at(s, out, size, NULL);
    return true;
}

bool pk_json_get_number(const char *text, const char *name, double *out)
{
    const char *s = find(text, name);
    return s && (*s == '-' || digit(*s)) && number_at(s, out);
}

bool pk_json_get_yes(const char *text, const char *name, bool *out)
{
    const char *s = find(text, name);
    if (!s || (*s != 't' && *s != 'f')) return false;
    *out = *s == 't';
    return true;
}

const char *pk_json_get_object(const char *text, const char *name)
{
    const char *s = find(text, name);
    return s && *s == '{' ? s : NULL;
}
