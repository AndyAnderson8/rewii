// Reading what ReWii writes on the drive: its channel and game folder names, and its JSON
// files. Plain C with no Wii calls, so tests/test_sync_parse.py builds and tests it on a
// computer (with AddressSanitizer and UBSan): everything here reads user-editable files.
#ifndef REWII_SYNC_PARSE_H
#define REWII_SYNC_PARSE_H

#include <stddef.h>

// "Mario Kart Wii - UMCE - RMCE01.wad" (how ReWii names channels) -> "Mario Kart Wii",
// and the game ID. Read from the end, as titles can have " - " in them too. Returns 1 if
// the name was in ReWii's form (else out is the name without ".wad", and game is "").
int display_name(const char *file, char *out, size_t n, char game[8]);

// The disc ID in a "Title [GAMEID]" folder name, as ReWii reads it (rewii.core.ids): six
// letters and digits in brackets; with several, the last one in capitals (a title can
// have "[Europe]" in it), else the last one. Returns where its bracket is, or -1.
int id_in_brackets(const char *name, char id[7]);

// ReWii's record of the channels it made (rewii/channel-ids.json)
typedef struct {
    char game[8];
    char channel[5];
} made_channel;

// The registry: a JSON object of game ID -> channel ID, which ReWii writes with strings
// only. Pairs that aren't a disc ID and a channel ID are skipped (anyone can edit the
// file). Returns how many it put in out, or -1 if the file is damaged or has more than
// max: then Sync can't be sure which channels ReWii made, and removes none.
int parse_registry(const char *json, made_channel *out, int max);

// rewii/sync.json says {"ask_to_add_channel": false} (the user chose "Don't ask again")
int parse_never_ask(const char *json);

#endif
