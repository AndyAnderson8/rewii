// The USB drive through d2x cIOS's own USB 2.0 module (its "/dev/usb2" device).
//
// Adapted for ReWii Sync from USB Loader GX's usbstorage2.c (altered: port 0 only, a MEM2
// bounce buffer taken from the top of MEM2, and the device closed on shutdown):
//
//   Copyright (C) 2011 Dimok
//   Copyright (C) 2011 Rodries
//   Copyright (C) 2009 Kwiirk
//
//   This software is provided 'as-is', without any express or implied warranty. In no
//   event will the authors be held liable for any damages arising from the use of this
//   software.
//
//   Permission is granted to anyone to use this software for any purpose, including
//   commercial applications, and to alter it and redistribute it freely, subject to the
//   following restrictions:
//
//   1. The origin of this software must not be misrepresented; you must not claim that
//   you wrote the original software. If you use this software in a product, an
//   acknowledgment in the product documentation would be appreciated but is not required.
//
//   2. Altered source versions must be plainly marked as such, and must not be
//   misrepresented as being the original software.
//
//   3. This notice may not be removed or altered from any source distribution.
#include "usb.h"

#include <gccore.h>
#include <string.h>

#define UMS_BASE (('U' << 24) | ('M' << 16) | ('S' << 8))
#define UMS_INIT (UMS_BASE + 0x1)
#define UMS_GET_CAPACITY (UMS_BASE + 0x2)
#define UMS_READ_SECTORS (UMS_BASE + 0x3)
#define UMS_WRITE_SECTORS (UMS_BASE + 0x4)

#define MAX_SECTOR_SIZE 4096
#define MAX_SECTORS 64                                   // per request
#define BOUNCE_SIZE (MAX_SECTOR_SIZE * MAX_SECTORS)      // 256 KB
#define IN_MEM2(p) (((u32)(p) & 0x10000000) != 0)

// d2x and Hermes cIOS name the device /dev/usb2, Waninkoko's /dev/usb123
static char dev_usb2[] ATTRIBUTE_ALIGN(32) = "/dev/usb2";
static char dev_usb123[] ATTRIBUTE_ALIGN(32) = "/dev/usb123";

static s32 heap = -1, fd = -1;
static u32 sector_size = 512;
static u8 *bounce;  // the cIOS reads and writes MEM2 only

static s32 capacity(u32 *size) {
    if (fd < 0) return 0;
    u32 s = 0;
    s32 sectors = IOS_IoctlvFormat(heap, fd, UMS_GET_CAPACITY, ":i", &s);
    if (sectors > 0 && size) *size = s;
    return sectors > 0 ? sectors : 0;
}

static void close_dev(void) {
    if (fd >= 0) IOS_Close(fd);
    fd = -1;
}

static bool startup(void) {
    if (heap < 0) heap = iosCreateHeap(2048);
    if (heap < 0) return false;
    if (!bounce) {
        // taken off the top of MEM2 for good, as libogc does for its own IPC buffers
        u32 hi = ((u32)SYS_GetArena2Hi() - BOUNCE_SIZE) & ~31u;
        if (hi < (u32)SYS_GetArena2Lo()) return false;
        SYS_SetArena2Hi((void *)hi);
        bounce = (u8 *)hi;
    }
    if (fd < 0) fd = IOS_Open(dev_usb2, 0);
    if (fd < 0) fd = IOS_Open(dev_usb123, 0);
    if (fd < 0) return false;
    IOS_IoctlvFormat(heap, fd, UMS_INIT, ":");
    u32 size = 0;
    if (!capacity(&size) || size == 0 || size > MAX_SECTOR_SIZE || (size & (size - 1))) {
        close_dev();
        return false;
    }
    sector_size = size;
    return true;
}

static bool inserted(void) { return capacity(NULL) > 0; }

static bool transfer(int cmd, sec_t sector, sec_t count, u8 *buf) {
    if (fd < 0) return false;
    while (count > 0) {
        u32 n = count > MAX_SECTORS ? MAX_SECTORS : count, bytes = n * sector_size;
        int direct = IN_MEM2(buf) && !((u32)buf & 31);
        u8 *io = direct ? buf : bounce;
        if (cmd == UMS_WRITE_SECTORS && !direct) memcpy(bounce, buf, bytes);
        if (IOS_IoctlvFormat(heap, fd, cmd, "ii:d", sector, n, io, bytes) < 0) return false;
        if (cmd == UMS_READ_SECTORS && !direct) memcpy(buf, bounce, bytes);
        sector += n, count -= n, buf += bytes;
    }
    return true;
}

static bool read_sectors(sec_t sector, sec_t count, void *buf) {
    return transfer(UMS_READ_SECTORS, sector, count, buf);
}

static bool write_sectors(sec_t sector, sec_t count, const void *buf) {
    // the buffer is only read from: the ioctl's ":d" just passes it on
    return transfer(UMS_WRITE_SECTORS, sector, count, (u8 *)(uintptr_t)buf);
}

static bool clear_status(void) { return true; }

static bool shutdown(void) {
    close_dev();
    return true;
}

const DISC_INTERFACE usb_cios = {
    (('W' << 24) | ('U' << 16) | ('M' << 8) | 'S'),
    FEATURE_MEDIUM_CANREAD | FEATURE_MEDIUM_CANWRITE | FEATURE_WII_USB,
    startup,
    inserted,
    read_sectors,
    write_sectors,
    clear_status,
    shutdown,
};
