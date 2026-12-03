// ReWii Sync: the parts of ReWii that need the Wii itself.
//
// Channels: every channel on the drive (the WADs ReWii put in wad/) and on the Wii, to
// install, update or remove. Only ordinary channels are ever installed or removed; system
// titles are refused (wad.c) and the Homebrew Channel and Sync are never removed
// (titles.c).
// Wii: region, Wii Menu version, cIOS and free space, also saved on the drive
// (rewii/wii.json) whenever they change, so ReWii can show what's on the Wii.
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
#include <ogc/lwp_watchdog.h>

#include "titles.h"
#include "ui.h"
#include "wad.h"
#include "wiiinfo.h"

#define CIOS 249
#define MAX_ITEMS 300
#define ROW_H 24

// ------------------------------------------------------------------ what's on the drive and the Wii
enum { G_WII, G_GC, G_VC, G_WIIWARE, G_HOMEBREW, G_OTHER, G_COUNT };
static const char *GROUP_NAMES[G_COUNT] = {"Wii games",  "GameCube games", "Virtual Console",
                                           "WiiWare",    "Homebrew",       "Other channels"};

typedef struct {
    u64 tid;
    char name[64];
    int group;
    int wad;     // index into wads[], or -1 if it isn't on the drive
    int on_wii;  // installed
    u32 blocks;
    u32 wii_blocks;  // what the installed copy takes
    int checked;
} item;

static wad_info wads[MAX_ITEMS];
static int nwads;
static wii_title wii[MAX_ITEMS];
static int nwii;
static item items[MAX_ITEMS];
static int nitems;

// the table: a group's header row (item -1), then its channels
typedef struct {
    int group, item;
} trow;
static trow trows[MAX_ITEMS + G_COUNT];
static int ntrows, scroll;

static int can_install, have_wad_dir;
static const char *source = "";
static const char *wad_dir = "usb:/wad";
static const char *drive_root = "usb:";
enum { S_CHANNELS, S_WII };
static const char *SECTIONS[] = {"Channels", "Wii", NULL};
static int section;
static wii_info info;
static char record_err[96];  // why rewii/wii.json couldn't be written, or ""

static int installable(const item *it) {
    return it->wad >= 0 && (wads[it->wad].state == WAD_NEW || wads[it->wad].state == WAD_UPDATE);
}
static int removable(const item *it) { return it->on_wii && !title_protected(it->tid); }
static int checkable(const item *it) { return installable(it) || removable(it); }

// "Mario Kart Wii - UMCE - RMCE01.wad" (how ReWii names channels) -> "Mario Kart Wii".
// Returns 1 if the name was in ReWii's form.
static int display_name(const char *file, char *out, size_t n) {
    snprintf(out, n, "%s", file);
    size_t len = strlen(out);
    if (len > 4 && strcasecmp(out + len - 4, ".wad") == 0) out[len -= 4] = 0;
    char *a = strstr(out, " - ");
    if (!a) return 0;
    char *b = strstr(a + 3, " - ");
    if (!b || b - (a + 3) != 4 || strlen(b + 3) != 6) return 0;
    for (char *c = a + 3; c < b; c++)
        if (!isalnum((unsigned char)*c)) return 0;
    *a = 0;
    return 1;
}

static int group_of(u64 tid, int made_by_rewii) {
    char code[5];
    title_code(tid, code);
    if ((u32)(tid >> 32) != TITLE_TYPE_CHANNEL) return G_OTHER;
    if (title_protected(tid)) return G_HOMEBREW;
    if (made_by_rewii && strchr("UVYZ", code[0])) return G_WII;
    if (made_by_rewii && strchr("GKOT", code[0])) return G_GC;
    if (code[0] == 'W') return G_WIIWARE;
    if (strchr("CEFJLMNPQ", code[0])) return G_VC;
    return G_OTHER;
}

static int by_group_then_name(const void *a, const void *b) {
    const item *x = a, *y = b;
    if (x->group != y->group) return x->group - y->group;
    return strcasecmp(x->name, y->name);
}

// Reads the drive's wad folder and the Wii's channels again, and rebuilds the table.
static void scan(void) {
    nwads = nitems = ntrows = 0;
    static char names[MAX_ITEMS][64];
    static int rewii_named[MAX_ITEMS];
    DIR *dir = opendir(wad_dir);
    have_wad_dir = dir != NULL;
    struct dirent *e;
    while (dir && (e = readdir(dir)) != NULL && nwads < MAX_ITEMS) {
        size_t n = strlen(e->d_name);
        if (n < 5 || e->d_name[0] == '.' || strcasecmp(e->d_name + n - 4, ".wad")) continue;
        char path[300];
        snprintf(path, sizeof(path), "%s/%s", wad_dir, e->d_name);
        wad_inspect(path, e->d_name, &wads[nwads]);
        rewii_named[nwads] = display_name(e->d_name, names[nwads], sizeof(names[nwads]));
        nwads++;
    }
    if (dir) closedir(dir);
    nwii = titles_installed(wii, MAX_ITEMS);

    for (int i = 0; i < nwads && nitems < MAX_ITEMS; i++) {
        int dup = 0;
        for (int j = 0; j < nitems; j++) dup |= wads[i].title_id && items[j].tid == wads[i].title_id;
        if (dup) continue;
        item *it = &items[nitems++];
        memset(it, 0, sizeof(*it));
        it->tid = wads[i].title_id;
        it->wad = i;
        it->blocks = wads[i].blocks;
        it->group = wads[i].state == WAD_REFUSED ? G_OTHER : group_of(it->tid, rewii_named[i]);
        snprintf(it->name, sizeof(it->name), "%.63s", names[i]);
    }
    for (int i = 0; i < nwii; i++) {
        item *it = NULL;
        for (int j = 0; j < nitems; j++)
            if (items[j].tid == wii[i].title_id) it = &items[j];
        if (!it) {
            if (nitems >= MAX_ITEMS) break;
            it = &items[nitems++];
            memset(it, 0, sizeof(*it));
            it->tid = wii[i].title_id;
            it->wad = -1;
            it->blocks = wii[i].blocks;
            it->group = group_of(it->tid, 0);
            title_code(it->tid, it->name);
        }
        it->on_wii = 1;
        it->wii_blocks = wii[i].blocks;
        if (wii[i].name[0]) snprintf(it->name, sizeof(it->name), "%s", wii[i].name);
    }
    qsort(items, nitems, sizeof(item), by_group_then_name);
    for (int i = 0; i < nitems; i++) {
        if (i == 0 || items[i].group != items[i - 1].group) trows[ntrows++] = (trow){items[i].group, -1};
        trows[ntrows++] = (trow){items[i].group, i};
    }
    if (scroll > ntrows) scroll = 0;
}

// Everything again, after a change: the channels, the Wii's details, and the record of
// them on the drive.
static void refresh(void) {
    scan();
    wii_info_read(&info);
    record_err[0] = 0;
    wii_record_write(drive_root, &info, wii, nwii, record_err, sizeof(record_err));
}

// "1,234"
static void thousands(char *out, size_t n, int v) {
    if (v >= 1000) snprintf(out, n, "%d,%03d", v / 1000, v % 1000);
    else snprintf(out, n, "%d", v);
}

static void counts(int *n_install, int *n_remove, int *n_checkable, int *n_checked) {
    *n_install = *n_remove = *n_checkable = *n_checked = 0;
    for (int i = 0; i < nitems; i++) {
        if (checkable(&items[i])) ++*n_checkable;
        if (!items[i].checked) continue;
        ++*n_checked;
        if (installable(&items[i])) ++*n_install;
        if (removable(&items[i])) ++*n_remove;
    }
}

static void check_all(int on) {
    for (int i = 0; i < nitems; i++) items[i].checked = on && checkable(&items[i]);
}

// ------------------------------------------------------------------ the Channels page
enum { B_INSTALL, B_REMOVE, B_ALL, B_OK = 100, B_CANCEL, B_CONFIRM };

static int x0(void) { return SIDE_W + 22; }
static int x1(void) { return gfx_w - 22; }
static int table_y(void) { return BAR_H + 108; }
static int visible_rows(void) { return (gfx_h - FOOT_H - 34 - (table_y() + ROW_H)) / ROW_H; }

static const char *HINTS[] = {"A", "Check", "+", "Check all", "HOME", "Leave", NULL};

static void draw_row(int r, int y) {
    const trow *t = &trows[r];
    int xa = x0(), xb = x1(), w = xb - xa;
    int f = ui_focused(W_ROW, r);
    int c_size = xb - 8, c_wii = c_size - 70 - 92, c_id = c_wii - 52, c_title = xa + 32;
    ui_add(W_ROW, r, xa, y, w, ROW_H);
    if (t->item < 0) {
        int n = 0, on = 0, any = 0;
        for (int i = 0; i < nitems; i++)
            if (items[i].group == t->group) {
                n++;
                if (checkable(&items[i])) any++, on += items[i].checked;
            }
        gfx_rect(xa, y, w, ROW_H, f ? C_BLUE : C_HEAD);
        ui_checkbox(xa + 9, y + 5, any && on == any, any, f ? C_ON_BLUE : C_BLUE);
        char label[64];
        snprintf(label, sizeof(label), "%s (%d)", GROUP_NAMES[t->group], n);
        gfx_text(&font_small_bold, c_title, y + 17, label, f ? C_ON_BLUE : C_MUTED);
        return;
    }
    const item *it = &items[t->item];
    gfx_rect(xa, y, w, ROW_H, f ? C_BLUE : (r % 2 ? C_ROW_A : C_ROW_B));
    u32 text = f ? C_ON_BLUE : C_TEXT;
    ui_checkbox(xa + 9, y + 5, it->checked, checkable(it), f ? RGB(0x00, 0x50, 0x96) : C_BLUE);
    gfx_text_fit(&font_small, c_title, y + 17, it->name, c_id - c_title - 10, text);
    char code[5];
    title_code(it->tid, code);
    if (it->tid) gfx_text(&font_small, c_id, y + 17, code, text);
    const char *on;
    u32 oc;
    if (it->on_wii && it->wad >= 0 && wads[it->wad].state == WAD_UPDATE) on = "Older", oc = C_ORANGE;
    else if (it->on_wii) on = "Installed", oc = C_GREEN;
    else if (it->wad >= 0 && wads[it->wad].state == WAD_REFUSED) on = "Can't install", oc = C_MUTED;
    else on = "Not installed", oc = C_MUTED;
    gfx_text(&font_small, c_wii, y + 17, on, f ? C_ON_BLUE : oc);
    if (it->blocks) {
        char size[24];
        snprintf(size, sizeof(size), it->blocks == 1 ? "1 block" : "%u blocks", (unsigned)it->blocks);
        gfx_text(&font_small, c_size - gfx_text_width(&font_small, size), y + 17, size, text);
    }
}

static void draw_wii_page(void);

static void draw_page(void) {
    static const char *WII_HINTS[] = {"A", "Open", "HOME", "Leave", NULL};
    ui_begin();
    ui_frame(source, SECTIONS, section, section == S_CHANNELS ? HINTS : WII_HINTS);
    if (section == S_WII) {
        draw_wii_page();
        return;
    }
    int xa = x0(), xb = x1(), w = xb - xa;
    int n_install, n_remove, n_checkable, n_checked;
    counts(&n_install, &n_remove, &n_checkable, &n_checked);

    gfx_text(&font_bold, xa, BAR_H + 30, "Channels", C_ORANGE);
    if (!can_install)
        gfx_text_fit(&font_small, xa, BAR_H + 52, "Installing needs d2x cIOS. wii.hacks.guide shows how to add it.",
                     w, C_ORANGE);
    else
        gfx_text_fit(&font_small, xa, BAR_H + 52, "Channels on the drive and on the Wii. Check them to install or remove them.",
                     w, C_MUTED);
    int bx = xa, by = BAR_H + 66;
    bx += ui_button(B_INSTALL, bx, by, "Install", n_install && can_install) + 8;
    bx += ui_button(B_REMOVE, bx, by, "Remove from Wii", n_remove) + 8;
    ui_button(B_ALL, bx, by, n_checkable && n_checked == n_checkable ? "Uncheck all" : "Check all", n_checkable);

    // table: header, rows, and the rest of its background
    int ty = table_y(), bottom = ty + ROW_H + visible_rows() * ROW_H;
    int c_size = xb - 8, c_wii = c_size - 70 - 92, c_id = c_wii - 52;
    gfx_rect(xa, ty, w, ROW_H, C_HEAD);
    gfx_text(&font_small_bold, xa + 32, ty + 17, "Title", C_TEXT);
    gfx_text(&font_small_bold, c_id, ty + 17, "ID", C_TEXT);
    gfx_text(&font_small_bold, c_wii, ty + 17, "On the Wii", C_TEXT);
    gfx_text(&font_small_bold, c_size - gfx_text_width(&font_small_bold, "Size"), ty + 17, "Size", C_TEXT);
    gfx_rect(xa, ty + ROW_H, w, bottom - ty - ROW_H, C_ROW_A);
    for (int i = 0; i < visible_rows() && scroll + i < ntrows; i++) draw_row(scroll + i, ty + ROW_H + i * ROW_H);
    if (ntrows == 0) {
        const char *empty = have_wad_dir ? "No channels on the drive or the Wii yet."
                                         : "There's no wad folder on the drive. Create channels in ReWii first.";
        gfx_text_wrap(&font_small, xa + w / 2, ty + 70, empty, w - 40, 20, C_MUTED, 1);
    }
    if (ntrows > visible_rows()) {  // scrollbar
        int track = bottom - ty - ROW_H, th = track * visible_rows() / ntrows;
        int tpos = ty + ROW_H + (track - th) * scroll / (ntrows - visible_rows());
        gfx_rect(xb - 3, tpos, 3, th, C_MUTED);
    }

    // status line
    int on_drive = 0, on_wii = 0;
    for (int i = 0; i < nitems; i++) on_drive += items[i].wad >= 0, on_wii += items[i].on_wii;
    char status[128];
    int o = snprintf(status, sizeof(status), "%d on the drive · %d on the Wii", on_drive, on_wii);
    if (info.free_blocks >= 0) {
        char free[16];
        thousands(free, sizeof(free), info.free_blocks);
        o += snprintf(status + o, sizeof(status) - o, " · %s blocks free", free);
    }
    if (n_checked) snprintf(status + o, sizeof(status) - o, " · %d checked", n_checked);
    gfx_text(&font_small, xa, gfx_h - FOOT_H - 12, status, C_TEXT);
}

// ------------------------------------------------------------------ the Wii page
static void draw_wii_page(void) {
    int xa = x0(), xb = x1(), w = xb - xa;
    gfx_text(&font_bold, xa, BAR_H + 30, "Wii", C_ORANGE);
    gfx_text_fit(&font_small, xa, BAR_H + 52, "About this Wii. Sync keeps a copy on the drive for ReWii.", w, C_MUTED);

    char free[32] = "Unknown", channels[32], saved[112];
    if (info.free_blocks >= 0) {
        thousands(free, sizeof(free), info.free_blocks);
        strcat(free, " blocks");
    }
    int n = 0;
    for (int i = 0; i < nwii; i++) n += !title_protected(wii[i].title_id);
    snprintf(channels, sizeof(channels), n == 1 ? "1 installed" : "%d installed", n);
    if (record_err[0]) snprintf(saved, sizeof(saved), "No: %s", record_err);
    else snprintf(saved, sizeof(saved), "rewii/wii.json on the %s", strcmp(source, "SD card") ? "USB drive" : "SD card");

    struct {
        const char *label, *value;
        u32 color;
    } rows[] = {
        {"Region", info.region, C_TEXT},
        {"Wii Menu", info.menu, C_TEXT},
        {"d2x cIOS",
         !info.cios ? "Not installed" : can_install ? "Installed in slot 249" : "In slot 249, but it didn't start",
         info.cios && can_install ? C_GREEN : C_ORANGE},
        {"Free space", free, C_TEXT},
        {"Channels", channels, C_TEXT},
        {"Saved for ReWii", saved, record_err[0] ? C_RED : C_TEXT},
    };
    int y = BAR_H + 74, rh = 30, nr = sizeof(rows) / sizeof(*rows);
    gfx_rect(xa, y, w, rh * nr, C_ROW_A);
    for (int i = 0; i < nr; i++, y += rh) {
        gfx_rect(xa, y, w, rh, i % 2 ? C_ROW_B : C_ROW_A);
        gfx_text(&font_small_bold, xa + 14, y + 20, rows[i].label, C_MUTED);
        gfx_text_fit(&font_small, xa + 170, y + 20, rows[i].value, w - 184, rows[i].color);
    }
    if (!can_install)
        gfx_text_wrap(&font_small, xa, y + 30, "Installing channels needs d2x cIOS. wii.hacks.guide shows how to add it.",
                      w, 19, C_MUTED, 0);
}

// ------------------------------------------------------------------ dialogs
static void message_lines(int x, int *y, const char *s, int w) { *y = gfx_text_wrap(&font_small, x, *y, s, w, 19, C_TEXT, 0); }

// Shows a dialog with buttons ({id, label}...) and returns the id chosen, or -1 for B.
static int ask(const char *title, const char *body, const char *more, const int *ids, const char **labels, int nb,
               int focus) {
    ui_focus(W_BUTTON, focus);
    for (int first = 1;; first = 0) {
        draw_page();
        ui_begin();
        // title, then the text, then the buttons
        int w = 420, tw = w - 40;
        int text = (body && *body ? gfx_text_wrap_height(&font_small, body, tw, 19) : 0) +
                   (more && *more ? 4 + gfx_text_wrap_height(&font_small, more, tw, 19) : 0);
        int h = 44 + (text ? 14 + text : 0) + 16 + 28 + 18;
        int y, x = ui_dialog(w, h, title, &y);
        y += 14;
        message_lines(x, &y, body, w - 40);
        if (more && *more) {
            y += 4;
            y = gfx_text_wrap(&font_small, x, y, more, w - 40, 19, C_MUTED, 0);
        }
        int bx = x + w - 40, by = (gfx_h + h) / 2 - 46;
        for (int i = nb - 1; i >= 0; i--) {
            bx -= gfx_text_width(&font_small_bold, labels[i]) + 28;
            ui_button(ids[i], bx, by, labels[i], 1);
            bx -= 8;
        }
        if (first) gfx_present_fade(6);
        else gfx_present();
        switch (ui_wait()) {
            case EV_ACTIVATE:
                if (ui_focus_kind() == W_BUTTON) return ui_focus_id();
                break;
            case EV_BACK:
            case EV_HOME: return -1;
            default: break;
        }
    }
}

static const char *busy_title;
static char busy_name[64];
static int busy_k, busy_n, busy_pct;

static void draw_busy(void) {
    draw_page();
    ui_begin();
    int y, w = 420;
    int x = ui_dialog(w, 150, busy_title, &y);
    char line[96];
    snprintf(line, sizeof(line), "%d of %d", busy_k, busy_n);
    gfx_text(&font_small, x + w - 40 - gfx_text_width(&font_small, line), y - 12, line, C_MUTED);
    gfx_text_fit(&font_body, x, y + 22, busy_name, w - 40, C_TEXT);
    gfx_rect(x, y + 40, w - 40, 6, C_HEAD);
    gfx_rect(x, y + 40, (w - 40) * busy_pct / 100, 6, C_BLUE);
    gfx_text(&font_small, x, y + 72, "Leave the Wii on until this finishes.", C_MUTED);
    gfx_present();
}

static void progress(u64 done, u64 total) {
    int pct = total ? (int)(done * 100 / total) : 100;
    if (pct == busy_pct) return;
    busy_pct = pct;
    draw_busy();
}

// Results: "2 installed", then what failed and why
static void report(const char *done, int ok, int failed, char fails[][160], int nf) {
    char title[64];
    if (failed) snprintf(title, sizeof(title), "%d %s, %d failed", ok, done, failed);
    else if (ok == 1) snprintf(title, sizeof(title), "1 channel %s", done);
    else snprintf(title, sizeof(title), "%d channels %s", ok, done);
    char body[700] = "";
    int o = 0;
    for (int i = 0; i < nf && i < 4; i++) o += snprintf(body + o, sizeof(body) - o, "%s%s", i ? "  " : "", fails[i]);
    static const int ids[] = {B_OK};
    static const char *labels[] = {"OK"};
    ask(title, failed ? body : "", NULL, ids, labels, 1, B_OK);
}

static void do_install(void) {
    int n = 0, ok = 0, failed = 0, need = 0;
    static char fails[8][160];
    for (int i = 0; i < nitems; i++) {
        const item *it = &items[i];
        if (!it->checked || !installable(it)) continue;
        n++;
        // an update replaces the copy on the Wii
        if (it->blocks > it->wii_blocks) need += it->blocks - it->wii_blocks;
    }
    if (info.free_blocks >= 0 && need > info.free_blocks) {
        char body[160];
        snprintf(body, sizeof(body), "%s about %d blocks and the Wii has %d free. %s",
                 n == 1 ? "It needs" : "They need", need, info.free_blocks,
                 n == 1 ? "Remove channels you don't play first." : "Uncheck some, or remove channels you don't play.");
        static const int ids[] = {B_CANCEL, B_CONFIRM};
        static const char *labels[] = {"Cancel", "Install anyway"};
        if (ask("Not enough space", body, NULL, ids, labels, 2, B_CANCEL) != B_CONFIRM) return;
    }
    busy_title = "Installing", busy_n = n, busy_k = 0;
    for (int i = 0; i < nitems; i++) {
        item *it = &items[i];
        if (!it->checked || !installable(it)) continue;
        busy_k++;
        snprintf(busy_name, sizeof(busy_name), "%s", it->name);
        busy_pct = -1;
        progress(0, 1);
        char err[96];
        if (wad_install(&wads[it->wad], progress, err, sizeof(err)) == 0) ok++;
        else if (failed++ < 8) snprintf(fails[failed - 1], sizeof(fails[0]), "%s: %s.", it->name, err);
    }
    report("installed", ok, failed, fails, failed);
    refresh();
}

static void do_remove(void) {
    int n = 0, gone = 0;
    for (int i = 0; i < nitems; i++)
        if (items[i].checked && removable(&items[i])) n++, gone += items[i].wad < 0;
    char title[64], more[160] = "";
    snprintf(title, sizeof(title), n == 1 ? "Remove 1 channel from the Wii?" : "Remove %d channels from the Wii?", n);
    if (gone)
        snprintf(more, sizeof(more), n == 1 ? "It isn't on the drive, so Sync can't put it back."
                                     : gone == 1 ? "1 of them isn't on the drive, so Sync can't put it back."
                                               : "%d of them aren't on the drive, so Sync can't put them back.",
                 gone);
    static const int ids[] = {B_CANCEL, B_CONFIRM};
    static const char *labels[] = {"Cancel", "Remove"};
    if (ask(title, n == 1 ? "Its save stays on the Wii." : "Their saves stay on the Wii.", gone ? more : NULL, ids, labels, 2, B_CANCEL) != B_CONFIRM) return;

    int ok = 0, failed = 0;
    static char fails[8][160];
    busy_title = "Removing", busy_n = n, busy_k = 0;
    for (int i = 0; i < nitems; i++) {
        item *it = &items[i];
        if (!it->checked || !removable(it)) continue;
        busy_k++;
        snprintf(busy_name, sizeof(busy_name), "%s", it->name);
        busy_pct = 0;
        draw_busy();
        char err[96];
        if (title_remove(it->tid, err, sizeof(err)) == 0) ok++;
        else if (failed++ < 8) snprintf(fails[failed - 1], sizeof(fails[0]), "%s: %s.", it->name, err);
    }
    report("removed", ok, failed, fails, failed);
    refresh();
}

// ------------------------------------------------------------------ start-up
static int cx_main(void) { return SIDE_W + (gfx_w - SIDE_W) / 2; }

static void centered(const char *title, const char *body, int hints) {
    static const char *LEAVE[] = {"HOME", "Leave", NULL};
    ui_begin();
    ui_frame(source, SECTIONS, 0, hints ? LEAVE : NULL);
    int cx = cx_main();
    gfx_text(&font_bold, cx - gfx_text_width(&font_bold, title) / 2, 240, title, C_TEXT);
    gfx_text_wrap(&font_small, cx, 266, body, gfx_w - SIDE_W - 80, 20, C_MUTED, 1);
}

static int mount_usb(void) {
    // the drive can take a few seconds to answer after IOS is reloaded: try for 6 seconds,
    // with a spinner (only it is redrawn each frame)
    centered("Looking for the USB drive", "This can take a few seconds.", 0);
    gfx_present_fade(8);
    gfx_save();
    u64 start = gettime(), next_try = start;
    while (ticks_to_millisecs(gettime() - start) < 6000) {
        if (gettime() >= next_try) {
            if (fatMountSimple("usb", &__io_usbstorage)) return 1;
            next_try = gettime() + millisecs_to_ticks(500);
        }
        gfx_restore();
        gfx_arc(cx_main(), 180, 22, 4, 0, 360, C_HEAD);
        gfx_arc(cx_main(), 180, 22, 4, ticks_to_millisecs(gettime() - start) * 360 / 1000 % 360, 100, C_BLUE);
        gfx_present();
    }
    return 0;
}

int main(int argc, char **argv) {
    // d2x cIOS first: installing channels ReWii made (signed by ReWii, not Nintendo)
    // needs its patched title installer. Reloading IOS resets the hardware, so it comes
    // before anything else is started.
    s32 ios_ok = IOS_ReloadIOS(CIOS);
    can_install = ios_ok >= 0 && IOS_GetVersion() == CIOS;
    gfx_init();
    ui_init();
    ISFS_Initialize();

    // the USB drive ReWii set up, or else the SD card
    if (mount_usb()) {
        source = "USB drive";
    } else if (fatMountSimple("sd", &__io_wiisd)) {
        source = "SD card", wad_dir = "sd:/wad", drive_root = "sd:";
    } else {
        centered("The USB drive can't be read",
                 "Plug it into the USB port nearest the edge of the Wii, then open Sync again.", 1);
        gfx_present_fade(8);
        while (ui_wait() != EV_HOME) {}
        return 0;
    }

    refresh();
    ui_focus(W_BUTTON, B_INSTALL);
    for (int first = 1;; first = 0) {
        draw_page();
        if (first) gfx_present_fade(8);
        else gfx_present();
        int fk = ui_focus_kind(), fi = ui_focus_id();
        ui_ev ev = ui_wait();
        // up from the first row shown scrolls, rather than jumping to the buttons
        if (ev == EV_REDRAW && fk == W_ROW && fi == scroll && scroll > 0 && ui_focus_kind() != W_ROW) {
            int k = ui_focus_kind();
            if (k == W_BUTTON) ev = EV_EDGE_UP, ui_focus(W_ROW, fi);
        }
        switch (ev) {
            case EV_EDGE_UP:
                if (ui_focus_kind() == W_ROW && scroll > 0) scroll--, ui_focus(W_ROW, ui_focus_id() - 1);
                break;
            case EV_EDGE_DOWN:
                if (ui_focus_kind() == W_ROW && ui_focus_id() + 1 < ntrows)
                    scroll++, ui_focus(W_ROW, ui_focus_id() + 1);
                break;
            case EV_PLUS: {
                if (section != S_CHANNELS) break;
                int a, b, c, d;
                counts(&a, &b, &c, &d);
                check_all(!(c && d == c));
                break;
            }
            case EV_HOME: fatUnmount(drive_root); return 0;
            case EV_ACTIVATE:
                if (ui_focus_kind() == W_SECTION) {
                    section = ui_focus_id();
                } else if (ui_focus_kind() == W_ROW) {
                    const trow *t = &trows[ui_focus_id()];
                    if (t->item >= 0) {
                        item *it = &items[t->item];
                        if (checkable(it)) it->checked = !it->checked;
                    } else {
                        int any = 0, on = 0;
                        for (int i = 0; i < nitems; i++)
                            if (items[i].group == t->group && checkable(&items[i])) any++, on += items[i].checked;
                        for (int i = 0; i < nitems; i++)
                            if (items[i].group == t->group) items[i].checked = on < any && checkable(&items[i]);
                    }
                } else if (ui_focus_kind() == W_BUTTON) {
                    int a, b, c, d;
                    counts(&a, &b, &c, &d);
                    if (ui_focus_id() == B_INSTALL && a && can_install) do_install();
                    else if (ui_focus_id() == B_REMOVE && b) do_remove();
                    else if (ui_focus_id() == B_ALL && c) check_all(!(d == c));
                }
                break;
            default: break;
        }
    }
}
