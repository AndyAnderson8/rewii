// Wii saves: the Wii's own (/title/<type>/<id>/data on its storage) and their backups on
// the drive, in SaveGame Manager GX's "extract" layout that ReWii reads:
// savegames/<16 hex title ID>/banner.bin and the save's other files.
#ifndef REWII_SYNC_SAVES_H
#define REWII_SYNC_SAVES_H

#include <gccore.h>
#include <stddef.h>

typedef struct {
    u64 tid;
    char name[64];  // from banner.bin
    u32 bytes;
    int on_wii;     // the Wii has this save
    int on_drive;   // the drive has a backup of it
    int same;       // both, and identical
} save_item;

// Saves on the Wii (games, channels and game channels that have a banner.bin) and backups
// on the drive under root ("usb:"). Returns how many, up to max.
int saves_list(const char *root, save_item *out, int max);

// Copies the Wii's save to the drive, replacing the backup there.
int save_backup(const char *root, u64 tid, char *err, size_t errlen);

// Puts the drive's backup back on the Wii. The save it replaces is first copied to
// rewii/replaced-saves/<16 hex title ID>/ on the drive. The game must have been played
// once, so the Wii has a place for its save.
int save_restore(const char *root, u64 tid, char *err, size_t errlen);

#endif
