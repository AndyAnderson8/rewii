// Reading and installing channel WADs (ReWii Sync).
#ifndef REWII_SYNC_WAD_H
#define REWII_SYNC_WAD_H

#include <gccore.h>
#include <stddef.h>

#include "titles.h"

typedef enum {
    WAD_NEW,      // not on the Wii yet
    WAD_UPDATE,   // on the Wii, but different (and not older)
    WAD_SAME,     // on the Wii exactly like this
    WAD_OLDER,    // the Wii has a newer version: left alone
    WAD_REFUSED,  // not an ordinary channel, or not a WAD Sync understands
} wad_state;

typedef struct {
    char path[256];
    u64 title_id;
    u16 version;
    u16 installed;  // the version on the Wii, for WAD_UPDATE, WAD_SAME and WAD_OLDER
    u32 blocks;     // Wii Menu blocks (128 KB) its contents take
    wad_state state;
    char why[96];  // for WAD_REFUSED: what's wrong
} wad_info;

// Read a WAD's header and TMD and compare it with what is installed.
void wad_inspect(const char *path, wad_info *out);

// Is the content with this index in the WAD exactly the file at file_path (the same
// size and SHA-1)? 1 yes, 0 no, -1 if it can't be told.
int wad_content_is(const char *path, u16 index, const char *file_path);

// Install a WAD. Returns 0, or a negative error with a message in err.
// progress is called with bytes written so far and the total.
int wad_install(const wad_info *w, void (*progress)(u64 done, u64 total), char *err, size_t errlen);

// The four characters of a title ID's low half ("RMCE"), for showing.
void title_code(u64 title_id, char out[5]);

#endif
