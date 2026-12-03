// ReWii Sync: installs the channel WADs ReWii put in the drive's wad/ folder.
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

// ReWii's colours
#define C_BG_TOP RGB(0x1a, 0x1d, 0x23)
#define C_BG_BOTTOM RGB(0x0e, 0x0f, 0x12)
#define C_CARD RGB(0x23, 0x27, 0x2e)
#define C_TRACK RGB(0x33, 0x38, 0x41)
#define C_TEXT RGB(0xec, 0xee, 0xf1)
#define C_MUTED RGB(0x93, 0x9a, 0xa5)
#define C_BLUE RGB(0x46, 0xa6, 0xf2)
#define C_OK RGB(0x5c, 0xc9, 0x7d)
#define C_WARN RGB(0xff, 0xb1, 0x47)
#define C_ERR RGB(0xf0, 0x6a, 0x84)
#define C_DARK RGB(0x14, 0x16, 0x1a)

#define MARGIN 44
#define LIST_Y 182
#define ROW_STEP 60
#define ROW_H 52
#define FADE 10  // frames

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
static int nrows, scroll, busy_pct;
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
static int footer_y(void) { return gfx_h - 34; }
static int visible_rows(void) { return (footer_y() - 30 - LIST_Y) / ROW_STEP; }

static void button_hint(int *x, int y, const char *key, const char *label) {
    if (strlen(key) == 1) {
        gfx_circle(*x + 12, y - 6, 12, C_TEXT);
        gfx_text(&font_bold, *x + 12 - gfx_text_width(&font_bold, key) / 2, y, key, C_DARK);
        *x += 32;
    } else {
        int w = gfx_text_width(&font_small_bold, key) + 18;
        gfx_round_rect(*x, y - 18, w, 24, 12, C_TEXT);
        gfx_text(&font_small_bold, *x + 9, y - 1, key, C_DARK);
        *x += w + 8;
    }
    *x += gfx_text(&font_body, *x, y, label, C_TEXT) + 30;
}

// background, header, and the buttons along the bottom ({"A", "Install", ...})
static void draw_frame(const char **hints) {
    gfx_gradient(0, gfx_h, C_BG_TOP, C_BG_BOTTOM);
    gfx_image(&logo, MARGIN, 34);
    gfx_text(&font_title, MARGIN + 68, 66, "ReWii Sync", C_TEXT);
    if (*source) gfx_text(&font_small, MARGIN + 69, 88, source, C_MUTED);
    gfx_rect(MARGIN, 112, gfx_w - 2 * MARGIN, 1, C_TRACK);
    int x = MARGIN, y = footer_y();
    for (int i = 0; hints && hints[i]; i += 2) button_hint(&x, y, hints[i], hints[i + 1]);
}

static void draw_row(int i, int y) {
    const wad_info *w = &wads[rows[i]];
    int x = MARGIN, cw = gfx_w - 2 * MARGIN;
    const char *status;
    u32 c;
    char detail[128], pct[16], code[5];
    title_code(w->title_id, code);
    switch (rstate[i]) {
        case ROW_BUSY:
            snprintf(pct, sizeof(pct), "%d%%", busy_pct < 0 ? 0 : busy_pct);
            status = pct, c = C_BLUE;
            break;
        case ROW_DONE: status = "Installed", c = C_OK; break;
        case ROW_FAILED: status = "Failed", c = C_ERR; break;
        default:
            if (w->state == WAD_NEW) status = "Install", c = C_BLUE;
            else if (w->state == WAD_UPDATE) status = "Update", c = C_WARN;
            else status = "Skip", c = C_MUTED;
    }
    if (rstate[i] == ROW_FAILED) snprintf(detail, sizeof(detail), "%s", rerr[i]);
    else if (w->state == WAD_REFUSED) snprintf(detail, sizeof(detail), "%s", w->why);
    else snprintf(detail, sizeof(detail), "%s · %s", code, w->state == WAD_NEW ? "New channel" : "Newer version");

    gfx_round_rect(x, y, cw, ROW_H, 10, C_CARD);
    gfx_round_rect(x + 12, y + 12, 4, ROW_H - 24, 2, c);
    int sw = gfx_text_width(&font_small_bold, status);
    gfx_text(&font_small_bold, x + cw - 18 - sw, y + 32, status, c);
    int tw = cw - 34 - sw - 30;
    gfx_text_fit(&font_name, x + 30, y + 23, shown[rows[i]], tw, C_TEXT);
    gfx_text_fit(&font_small, x + 30, y + 42, detail, tw, rstate[i] == ROW_FAILED ? C_ERR : C_MUTED);
    if (rstate[i] == ROW_BUSY) {
        int bx = x + 30, bw = cw - 48;
        gfx_round_rect(bx, y + ROW_H - 6, bw, 3, 1, C_TRACK);
        if (busy_pct > 0) gfx_round_rect(bx, y + ROW_H - 6, bw * busy_pct / 100, 3, 1, C_BLUE);
    }
}

// fade: cross-fade in (a new screen) or not (a change on the same screen)
static void draw_plan(const char *heading, const char *sub, u32 sub_color, const char **hints, int fade) {
    draw_frame(hints);
    gfx_text(&font_heading, MARGIN, 146, heading, C_TEXT);
    if (sub) gfx_text(&font_small, MARGIN, 168, sub, sub_color);
    int vis = visible_rows();
    for (int i = 0; i < vis && scroll + i < nrows; i++) draw_row(scroll + i, LIST_Y + i * ROW_STEP);
    if (nrows > vis) {
        char more[80];
        snprintf(more, sizeof(more), "%d-%d of %d  ·  scroll with up and down", scroll + 1,
                 scroll + vis < nrows ? scroll + vis : nrows, nrows);
        gfx_text(&font_small, gfx_w - MARGIN - gfx_text_width(&font_small, more), 168, more, C_MUTED);
    }
    if (fade) gfx_present_fade(FADE);
    else gfx_present();
}

typedef enum { ICON_WAIT, ICON_OK, ICON_ERR } icon_kind;

// a message in the middle of the screen, under an icon
static void draw_message(icon_kind icon, int frame, const char *title, const char *body, const char **hints,
                         int fade) {
    draw_frame(hints);
    int cx = gfx_w / 2, cy = 196;
    if (icon == ICON_WAIT) {
        gfx_arc(cx, cy, 26, 5, 0, 360, C_TRACK);
        gfx_arc(cx, cy, 26, 5, frame * 6 % 360, 100, C_BLUE);
    } else {
        u32 c = icon == ICON_OK ? C_OK : C_ERR;
        gfx_circle(cx, cy, 26, c);
        if (icon == ICON_OK) {
            gfx_line(cx - 11, cy + 1, cx - 3, cy + 9, 5, C_DARK);
            gfx_line(cx - 3, cy + 9, cx + 12, cy - 8, 5, C_DARK);
        } else {
            gfx_round_rect(cx - 3, cy - 15, 6, 19, 3, C_DARK);
            gfx_circle(cx, cy + 11, 3, C_DARK);
        }
    }
    gfx_text(&font_heading, cx - gfx_text_width(&font_heading, title) / 2, 262, title, C_TEXT);
    gfx_text_wrap(&font_body, cx, 292, body, gfx_w - 2 * MARGIN - 80, 25, C_MUTED, 1);
    if (fade) gfx_present_fade(FADE);
    else gfx_present();
}

static const char *HINTS_LEAVE[] = {"HOME", "Leave", NULL};

static void fail(const char *title, const char *body) {
    draw_message(ICON_ERR, 0, title, body, HINTS_LEAVE, 1);
    wait_key(KEY_HOME | KEY_B);
    exit(0);
}

// ------------------------------------------------------------------ drives
// The drive can take a few seconds to answer after IOS is reloaded; spin while waiting.
static int mount_usb(void) {
    for (int frame = 0; frame < 6 * 60; frame++) {
        if (frame % 30 == 0 && fatMountSimple("usb", &__io_usbstorage)) return 1;
        draw_message(ICON_WAIT, frame, "Looking for the USB drive", "This can take a few seconds.", NULL, frame == 0);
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
    draw_plan("Installing", plan_sub, C_MUTED, NULL, 0);
}

int main(int argc, char **argv) {
    // d2x cIOS first: installing channels ReWii made (signed by ReWii, not Nintendo)
    // needs its patched title installer. Reloading IOS resets the hardware, so it comes
    // before anything else is started.
    s32 ios_ok = IOS_ReloadIOS(CIOS);
    int can_install = ios_ok >= 0 && IOS_GetVersion() == CIOS;
    gfx_init();
    WPAD_Init();
    PAD_Init();

    // the USB drive ReWii set up, or else the SD card
    const char *wad_dir = "usb:/wad";
    source = "USB drive";
    if (!mount_usb()) {
        if (!fatMountSimple("sd", &__io_wiisd))
            fail("The USB drive can't be read",
                 "Plug it into the USB port nearest the edge of the Wii, then open Sync again.");
        wad_dir = "sd:/wad";
        source = "SD card";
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
        draw_message(ICON_OK, 0, "Everything is up to date",
                     n ? "Every channel in the wad folder is already on the Wii."
                       : "The wad folder is empty. Create channels in ReWii first.",
                     HINTS_LEAVE, 1);
        wait_key(KEY_HOME | KEY_B);
        exit(0);
    }

    char sub[96] = "";
    u32 sub_color = C_MUTED;
    if (todo && !can_install) {
        snprintf(sub, sizeof(sub), "Installing needs d2x cIOS in slot 249. Install it as wii.hacks.guide shows.");
        sub_color = C_WARN;
    } else {
        int o = 0;
        if (same) o += snprintf(sub + o, sizeof(sub) - o, "%d already on the Wii", same);
        if (refused) snprintf(sub + o, sizeof(sub) - o, "%s%d skipped", o ? "  ·  " : "", refused);
    }
    char heading[48];
    if (todo == 1) snprintf(heading, sizeof(heading), "1 channel to install");
    else snprintf(heading, sizeof(heading), "%d channels to install", todo);
    static const char *HINTS_PLAN[] = {"A", "Install", "B", "Leave without changes", NULL};
    static const char *HINTS_NONE[] = {"B", "Leave", NULL};
    for (int first = 1;; first = 0) {
        draw_plan(heading, sub[0] ? sub : NULL, sub_color, todo && can_install ? HINTS_PLAN : HINTS_NONE, first);
        int k = wait_key(KEY_A | KEY_B | KEY_HOME | KEY_UP | KEY_DOWN);
        if ((k & KEY_UP) && scroll > 0) scroll--;
        else if ((k & KEY_DOWN) && scroll + visible_rows() < nrows) scroll++;
        else if ((k & KEY_A) && todo && can_install) break;
        else if (k & (KEY_B | KEY_HOME)) exit(0);
    }

    int ok = 0, failed = 0;
    for (int i = 0; i < nrows; i++) {
        const wad_info *w = &wads[rows[i]];
        if (w->state != WAD_NEW && w->state != WAD_UPDATE) continue;
        snprintf(plan_sub, sizeof(plan_sub), "%d of %d  ·  leave the Wii on", ok + failed + 1, todo);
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
    for (int first = 1;; first = 0) {
        draw_plan(done, failed ? NULL : "They're on the Wii Menu now.", C_MUTED, HINTS_LEAVE, first);
        int k = wait_key(KEY_B | KEY_HOME | KEY_UP | KEY_DOWN);
        if ((k & KEY_UP) && scroll > 0) scroll--;
        else if ((k & KEY_DOWN) && scroll + visible_rows() < nrows) scroll++;
        else if (k & (KEY_B | KEY_HOME)) break;
    }
    return 0;
}
