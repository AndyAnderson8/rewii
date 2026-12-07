#include "saves.h"

#include <dirent.h>
#include <malloc.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#include "titles.h"

#define NAND_PATH 64  // the Wii's storage takes paths up to 63 characters
#define NAND_NAME 12  // and names up to 12
#define MAX_NAMES 256    // things in one folder of a save
#define MAX_TITLES 1024  // titles of one kind on the Wii
#define MAX_DEPTH 4                    // folders in a save; real ones have one or two
#define MAX_FILE (16 * 1024 * 1024)    // the biggest file Sync copies (saves are a few MB)
#define MAX_SAVE (64 * 1024 * 1024)    // and the biggest save

// Games, channels, and channels a game disc installs. Nothing else is ever listed, backed
// up or written: the Wii Menu's and system channels' data can brick the Wii.
static const u32 TYPES[] = {0x00010000, 0x00010001, 0x00010004};
#define NTYPES (sizeof(TYPES) / sizeof(*TYPES))

static int save_kind_ok(u64 tid) {
    for (size_t i = 0; i < NTYPES; i++)
        if ((u32)(tid >> 32) == TYPES[i]) return 1;
    return 0;
}

// Names Sync leaves alone on the drive: ".", "..", its own unfinished copies (".<id>.new")
// and the files macOS adds ("._banner.bin", ".DS_Store")
static int hidden(const char *name) { return name[0] == '.'; }

// ------------------------------------------------------------------ the Wii's storage
// ISFS wants its paths and buffers 32-byte aligned
static char *npath(const char *p) {
    static char path[NAND_PATH] ATTRIBUTE_ALIGN(32);
    snprintf(path, sizeof(path), "%s", p);
    return path;
}

// The names in a folder on the Wii's storage, or -1 if it isn't a folder (or has more than
// max things in it, so that nothing is ever copied or compared in part).
static int nand_names(const char *dir, char (*names)[16], int max) {
    u32 n = 0;
    if (ISFS_ReadDir(npath(dir), NULL, &n) < 0) return -1;
    if (n == 0) return 0;
    if (n > (u32)max) return -1;
    char *list = memalign(32, (n * 13 + 31) & ~31);
    if (!list) return -1;
    int got = -1;
    if (ISFS_ReadDir(npath(dir), list, &n) >= 0) {
        got = 0;
        char *p = list;
        for (u32 i = 0; i < n; i++) {
            snprintf(names[got++], 16, "%s", p);
            p += strlen(p) + 1;
        }
    }
    free(list);
    return got;
}

static int nand_is_dir(const char *p) {
    u32 n = 0;
    return ISFS_ReadDir(npath(p), NULL, &n) >= 0;
}

static int nand_read(const char *p, u8 **data, u32 *size) {
    *data = NULL;
    s32 fd = ISFS_Open(npath(p), ISFS_OPEN_READ);
    if (fd < 0) return fd;
    static fstats st ATTRIBUTE_ALIGN(32);
    s32 r = ISFS_GetFileStats(fd, &st);
    if (r >= 0 && st.file_length > MAX_FILE) r = -1;
    if (r >= 0) {
        *size = st.file_length;
        *data = memalign(32, (*size + 63) & ~31);
        r = !*data ? -1 : *size ? ISFS_Read(fd, *data, *size) : 0;
        if (r >= 0 && (u32)r != *size) r = -1;
    }
    ISFS_Close(fd);
    if (r < 0) free(*data), *data = NULL;
    return r < 0 ? r : 0;
}

typedef struct {
    u32 uid;
    u16 gid;
    u8 other;
} owner;

// A file on the Wii's storage, owned by the save's title so the game can use it
static int nand_write(const char *p, const u8 *data, u32 size, const owner *o) {
    ISFS_Delete(npath(p));
    s32 r = ISFS_CreateFile(npath(p), 0, 3, 3, 3);
    if (r < 0) return r;
    s32 fd = ISFS_Open(npath(p), ISFS_OPEN_WRITE);
    if (fd < 0) return fd;
    u8 *buf = memalign(32, (size + 63) & ~31);
    if (!buf)
        r = -1;
    else {
        memcpy(buf, data, size);
        r = size ? ISFS_Write(fd, buf, size) : 0;
        if (r >= 0 && (u32)r != size) r = -1;
        free(buf);
    }
    ISFS_Close(fd);
    if (r >= 0) ISFS_SetAttr(npath(p), o->uid, o->gid, 0, 3, 3, o->other);  // may be refused: the file stays usable
    return r < 0 ? r : 0;
}

static u32 nand_size(const char *dir) {
    char (*mine)[16] = malloc(MAX_NAMES * 16);
    if (!mine) return 0;
    int n = nand_names(dir, mine, MAX_NAMES);
    u32 total = 0;
    for (int i = 0; i < n; i++) {
        char p[NAND_PATH];
        snprintf(p, sizeof(p), "%s/%s", dir, mine[i]);
        if (nand_is_dir(p)) {
            total += nand_size(p);
            continue;
        }
        s32 fd = ISFS_Open(npath(p), ISFS_OPEN_READ);
        if (fd < 0) continue;
        static fstats st ATTRIBUTE_ALIGN(32);
        if (ISFS_GetFileStats(fd, &st) >= 0) total += st.file_length;
        ISFS_Close(fd);
    }
    free(mine);
    return total;
}

// ------------------------------------------------------------------ the drive
static int fat_is_dir(const char *p) {
    struct stat st;
    return stat(p, &st) == 0 && S_ISDIR(st.st_mode);
}

static int fat_read(const char *p, u8 **data, u32 *size) {
    *data = NULL;
    *size = 0;
    FILE *f = fopen(p, "rb");
    if (!f) return -1;
    long n = fseek(f, 0, SEEK_END) == 0 ? ftell(f) : -1;
    int ok = n >= 0 && n <= MAX_FILE && fseek(f, 0, SEEK_SET) == 0 && (*data = malloc(n + 1)) != NULL &&
             fread(*data, 1, n, f) == (size_t)n;
    fclose(f);
    if (!ok)
        free(*data), *data = NULL;
    else
        *size = n;
    return ok ? 0 : -1;
}

static int fat_write(const char *p, const u8 *data, u32 size) {
    FILE *f = fopen(p, "wb");
    if (!f) return -1;
    int bad = fwrite(data, 1, size, f) != size;
    bad |= fflush(f) != 0;
    fsync(fileno(f));  // libfat keeps writes in its cache until a flush
    bad |= fclose(f) != 0;
    return bad ? -1 : 0;
}

// Deletes a folder on the drive and everything in it (nothing if it isn't there)
static void fat_remove(const char *dir) {
    DIR *d = opendir(dir);
    struct dirent *e;
    while (d && (e = readdir(d)) != NULL) {
        if (!strcmp(e->d_name, ".") || !strcmp(e->d_name, "..")) continue;
        char p[300];
        if (snprintf(p, sizeof(p), "%s/%s", dir, e->d_name) >= (int)sizeof(p)) continue;
        if (fat_is_dir(p))
            fat_remove(p);
        else
            unlink(p);
    }
    if (d) closedir(d);
    rmdir(dir);
}

static int fat_count(const char *dir) {
    int n = 0;
    DIR *d = opendir(dir);
    struct dirent *e;
    while (d && (e = readdir(d)) != NULL) {
        if (hidden(e->d_name)) continue;
        char p[300];
        snprintf(p, sizeof(p), "%s/%s", dir, e->d_name);
        n += fat_is_dir(p) ? fat_count(p) : 1;
    }
    if (d) closedir(d);
    return n;
}

// ------------------------------------------------------------------ copying both ways
static int nand_to_fat(const char *from, const char *to) {
    if (mkdir(to, 0777) != 0 && !fat_is_dir(to)) return -1;
    char (*names)[16] = malloc(MAX_NAMES * 16);
    if (!names) return -1;
    int n = nand_names(from, names, MAX_NAMES), r = n < 0 ? -1 : 0;
    for (int i = 0; i < n && r == 0; i++) {
        char np[NAND_PATH], fp[300];
        if (snprintf(np, sizeof(np), "%s/%s", from, names[i]) >= (int)sizeof(np) ||
            snprintf(fp, sizeof(fp), "%s/%s", to, names[i]) >= (int)sizeof(fp)) {
            r = -1;
            break;
        }
        if (nand_is_dir(np)) {
            r = nand_to_fat(np, fp);
            continue;
        }
        u8 *data;
        u32 size;
        r = nand_read(np, &data, &size);
        if (r == 0) r = fat_write(fp, data, size), free(data);
    }
    free(names);
    return r;
}

static int fat_to_nand(const char *from, const char *to, const owner *o) {
    DIR *d = opendir(from);
    if (!d) return -1;
    struct dirent *e;
    int r = 0;
    while (r == 0 && (e = readdir(d)) != NULL) {
        if (hidden(e->d_name)) continue;
        char fp[300], np[NAND_PATH];
        if (snprintf(fp, sizeof(fp), "%s/%s", from, e->d_name) >= (int)sizeof(fp) ||
            snprintf(np, sizeof(np), "%s/%s", to, e->d_name) >= (int)sizeof(np) || strlen(e->d_name) > NAND_NAME) {
            r = -1;  // fat_check refuses these first
            break;
        }
        if (fat_is_dir(fp)) {
            r = ISFS_CreateDir(npath(np), 0, 3, 3, 3);
            if (r >= 0) ISFS_SetAttr(npath(np), o->uid, o->gid, 0, 3, 3, o->other), r = fat_to_nand(fp, np, o);
            continue;
        }
        u8 *data;
        u32 size;
        r = fat_read(fp, &data, &size);
        if (r == 0) r = nand_write(np, data, size, o), free(data);
    }
    closedir(d);
    return r;
}

// Every file of the Wii's save matches the drive's; counts the files compared
static int nand_matches_fat(const char *nand, const char *fat, int *files) {
    char (*names)[16] = malloc(MAX_NAMES * 16);
    if (!names) return 0;
    int n = nand_names(nand, names, MAX_NAMES), same = n >= 0;
    for (int i = 0; i < n && same; i++) {
        char np[NAND_PATH], fp[300];
        snprintf(np, sizeof(np), "%s/%s", nand, names[i]);
        snprintf(fp, sizeof(fp), "%s/%s", fat, names[i]);
        if (nand_is_dir(np)) {
            same = nand_matches_fat(np, fp, files);
            continue;
        }
        u8 *a, *b;
        u32 na, nb;
        same = nand_read(np, &a, &na) == 0;
        if (same) {
            same = fat_read(fp, &b, &nb) == 0 && na == nb && memcmp(a, b, na) == 0;
            free(b);
            free(a);
        }
        ++*files;
    }
    free(names);
    return same;
}

// ------------------------------------------------------------------ the saves
static void nand_dir(u64 tid, char *out, size_t n) {
    snprintf(out, n, "/title/%08x/%08x/data", (u32)(tid >> 32), (u32)tid);
}
static void drive_dir(const char *root, const char *folder, u64 tid, char *out, size_t n) {
    snprintf(out, n, "%s/%s/%016llx", root, folder, tid);
}

// The save's name: banner.bin holds it as UTF-16 from 0x20
static void banner_title(const u8 *b, u32 size, char *out, size_t n) {
    out[0] = 0;
    if (size >= 0xA0 && memcmp(b, "WIBN", 4) == 0) utf16_name(b + 0x20, 32, out, n);
}

static int compare(const char *root, u64 tid) {
    char nd[NAND_PATH], fd[300];
    nand_dir(tid, nd, sizeof(nd));
    drive_dir(root, "savegames", tid, fd, sizeof(fd));
    int files = 0;
    return nand_matches_fat(nd, fd, &files) && files == fat_count(fd);
}

int saves_list(const char *root, save_item *out, int max) {
    int n = 0;
    static char ids[MAX_TITLES][16];
    for (size_t t = 0; t < NTYPES; t++) {
        char dir[32];
        snprintf(dir, sizeof(dir), "/title/%08x", (unsigned)TYPES[t]);
        int k = nand_names(dir, ids, MAX_TITLES);
        for (int i = 0; i < k && n < max; i++) {
            u64 tid = ((u64)TYPES[t] << 32) | strtoul(ids[i], NULL, 16);
            char nd[NAND_PATH], bp[NAND_PATH];
            nand_dir(tid, nd, sizeof(nd));
            snprintf(bp, sizeof(bp), "%.40s/banner.bin", nd);
            u8 *b;
            u32 bs;
            if (nand_read(bp, &b, &bs) < 0) continue;  // the Wii Menu only shows saves with a banner
            save_item *s = &out[n++];
            memset(s, 0, sizeof(*s));
            s->tid = tid;
            banner_title(b, bs, s->name, sizeof(s->name));
            free(b);
            s->bytes = nand_size(nd);
            s->on_wii = 1;
            char fd[300], fb[320];
            drive_dir(root, "savegames", tid, fd, sizeof(fd));
            snprintf(fb, sizeof(fb), "%s/banner.bin", fd);
            s->on_drive = access(fb, F_OK) == 0;
            s->same = s->on_drive && compare(root, tid);
        }
    }
    // backups of saves the Wii doesn't have
    char sg[48];
    snprintf(sg, sizeof(sg), "%s/savegames", root);
    DIR *d = opendir(sg);
    struct dirent *e;
    while (d && (e = readdir(d)) != NULL && n < max) {
        if (strlen(e->d_name) != 16 || strspn(e->d_name, "0123456789abcdefABCDEF") != 16) continue;
        u64 tid = strtoull(e->d_name, NULL, 16);
        if (!save_kind_ok(tid)) continue;  // e.g. a folder named after the Wii Menu: never offered
        int known = 0;
        for (int i = 0; i < n; i++) known |= out[i].tid == tid;
        char fb[320];
        snprintf(fb, sizeof(fb), "%s/%s/banner.bin", sg, e->d_name);
        u8 *b;
        u32 bs;
        if (known || fat_read(fb, &b, &bs) < 0) continue;
        save_item *s = &out[n++];
        memset(s, 0, sizeof(*s));
        s->tid = tid, s->on_drive = 1;
        banner_title(b, bs, s->name, sizeof(s->name));
        free(b);
    }
    if (d) closedir(d);
    return n;
}

// The drive's copy of a save can go onto the Wii as it is: names the Wii's storage
// allows, paths that fit, not too deep, not too big. Checked before anything is replaced.
static int fat_check(const char *dir, const char *nand, int depth, u32 *total) {
    if (depth > MAX_DEPTH) return -1;
    DIR *d = opendir(dir);
    if (!d) return -1;
    struct dirent *e;
    int r = 0;
    while (r == 0 && (e = readdir(d)) != NULL) {
        if (hidden(e->d_name)) continue;
        char fp[300], np[NAND_PATH];
        struct stat st;
        int fits = strlen(e->d_name) <= NAND_NAME &&
                   snprintf(fp, sizeof(fp), "%s/%s", dir, e->d_name) < (int)sizeof(fp) &&
                   snprintf(np, sizeof(np), "%s/%s", nand, e->d_name) < (int)sizeof(np) && stat(fp, &st) == 0;
        if (fits && S_ISDIR(st.st_mode)) {
            r = fat_check(fp, np, depth + 1, total);
            continue;
        }
        if (!fits || st.st_size > MAX_FILE || (*total += (u32)st.st_size) > MAX_SAVE) r = -1;
    }
    closedir(d);
    return r;
}

// Deletes everything in a folder on the Wii's storage (the folder stays)
static int nand_empty(const char *dir) {
    static char names[MAX_NAMES][16];
    int n = nand_names(dir, names, MAX_NAMES), r = n < 0 ? -1 : 0;
    for (int i = 0; i < n; i++) {
        char p[NAND_PATH];
        if (snprintf(p, sizeof(p), "%s/%s", dir, names[i]) >= (int)sizeof(p) || ISFS_Delete(npath(p)) < 0) r = -1;
    }
    return r;
}

// Copies a folder on the Wii's storage to the drive as `to`, replacing what is there only
// once the copy is complete, so a failed copy never costs the old one. The copy is made
// next to it (".<name>.new"): libfat can only rename a folder within its own folder.
static int nand_to_fat_replacing(const char *from, const char *parent, const char *name) {
    char to[300], tmp[300], old[300];
    snprintf(to, sizeof(to), "%s/%s", parent, name);
    snprintf(tmp, sizeof(tmp), "%s/.%s.new", parent, name);
    snprintf(old, sizeof(old), "%s/.%s.old", parent, name);
    if (mkdir(parent, 0777) != 0 && !fat_is_dir(parent)) return -1;
    fat_remove(tmp);
    fat_remove(old);
    if (nand_to_fat(from, tmp) < 0) {
        fat_remove(tmp);
        return -1;
    }
    if (fat_is_dir(to) && rename(to, old) != 0) {
        fat_remove(tmp);
        return -1;
    }
    if (rename(tmp, to) != 0) {
        rename(old, to);  // put the old one back
        fat_remove(tmp);
        return -1;
    }
    fat_remove(old);
    return 0;
}

static void tid_name(u64 tid, char out[17]) { snprintf(out, 17, "%016llx", tid); }

int save_backup(const char *root, u64 tid, char *err, size_t errlen) {
    char nd[NAND_PATH], sg[48], name[17];
    if (!save_kind_ok(tid)) {
        snprintf(err, errlen, "not a game or channel save");
        return -1;
    }
    nand_dir(tid, nd, sizeof(nd));
    snprintf(sg, sizeof(sg), "%s/savegames", root);
    tid_name(tid, name);
    if (nand_to_fat_replacing(nd, sg, name) < 0) {
        snprintf(err, errlen, "couldn't copy it to the drive");
        return -1;
    }
    return 0;
}

int save_restore(const char *root, u64 tid, char *err, size_t errlen) {
    char nd[NAND_PATH], fd[300], keep[300], kp[48], name[17];
    if (!save_kind_ok(tid)) {
        snprintf(err, errlen, "Sync only puts back game and channel saves");
        return -1;
    }
    nand_dir(tid, nd, sizeof(nd));
    drive_dir(root, "savegames", tid, fd, sizeof(fd));
    if (!nand_is_dir(nd)) {
        snprintf(err, errlen, "play the game once first, so the Wii has a place for its save");
        return -1;
    }
    if (!fat_is_dir(fd)) {
        snprintf(err, errlen, "there's no backup of it on the drive");
        return -1;
    }
    u32 total = 0;
    if (fat_check(fd, nd, 0, &total) < 0) {
        snprintf(err, errlen, "the backup has files the Wii can't store (a name over 12 characters, or too big)");
        return -1;
    }
    u32 uid = 0;
    u16 gid = 0;
    u8 attr, op, gp, other = 0;
    if (ISFS_GetAttr(npath(nd), &uid, &gid, &attr, &op, &gp, &other) < 0) uid = gid = other = 0;
    owner o = {uid, gid, other};
    // keep what is about to be replaced
    snprintf(kp, sizeof(kp), "%s/rewii", root);
    mkdir(kp, 0777);
    snprintf(kp, sizeof(kp), "%s/rewii/replaced-saves", root);
    tid_name(tid, name);
    if (nand_to_fat_replacing(nd, kp, name) < 0) {
        snprintf(err, errlen, "couldn't keep a copy of the save on the Wii, so it wasn't replaced");
        return -1;
    }
    drive_dir(root, "rewii/replaced-saves", tid, keep, sizeof(keep));
    if (nand_empty(nd) == 0 && fat_to_nand(fd, nd, &o) == 0) return 0;
    // put the old save back
    if (nand_empty(nd) == 0 && fat_to_nand(keep, nd, &o) == 0)
        snprintf(err, errlen, "couldn't write it to the Wii, so the old save was put back");
    else
        snprintf(err, errlen, "couldn't write it to the Wii. The old save is in rewii/replaced-saves on the drive");
    return -1;
}
