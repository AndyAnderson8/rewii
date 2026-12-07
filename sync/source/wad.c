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

#include "sha1.h"
#include "titles.h"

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

static u64 round_up(u64 n, u64 a) { return (n + a - 1) & ~(a - 1); }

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
    u8 *buf = memalign(32, (u32)round_up(len, 32));
    if (!buf) return NULL;
    if (fseek(f, (long)off, SEEK_SET) != 0 || fread(buf, 1, len, f) != len) {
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

// Opens a WAD and reads its TMD, checking that every section and content is inside the
// file (the lengths come from the file, so they are added up in 64 bits).
static int open_failed(wad_file *w, FILE *f) {
    fclose(f);
    wad_close(w);
    return -1;
}

static int wad_open(const char *path, wad_file *w, char *why, size_t whylen) {
    memset(w, 0, sizeof(*w));
    FILE *f = fopen(path, "rb");
    if (!f) {
        snprintf(why, whylen, "can't be read");
        return -1;
    }
    if (fread(&w->h, 1, sizeof(w->h), f) != sizeof(w->h) || w->h.header_len != 0x20) {
        snprintf(why, whylen, "isn't a WAD");
        return open_failed(w, f);
    }
    if (w->h.type != WAD_TYPE_INSTALLABLE) {
        snprintf(why, whylen, "is a kind of WAD Sync doesn't install");
        return open_failed(w, f);
    }
    long size = fseek(f, 0, SEEK_END) == 0 ? ftell(f) : -1;
    u64 certs = round_up(w->h.header_len, 64), crl = certs + round_up(w->h.certs_len, 64);
    u64 tik_at = crl + round_up(w->h.crl_len, 64), tmd_at = tik_at + round_up(w->h.tik_len, 64);
    u64 data = tmd_at + round_up(w->h.tmd_len, 64);
    if (size < 0 || data > (u64)size || w->h.tmd_len > MAX_SECTION) {
        snprintf(why, whylen, "is cut short or damaged");
        return open_failed(w, f);
    }
    w->certs_off = (u32)certs, w->crl_off = (u32)crl, w->tik_off = (u32)tik_at, w->tmd_off = (u32)tmd_at;
    w->data_off = (u32)data;
    w->tmd = read_at(f, w->tmd_off, w->h.tmd_len);
    if (!w->tmd || !tmd_fits((signed_blob *)w->tmd, w->h.tmd_len)) {
        snprintf(why, whylen, "has a damaged title record (TMD)");
        return open_failed(w, f);
    }
    const tmd *t = SIGNATURE_PAYLOAD((signed_blob *)w->tmd);
    u64 end = data;
    for (u32 i = 0; i < t->num_contents; i++) end += round_up(round_up(t->contents[i].size, 16), 64);
    if (end > (u64)size + 63) {  // the last content needn't be padded to 64
        snprintf(why, whylen, "is cut short");
        return open_failed(w, f);
    }
    w->f = f;
    return 0;
}

void wad_inspect(const char *path, wad_info *out) {
    memset(out, 0, sizeof(*out));
    snprintf(out->path, sizeof(out->path), "%s", path);
    wad_file w;
    if (wad_open(path, &w, out->why, sizeof(out->why)) < 0) {
        out->state = WAD_REFUSED;
        wad_close(&w);
        return;
    }
    const tmd *t = SIGNATURE_PAYLOAD((signed_blob *)w.tmd);
    out->title_id = t->title_id;
    out->version = t->title_version;
    u64 bytes = 0;
    for (u32 i = 0; i < t->num_contents; i++) bytes += t->contents[i].size;
    out->blocks = wii_blocks(bytes);
    signed_blob *stored = NULL;
    if ((u32)(t->title_id >> 32) != TITLE_TYPE_CHANNEL) {
        // system menu, IOS, hidden and system channels: the ones that can brick
        out->state = WAD_REFUSED;
        snprintf(out->why, sizeof(out->why), "it's a system title, which Sync never installs");
    } else if ((stored = title_stored_tmd(t->title_id)) == NULL ||
               !title_has_contents(t->title_id, SIGNATURE_PAYLOAD(stored))) {
        out->state = WAD_NEW;
    } else {
        const tmd *s = SIGNATURE_PAYLOAD(stored);
        int same = s->title_version == t->title_version && s->num_contents == t->num_contents;
        for (u32 i = 0; same && i < t->num_contents; i++)
            same = memcmp(s->contents[i].hash, t->contents[i].hash, sizeof(sha1)) == 0;
        out->installed = s->title_version;
        out->state = same ? WAD_SAME : t->title_version < s->title_version ? WAD_OLDER : WAD_UPDATE;
    }
    free(stored);
    wad_close(&w);
}

int wad_content_is(const char *path, u16 index, const char *file_path) {
    wad_file w;
    char why[96];
    if (wad_open(path, &w, why, sizeof(why)) < 0) {
        wad_close(&w);
        return -1;
    }
    const tmd *t = SIGNATURE_PAYLOAD((signed_blob *)w.tmd);
    const tmd_content *c = NULL;
    for (u32 i = 0; i < t->num_contents; i++)
        if (t->contents[i].index == index) c = &t->contents[i];
    int result = -1;
    FILE *f = c ? fopen(file_path, "rb") : NULL;
    long size = f && fseek(f, 0, SEEK_END) == 0 ? ftell(f) : -1;
    if (size >= 0 && (u64)size != c->size) {
        result = 0;
    } else if (size > 0 && size <= 16 * 1024 * 1024) {
        // the same size: compare the SHA-1 the TMD has for it
        u8 *buf = malloc((size_t)size);
        u8 hash[20];
        if (buf && fseek(f, 0, SEEK_SET) == 0 && fread(buf, 1, (size_t)size, f) == (size_t)size) {
            sha1_digest(buf, (size_t)size, hash);
            result = memcmp(hash, c->hash, sizeof(hash)) == 0;
        }
        free(buf);
    }
    if (f) fclose(f);
    wad_close(&w);
    return result;
}

// The ticket is for this title (a WAD can pair any ticket with its TMD, and ES adds the
// ticket before it looks at the TMD)
static int ticket_matches(const u8 *ticket, u32 len, u64 title_id) {
    const signed_blob *s = (const signed_blob *)ticket;
    if (len < sizeof(u32) || !IS_VALID_SIGNATURE(s) || SIGNED_TIK_SIZE(s) > len) return 0;
    return ((const tik *)SIGNATURE_PAYLOAD(s))->titleid == title_id;
}

int wad_install(const wad_info *info, void (*progress)(u64 done, u64 total), char *err, size_t errlen) {
    wad_file w;
    char why[96];
    u8 *certs = NULL, *crl = NULL, *ticket = NULL, *buf = NULL;
    int ret = -1, started = 0;
    const tmd *t = NULL;
    u64 total = 0, done = 0;
    u32 off = 0;
    if (info->state == WAD_REFUSED) {
        snprintf(err, errlen, "refused");
        return -1;
    }
    if (wad_open(info->path, &w, why, sizeof(why)) < 0) {
        snprintf(err, errlen, "%s", why);
        goto out;
    }
    t = SIGNATURE_PAYLOAD((signed_blob *)w.tmd);
    // checked again: the file may have changed since it was inspected
    if ((u32)(t->title_id >> 32) != TITLE_TYPE_CHANNEL || t->title_id != info->title_id) {
        snprintf(err, errlen, "the WAD changed on the drive");
        goto out;
    }
    certs = read_at(w.f, w.certs_off, w.h.certs_len);
    ticket = read_at(w.f, w.tik_off, w.h.tik_len);
    if (w.h.crl_len) crl = read_at(w.f, w.crl_off, w.h.crl_len);
    buf = memalign(32, CHUNK);
    if (!certs || !ticket || !buf || (w.h.crl_len && !crl)) {
        snprintf(err, errlen, "can't read the WAD");
        goto out;
    }
    if (!ticket_matches(ticket, w.h.tik_len, t->title_id)) {
        snprintf(err, errlen, "its ticket is for another title");
        goto out;
    }
    ret = ES_AddTicket((signed_blob *)ticket, w.h.tik_len, (signed_blob *)certs, w.h.certs_len, (signed_blob *)crl,
                       w.h.crl_len);
    if (ret < 0) {
        snprintf(err, errlen, "ticket refused (%d)", ret);
        goto out;
    }
    ret = ES_AddTitleStart((signed_blob *)w.tmd, w.h.tmd_len, (signed_blob *)certs, w.h.certs_len, (signed_blob *)crl,
                           w.h.crl_len);
    if (ret < 0) {
        snprintf(err, errlen, "title refused (%d)", ret);
        goto out;
    }
    started = 1;
    for (u32 i = 0; i < t->num_contents; i++) total += t->contents[i].size;
    off = w.data_off;
    for (u32 i = 0; i < t->num_contents; i++) {
        const tmd_content *c = &t->contents[i];
        u64 left = round_up(c->size, 16);  // stored encrypted, padded to the AES block
        s32 cfd = ES_AddContentStart(t->title_id, c->cid);
        if (cfd < 0) {
            ret = cfd;
            snprintf(err, errlen, "content %u refused (%d)", (unsigned)i, ret);
            goto out;
        }
        if (fseek(w.f, (long)off, SEEK_SET) != 0) {
            ret = -1;
            snprintf(err, errlen, "can't read content %u", (unsigned)i);
            goto out;
        }
        while (left > 0) {
            u32 n = left < CHUNK ? (u32)left : CHUNK;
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
        off += (u32)round_up(round_up(c->size, 16), 64);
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
    free(buf);
    free(ticket);
    free(crl);
    free(certs);
    wad_close(&w);
    return ret < 0 ? ret : 0;
}
