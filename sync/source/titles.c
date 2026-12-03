#include "titles.h"

#include <malloc.h>
#include <stdio.h>
#include <string.h>

#include "wad.h"  // title_code

#define MAX_TMD 0x10000  // a TMD with 512 contents, the most a title can have, is 19 KB

// The Homebrew Channel's IDs (current and older versions), and Sync's own channel
static const char *PROTECTED[] = {"LULZ", "HAXX", "JODI", "MAUI", "RWSY", NULL};

int title_protected(u64 title_id) {
    char code[5];
    title_code(title_id, code);
    for (int i = 0; PROTECTED[i]; i++)
        if (strcmp(code, PROTECTED[i]) == 0) return 1;
    return 0;
}

// The channel's English name, from the IMET header at the start of its banner (the
// content with index 0), read straight from the Wii's storage. Returns -1 when the
// banner isn't there at all.
static int banner_name(u64 tid, u32 cid, char *out, size_t n) {
    out[0] = 0;
    static char path[64] ATTRIBUTE_ALIGN(32);
    snprintf(path, sizeof(path), "/title/%08x/%08x/content/%08x.app", (unsigned)(tid >> 32), (unsigned)tid,
             (unsigned)cid);
    s32 fd = ISFS_Open(path, ISFS_OPEN_READ);
    if (fd < 0) return -1;
    static u8 buf[0x180] ATTRIBUTE_ALIGN(32);
    s32 got = ISFS_Read(fd, buf, sizeof(buf));
    ISFS_Close(fd);
    if (got != (s32)sizeof(buf)) return 0;
    // "IMET" is at 0x40, or 0x80 when the banner has a build header in front
    int m = memcmp(buf + 0x40, "IMET", 4) == 0 ? 0x40 : memcmp(buf + 0x80, "IMET", 4) == 0 ? 0x80 : 0;
    if (!m) return 0;
    // ten names of 42 UTF-16 characters from 0x1C after it; English is the second
    utf16_name(buf + m + 0x1C + 84, 42, out, n);
    return 0;
}

void utf16_name(const u8 *s, int chars, char *out, size_t n) {
    size_t o = 0;
    for (int i = 0; i < chars && o + 3 < n; i++) {
        unsigned c = (s[2 * i] << 8) | s[2 * i + 1];
        if (!c) break;
        if (c < 0x80)
            out[o++] = (char)c;
        else if (c < 0x100)
            out[o++] = (char)(0xC0 | (c >> 6)), out[o++] = (char)(0x80 | (c & 0x3F));
        else
            out[o++] = '?';
    }
    out[o] = 0;
}

int tmd_fits(const signed_blob *s, u32 size) {
    if (size < sizeof(u32) || !IS_VALID_SIGNATURE(s)) return 0;
    u32 head = SIGNATURE_SIZE(s) + sizeof(tmd);
    if (head > size) return 0;
    const tmd *t = SIGNATURE_PAYLOAD(s);
    return (u64)head + (u64)t->num_contents * sizeof(tmd_content) <= size;
}

signed_blob *title_stored_tmd(u64 tid) {
    u32 size = 0;
    if (ES_GetStoredTMDSize(tid, &size) < 0 || size < sizeof(tmd) || size > MAX_TMD) return NULL;
    signed_blob *s = memalign(32, (size + 31) & ~31);
    if (!s) return NULL;
    if (ES_GetStoredTMD(tid, s, size) < 0 || !tmd_fits(s, size)) {
        free(s);
        return NULL;
    }
    return s;
}

int title_has_contents(u64 tid, const tmd *t) {
    // the first content of its own (shared ones live elsewhere and are never removed)
    for (u32 i = 0; i < t->num_contents; i++) {
        if (t->contents[i].type & 0x8000) continue;
        static char path[64] ATTRIBUTE_ALIGN(32);
        snprintf(path, sizeof(path), "/title/%08x/%08x/content/%08x.app", (unsigned)(tid >> 32), (unsigned)tid,
                 (unsigned)t->contents[i].cid);
        s32 fd = ISFS_Open(path, ISFS_OPEN_READ);
        if (fd < 0) return 0;
        ISFS_Close(fd);
        return 1;
    }
    return t->num_contents > 0;
}

// The installed channel's version, size, contents and banner content; -1 if it isn't
// installed
static int read_tmd(u64 tid, wii_title *w, u32 *banner_cid) {
    signed_blob *s = title_stored_tmd(tid);
    if (!s) return -1;
    const tmd *t = SIGNATURE_PAYLOAD(s);
    int ok = title_has_contents(tid, t) ? 0 : -1;
    u64 bytes = 0;
    *banner_cid = t->num_contents ? t->contents[0].cid : 0;
    for (u32 i = 0; i < t->num_contents; i++) {
        bytes += t->contents[i].size;
        if (t->contents[i].index == 0) *banner_cid = t->contents[i].cid;
    }
    w->version = t->title_version;
    w->blocks = wii_blocks(bytes);
    w->ncontents = t->num_contents <= MAX_HASHED ? (u8)t->num_contents : 0;
    for (u32 i = 0; i < w->ncontents; i++) memcpy(w->hashes[i], t->contents[i].hash, 20);
    free(s);
    return ok;
}

int titles_installed(wii_title *out, int max) {
    u32 count = 0;
    if (ES_GetNumTitles(&count) < 0 || count == 0) return 0;
    u64 *ids = memalign(32, sizeof(u64) * ((count + 3) & ~3));
    if (!ids) return 0;
    int n = 0;
    if (ES_GetTitles(ids, count) >= 0) {
        for (u32 i = 0; i < count && n < max; i++) {
            if ((u32)(ids[i] >> 32) != TITLE_TYPE_CHANNEL) continue;
            wii_title *t = &out[n];
            u32 cid;
            if (read_tmd(ids[i], t, &cid) < 0) continue;
            if (banner_name(ids[i], cid, t->name, sizeof(t->name)) < 0) continue;
            t->title_id = ids[i];
            n++;
        }
    }
    free(ids);
    return n;
}

int title_remove(u64 tid, char *err, size_t errlen) {
    if ((u32)(tid >> 32) != TITLE_TYPE_CHANNEL || title_protected(tid)) {
        snprintf(err, errlen, "this channel is never removed");
        return -1;
    }
    s32 ret = ES_DeleteTitleContent(tid);
    if (ret < 0) {
        snprintf(err, errlen, "couldn't remove it (%d)", ret);
        return ret;
    }
    return 0;
}
