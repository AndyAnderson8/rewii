// ReWii Sync: installs the channel WADs ReWii put in the USB drive's wad/ folder.
//
// It shows a plan first (what is new, what changed, what is already on the Wii) and
// installs only after one press of A. Only ordinary channels are ever installed; system
// titles are refused (see wad.c). Nothing is removed in this version.
#include <dirent.h>
#include <fat.h>
#include <gccore.h>
#include <ogc/usbstorage.h>
#include <sdcard/wiisd_io.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <unistd.h>
#include <wiiuse/wpad.h>

#include "wad.h"

#define CIOS 249
#define MAX_WADS 200

static void *xfb = NULL;
static GXRModeObj *rmode = NULL;

static void video_init(void) {
    VIDEO_Init();
    rmode = VIDEO_GetPreferredMode(NULL);
    xfb = MEM_K0_TO_K1(SYS_AllocateFramebuffer(rmode));
    console_init(xfb, 20, 20, rmode->fbWidth, rmode->xfbHeight, rmode->fbWidth * VI_DISPLAY_PIX_SZ);
    VIDEO_Configure(rmode);
    VIDEO_SetNextFramebuffer(xfb);
    VIDEO_SetBlack(false);
    VIDEO_Flush();
    VIDEO_WaitVSync();
    if (rmode->viTVMode & VI_NON_INTERLACE) VIDEO_WaitVSync();
}

// Buttons pressed now, from any Wii Remote or GameCube controller.
enum { KEY_A = 1, KEY_B = 2, KEY_HOME = 4 };
static int keys_down(void) {
    WPAD_ScanPads();
    PAD_ScanPads();
    u32 w = 0;
    for (int i = 0; i < 4; i++) w |= WPAD_ButtonsDown(i);
    u16 p = 0;
    for (int i = 0; i < 4; i++) p |= PAD_ButtonsDown(i);
    int k = 0;
    if ((w & WPAD_BUTTON_A) || (p & PAD_BUTTON_A)) k |= KEY_A;
    if ((w & WPAD_BUTTON_B) || (p & PAD_BUTTON_B)) k |= KEY_B;
    if ((w & WPAD_BUTTON_HOME) || (p & PAD_BUTTON_START)) k |= KEY_HOME;
    return k;
}

static int wait_key(int mask) {
    for (;;) {
        int k = keys_down() & mask;
        if (k) return k;
        VIDEO_WaitVSync();
    }
}

static void finish(const char *msg) {
    if (msg) printf("\n%s\n", msg);
    printf("\nPress HOME to leave.\n");
    wait_key(KEY_HOME | KEY_B);
    exit(0);
}

// Dolphin answers on /dev/dolphin; a real Wii has no such device.
static int in_dolphin(void) {
    s32 fd = IOS_Open("/dev/dolphin", IPC_OPEN_NONE);
    if (fd < 0) return 0;
    IOS_Close(fd);
    return 1;
}

static int mount_usb(int tries_max) {
    // the drive can take a few seconds to answer after IOS is reloaded
    for (int tries = 0; tries < tries_max; tries++) {
        if (fatMountSimple("usb", &__io_usbstorage)) return 1;
        usleep(500 * 1000);
    }
    return 0;
}

static int has_wad_ext(const char *name) {
    size_t n = strlen(name);
    return n > 4 && strcasecmp(name + n - 4, ".wad") == 0 && name[0] != '.';
}

static wad_info wads[MAX_WADS];

static void progress(u64 done, u64 total) {
    int pct = total ? (int)(done * 100 / total) : 100;
    printf("\r    %3d%%", pct);
}

int main(int argc, char **argv) {
    // d2x cIOS first: installing channels ReWii made (signed by ReWii, not Nintendo)
    // needs its patched title installer. Reloading IOS resets the hardware, so it comes
    // before anything else is started.
    s32 ios_ok = IOS_ReloadIOS(CIOS);
    video_init();
    WPAD_Init();
    PAD_Init();
    printf("\n  ReWii Sync\n  ==========\n\n");
    int dolphin = in_dolphin();
    if (ios_ok < 0 || IOS_GetVersion() != CIOS) {
        // Dolphin has no cIOS, and its own IOS installs ReWii's channels without one
        if (!dolphin)
            finish("d2x cIOS isn't installed in slot 249. Install it as wii.hacks.guide shows, then try again.");
        printf("  Running in Dolphin, without cIOS.\n\n");
    }
    // The USB drive ReWii set up, or else the SD card (Dolphin has no USB drives)
    const char *wad_dir = "usb:/wad";
    if (!mount_usb(dolphin ? 1 : 20)) {
        if (!fatMountSimple("sd", &__io_wiisd))
            finish("The USB drive can't be read. Plug it into the port nearest the edge of the Wii.");
        wad_dir = "sd:/wad";
        printf("  No USB drive, so reading the SD card.\n\n");
    }

    DIR *dir = opendir(wad_dir);
    if (!dir) finish("There's no wad folder on the drive. Create channels in ReWii first.");
    int n = 0;
    struct dirent *e;
    while ((e = readdir(dir)) != NULL && n < MAX_WADS) {
        if (!has_wad_ext(e->d_name)) continue;
        char path[300];
        snprintf(path, sizeof(path), "%s/%s", wad_dir, e->d_name);
        wad_inspect(path, e->d_name, &wads[n++]);
    }
    closedir(dir);

    int todo = 0, same = 0, refused = 0;
    for (int i = 0; i < n; i++) {
        if (wads[i].state == WAD_NEW || wads[i].state == WAD_UPDATE) todo++;
        else if (wads[i].state == WAD_SAME) same++;
        else refused++;
    }
    for (int i = 0; i < n; i++) {
        char code[5];
        title_code(wads[i].title_id, code);
        switch (wads[i].state) {
            case WAD_NEW: printf("  Install  %s  %.50s\n", code, wads[i].name); break;
            case WAD_UPDATE: printf("  Update   %s  %.50s\n", code, wads[i].name); break;
            case WAD_REFUSED: printf("  Skip     %.50s: %s\n", wads[i].name, wads[i].why); break;
            default: break;
        }
    }
    printf("\n  %d to install, %d already on the Wii", todo, same);
    if (refused) printf(", %d skipped", refused);
    printf(".\n");
    if (todo == 0) finish("Everything is up to date.");

    printf("\n  Press A to install, HOME to leave without changes.\n");
    if (wait_key(KEY_A | KEY_HOME | KEY_B) != KEY_A) exit(0);

    int ok = 0, failed = 0;
    for (int i = 0; i < n; i++) {
        if (wads[i].state != WAD_NEW && wads[i].state != WAD_UPDATE) continue;
        char err[128];
        printf("\n  %.60s\n", wads[i].name);
        if (wad_install(&wads[i], progress, err, sizeof(err)) == 0) {
            printf("\r    done   \n");
            ok++;
        } else {
            printf("\r    failed: %s\n", err);
            failed++;
        }
    }
    printf("\n  %d installed", ok);
    if (failed) printf(", %d failed", failed);
    printf(".\n");
    finish(NULL);
    return 0;
}
