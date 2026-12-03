// Reading and installing channel WADs (ReWii Sync).
//
// A WAD is a header followed by sections, each starting on a 64-byte boundary:
// certificate chain, certificate revocation list, ticket, TMD, then the encrypted
// contents (each padded to 16 bytes and starting on a 64-byte boundary), then a footer.
// ES (the Wii's title installer) takes the contents still encrypted, as they are in
// the file, so installing is: ticket, TMD, each content, finish.
#include "wad.h"

#include <malloc.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define WAD_TYPE_INSTALLABLE 0x4973  // "Is"; "ib" (boot2) is refused
#define CHUNK (64 * 1024)
#define MAX_SECTION (1024 * 1024)  // certs, ticket and TMD are a few KB

typedef struct {
    u32 header_len;
    u16 type;
    u16 version;
    u32 certs_len;
    u32 crl_len;
    u32 tik_len;
    u32 tmd_len;
    u32 data_len;
    u32 footer_len;
} __attribute__((packed)) wad_header;

static u32 round_up(u32 n, u32 a) { return (n + a - 1) & ~(a - 1); }

void title_code(u64 title_id, char out[5]) {
    for (int i = 0; i < 4; i++) {
        char c = (char)((title_id >> (8 * (3 - i))) & 0xFF);
        out[i] = (c >= 0x20 && c < 0x7F) ? c : '?';
    }
    out[4] = 0;
}

// Read len bytes at off into a new 32-byte-aligned buffer (ES needs aligned buffers).
static u8 *read_at(FILE *f, u32 off, u32 len) {
    if (len == 0 || len > MAX_SECTION) return NULL;
    u8 *buf = memalign(32, round_up(len, 32));
    if (!buf) return NULL;
    if (fseek(f, off, SEEK_SET) != 0 || fread(buf, 1, len, f) != len) {
        free(buf);
        return NULL;
    }
    return buf;
}

typedef struct {
    FILE *f;
    wad_header h;
    u32 certs_off, crl_off, tik_off, tmd_off, data_off;
    u8 *tmd;  // signed blob
} wad_file;

static void wad_close(wad_file *w) {
    if (w->tmd) free(w->tmd);
    if (w->f) fclose(w->f);
    memset(w, 0, sizeof(*w));
}

static int wad_open(const char *path, wad_file *w, char *why, size_t whylen) {
    memset(w, 0, sizeof(*w));
    w->f = fopen(path, "rb");
    if (!w->f) {
        snprintf(why, whylen, "can't be read");
        return -1;
    }
    if (fread(&w->h, 1, sizeof(w->h), w->f) != sizeof(w->h) || w->h.header_len != 0x20) {
        snprintf(why, whylen, "isn't a WAD");
        return -1;
    }
    if (w->h.type != WAD_TYPE_INSTALLABLE) {
        snprintf(why, whylen, "is a kind of WAD Sync doesn't install");
        return -1;
    }
    w->certs_off = round_up(w->h.header_len, 64);
    w->crl_off = w->certs_off + round_up(w->h.certs_len, 64);
    w->tik_off = w->crl_off + round_up(w->h.crl_len, 64);
    w->tmd_off = w->tik_off + round_up(w->h.tik_len, 64);
    w->data_off = w->tmd_off + round_up(w->h.tmd_len, 64);
    w->tmd = read_at(w->f, w->tmd_off, w->h.tmd_len);
    if (!w->tmd || !IS_VALID_SIGNATURE((signed_blob *)w->tmd)) {
        snprintf(why, whylen, "has a damaged title record (TMD)");
        return -1;
    }
    tmd *t = SIGNATURE_PAYLOAD((signed_blob *)w->tmd);
    u32 need = sizeof(tmd) + t->num_contents * sizeof(tmd_content);
    if ((u8 *)t + need > w->tmd + w->h.tmd_len) {
        snprintf(why, whylen, "has a damaged title record (TMD)");
        return -1;
    }
    return 0;
}

// Is the installed title exactly the one in this TMD (same version, same contents)?
static int same_as_installed(tmd *t) {
    u32 size = 0;
    if (ES_GetStoredTMDSize(t->title_id, &size) < 0 || size == 0 || size > MAX_SECTION) return 0;
    signed_blob *stored = memalign(32, round_up(size, 32));
    if (!stored) return 0;
    int same = 0;
    if (ES_GetStoredTMD(t->title_id, stored, size) >= 0) {
        tmd *s = SIGNATURE_PAYLOAD(stored);
        same = s->title_version == t->title_version && s->num_contents == t->num_contents;
        for (u32 i = 0; same && i < t->num_contents; i++)
            same = memcmp(s->contents[i].hash, t->contents[i].hash, sizeof(sha1)) == 0;
    }
    free(stored);
    return same;
}

static int is_installed(u64 title_id) {
    u32 size = 0;
    return ES_GetStoredTMDSize(title_id, &size) >= 0 && size > 0;
}

void wad_inspect(const char *path, const char *name, wad_info *out) {
    memset(out, 0, sizeof(*out));
    snprintf(out->path, sizeof(out->path), "%s", path);
    snprintf(out->name, sizeof(out->name), "%s", name);
    wad_file w;
    if (wad_open(path, &w, out->why, sizeof(out->why)) < 0) {
        out->state = WAD_REFUSED;
        wad_close(&w);
        return;
    }
    tmd *t = SIGNATURE_PAYLOAD((signed_blob *)w.tmd);
    out->title_id = t->title_id;
    out->version = t->title_version;
    u64 bytes = 0;
    for (u32 i = 0; i < t->num_contents; i++) bytes += t->contents[i].size;
    out->blocks = (bytes + 128 * 1024 - 1) / (128 * 1024);
    if ((u32)(t->title_id >> 32) != TITLE_TYPE_CHANNEL) {
        // system menu, IOS, hidden and system channels: the ones that can brick
        out->state = WAD_REFUSED;
        snprintf(out->why, sizeof(out->why), "system title, never installed");
    } else if (same_as_installed(t)) {
        out->state = WAD_SAME;
    } else {
        out->state = is_installed(t->title_id) ? WAD_UPDATE : WAD_NEW;
    }
    wad_close(&w);
}

int wad_install(const wad_info *info, void (*progress)(u64 done, u64 total), char *err, size_t errlen) {
    wad_file w;
    char why[96];
    u8 *certs = NULL, *crl = NULL, *tik = NULL, *buf = NULL;
    int ret = -1, started = 0;
    if (info->state == WAD_REFUSED) {
        snprintf(err, errlen, "refused");
        return -1;
    }
    if (wad_open(info->path, &w, why, sizeof(why)) < 0) {
        snprintf(err, errlen, "%s", why);
        goto out;
    }
    tmd *t = SIGNATURE_PAYLOAD((signed_blob *)w.tmd);
    if ((u32)(t->title_id >> 32) != TITLE_TYPE_CHANNEL) {  // checked again: the file may have changed
        snprintf(err, errlen, "not an ordinary channel");
        goto out;
    }
    certs = read_at(w.f, w.certs_off, w.h.certs_len);
    tik = read_at(w.f, w.tik_off, w.h.tik_len);
    if (w.h.crl_len) crl = read_at(w.f, w.crl_off, w.h.crl_len);
    buf = memalign(32, CHUNK);
    if (!certs || !tik || !buf || (w.h.crl_len && !crl)) {
        snprintf(err, errlen, "can't read the WAD");
        goto out;
    }
    ret = ES_AddTicket((signed_blob *)tik, w.h.tik_len, (signed_blob *)certs, w.h.certs_len,
                       (signed_blob *)crl, w.h.crl_len);
    if (ret < 0) {
        snprintf(err, errlen, "ticket refused (%d)", ret);
        goto out;
    }
    ret = ES_AddTitleStart((signed_blob *)w.tmd, w.h.tmd_len, (signed_blob *)certs, w.h.certs_len,
                           (signed_blob *)crl, w.h.crl_len);
    if (ret < 0) {
        snprintf(err, errlen, "title refused (%d)", ret);
        goto out;
    }
    started = 1;
    u64 total = 0, done = 0;
    for (u32 i = 0; i < t->num_contents; i++) total += t->contents[i].size;
    u32 off = w.data_off;
    for (u32 i = 0; i < t->num_contents; i++) {
        tmd_content *c = &t->contents[i];
        u32 left = round_up((u32)c->size, 16);  // stored encrypted, padded to the AES block
        s32 cfd = ES_AddContentStart(t->title_id, c->cid);
        if (cfd < 0) {
            ret = cfd;
            snprintf(err, errlen, "content %u refused (%d)", (unsigned)i, ret);
            goto out;
        }
        if (fseek(w.f, off, SEEK_SET) != 0) {
            ret = -1;
            snprintf(err, errlen, "can't read content %u", (unsigned)i);
            goto out;
        }
        while (left > 0) {
            u32 n = left < CHUNK ? left : CHUNK;
            if (fread(buf, 1, n, w.f) != n) {
                ret = -1;
                snprintf(err, errlen, "the WAD ends early (content %u)", (unsigned)i);
                goto out;
            }
            ret = ES_AddContentData(cfd, buf, n);
            if (ret < 0) {
                snprintf(err, errlen, "writing content %u failed (%d)", (unsigned)i, ret);
                goto out;
            }
            left -= n;
            done += n;
            if (progress) progress(done > total ? total : done, total);
        }
        ret = ES_AddContentFinish(cfd);
        if (ret < 0) {
            snprintf(err, errlen, "content %u is damaged (%d)", (unsigned)i, ret);
            goto out;
        }
        off += round_up(round_up((u32)c->size, 16), 64);
    }
    ret = ES_AddTitleFinish();
    if (ret < 0) {
        snprintf(err, errlen, "couldn't finish (%d)", ret);
        goto out;
    }
    started = 0;
    ret = 0;
out:
    if (started) ES_AddTitleCancel();
    if (buf) free(buf);
    if (tik) free(tik);
    if (crl) free(crl);
    if (certs) free(certs);
    wad_close(&w);
    return ret < 0 ? ret : 0;
}
