#include "parse.h"

#include <ctype.h>
#include <stdio.h>
#include <string.h>
#include <strings.h>

int display_name(const char *file, char *out, size_t n, char game[8]) {
    game[0] = 0;
    snprintf(out, n, "%s", file);
    size_t len = strlen(out);
    if (len > 4 && strcasecmp(out + len - 4, ".wad") == 0) len -= 4, out[len] = 0;
    const size_t tail = strlen(" - UMCE - RMCE01");
    if (len <= tail) return 0;
    char *a = out + len - tail;  // " - UMCE - RMCE01"
    if (strncmp(a, " - ", 3) != 0 || strncmp(a + 7, " - ", 3) != 0) return 0;
    for (int i = 0; i < 4; i++)
        if (!isalnum((unsigned char)a[3 + i])) return 0;
    for (int i = 0; i < 6; i++)
        if (!isalnum((unsigned char)a[10 + i])) return 0;
    snprintf(game, 8, "%s", a + 10);
    *a = 0;
    return 1;
}

int id_in_brackets(const char *name, char id[7]) {
    const char *upper = NULL, *any = NULL;
    for (const char *l = strchr(name, '['); l; l = strchr(l + 1, '[')) {
        int ok = 1, caps = 1;
        for (int i = 1; ok && i <= 6; i++) {  // stops at the string's end: '\0' isn't alphanumeric
            ok = isalnum((unsigned char)l[i]) != 0;
            caps &= !islower((unsigned char)l[i]);
        }
        if (!ok || l[7] != ']') continue;
        any = l + 1;
        if (caps) upper = l + 1;
    }
    const char *got = upper ? upper : any;
    if (!got) return -1;
    snprintf(id, 7, "%.6s", got);
    return (int)(got - 1 - name);  // where the bracket starts
}

static const char *skip_space(const char *p) {
    while (*p == ' ' || *p == '\t' || *p == '\n' || *p == '\r') p++;
    return p;
}

// A JSON string starting just after its opening quote: its text (escapes undone, \uXXXX as
// '?'), cut to fit. Returns where it ends, past the closing quote, or NULL if it's broken.
static const char *json_string(const char *p, char *out, size_t n) {
    size_t o = 0;
    while (*p && *p != '"') {
        char c = *p++;
        if (c == '\\') {
            c = *p++;
            if (c == 'u') {
                for (int i = 0; i < 4; i++)
                    if (!isxdigit((unsigned char)*p++)) return NULL;
                c = '?';
            } else if (!c || !strchr("\"\\/bfnrt", c)) {
                return NULL;
            }
        }
        if (o + 1 < n) out[o++] = c;
    }
    if (*p != '"') return NULL;
    out[o] = 0;
    return p + 1;
}

static int all_alnum(const char *s, size_t len, int caps) {
    if (strlen(s) != len) return 0;
    for (; *s; s++)
        if (!isalnum((unsigned char)*s) || (caps && islower((unsigned char)*s))) return 0;
    return 1;
}

int parse_registry(const char *json, made_channel *out, int max) {
    int n = 0;
    const char *p = skip_space(json);
    if (*p != '{') return -1;
    p = skip_space(p + 1);
    if (*p == '}') return 0;
    for (;;) {
        char game[16], channel[16];
        if (*p != '"') return -1;
        p = json_string(p + 1, game, sizeof(game));
        if (!p) return -1;
        p = skip_space(p);
        if (*p != ':') return -1;
        p = skip_space(p + 1);
        if (*p != '"') return -1;
        p = json_string(p + 1, channel, sizeof(channel));
        if (!p) return -1;
        if (all_alnum(game, 6, 0) && all_alnum(channel, 4, 1)) {
            if (n >= max) return -1;
            memcpy(out[n].game, game, 7);  // all_alnum checked the lengths: 6 and 4
            memcpy(out[n].channel, channel, 5);
            n++;
        }
        p = skip_space(p);
        if (*p == '}') return n;
        if (*p != ',') return -1;
        p = skip_space(p + 1);
    }
}

int parse_never_ask(const char *json) {
    const char *key = "\"ask_to_add_channel\"";
    const char *p = strstr(json, key);
    if (!p) return 0;
    p = skip_space(p + strlen(key));
    return *p == ':' && strncmp(skip_space(p + 1), "false", 5) == 0;
}
