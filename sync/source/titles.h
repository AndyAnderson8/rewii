// Channels installed on the Wii.
#ifndef REWII_SYNC_TITLES_H
#define REWII_SYNC_TITLES_H

#include <gccore.h>

typedef struct {
    u64 title_id;
    u16 version;
    u32 blocks;     // Wii Menu blocks (128 KB) its contents take
    char name[64];  // from its banner, or "" if it can't be read
} wii_title;

// The ordinary channels (00010001) installed, up to max. Returns how many.
int titles_installed(wii_title *out, int max);

// Channels that are never removed: the Homebrew Channel, and Sync itself.
int title_protected(u64 title_id);

// Removes a channel from the Wii, keeping its save (like the Wii Menu's Erase).
// Returns 0, or a negative error with a message in err.
int title_remove(u64 title_id, char *err, size_t errlen);

#endif
