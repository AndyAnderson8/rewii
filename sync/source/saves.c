#include "saves.h"

#include <dirent.h>
#include <malloc.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#define NAND_PATH 64
#define MAX_NAMES 256

// Games, channels, and channels a game disc installs
static const u32 TYPES[] = {0x00010000, 0x00010001, 0x00010004};

// ------------------------------------------------------------------ the Wii's storage
// ISFS wants its paths and buffers 32-byte aligned
static char *npath(const char *p) {
    static char path[NAND_PATH] ATTRIBUTE_ALIGN(32);
    snprintf(path, sizeof(path), "%s", p);
    return path;
}

// The names in a folder on the Wii's storage, or -1 if it isn't a folder.
static int nand_names(const char *dir, char (*names)[16], int max) {
    u32 n = 0;
    if (ISFS_ReadDir(npath(dir), NULL, &n) < 0) return -1;
    if (n == 0) return 0;
    char *list = memalign(32, (n * 13 + 31) & ~31);
    if (!list) return -1;
    int got = -1;
    if (ISFS_ReadDir(npath(dir), list, &n) >= 0) {
        got = 0;
        char *p = list;
        for (u32 i = 0; i < n && got < max; i++) {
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
    if (!buf) r = -1;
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
    FILE *f = fopen(p, "rb");
    if (!f) return -1;
    fseek(f, 0, SEEK_END);
    long n = ftell(f);
    fseek(f, 0, SEEK_SET);
    int ok = n >= 0 && (*data = malloc(n + 1)) != NULL && fread(*data, 1, n, f) == (size_t)n;
    fclose(f);
    if (!ok) free(*data), *data = NULL;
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

// Empties a folder on the drive (and the folders in it)
static void fat_clear(const char *dir) {
    DIR *d = opendir(dir);
    struct dirent *e;
    while (d && (e = readdir(d)) != NULL) {
        if (!strcmp(e->d_name, ".") || !strcmp(e->d_name, "..")) continue;
        char p[300];
        snprintf(p, sizeof(p), "%s/%s", dir, e->d_name);
        if (fat_is_dir(p)) fat_clear(p), rmdir(p);
        else unlink(p);
    }
    if (d) closedir(d);
}

static int fat_count(const char *dir) {
    int n = 0;
    DIR *d = opendir(dir);
    struct dirent *e;
    while (d && (e = readdir(d)) != NULL) {
        if (!strcmp(e->d_name, ".") || !strcmp(e->d_name, "..")) continue;
        char p[300];
        snprintf(p, sizeof(p), "%s/%s", dir, e->d_name);
        n += fat_is_dir(p) ? fat_count(p) : 1;
    }
    if (d) closedir(d);
    return n;
}

// ------------------------------------------------------------------ copying both ways
static int nand_to_fat(const char *from, const char *to) {
    mkdir(to, 0777);
    char (*names)[16] = malloc(MAX_NAMES * 16);
    if (!names) return -1;
    int n = nand_names(from, names, MAX_NAMES), r = n < 0 ? -1 : 0;
    for (int i = 0; i < n && r == 0; i++) {
        char np[NAND_PATH], fp[300];
        snprintf(np, sizeof(np), "%s/%s", from, names[i]);
        snprintf(fp, sizeof(fp), "%s/%s", to, names[i]);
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
        if (!strcmp(e->d_name, ".") || !strcmp(e->d_name, "..")) continue;
        char fp[300], np[NAND_PATH];
        snprintf(fp, sizeof(fp), "%s/%s", from, e->d_name);
        if (snprintf(np, sizeof(np), "%s/%s", to, e->d_name) >= (int)sizeof(np) || strlen(e->d_name) > 12) {
            r = -1;  // the Wii's storage allows 12-character names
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
    if (size < 0xA0 || memcmp(b, "WIBN", 4)) return;
    size_t o = 0;
    for (int i = 0; i < 32 && o + 3 < n; i++) {
        unsigned c = (b[0x20 + 2 * i] << 8) | b[0x21 + 2 * i];
        if (!c) break;
        if (c < 0x80) out[o++] = c;
        else if (c < 0x100) out[o++] = 0xC0 | (c >> 6), out[o++] = 0x80 | (c & 0x3F);
        else out[o++] = '?';
    }
    out[o] = 0;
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
    static char ids[MAX_NAMES][16];
    for (int t = 0; t < 3; t++) {
        char dir[32];
        snprintf(dir, sizeof(dir), "/title/%08x", TYPES[t]);
        int k = nand_names(dir, ids, MAX_NAMES);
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

int save_backup(const char *root, u64 tid, char *err, size_t errlen) {
    char nd[NAND_PATH], fd[300], sg[48];
    nand_dir(tid, nd, sizeof(nd));
    snprintf(sg, sizeof(sg), "%s/savegames", root);
    mkdir(sg, 0777);
    drive_dir(root, "savegames", tid, fd, sizeof(fd));
    fat_clear(fd);
    if (nand_to_fat(nd, fd) < 0) {
        snprintf(err, errlen, "couldn't copy it to the drive");
        return -1;
    }
    return 0;
}

int save_restore(const char *root, u64 tid, char *err, size_t errlen) {
    char nd[NAND_PATH], fd[300], keep[300], kp[48];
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
    static u32 uid;
    static u16 gid;
    static u8 attr, op, gp, other;
    if (ISFS_GetAttr(npath(nd), &uid, &gid, &attr, &op, &gp, &other) < 0) uid = gid = other = 0;
    owner o = {uid, gid, other};
    // keep what is about to be replaced
    snprintf(kp, sizeof(kp), "%s/rewii", root);
    mkdir(kp, 0777);
    snprintf(kp, sizeof(kp), "%s/rewii/replaced-saves", root);
    mkdir(kp, 0777);
    drive_dir(root, "rewii/replaced-saves", tid, keep, sizeof(keep));
    fat_clear(keep);
    if (nand_to_fat(nd, keep) < 0) {
        snprintf(err, errlen, "couldn't keep a copy of the save on the Wii, so it wasn't replaced");
        return -1;
    }
    static char names[MAX_NAMES][16];
    int n = nand_names(nd, names, MAX_NAMES);
    for (int i = 0; i < n; i++) {
        char p[NAND_PATH];
        snprintf(p, sizeof(p), "%.40s/%.15s", nd, names[i]);
        ISFS_Delete(npath(p));
    }
    if (fat_to_nand(fd, nd, &o) < 0) {
        snprintf(err, errlen, "couldn't write it to the Wii. The old save is in rewii/replaced-saves on the drive");
        return -1;
    }
    return 0;
}
