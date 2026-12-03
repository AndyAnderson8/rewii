#include "wiiinfo.h"

#include <errno.h>
#include <malloc.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

#include "wad.h"

#define WII_MENU 0x0000000100000002ULL
#define CIOS_TITLE 0x00000001000000F9ULL
#define BLOCK (128 * 1024)

static u16 stored_version(u64 tid, int *found) {
    u32 size = 0;
    *found = 0;
    if (ES_GetStoredTMDSize(tid, &size) < 0 || size == 0 || size > 0x10000) return 0;
    signed_blob *s = memalign(32, (size + 31) & ~31);
    if (!s) return 0;
    u16 v = 0;
    if (ES_GetStoredTMD(tid, s, size) >= 0) v = ((tmd *)SIGNATURE_PAYLOAD(s))->title_version, *found = 1;
    free(s);
    return v;
}

// The Wii Menu's version number holds its release (in steps of 32) and its region (the rest)
static void menu_name(u16 v, char *out, size_t n) {
    static const char *RELEASES[] = {[7] = "3.0",  [8] = "3.1",  [9] = "3.2",  [11] = "3.3", [12] = "3.4",
                                     [13] = "4.0", [14] = "4.1", [15] = "4.2", [16] = "4.3", [19] = "4.3"};
    const char *rel = v / 32 < sizeof(RELEASES) / sizeof(*RELEASES) ? RELEASES[v / 32] : NULL;
    char reg = v % 32 == 0 ? 'J' : v % 32 == 1 ? 'U' : v % 32 == 2 ? 'E' : v % 32 == 6 ? 'K' : 0;
    if (v == 390) rel = "3.5";  // Korea's 3.5 shares 3.4's number range
    if (rel && reg) snprintf(out, n, "%s%c", rel, reg);
    else snprintf(out, n, "version %u", v);
}

void wii_info_read(wii_info *w) {
    memset(w, 0, sizeof(*w));
    CONF_Init();
    switch (CONF_GetRegion()) {
        case CONF_REGION_US: w->region = "USA"; break;
        case CONF_REGION_EU: w->region = "Europe"; break;
        case CONF_REGION_JP: w->region = "Japan"; break;
        case CONF_REGION_KR: w->region = "Korea"; break;
        case CONF_REGION_CN: w->region = "China"; break;
        default: w->region = "Unknown"; break;
    }
    int found;
    w->menu_version = stored_version(WII_MENU, &found);
    if (found) menu_name(w->menu_version, w->menu, sizeof(w->menu));
    else snprintf(w->menu, sizeof(w->menu), "Unknown");
    stored_version(CIOS_TITLE, &w->cios);

    // the file system's own count of free clusters, as Wii Menu blocks
    static u32 stats[8] ATTRIBUTE_ALIGN(32);
    w->free_blocks = -1;
    if (ISFS_GetStats(stats) >= 0 && stats[0]) w->free_blocks = (int)((u64)stats[1] * stats[0] / BLOCK);
}

// a JSON string, with quotes
static void json_str(FILE *f, const char *s) {
    fputc('"', f);
    for (; *s; s++) {
        unsigned char c = *s;
        if (c == '"' || c == '\\') fprintf(f, "\\%c", c);
        else if (c < 0x20) fprintf(f, "\\u%04x", c);
        else fputc(c, f);
    }
    fputc('"', f);
}

int wii_record_write(const char *root, const wii_info *w, const wii_title *t, int n, char *err, size_t errlen) {
    char dir[32], path[48];
    snprintf(dir, sizeof(dir), "%s/rewii", root);
    snprintf(path, sizeof(path), "%s/wii.json", dir);
    mkdir(dir, 0777);
    FILE *f = fopen(path, "w");
    if (!f) {
        snprintf(err, errlen, "couldn't write to the drive (%d)", errno);
        return -1;
    }
    char when[32] = "";
    time_t now = time(NULL);
    strftime(when, sizeof(when), "%Y-%m-%d %H:%M", localtime(&now));
    fprintf(f, "{\n  \"written_by\": \"ReWii Sync %s\",\n  \"written\": \"%s\",\n", SYNC_VERSION, when);
    fprintf(f, "  \"region\": \"%s\",\n  \"menu\": \"%s\",\n  \"menu_version\": %u,\n", w->region, w->menu,
            w->menu_version);
    fprintf(f, "  \"cios_249\": %s,\n  \"free_blocks\": %d,\n  \"channels\": [", w->cios ? "true" : "false",
            w->free_blocks);
    for (int i = 0; i < n; i++) {
        char code[5];
        title_code(t[i].title_id, code);
        fprintf(f, "%s\n    {\"id\": ", i ? "," : "");
        json_str(f, code);
        fprintf(f, ", \"title_id\": \"%016llx\", \"version\": %u, \"blocks\": %u, \"name\": ", t[i].title_id,
                t[i].version, t[i].blocks);
        json_str(f, t[i].name);
        fputc('}', f);
    }
    fprintf(f, "%s]\n}\n", n ? "\n  " : "");
    // libfat keeps writes in its cache until a flush: without fsync, switching the Wii
    // off could lose the record. A damaged record is ignored by ReWii.
    int bad = fflush(f) != 0;
    bad |= fsync(fileno(f)) != 0;
    bad |= fclose(f) != 0;
    if (bad) {
        snprintf(err, errlen, "couldn't write to the drive");
        return -1;
    }
    return 0;
}
