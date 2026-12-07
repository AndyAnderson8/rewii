// ReWii Sync: the parts of ReWii that need the Wii itself.
//
// Channels: makes the Wii's channels match the drive in one go. ReWii on the computer is
// where things are chosen; Sync installs every channel WAD in the drive's wad/ folder
// (or updates the copy on the Wii), and removes the channels ReWii made for games that
// are gone from the drive. It never touches other channels: system titles are refused
// (wad.c), and the Homebrew Channel and Sync are never removed (titles.c).
// Wii: region, Wii Menu version, cIOS and free space, also saved on the drive
// (rewii/wii.json) whenever they change, so ReWii can show what's on the Wii.
#include <ctype.h>
#include <dirent.h>
#include <errno.h>
#include <fat.h>
#include <stdarg.h>
#include <gccore.h>
#include <ogc/usbstorage.h>
#include <ogc/wiilaunch.h>
#include <sdcard/wiisd_io.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/stat.h>
#include <unistd.h>
#include <ogc/lwp_watchdog.h>

#include "parse.h"
#include "titles.h"
#include "ui.h"
#include "usb.h"
#include "saves.h"
#include "wad.h"
#include "wiiinfo.h"

#define CIOS 249
#define MAX_ITEMS 600
#define MAX_GAMES 3000
#define MAX_SAVES 600
#define ROW_H 24

// ------------------------------------------------------------------ what's on the drive and the Wii
// ReWii's groups, in ReWii's order
enum { G_WII, G_GC, G_WIIWARE, G_VC, G_NO_GAME, G_OTHER, G_COUNT };
static const char *GROUP_NAMES[G_COUNT] = {
    "Wii games",     "GameCube games", "WiiWare", "Virtual Console", "Channels for games not on the drive",
    "Other channels"};

// what Sync does with a channel (A_OLDER: the Wii's copy is newer, so it's left alone)
enum { A_NONE, A_INSTALL, A_UPDATE, A_REMOVE, A_REFUSED, A_OLDER };

typedef struct {
    u64 tid;
    char name[64];
    char game[8];  // the game a channel ReWii made boots, or ""
    int group;
    int wad;     // index into wads[], or -1 if it isn't on the drive
    int on_wii;  // installed
    u32 blocks;
    u32 wii_blocks;  // what the installed copy takes
    int action;
} item;

static wad_info wads[MAX_ITEMS];
static int nwads;
static wii_title wii[MAX_ITEMS];
static int nwii;
static item items[MAX_ITEMS];
static int nitems;

// the games on the drive, from their folders ("Mario Kart Wii [RMCE01]")
typedef struct {
    char id[8];
    char title[64];
    int gc;
} drive_game;
static drive_game games[MAX_GAMES];
static int ngames;
// Sync read every game folder and WAD and the whole registry, so a channel whose game
// and WAD it didn't see really is gone. Anything less and nothing is removed.
static int sure_what_is_gone;

// ReWii's record of the channels it made (rewii/channel-ids.json: game ID -> channel ID)
static made_channel made[MAX_GAMES];
static int nmade;

// the table: a group's header row (item -1), then its channels
typedef struct {
    int group, item;
} trow;
static trow trows[MAX_ITEMS + G_COUNT];
static int ntrows, scroll;

static int can_install, have_wad_dir;
static const char *source = "";
static const char *drive_root = "usb:";
enum { S_CHANNELS, S_SAVES, S_WII };
static const char *SECTIONS[] = {"Channels", "Saves", "Wii", NULL};
static int section;
static wii_info info;
static char record_err[96];  // why rewii/wii.json couldn't be written, or ""

// Sync's own channel. ReWii puts it on the drive as apps/ReWiiSync/channel.wad (outside
// wad/, so a sync never adds it without asking). rewii/sync.json keeps "Don't ask again".
#define SELF_TID 0x0001000152575359ULL  // RWSY
enum { CH_NONE, CH_ADD, CH_UPDATE, CH_OK, CH_STALE };  // CH_STALE: the drive's channel isn't of its Sync
static int self_state;  // CH_NONE: no channel on the drive
static int self_installed = -1;  // the version on the Wii, or -1
static wad_info self_wad;

// Adds the games in a folder. Returns 0 if the folder was read to the end (or isn't there:
// ReWii makes both, so a missing one has no games), -1 if not.
static int read_games(const char *folder, int gc) {
    char path[64];
    snprintf(path, sizeof(path), "%s/%s", drive_root, folder);
    DIR *dir = opendir(path);
    if (!dir) return errno == ENOENT ? 0 : -1;
    struct dirent *e;
    int ok = 0;
    errno = 0;
    while ((e = readdir(dir)) != NULL) {
        char id[7];
        int at = id_in_brackets(e->d_name, id);
        if (at < 0) continue;
        if (ngames >= MAX_GAMES) {
            ok = -1;  // more than Sync can hold: it can't be sure about the rest
            break;
        }
        drive_game *g = &games[ngames++];
        snprintf(g->id, sizeof(g->id), "%s", id);
        int tl = at;
        while (tl > 0 && e->d_name[tl - 1] == ' ') tl--;
        snprintf(g->title, sizeof(g->title), "%.*s", tl > 63 ? 63 : tl, e->d_name);
        g->gc = gc;
        errno = 0;
    }
    if (errno) ok = -1;  // readdir stopped on an error, not at the end
    closedir(dir);
    return ok;
}

static const drive_game *game_on_drive(const char *id) {
    for (int i = 0; id[0] && i < ngames; i++)
        if (strcasecmp(games[i].id, id) == 0) return &games[i];  // disc IDs can have lower case
    return NULL;
}

// Reads ReWii's registry (see parse_registry). Returns 0 if it was read whole (or isn't
// there), -1 if not: then Sync removes nothing.
static int read_made(void) {
    nmade = 0;
    char path[64];
    snprintf(path, sizeof(path), "%s/rewii/channel-ids.json", drive_root);
    FILE *f = fopen(path, "rb");
    if (!f) return errno == ENOENT ? 0 : -1;
    static char buf[65536];
    size_t n = fread(buf, 1, sizeof(buf) - 1, f);
    int whole = !ferror(f) && n < sizeof(buf) - 1;  // a registry this big isn't ReWii's
    fclose(f);
    if (!whole) return -1;
    buf[n] = 0;
    int got = parse_registry(buf, made, MAX_GAMES);
    nmade = got < 0 ? 0 : got;
    return got < 0 ? -1 : 0;
}

// The first letters ReWii gives its channels (rewii.core.forwarder: Wii, then GameCube).
// Only these are ever removed: Virtual Console (C, E, F, J, L, M, N, P, Q), WiiWare (W)
// and others can't be ReWii's, whatever the registry says.
static int rewii_channel(u64 tid) {
    char code[5];
    title_code(tid, code);
    return strchr("UVYZGKOT", code[0]) != NULL;
}

static const char *made_for(u64 tid) {
    char code[5];
    title_code(tid, code);
    for (int i = 0; i < nmade; i++)
        if (strcmp(made[i].channel, code) == 0) return made[i].game;
    return NULL;
}

static int group_of(const item *it) {
    if (it->action == A_REFUSED) return G_OTHER;
    if (it->game[0]) {
        const drive_game *g = game_on_drive(it->game);
        return !g ? G_NO_GAME : g->gc ? G_GC : G_WII;
    }
    char code[5];
    title_code(it->tid, code);
    if (code[0] == 'W') return G_WIIWARE;
    if (code[0] && strchr("CEFJLMNPQ", code[0])) return G_VC;
    return G_OTHER;
}

static int by_group_then_name(const void *a, const void *b) {
    const item *x = a, *y = b;
    if (x->group != y->group) return x->group - y->group;
    return strcasecmp(x->name, y->name);
}

// Reads the drive and the Wii again, works out what Sync will do, and rebuilds the table.
static void scan(void) {
    nwads = nitems = ntrows = ngames = 0;
    int sure = read_games("wbfs", 0) == 0;
    sure &= read_games("games", 1) == 0;
    sure &= read_made() == 0;

    static char names[MAX_ITEMS][64], wad_games[MAX_ITEMS][8];
    char wad_dir[32];
    snprintf(wad_dir, sizeof(wad_dir), "%s/wad", drive_root);
    DIR *dir = opendir(wad_dir);
    have_wad_dir = dir != NULL;
    if (!dir && errno != ENOENT) sure = 0;
    struct dirent *e;
    errno = 0;
    while (dir && (e = readdir(dir)) != NULL) {
        size_t n = strlen(e->d_name);
        if (n < 5 || e->d_name[0] == '.' || strcasecmp(e->d_name + n - 4, ".wad")) continue;
        if (nwads >= MAX_ITEMS) {
            sure = 0;
            break;
        }
        char path[300];
        snprintf(path, sizeof(path), "%s/%s", wad_dir, e->d_name);
        wad_inspect(path, &wads[nwads]);
        display_name(e->d_name, names[nwads], sizeof(names[nwads]), wad_games[nwads]);
        nwads++;
        errno = 0;
    }
    if (dir && errno) sure = 0;
    if (dir) closedir(dir);
    nwii = titles_installed(wii, MAX_ITEMS);
    sure_what_is_gone = sure;

    // every channel WAD on the drive (of two with the same ID, the newer)
    for (int i = 0; i < nwads; i++) {
        item *it = NULL;
        for (int j = 0; j < nitems && wads[i].title_id; j++)
            if (items[j].tid == wads[i].title_id) it = &items[j];
        if (it && wads[it->wad].version >= wads[i].version) continue;
        if (!it) {
            if (nitems >= MAX_ITEMS) break;
            it = &items[nitems++];
        }
        memset(it, 0, sizeof(*it));
        it->tid = wads[i].title_id;
        it->wad = i;
        it->blocks = wads[i].blocks;
        if (wads[i].state != WAD_REFUSED && title_protected(it->tid)) {
            // the Homebrew Channel and Sync's own channel aren't changed from wad/
            wads[i].state = WAD_REFUSED;
            snprintf(wads[i].why, sizeof(wads[i].why), "%s",
                     it->tid == SELF_TID ? "Sync's own channel is added from the Wii page"
                                         : "Sync never replaces the Homebrew Channel");
        }
        it->action = wads[i].state == WAD_NEW       ? A_INSTALL
                     : wads[i].state == WAD_UPDATE  ? A_UPDATE
                     : wads[i].state == WAD_REFUSED ? A_REFUSED
                     : wads[i].state == WAD_OLDER   ? A_OLDER
                                                    : A_NONE;
        const char *g = wads[i].state == WAD_REFUSED ? NULL : made_for(it->tid);
        snprintf(it->game, sizeof(it->game), "%.7s", g ? g : wad_games[i]);
        snprintf(it->name, sizeof(it->name), "%.63s", names[i]);
    }
    // and the channels on the Wii: the ones the drive has, and the ones ReWii made
    for (int i = 0; i < nwii; i++) {
        item *it = NULL;
        for (int j = 0; j < nitems; j++)
            if (items[j].tid == wii[i].title_id) it = &items[j];
        if (!it) {
            const char *g = made_for(wii[i].title_id);
            if (!g || nitems >= MAX_ITEMS) continue;
            it = &items[nitems++];
            memset(it, 0, sizeof(*it));
            it->tid = wii[i].title_id;
            it->wad = -1;
            it->blocks = wii[i].blocks;
            snprintf(it->game, sizeof(it->game), "%s", g);
            title_code(it->tid, it->name);
            // its game is gone and so is its WAD: ReWii deleted the game
            it->action = sure_what_is_gone && !game_on_drive(g) && rewii_channel(it->tid) && !title_protected(it->tid)
                             ? A_REMOVE
                             : A_NONE;
        }
        it->on_wii = 1;
        it->wii_blocks = wii[i].blocks;
        if (wii[i].name[0]) snprintf(it->name, sizeof(it->name), "%s", wii[i].name);
    }
    for (int i = 0; i < nitems; i++) {
        item *it = &items[i];
        it->group = group_of(it);
        const drive_game *g = game_on_drive(it->game);
        if (g && g->title[0]) snprintf(it->name, sizeof(it->name), "%s", g->title);
    }
    qsort(items, nitems, sizeof(item), by_group_then_name);
    for (int i = 0; i < nitems; i++) {
        if (i == 0 || items[i].group != items[i - 1].group) trows[ntrows++] = (trow){items[i].group, -1};
        trows[ntrows++] = (trow){items[i].group, i};
    }
}

static save_item saves[MAX_SAVES];
static int nsaves, sscroll;

static int by_save_name(const void *a, const void *b) {
    return strcasecmp(((const save_item *)a)->name, ((const save_item *)b)->name);
}

// Is Sync's channel on the drive, on the Wii, and which is newer
static void self_check(void) {
    char path[64];
    snprintf(path, sizeof(path), "%s/apps/ReWiiSync/channel.wad", drive_root);
    self_state = CH_NONE, self_installed = -1;
    for (int i = 0; i < nwii; i++)
        if (wii[i].title_id == SELF_TID) self_installed = wii[i].version;
    if (access(path, F_OK) != 0) return;
    wad_inspect(path, &self_wad);
    if (self_wad.state == WAD_REFUSED || self_wad.title_id != SELF_TID) return;
    // channel.wad holds a copy of boot.dol (content 1). If they differ, the WAD was made
    // for another Sync (boot.dol was replaced by hand): ReWii on the computer remakes it.
    char dol[64];
    snprintf(dol, sizeof(dol), "%s/apps/ReWiiSync/boot.dol", drive_root);
    if (wad_content_is(path, 1, dol) == 0) {
        self_state = CH_STALE;
        return;
    }
    // a different channel of the same version is an update too
    self_state = self_installed < 0 ? CH_ADD : self_wad.state == WAD_UPDATE ? CH_UPDATE : CH_OK;
}

static int never_ask(void) {
    char path[64], buf[512];
    snprintf(path, sizeof(path), "%s/rewii/sync.json", drive_root);
    FILE *f = fopen(path, "rb");
    if (!f) return 0;
    size_t n = fread(buf, 1, sizeof(buf) - 1, f);
    fclose(f);
    buf[n] = 0;
    return parse_never_ask(buf);
}

// Saves "Don't ask again" in rewii/sync.json. Returns 0, or -1 if it couldn't be saved
static int save_never_ask(void) {
    char dir[32], path[64], tmp[64];
    snprintf(dir, sizeof(dir), "%s/rewii", drive_root);
    snprintf(path, sizeof(path), "%s/sync.json", dir);
    snprintf(tmp, sizeof(tmp), "%s/.sync.json.new", dir);
    mkdir(dir, 0777);
    FILE *f = fopen(tmp, "wb");
    if (!f) return -1;
    int bad = fputs("{\n  \"ask_to_add_channel\": false\n}\n", f) < 0;
    bad |= fflush(f) != 0;
    bad |= fsync(fileno(f)) != 0;  // libfat keeps writes in its cache until a flush
    bad |= fclose(f) != 0;
    if (bad || (unlink(path) != 0 && errno != ENOENT) || rename(tmp, path) != 0) {
        unlink(tmp);
        return -1;
    }
    return 0;
}

static int visible_rows(void);

// Keeps a list's scroll inside it after it changed
static void clamp_scroll(int *sc, int rows) {
    int top = rows - visible_rows();
    if (*sc > top) *sc = top;
    if (*sc < 0) *sc = 0;
}

// Everything again, after a change: the channels, the saves, the Wii's details, and the
// record of them on the drive.
static void refresh(void) {
    scan();
    nsaves = saves_list(drive_root, saves, MAX_SAVES);
    qsort(saves, nsaves, sizeof(save_item), by_save_name);
    clamp_scroll(&scroll, ntrows);
    clamp_scroll(&sscroll, nsaves);
    wii_info_read(&info);
    record_err[0] = 0;
    wii_record_write(drive_root, &info, wii, nwii, record_err, sizeof(record_err));
    self_check();
}

// Adds to the end of a string, cut to fit its buffer
__attribute__((format(printf, 3, 4))) static void append(char *buf, size_t n, const char *fmt, ...) {
    size_t used = strlen(buf);
    if (used + 1 >= n) return;
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(buf + used, n - used, fmt, ap);
    va_end(ap);
}

// "1,234"
static void thousands(char *out, size_t n, int v) {
    if (v >= 1000)
        snprintf(out, n, "%d,%03d", v / 1000, v % 1000);
    else
        snprintf(out, n, "%d", v);
}

// what a press of Sync would do (installing only with cIOS)
static int will(const item *it) {
    if (it->action == A_INSTALL || it->action == A_UPDATE) return can_install ? it->action : A_NONE;
    return it->action == A_REMOVE ? A_REMOVE : A_NONE;
}
static int will_back_up(const save_item *s) { return s->on_wii && !s->same; }

// how many of each: install, update, remove, back up
enum { P_INSTALL, P_UPDATE, P_REMOVE, P_BACKUP, P_COUNT };
static void plan(int p[P_COUNT]) {
    memset(p, 0, sizeof(int) * P_COUNT);
    for (int i = 0; i < nitems; i++) {
        int a = will(&items[i]);
        p[P_INSTALL] += a == A_INSTALL, p[P_UPDATE] += a == A_UPDATE, p[P_REMOVE] += a == A_REMOVE;
    }
    for (int i = 0; i < nsaves; i++) p[P_BACKUP] += will_back_up(&saves[i]);
}
static int plan_total(const int p[P_COUNT]) { return p[0] + p[1] + p[2] + p[3]; }

// "install 2 channels, update 1 and back up 3 saves" (verbs: what Sync will do, or did)
static void plan_words(char *out, size_t n, const int p[P_COUNT], const char *verbs[P_COUNT]) {
    int k = 0, total = 0, channel_noun = 0;
    for (int i = 0; i < P_COUNT; i++) total += p[i] > 0;
    out[0] = 0;
    for (int i = 0; i < P_COUNT; i++) {
        if (!p[i]) continue;
        const char *noun = "";
        if (i == P_BACKUP)
            noun = p[i] == 1 ? " save" : " saves";
        else if (!channel_noun++)
            noun = p[i] == 1 ? " channel" : " channels";
        append(out, n, "%s%s %d%s",
               k == 0           ? ""
               : k == total - 1 ? " and "
                                : ", ",
               k == 0 ? verbs[i] : verbs[i + P_COUNT], p[i], noun);
        k++;
    }
}
// the first verb of a sentence, then the same verbs after it
static const char *WILL[2 * P_COUNT] = {"install", "update", "remove", "back up",
                                        "install", "update", "remove", "back up"};
static const char *DID[2 * P_COUNT] = {"Installed", "Updated", "Removed", "Backed up",
                                       "installed", "updated", "removed", "backed up"};

// ------------------------------------------------------------------ the Channels and Saves pages
enum { B_SYNC, B_SELF };                              // on the pages
enum { B_OK = 100, B_CANCEL, B_CONFIRM, B_NEVER, B_RETRY };  // in dialogs and messages

static int x0(void) { return SIDE_W + 22; }
static int x1(void) { return gfx_w - 22; }
static int table_y(void) { return BAR_H + 108; }
static int visible_rows(void) { return (gfx_h - FOOT_H - 34 - (table_y() + ROW_H)) / ROW_H; }
static int page_rows(void) { return section == S_SAVES ? nsaves : ntrows; }
static int *page_scroll(void) { return section == S_SAVES ? &sscroll : &scroll; }

static const char *HINTS[] = {"A", "Select", "HOME", "Leave", NULL};

// columns: title, then ID, status and size from the right
static int c_size(void) { return x1() - 12; }
static int c_status(void) { return c_size() - 78 - 142; }
static int c_id(void) { return c_status() - 66; }

static void draw_cells(int r, int y, int f, const char *name, u64 tid, const char *st, u32 sc, u32 blocks) {
    int xa = x0(), w = x1() - xa;
    gfx_rect(xa, y, w, ROW_H, f ? C_BLUE : (r % 2 ? C_ROW_A : C_ROW_B));
    u32 text = f ? C_ON_BLUE : C_TEXT;
    gfx_text_fit(&font_small, xa + 24, y + 17, name, c_id() - xa - 36, text);
    char code[5];
    title_code(tid, code);
    if (tid) gfx_text(&font_small, c_id(), y + 17, code, text);
    gfx_text(&font_small, c_status(), y + 17, st, f ? C_ON_BLUE : sc);
    if (blocks) {
        char size[24];
        snprintf(size, sizeof(size), blocks == 1 ? "1 block" : "%u blocks", (unsigned)blocks);
        gfx_text(&font_small, c_size() - gfx_text_width(&font_small, size), y + 17, size, text);
    }
}

static void draw_row(int r, int y) {
    const trow *t = &trows[r];
    int xa = x0(), w = x1() - xa;
    int f = ui_focused(W_ROW, r);
    ui_add(W_ROW, r, xa, y, w, ROW_H);
    if (t->item < 0) {
        int n = 0;
        for (int i = 0; i < nitems; i++) n += items[i].group == t->group;
        gfx_rect(xa, y, w, ROW_H, f ? C_BLUE : C_HEAD);
        char label[64];
        snprintf(label, sizeof(label), "%s (%d)", GROUP_NAMES[t->group], n);
        gfx_text(&font_small_bold, xa + 12, y + 17, label, f ? C_ON_BLUE : C_MUTED);
        return;
    }
    const item *it = &items[t->item];
    const char *st;
    u32 sc;
    switch (it->action) {
        case A_INSTALL: st = "Not installed", sc = C_ORANGE; break;
        case A_UPDATE:
            st = wads[it->wad].version > wads[it->wad].installed ? "Older version" : "Changed", sc = C_ORANGE;
            break;
        case A_OLDER: st = "Newer on the Wii", sc = C_MUTED; break;
        case A_REMOVE: st = "Game not on drive", sc = C_ORANGE; break;
        case A_REFUSED: st = "Can't install", sc = C_DIM; break;
        default: st = "Installed", sc = C_GREEN; break;
    }
    draw_cells(r, y, f, it->name, it->tid, st, sc, it->blocks);
}

static void draw_save_row(int r, int y) {
    const save_item *s = &saves[r];
    int f = ui_focused(W_ROW, r);
    ui_add(W_ROW, r, x0(), y, x1() - x0(), ROW_H);
    const char *st = s->same       ? "Backed up"
                     : !s->on_wii  ? "Only on the drive"
                     : s->on_drive ? "Changed"
                                   : "Not backed up";
    u32 sc = s->same ? C_GREEN : !s->on_wii ? C_MUTED : C_ORANGE;
    char code[5];
    title_code(s->tid, code);
    draw_cells(r, y, f, s->name[0] ? s->name : code, s->tid, st, sc, (s->bytes + 128 * 1024 - 1) / (128 * 1024));
}

// The page title, what Sync will do, and the Sync button: the same on Channels and Saves
static void draw_plan(const char *title) {
    int xa = x0(), w = x1() - xa, p[P_COUNT];
    plan(p);
    int waiting = 0;  // installs that need cIOS
    for (int i = 0; i < nitems; i++) waiting += items[i].action == A_INSTALL || items[i].action == A_UPDATE;
    gfx_text(&font_bold, xa, BAR_H + 30, title, C_ORANGE);
    char line[220], words[120];
    plan_words(words, sizeof(words), p, WILL);
    int blocked = waiting && !can_install && section == S_CHANNELS;
    if (blocked && plan_total(p))
        snprintf(line, sizeof(line), "Sync will %s. Installing needs d2x cIOS (wii.hacks.guide shows how).", words);
    else if (blocked)
        snprintf(line, sizeof(line), "Installing needs d2x cIOS. wii.hacks.guide shows how to add it.");
    else if (plan_total(p))
        snprintf(line, sizeof(line), "Sync will %s.", words);
    else if (section == S_SAVES)
        snprintf(line, sizeof(line), "Saves are backed up to the drive. Select one to put its backup back on the Wii.");
    else
        snprintf(line, sizeof(line), nitems || nsaves ? "The Wii and the drive match." : "");
    gfx_text_fit(&font_small, xa, BAR_H + 52, line, w, blocked ? C_ORANGE : C_MUTED);
    ui_button(B_SYNC, xa, BAR_H + 66, "Sync", plan_total(p) > 0);
}

static void draw_table(int rows, int sc, void (*row)(int, int), const char *empty, const char *status) {
    int xa = x0(), xb = x1(), w = xb - xa;
    int ty = table_y(), vr = visible_rows(), bottom = ty + ROW_H + vr * ROW_H;
    gfx_rect(xa, ty, w, ROW_H, C_HEAD);
    gfx_text(&font_small_bold, xa + 24, ty + 17, "Title", C_TEXT);
    gfx_text(&font_small_bold, c_id(), ty + 17, "ID", C_TEXT);
    gfx_text(&font_small_bold, c_status(), ty + 17, "Status", C_TEXT);
    gfx_text(&font_small_bold, c_size() - gfx_text_width(&font_small_bold, "Size"), ty + 17, "Size", C_TEXT);
    gfx_rect(xa, ty + ROW_H, w, bottom - ty - ROW_H, C_ROW_A);
    for (int i = 0; i < vr && sc + i < rows; i++) row(sc + i, ty + ROW_H + i * ROW_H);
    if (rows == 0) gfx_text_wrap(&font_small, xa + w / 2, ty + 70, empty, w - 40, 20, C_MUTED, 1);
    if (vr > 0 && rows > vr) {  // scrollbar
        int track = bottom - ty - ROW_H, th = track * vr / rows;
        int tpos = ty + ROW_H + (track - th) * sc / (rows - vr);
        gfx_rect(xb - 3, tpos, 3, th, C_MUTED);
    }
    gfx_text(&font_small, xa, gfx_h - FOOT_H - 12, status, C_TEXT);
}

static void draw_wii_page(void);

static void draw_page(void) {
    ui_begin();
    ui_frame(source, SECTIONS, section, HINTS);
    if (section == S_WII) {
        draw_wii_page();
        return;
    }
    char status[128];
    if (section == S_SAVES) {
        draw_plan("Saves");
        int backed = 0;
        for (int i = 0; i < nsaves; i++) backed += saves[i].same;
        snprintf(status, sizeof(status), "%d save%s · %d up to date on the drive", nsaves, nsaves == 1 ? "" : "s",
                 backed);
        draw_table(nsaves, sscroll, draw_save_row, "No saves on the Wii or the drive yet.", status);
        return;
    }
    draw_plan("Channels");
    int o = snprintf(status, sizeof(status), nitems == 1 ? "1 channel" : "%d channels", nitems);
    if (info.free_blocks >= 0) {
        char free[16];
        thousands(free, sizeof(free), info.free_blocks);
        snprintf(status + o, sizeof(status) - o, " · %s blocks free on the Wii", free);
    }
    draw_table(ntrows, scroll, draw_row,
               have_wad_dir ? "No channels on the drive yet. Make them in ReWii on your computer."
                            : "There's no wad folder on the drive. Make channels in ReWii first.",
               status);
}

// ------------------------------------------------------------------ the Wii page
static void draw_wii_page(void) {
    int xa = x0(), xb = x1(), w = xb - xa;
    gfx_text(&font_bold, xa, BAR_H + 30, "Wii", C_ORANGE);
    gfx_text_fit(&font_small, xa, BAR_H + 52, "About this Wii. Sync keeps a copy on the drive for ReWii.", w, C_MUTED);

    char free[32] = "Unknown", channels[32], saved[112];
    if (info.free_blocks >= 0) {
        char num[16];
        thousands(num, sizeof(num), info.free_blocks);
        snprintf(free, sizeof(free), "%s blocks", num);
    }
    int n = 0;
    for (int i = 0; i < nwii; i++) n += !title_protected(wii[i].title_id);
    snprintf(channels, sizeof(channels), n == 1 ? "1 installed" : "%d installed", n);
    if (record_err[0])
        snprintf(saved, sizeof(saved), "No: %s", record_err);
    else
        snprintf(saved, sizeof(saved), "rewii/wii.json on the %s", strcmp(source, "SD card") ? "USB drive" : "SD card");

    char self[64];
    if (self_state == CH_UPDATE && self_wad.version != self_installed)
        snprintf(self, sizeof(self), "%d.%d on the Wii Menu, %d.%d on the drive", self_installed >> 8,
                 self_installed & 0xff, self_wad.version >> 8, self_wad.version & 0xff);
    else if (self_state == CH_UPDATE)
        snprintf(self, sizeof(self), "The drive has a different copy");
    else
        snprintf(self, sizeof(self), "On the Wii Menu (%d.%d)", self_installed >> 8, self_installed & 0xff);
    const char *self_value = self_state == CH_ADD     ? "Not added to the Wii Menu"
                             : self_state == CH_STALE ? "Out of date on the drive (open ReWii on your computer)"
                             : self_installed >= 0    ? self
                                                      : "Not on the drive (set the drive up in ReWii)";
    struct {
        const char *label, *value;
        u32 color;
    } rows[] = {
        {"Region", info.region, C_TEXT},
        {"Wii Menu", info.menu, C_TEXT},
        {"d2x cIOS",
         !info.cios    ? "Not installed"
         : can_install ? "Installed in slot 249"
                       : "In slot 249, but it didn't start",
         info.cios && can_install ? C_GREEN : C_ORANGE},
        {"Free space", free, C_TEXT},
        {"Channels", channels, C_TEXT},
        {"Saved for ReWii", saved, record_err[0] ? C_RED : C_TEXT},
        {"Sync channel", self_value, self_installed >= 0 && self_state == CH_OK ? C_GREEN : C_TEXT},
    };
    int y = BAR_H + 74, rh = 30, nr = sizeof(rows) / sizeof(*rows);
    gfx_rect(xa, y, w, rh * nr, C_ROW_A);
    for (int i = 0; i < nr; i++, y += rh) {
        gfx_rect(xa, y, w, rh, i % 2 ? C_ROW_B : C_ROW_A);
        gfx_text(&font_small_bold, xa + 14, y + 20, rows[i].label, C_MUTED);
        gfx_text_fit(&font_small, xa + 170, y + 20, rows[i].value, w - 184, rows[i].color);
    }
    y += 16;
    if (self_state == CH_ADD || self_state == CH_UPDATE) {
        ui_button(B_SELF, xa, y, self_state == CH_ADD ? "Add Sync to the Wii Menu" : "Update Sync's channel",
                  can_install);
        y += 50;
    }
    if (!can_install)
        gfx_text_wrap(&font_small, xa, y + 14,
                      "Installing channels needs d2x cIOS. wii.hacks.guide shows how to add it.", w, 19, C_MUTED, 0);
}

// ------------------------------------------------------------------ dialogs
static void message_lines(int x, int *y, const char *s, int w) {
    *y = gfx_text_wrap(&font_small, x, *y, s, w, 19, C_TEXT, 0);
}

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
        if (first)
            gfx_present_fade(6);
        else
            gfx_present();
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

// What Sync will do with a channel, and why (A on its row)
static void explain(const trow *t) {
    if (t->item < 0) return;
    const item *it = &items[t->item];
    const wad_info *w = it->wad >= 0 ? &wads[it->wad] : NULL;
    char body[200];
    switch (it->action) {
        case A_REFUSED: snprintf(body, sizeof(body), "Sync won't install it: %s.", w ? w->why : "unknown"); break;
        case A_OLDER:
            snprintf(body, sizeof(body), "The Wii has a newer version (%u) than the drive (%u), so Sync leaves it.",
                     w ? w->installed : 0, w ? w->version : 0);
            break;
        case A_INSTALL: snprintf(body, sizeof(body), "Sync will install it from the drive's wad folder."); break;
        case A_UPDATE:
            snprintf(body, sizeof(body), "The drive has a different copy. Sync will install it over the Wii's.");
            break;
        case A_REMOVE:
            snprintf(body, sizeof(body),
                     "ReWii made it for %s, which is gone from the drive, and so is its WAD. Sync will "
                     "remove it and keep its save.",
                     it->game);
            break;
        default:
            snprintf(body, sizeof(body), "%s",
                     !it->on_wii ? "It isn't on the Wii."
                     : w         ? "The Wii has the same copy as the drive."
                                 : "Sync leaves it as it is.");
            break;
    }
    static const int ok_id[] = {B_OK};
    static const char *ok_label[] = {"OK"};
    ask(it->name, body, NULL, ok_id, ok_label, 1, B_OK);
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

// What happened ("Removed 1 channel."), then what failed and why
static void report(const int done[P_COUNT], int failed, char fails[][160], int nf) {
    const char *title = !failed ? "Done" : failed == 1 ? "1 thing didn't sync" : "Some things didn't sync";
    char body[800] = "";
    if (plan_total(done)) {
        char words[120];
        plan_words(words, sizeof(words), done, DID);
        append(body, sizeof(body), "%s.", words);
    }
    for (int i = 0; i < nf && i < 4; i++) append(body, sizeof(body), "%s%s", body[0] ? "  " : "", fails[i]);
    static const int ids[] = {B_OK};
    static const char *labels[] = {"OK"};
    ask(title, body, NULL, ids, labels, 1, B_OK);
}

// Removes first (that frees space), then installs and updates, then backs up saves,
// saying what it does.
static void do_sync(void) {
    int p[P_COUNT], need = 0;
    plan(p);
    for (int i = 0; i < nitems; i++) {
        const item *it = &items[i];
        int a = will(it);
        if (a == A_INSTALL || a == A_UPDATE) need += (int)it->blocks - (int)it->wii_blocks;
        if (a == A_REMOVE) need -= it->wii_blocks;
    }
    if (info.free_blocks >= 0 && need > info.free_blocks) {
        char body[200];
        snprintf(body, sizeof(body),
                 "The channels need about %d blocks more than the Wii has free (%d). Delete some games in ReWii, or "
                 "remove channels you don't play in the Wii Menu's Data Management.",
                 need - info.free_blocks, info.free_blocks);
        static const int ids[] = {B_CANCEL, B_CONFIRM};
        static const char *labels[] = {"Cancel", "Sync anyway"};
        if (ask("Not enough space", body, NULL, ids, labels, 2, B_CANCEL) != B_CONFIRM) return;
    }
    if (p[P_REMOVE]) {
        // say which: removing is the one thing Sync does that the drive can't undo
        char body[400] = "The games of these channels are gone from the drive: ";
        for (int i = 0, k = 0; i < nitems; i++) {
            if (will(&items[i]) != A_REMOVE) continue;
            if (k == 6) {
                append(body, sizeof(body), ", and %d more", p[P_REMOVE] - k);
                break;
            }
            append(body, sizeof(body), "%s%s", k++ ? ", " : "", items[i].name);
        }
        append(body, sizeof(body), ".");
        const char *more = "Their saves stay on the Wii.";
        static const int ids[] = {B_CANCEL, B_CONFIRM};
        static const char *labels[] = {"Cancel", "Remove and sync"};
        char title[64];
        snprintf(title, sizeof(title), p[P_REMOVE] == 1 ? "Remove 1 channel?" : "Remove %d channels?", p[P_REMOVE]);
        if (ask(title, body, more, ids, labels, 2, B_CANCEL) != B_CONFIRM) return;
    }
    int done[P_COUNT] = {0}, failed = 0;
    static char fails[8][160];
    busy_title = "Syncing", busy_n = plan_total(p), busy_k = 0;
    for (int pass = 0; pass < 2; pass++)
        for (int i = 0; i < nitems; i++) {
            item *it = &items[i];
            int a = will(it);
            if (a == A_NONE || (pass == 0) != (a == A_REMOVE)) continue;
            busy_k++;
            snprintf(busy_name, sizeof(busy_name), "%s %s",
                     a == A_REMOVE   ? "Removing"
                     : a == A_UPDATE ? "Updating"
                                     : "Installing",
                     it->name);
            busy_pct = -1;
            progress(0, 1);
            char err[96];
            int r = a == A_REMOVE ? title_remove(it->tid, err, sizeof(err))
                                  : wad_install(&wads[it->wad], progress, err, sizeof(err));
            int k = a == A_REMOVE ? P_REMOVE : a == A_UPDATE ? P_UPDATE : P_INSTALL;
            if (r == 0)
                done[k]++;
            else if (failed++ < 8)
                snprintf(fails[failed - 1], sizeof(fails[0]), "%s: %s.", it->name, err);
        }
    for (int i = 0; i < nsaves; i++) {
        save_item *s = &saves[i];
        if (!will_back_up(s)) continue;
        busy_k++;
        snprintf(busy_name, sizeof(busy_name), "Backing up %s", s->name);
        busy_pct = -1;
        progress(0, 1);
        char err[96];
        if (save_backup(drive_root, s->tid, err, sizeof(err)) == 0)
            done[P_BACKUP]++;
        else if (failed++ < 8)
            snprintf(fails[failed - 1], sizeof(fails[0]), "%s: %s.", s->name, err);
    }
    report(done, failed, fails, failed);
    refresh();
}

// Puts a save's backup back on the Wii, after asking
static void do_restore(save_item *s) {
    static const int ok_id[] = {B_OK};
    static const char *ok_label[] = {"OK"};
    if (!s->on_drive) {
        ask("No backup yet", "Press Sync to back this save up to the drive.", NULL, ok_id, ok_label, 1, B_OK);
        return;
    }
    if (s->same) {
        ask("Already the same", "The save on the Wii is the same as the backup.", NULL, ok_id, ok_label, 1, B_OK);
        return;
    }
    char title[96];
    snprintf(title, sizeof(title), "Put back %s?", s->name);
    static const int ids[] = {B_CANCEL, B_CONFIRM};
    static const char *labels[] = {"Cancel", "Put back"};
    const char *body = s->on_wii ? "The backup on the drive replaces the save on the Wii. Sync keeps the replaced save "
                                   "in rewii/replaced-saves on the drive."
                                 : "The backup on the drive goes onto the Wii.";
    if (ask(title, body, NULL, ids, labels, 2, B_CANCEL) != B_CONFIRM) return;
    busy_title = "Putting back", busy_n = 1, busy_k = 1;
    snprintf(busy_name, sizeof(busy_name), "%s", s->name);
    busy_pct = -1;
    progress(0, 1);
    char err[160];
    if (save_restore(drive_root, s->tid, err, sizeof(err)) == 0)
        ask("Done", "The save is back on the Wii.", NULL, ok_id, ok_label, 1, B_OK);
    else {
        char body2[200];
        snprintf(body2, sizeof(body2), "It wasn't put back: %s.", err);
        ask("Couldn't put it back", body2, NULL, ok_id, ok_label, 1, B_OK);
    }
    refresh();
}

// Adds Sync's channel to the Wii Menu, or updates it
static void self_install(void) {
    static const int ok_id[] = {B_OK};
    static const char *ok_label[] = {"OK"};
    int update = self_state == CH_UPDATE;
    busy_title = update ? "Updating" : "Adding", busy_n = 1, busy_k = 1;
    snprintf(busy_name, sizeof(busy_name), "ReWii Sync");
    busy_pct = -1;
    progress(0, 1);
    char err[96];
    if (wad_install(&self_wad, progress, err, sizeof(err)) == 0)
        ask(update ? "Sync's channel is up to date" : "ReWii Sync is on the Wii Menu",
            "Next time, you can open Sync from the Wii Menu.", NULL, ok_id, ok_label, 1, B_OK);
    else {
        char body[160];
        snprintf(body, sizeof(body), "%s: %s.", update ? "It wasn't updated" : "It wasn't added", err);
        ask(update ? "Couldn't update Sync's channel" : "Couldn't add Sync", body, NULL, ok_id, ok_label, 1, B_OK);
    }
    refresh();
}

// At start: offer to add Sync's channel (unless the user said not to), or to update it
static void self_offer(void) {
    if (!can_install) return;
    if (self_state == CH_ADD && !never_ask()) {
        static const int ids[] = {B_NEVER, B_CANCEL, B_CONFIRM};
        static const char *labels[] = {"Don't ask again", "Not now", "Add"};
        int r = ask("Add ReWii Sync to the Wii Menu?",
                    "Then you can open Sync from the Wii Menu, without the Homebrew Channel.",
                    "The Wii page can add it later too.", ids, labels, 3, B_CONFIRM);
        static const int ok_id[] = {B_OK};
        static const char *ok_label[] = {"OK"};
        if (r == B_NEVER && save_never_ask() < 0)
            ask("Couldn't save that", "Sync couldn't write rewii/sync.json on the drive, so it will ask again.", NULL,
                ok_id, ok_label, 1, B_OK);
        else if (r == B_CONFIRM)
            self_install();
    } else if (self_state == CH_UPDATE) {
        static const int ids[] = {B_CANCEL, B_CONFIRM};
        static const char *labels[] = {"Not now", "Update"};
        char body[160];
        if (self_wad.version != self_installed)
            snprintf(body, sizeof(body), "The drive has a newer version of Sync's channel (%d.%d, the Wii has %d.%d).",
                     self_wad.version >> 8, self_wad.version & 0xff, self_installed >> 8, self_installed & 0xff);
        else
            snprintf(body, sizeof(body), "The drive has a different copy of Sync's channel than the Wii.");
        if (ask("Update the ReWii Sync channel?", body, NULL, ids, labels, 2, B_CONFIRM) == B_CONFIRM) self_install();
    }
}

// ------------------------------------------------------------------ start-up
// Back to the Homebrew Channel when it started Sync, else (from Sync's channel) to the Wii Menu
static int from_hbc;

static void leave(void) {
    if (!from_hbc) {
        WII_Initialize();  // WII_ReturnToMenu needs it, and without it libogc reboots the Wii instead
        WII_ReturnToMenu();
        SYS_ResetSystem(SYS_RETURNTOMENU, 0, 0);
    }
    exit(0);
}

static int cx_main(void) { return SIDE_W + (gfx_w - SIDE_W) / 2; }

// A message on its own (no tabs: there's nothing to show in them yet), with a Try again
// button when retry is set
static void centered(const char *title, const char *body, int retry) {
    static const char *RETRY_HINTS[] = {"A", "Try again", "HOME", "Leave", NULL};
    ui_begin();
    ui_frame(source, NULL, -1, retry ? RETRY_HINTS : NULL);
    int cx = cx_main();
    gfx_text(&font_bold, cx - gfx_text_width(&font_bold, title) / 2, 240, title, C_TEXT);
    int y = gfx_text_wrap(&font_small, cx, 266, body, gfx_w - SIDE_W - 80, 20, C_MUTED, 1);
    if (retry) {
        int w = gfx_text_width(&font_small_bold, "Try again") + 28;
        ui_focus(W_BUTTON, B_RETRY);
        ui_button(B_RETRY, cx - w / 2, y + 14, "Try again", 1);
    }
}

// Shows a problem until A (try again: returns) or HOME (leaves Sync)
static void stuck(const char *title, const char *body) {
    centered(title, body, 1);
    gfx_present_fade(8);
    for (;;) {
        ui_ev ev = ui_wait();
        if (ev == EV_HOME) leave();
        if (ev == EV_ACTIVATE) return;
        if (ev == EV_REDRAW) {
            centered(title, body, 1);
            gfx_present();
        }
    }
}

static int mount_usb(void) {
    // the drive can take a while to answer after IOS is reloaded, more so a hard drive
    // that has to spin up when Sync starts from the Wii Menu: try for 20 seconds (the
    // loaders wait 30), with a spinner (only it is redrawn each frame)
    centered("Looking for the USB drive", "A hard drive can take a few seconds to wake up.", 0);
    gfx_present_fade(8);
    gfx_save();
    u64 start = gettime(), next_try = start;
    while (ticks_to_millisecs(gettime() - start) < 20000) {
        if (gettime() >= next_try) {
            // on d2x cIOS its own USB 2.0 module has the drive, and libogc's driver only
            // sees USB 1 devices; libogc's is for when the cIOS isn't there (IOS58)
            if (can_install && fatMountSimple("usb", &usb_cios)) return 1;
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
    // the Homebrew Channel leaves its return stub's signature here
    from_hbc = *(vu32 *)0x80001804 == 0x53545542 && *(vu32 *)0x80001808 == 0x48415858;  // "STUBHAXX"
    s32 ios_ok = IOS_ReloadIOS(CIOS);
    can_install = ios_ok >= 0 && IOS_GetVersion() == CIOS;
    gfx_init();
    ui_init();
    int storage_ok = ISFS_Initialize() >= 0;

    // the USB drive ReWii set up, or else the SD card
    for (;;) {
        if (mount_usb()) {
            source = "USB drive";
            break;
        }
        if (fatMountSimple("sd", &__io_wiisd)) {
            source = "SD card", drive_root = "sd:";
            break;
        }
        stuck("The USB drive can't be read", "Plug it into the USB port nearest the edge of the Wii.");
    }

    while (!storage_ok) {
        stuck("The Wii's storage can't be read", "If this keeps happening, the Wii needs a look.");
        storage_ok = ISFS_Initialize() >= 0;
    }
    refresh();
    ui_focus(W_BUTTON, B_SYNC);
    for (int first = 1;; first = 0) {
        draw_page();
        if (first)
            gfx_present_fade(8);
        else
            gfx_present();
        if (first) {
            self_offer();
            ui_focus(W_BUTTON, B_SYNC);
            continue;
        }
        int fk = ui_focus_kind(), fi = ui_focus_id(), *sc = page_scroll();
        ui_ev ev = ui_wait();
        // up from the first row shown scrolls, rather than jumping to the button
        if (ev == EV_REDRAW && fk == W_ROW && fi == *sc && *sc > 0 && ui_focus_kind() == W_BUTTON)
            ev = EV_EDGE_UP, ui_focus(W_ROW, fi);
        switch (ev) {
            case EV_EDGE_UP:
                if (ui_focus_kind() == W_ROW && *sc > 0) --*sc, ui_focus(W_ROW, ui_focus_id() - 1);
                break;
            case EV_EDGE_DOWN:
                if (ui_focus_kind() == W_ROW && ui_focus_id() + 1 < page_rows())
                    ++*sc, ui_focus(W_ROW, ui_focus_id() + 1);
                break;
            case EV_HOME:
                fatUnmount(drive_root);
                leave();
                break;
            case EV_ACTIVATE:
                if (ui_focus_kind() == W_SECTION) {
                    section = ui_focus_id();
                } else if (ui_focus_kind() == W_BUTTON && ui_focus_id() == B_SYNC) {
                    int p[P_COUNT];
                    plan(p);
                    if (plan_total(p)) do_sync();
                } else if (ui_focus_kind() == W_BUTTON && ui_focus_id() == B_SELF) {
                    if (can_install) self_install();
                } else if (ui_focus_kind() == W_ROW && section == S_SAVES && ui_focus_id() < nsaves) {
                    do_restore(&saves[ui_focus_id()]);
                } else if (ui_focus_kind() == W_ROW && section == S_CHANNELS && ui_focus_id() < ntrows) {
                    explain(&trows[ui_focus_id()]);
                }
                break;
            default: break;
        }
    }
}
