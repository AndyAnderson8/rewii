// ReWii Sync: installs the channel WADs ReWii put in the USB drive's wad/ folder.
//
// It shows a plan first (what is new, what changed, what is already on the Wii) and
// installs only after one press of A. Only ordinary channels are ever installed; system
// titles are refused (see wad.c). Nothing is removed in this version.
#include <ctype.h>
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

#include "assets.h"
#include "gfx.h"
#include "wad.h"

#define CIOS 249
#define MAX_WADS 200

// ReWii's colours (Textual's dark theme)
#define C_BG RGB(0x12, 0x12, 0x12)
#define C_SURFACE RGB(0x1e, 0x1e, 0x1e)
#define C_ROW RGB(0x26, 0x26, 0x26)
#define C_TEXT RGB(0xe0, 0xe0, 0xe0)
#define C_MUTED RGB(0x8a, 0x8a, 0x8a)
#define C_LOGO RGB(0x46, 0xa6, 0xf2)
#define C_OK RGB(0x4e, 0xbf, 0x71)
#define C_WARN RGB(0xff, 0xa6, 0x2b)
#define C_ERR RGB(0xd2, 0x4d, 0x6b)
#define C_DARK RGB(0x12, 0x12, 0x12)

// ------------------------------------------------------------------ input
// Buttons pressed now, from any Wii Remote or GameCube controller.
enum { KEY_A = 1, KEY_B = 2, KEY_HOME = 4, KEY_UP = 8, KEY_DOWN = 16 };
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
    if ((w & WPAD_BUTTON_UP) || (p & PAD_BUTTON_UP)) k |= KEY_UP;
    if ((w & WPAD_BUTTON_DOWN) || (p & PAD_BUTTON_DOWN)) k |= KEY_DOWN;
    return k;
}

static int wait_key(int mask) {
    for (;;) {
        int k = keys_down() & mask;
        if (k) return k;
        VIDEO_WaitVSync();
    }
}

// ------------------------------------------------------------------ the plan
typedef enum { ROW_TODO, ROW_BUSY, ROW_DONE, ROW_FAILED } row_state;

static wad_info wads[MAX_WADS];
static char shown[MAX_WADS][64];  // the name on screen ("Mario Kart Wii")
static row_state rstate[MAX_WADS];
static char rerr[MAX_WADS][96];
static int rows[MAX_WADS];  // indexes into wads[] of the rows the plan shows
static int nrows, scroll;
static int busy_pct;
static const char *source = "";

// "Mario Kart Wii - UMCE - RMCE01.wad" (how ReWii names channels) -> "Mario Kart Wii"
static void display_name(const char *file, char *out, size_t n) {
    snprintf(out, n, "%s", file);
    size_t len = strlen(out);
    if (len > 4 && strcasecmp(out + len - 4, ".wad") == 0) out[len -= 4] = 0;
    char *a = strstr(out, " - ");
    if (!a) return;
    char *b = strstr(a + 3, " - ");
    if (b && b - (a + 3) == 4 && strlen(b + 3) == 6) {
        for (char *c = a + 3; c < b; c++)
            if (!isalnum((unsigned char)*c)) return;
        *a = 0;
    }
}

// ------------------------------------------------------------------ drawing
#define MARGIN 40
#define ROW_H 36

static int panel_y(void) { return 104; }
static int panel_h(void) { return gfx_h - 104 - 64; }
static int visible_rows(void) { return (panel_h() - 56) / ROW_H; }

static void button_hint(int *x, int y, const char *key, const char *label) {
    if (strlen(key) == 1) {
        gfx_circle(*x + 11, y - 6, 11, C_TEXT);
        gfx_text(&font_bold, *x + 11 - gfx_text_width(&font_bold, key) / 2, y, key, C_DARK);
        *x += 28;
    } else {
        int w = gfx_text_width(&font_small, key) + 16;
        gfx_round_rect(*x, y - 17, w, 22, 11, C_TEXT);
        gfx_text(&font_small, *x + 8, y - 1, key, C_DARK);
        *x += w + 6;
    }
    *x += gfx_text(&font_body, *x, y, label, C_TEXT) + 26;
}

// background, header and the buttons along the bottom ("A Install", ...)
static void draw_frame(const char **hints) {
    gfx_clear(C_BG);
    gfx_image(&logo, MARGIN, 32);
    gfx_text(&font_title, MARGIN + 66, 62, "ReWii Sync", C_TEXT);
    gfx_text(&font_small, MARGIN + 67, 84, "Adds your ReWii channels to the Wii Menu", C_MUTED);
    if (*source) {
        int w = gfx_text_width(&font_small, source) + 24;
        int x = gfx_w - MARGIN - w;
        gfx_round_rect(x, 46, w, 26, 13, C_ROW);
        gfx_text(&font_small, x + 12, 64, source, C_LOGO);
    }
    int x = MARGIN + 4, y = gfx_h - 30;
    for (int i = 0; hints && hints[i]; i += 2) button_hint(&x, y, hints[i], hints[i + 1]);
}

static void tag(int x, int y, const char *s, u32 color) {
    int w = 92;
    gfx_round_rect(x, y, w, 24, 12, color);
    gfx_text(&font_small, x + (w - gfx_text_width(&font_small, s)) / 2, y + 17, s, C_DARK);
}

static void draw_row(int i, int y) {
    const wad_info *w = &wads[rows[i]];
    int x = MARGIN + 14, right = gfx_w - MARGIN - 14;
    gfx_round_rect(MARGIN + 6, y, gfx_w - 2 * MARGIN - 12, ROW_H - 4, 8, C_ROW);
    int ty = y + 4, base = y + 22;
    const char *t;
    u32 c;
    switch (rstate[i]) {
        case ROW_BUSY: t = "Installing"; c = C_LOGO; break;
        case ROW_DONE: t = "Installed"; c = C_OK; break;
        case ROW_FAILED: t = "Failed"; c = C_ERR; break;
        default:
            if (w->state == WAD_NEW) t = "Install", c = C_LOGO;
            else if (w->state == WAD_UPDATE) t = "Update", c = C_WARN;
            else t = "Skip", c = C_MUTED;
    }
    tag(x, ty, t, c);
    x += 106;
    // right-hand side: the channel's code, or why it was skipped or failed
    char code[5];
    title_code(w->title_id, code);
    const char *note = rstate[i] == ROW_FAILED ? rerr[i] : w->state == WAD_REFUSED ? w->why : code;
    u32 nc = rstate[i] == ROW_FAILED ? C_ERR : C_MUTED;
    int nw = gfx_text_width(&font_small, note);
    if (nw > 220) nw = 220;
    gfx_text_fit(&font_small, right - nw, base, note, 220, nc);
    gfx_text_fit(&font_body, x, base, shown[rows[i]], right - nw - 16 - x, C_TEXT);
    if (rstate[i] == ROW_BUSY && busy_pct >= 0) {
        int bw = right - nw - 16 - x;
        gfx_rect(x, y + ROW_H - 9, bw, 3, C_SURFACE);
        gfx_rect(x, y + ROW_H - 9, bw * busy_pct / 100, 3, C_LOGO);
    }
}

static void draw_plan(const char *heading, const char *sub, const char **hints) {
    draw_frame(hints);
    int py = panel_y(), ph = panel_h();
    gfx_round_rect(MARGIN, py, gfx_w - 2 * MARGIN, ph, 12, C_SURFACE);
    int hx = MARGIN + 18;
    hx += gfx_text(&font_bold, hx, py + 32, heading, C_TEXT);
    if (sub) gfx_text(&font_body, hx + 10, py + 32, sub, C_MUTED);
    int vis = visible_rows();
    for (int i = 0; i < vis && scroll + i < nrows; i++) draw_row(scroll + i, py + 48 + i * ROW_H);
    if (nrows > vis) {
        char more[48];
        snprintf(more, sizeof(more), "%d-%d of %d", scroll + 1, scroll + vis < nrows ? scroll + vis : nrows, nrows);
        gfx_text(&font_small, gfx_w - MARGIN - 18 - gfx_text_width(&font_small, more), py + 32, more, C_MUTED);
    }
    gfx_present();
}

// a card with a coloured edge: problems, and the end of the run
static void draw_message(const char *title, const char *body, u32 accent, const char **hints) {
    draw_frame(hints);
    int py = panel_y(), w = gfx_w - 2 * MARGIN;
    gfx_round_rect(MARGIN, py, w, 150, 12, C_SURFACE);
    gfx_round_rect(MARGIN, py, 8, 150, 4, accent);
    gfx_text(&font_bold, MARGIN + 28, py + 38, title, C_TEXT);
    gfx_text_wrap(&font_body, MARGIN + 28, py + 70, body, w - 56, 24, C_MUTED);
    gfx_present();
}

static const char *HINTS_LEAVE[] = {"HOME", "Leave", NULL};

static void fail(const char *title, const char *body) {
    draw_message(title, body, C_ERR, HINTS_LEAVE);
    wait_key(KEY_HOME | KEY_B);
    exit(0);
}

// ------------------------------------------------------------------ drives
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

static char plan_sub[96];

static void progress(u64 done, u64 total) {
    int pct = total ? (int)(done * 100 / total) : 100;
    if (pct == busy_pct) return;
    busy_pct = pct;
    draw_plan("Installing", plan_sub, NULL);
}

int main(int argc, char **argv) {
    // d2x cIOS first: installing channels ReWii made (signed by ReWii, not Nintendo)
    // needs its patched title installer. Reloading IOS resets the hardware, so it comes
    // before anything else is started.
    s32 ios_ok = IOS_ReloadIOS(CIOS);
    gfx_init();
    WPAD_Init();
    PAD_Init();
    int dolphin = in_dolphin();
    // Dolphin has no cIOS, and its own IOS reads ReWii's channels without one
    if ((ios_ok < 0 || IOS_GetVersion() != CIOS) && !dolphin)
        fail("d2x cIOS is missing",
             "Sync needs d2x cIOS in slot 249 to install ReWii's channels. Install it as "
             "wii.hacks.guide shows, then open Sync again.");
    draw_message("Looking for the USB drive", "This can take a few seconds.", C_LOGO, NULL);

    // The USB drive ReWii set up, or else the SD card (Dolphin has no USB drives)
    const char *wad_dir = "usb:/wad";
    source = "USB drive";
    if (!mount_usb(dolphin ? 1 : 20)) {
        if (!fatMountSimple("sd", &__io_wiisd))
            fail("The USB drive can't be read",
                 "Plug it into the USB port nearest the edge of the Wii, then open Sync again.");
        wad_dir = "sd:/wad";
        source = dolphin ? "Dolphin, SD card" : "SD card";
    }

    DIR *dir = opendir(wad_dir);
    if (!dir) fail("There's no wad folder", "Create channels in ReWii first. They go in the wad folder on the drive.");
    int n = 0;
    struct dirent *e;
    while ((e = readdir(dir)) != NULL && n < MAX_WADS) {
        if (!has_wad_ext(e->d_name)) continue;
        char path[300];
        snprintf(path, sizeof(path), "%s/%s", wad_dir, e->d_name);
        wad_inspect(path, e->d_name, &wads[n]);
        display_name(e->d_name, shown[n], sizeof(shown[n]));
        n++;
    }
    closedir(dir);

    // installs and updates first, then what is skipped; what's already there isn't listed
    int todo = 0, same = 0, refused = 0;
    for (int pass = 0; pass < 2; pass++)
        for (int i = 0; i < n; i++) {
            int t = wads[i].state == WAD_NEW || wads[i].state == WAD_UPDATE;
            if ((pass == 0 && t) || (pass == 1 && wads[i].state == WAD_REFUSED)) rows[nrows++] = i;
        }
    for (int i = 0; i < n; i++) {
        if (wads[i].state == WAD_NEW || wads[i].state == WAD_UPDATE) todo++;
        else if (wads[i].state == WAD_SAME) same++;
        else refused++;
    }

    if (todo == 0 && refused == 0) {
        draw_message("Everything is up to date",
                     n ? "Every channel in the wad folder is already on the Wii."
                       : "The wad folder is empty. Create channels in ReWii first.",
                     C_OK, HINTS_LEAVE);
        wait_key(KEY_HOME | KEY_B);
        exit(0);
    }

    char sub[96] = "";
    int o = 0;
    if (same) o += snprintf(sub + o, sizeof(sub) - o, "%d already on the Wii", same);
    if (refused) snprintf(sub + o, sizeof(sub) - o, "%s%d skipped", o ? ", " : "", refused);
    char heading[48];
    if (todo == 1) snprintf(heading, sizeof(heading), "1 channel to install");
    else snprintf(heading, sizeof(heading), "%d channels to install", todo);
    static const char *HINTS_PLAN[] = {"A", "Install", "B", "Leave without changes", NULL};
    static const char *HINTS_NONE[] = {"B", "Leave", NULL};
    for (;;) {
        draw_plan(heading, sub[0] ? sub : NULL, todo ? HINTS_PLAN : HINTS_NONE);
        int k = wait_key(KEY_A | KEY_B | KEY_HOME | KEY_UP | KEY_DOWN);
        if ((k & KEY_UP) && scroll > 0) scroll--;
        else if ((k & KEY_DOWN) && scroll + visible_rows() < nrows) scroll++;
        else if ((k & KEY_A) && todo) break;
        else if (k & (KEY_B | KEY_HOME)) exit(0);
    }

    int ok = 0, failed = 0;
    for (int i = 0; i < nrows; i++) {
        const wad_info *w = &wads[rows[i]];
        if (w->state != WAD_NEW && w->state != WAD_UPDATE) continue;
        snprintf(plan_sub, sizeof(plan_sub), "%d of %d. Leave the Wii on.", ok + failed + 1, todo);
        // keep the row being installed on screen
        if (i >= scroll + visible_rows()) scroll = i - visible_rows() + 1;
        rstate[i] = ROW_BUSY;
        busy_pct = -1;
        progress(0, 1);
        if (wad_install(w, progress, rerr[i], sizeof(rerr[i])) == 0) {
            rstate[i] = ROW_DONE;
            ok++;
        } else {
            rstate[i] = ROW_FAILED;
            failed++;
        }
    }
    char done[64];
    if (failed) snprintf(done, sizeof(done), "%d installed, %d failed", ok, failed);
    else if (ok == 1) snprintf(done, sizeof(done), "1 channel installed");
    else snprintf(done, sizeof(done), "%d channels installed", ok);
    scroll = 0;
    for (;;) {
        draw_plan(done, failed ? NULL : "They're on the Wii Menu now.", HINTS_LEAVE);
        int k = wait_key(KEY_B | KEY_HOME | KEY_UP | KEY_DOWN);
        if ((k & KEY_UP) && scroll > 0) scroll--;
        else if ((k & KEY_DOWN) && scroll + visible_rows() < nrows) scroll++;
        else if (k & (KEY_B | KEY_HOME)) break;
    }
    return 0;
}
