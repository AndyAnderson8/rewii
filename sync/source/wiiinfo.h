// What Sync knows about the Wii it runs on, and the record of it Sync leaves on the drive
// (rewii/wii.json) so ReWii can show it on the computer.
#ifndef REWII_SYNC_WIIINFO_H
#define REWII_SYNC_WIIINFO_H

#include <gccore.h>

#include "titles.h"

#define SYNC_VERSION "0.1"  // keep in step with apps/ReWiiSync/meta.xml

typedef struct {
    const char *region;  // "USA", "Europe", "Japan", "Korea", "China", or "Unknown"
    u16 menu_version;    // the Wii Menu's title version (513 = 4.3U), 0 if unknown
    char menu[24];       // "4.3U", or "version 513" when it isn't one Sync knows
    int cios;            // d2x cIOS is installed in slot 249
    int free_blocks;     // free space in Wii Menu blocks (128 KB), -1 if unknown
} wii_info;

void wii_info_read(wii_info *w);

// Writes rewii/wii.json under root ("usb:" or "sd:"). Returns 0, or -1 with a message.
int wii_record_write(const char *root, const wii_info *w, const wii_title *t, int n, char *err, size_t errlen);

#endif
