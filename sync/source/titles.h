// Titles on the Wii: reading what is installed, and removing channels.
#ifndef REWII_SYNC_TITLES_H
#define REWII_SYNC_TITLES_H

#include <gccore.h>
#include <stddef.h>

// Ordinary channels (Wii Shop titles, Virtual Console, WiiWare, ReWii's game channels).
// Sync installs and removes nothing else: system menus, IOS, BC, MIOS and hidden titles
// are refused.
#define TITLE_TYPE_CHANNEL 0x00010001u

// The Wii Menu's unit of space
#define WII_BLOCK (128 * 1024)
static inline u32 wii_blocks(u64 bytes) { return (u32)((bytes + WII_BLOCK - 1) / WII_BLOCK); }

typedef struct {
    u64 title_id;
    u16 version;
    u32 blocks;     // Wii Menu blocks (128 KB) its contents take
    char name[64];  // from its banner, or "" if it can't be read
    u8 ncontents;   // its contents' SHA-1s from the TMD, when it has up to MAX_HASHED
    u8 hashes[8][20];
} wii_title;
#define MAX_HASHED 8

// The ordinary channels (00010001) installed, up to max. Returns how many. A channel
// whose contents were removed (it keeps its save and its TMD) isn't installed.
int titles_installed(wii_title *out, int max);

// A signed TMD of `size` bytes has a signature Sync knows and holds all the contents it
// lists (so they can be read without going past its end)
int tmd_fits(const signed_blob *s, u32 size);

// The title's stored TMD (a signed blob, 32-byte aligned, checked to hold all its
// contents), or NULL. Free it with free().
signed_blob *title_stored_tmd(u64 title_id);

// The title is installed with its contents, not just remembered (Data Management's
// Erase and title_remove keep the TMD). t is its stored TMD.
int title_has_contents(u64 title_id, const tmd *t);

// Channels that are never installed from wad/ or removed: the Homebrew Channel, and Sync
// itself (Sync's channel is added from the Wii page).
int title_protected(u64 title_id);

// Removes a channel from the Wii, keeping its save (like the Wii Menu's Erase).
// Returns 0, or a negative error with a message in err.
int title_remove(u64 title_id, char *err, size_t errlen);

// A name stored as UTF-16 (big-endian, up to `chars` characters or a 0) as UTF-8. Latin-1
// is kept; other characters become '?' (Sync's fonts have no more).
void utf16_name(const u8 *s, int chars, char *out, size_t n);

#endif
