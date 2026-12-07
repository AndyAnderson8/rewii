// Tests for source/parse.c, built and run on a computer by tests/test_sync_parse.py (with
// AddressSanitizer and UBSan, so reading past a buffer fails the test too).
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "../source/parse.h"

static int failures;
#define CHECK(cond)                                                            \
    do {                                                                       \
        if (!(cond)) {                                                         \
            fprintf(stderr, "%s:%d: failed: %s\n", __FILE__, __LINE__, #cond); \
            failures++;                                                        \
        }                                                                      \
    } while (0)

static void test_display_name(void) {
    char out[64], game[8];
    CHECK(display_name("Mario Kart Wii - UMCE - RMCE01.wad", out, sizeof(out), game) == 1);
    CHECK(!strcmp(out, "Mario Kart Wii") && !strcmp(game, "RMCE01"));
    // a title with " - " in it: read from the end
    CHECK(display_name("Zelda - Twilight Princess - UZDE - RZDE01.WAD", out, sizeof(out), game) == 1);
    CHECK(!strcmp(out, "Zelda - Twilight Princess") && !strcmp(game, "RZDE01"));
    CHECK(display_name("Some channel.wad", out, sizeof(out), game) == 0);
    CHECK(!strcmp(out, "Some channel") && !strcmp(game, ""));
    CHECK(display_name(" - UMCE - RMCE01.wad", out, sizeof(out), game) == 0);  // no title
    CHECK(display_name("X - UM!E - RMCE01.wad", out, sizeof(out), game) == 0);
    CHECK(display_name("", out, sizeof(out), game) == 0 && !strcmp(out, ""));
    CHECK(display_name(".wad", out, sizeof(out), game) == 0);
    // cut to fit: never past the buffer
    char small[8];
    CHECK(display_name("Mario Kart Wii - UMCE - RMCE01.wad", small, sizeof(small), game) == 0);
    CHECK(strlen(small) == 7);
}

static void test_id_in_brackets(void) {
    char id[7];
    CHECK(id_in_brackets("Mario Kart Wii [RMCE01]", id) == 15 && !strcmp(id, "RMCE01"));
    CHECK(id_in_brackets("[RMCE01]", id) == 0 && !strcmp(id, "RMCE01"));
    // a six-letter word in brackets in the title: the one in capitals is the ID
    CHECK(id_in_brackets("Mario Kart [Europe] [RMCP01]", id) == 20 && !strcmp(id, "RMCP01"));
    CHECK(id_in_brackets("Mario Kart [RMCP01] [Europe]", id) == 11 && !strcmp(id, "RMCP01"));
    CHECK(id_in_brackets("Odd [abcdef]", id) == 4 && !strcmp(id, "abcdef"));  // no capitals: the last
    CHECK(id_in_brackets("Game [Disc 2]", id) == -1);
    CHECK(id_in_brackets("Game [RMCE0]", id) == -1 && id_in_brackets("Game [RMCE011]", id) == -1);
    CHECK(id_in_brackets("Game [RMCE01", id) == -1 && id_in_brackets("Game [", id) == -1);
    CHECK(id_in_brackets("", id) == -1);
}

static void test_registry(void) {
    made_channel m[4];
    CHECK(parse_registry("{}", m, 4) == 0 && parse_registry(" \n{ } ", m, 4) == 0);
    CHECK(parse_registry("{\n \"RMCE01\": \"UMCE\",\n \"GALE01\": \"GALE\"\n}", m, 4) == 2);
    CHECK(!strcmp(m[0].game, "RMCE01") && !strcmp(m[0].channel, "UMCE") && !strcmp(m[1].channel, "GALE"));
    // pairs that can't be ReWii's are skipped, the rest still read
    CHECK(parse_registry("{\"x\": \"UMCE\", \"RMCE01\": \"umce\", \"RMCE02\": \"UMCEE\", \"RMCE03\": \"UM\\u0043E\","
                         " \"RMCE04\": \"UMC4\"}",
                         m, 4) == 1);
    CHECK(!strcmp(m[0].game, "RMCE04"));
    // escapes are undone before checking
    CHECK(parse_registry("{\"RMCE\\u003001\": \"UMCE\"}", m, 4) == 0);  // 0 reads as '?'
    CHECK(parse_registry("{\"RM\\\"E01\": \"UMCE\"}", m, 4) == 0);
    // damaged or not what ReWii writes: no registry at all
    const char *bad[] = {"",
                         "[]",
                         "{",
                         "{\"RMCE01\"}",
                         "{\"RMCE01\": 5}",
                         "{\"RMCE01\": \"UMCE\"",
                         "{\"RMCE01\": \"UMCE\",}",
                         "{\"RMCE01\": \"UMCE\" \"A\": \"B\"}",
                         "{\"RMCE01\": \"UM\\",
                         "{\"RMCE01\": \"UM\\u00",
                         "{\"RMCE01\": \"UM\\q\"}",
                         "{\"a\": {}}",
                         NULL};
    for (int i = 0; bad[i]; i++) {
        if (parse_registry(bad[i], m, 4) != -1) fprintf(stderr, "accepted: %s\n", bad[i]);
        CHECK(parse_registry(bad[i], m, 4) == -1);
    }
    // more than fit: not sure which channels are ReWii's
    CHECK(parse_registry("{\"AAAA01\": \"UAAA\", \"BBBB01\": \"UBBB\", \"CCCC01\": \"UCCC\"}", m, 2) == -1);
}

static void test_never_ask(void) {
    CHECK(parse_never_ask("{\n  \"ask_to_add_channel\": false\n}\n"));
    CHECK(parse_never_ask("{\"ask_to_add_channel\":false}"));
    CHECK(!parse_never_ask("{\"ask_to_add_channel\": true}"));
    CHECK(!parse_never_ask("{}") && !parse_never_ask("") && !parse_never_ask("\"ask_to_add_channel\""));
}

// every parser on every prefix of these, each in a buffer of exactly its size, so reading
// past the end of a cut-off file fails under AddressSanitizer
static void test_cut_off(void) {
    const char *texts[] = {"{\"RMCE01\": \"UMCE\", \"GALE01\": \"G\\u0041LE\", \"x\": \"\\\"\"}",
                           "{\"ask_to_add_channel\": false}", "Mario [Europe] [RMCP01] - UMCE - RMCE01.wad", NULL};
    for (int t = 0; texts[t]; t++) {
        size_t len = strlen(texts[t]);
        for (size_t n = 0; n <= len; n++) {
            char *s = malloc(n + 1);
            if (!s) abort();
            memcpy(s, texts[t], n);
            s[n] = 0;
            made_channel m[4];
            char out[64], game[8], id[7];
            (void)parse_registry(s, m, 4);
            (void)parse_never_ask(s);
            (void)display_name(s, out, sizeof(out), game);
            (void)id_in_brackets(s, id);
            free(s);
        }
    }
}

int main(void) {
    test_cut_off();
    test_display_name();
    test_id_in_brackets();
    test_registry();
    test_never_ask();
    if (failures)
        fprintf(stderr, "%d failed\n", failures);
    else
        printf("all passed\n");
    return failures != 0;
}
