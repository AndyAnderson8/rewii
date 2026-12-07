#include "gfx.h"

#include <malloc.h>
#include <math.h>
#include <stdlib.h>
#include <string.h>

int gfx_w = 640, gfx_h = 480;

// On a Wii set to 16:9 the TV spreads the picture a third wider, so the canvas is a third
// wider than the frame (854 x 480) and each row is squeezed into it on the way to the TV
// (an average of the canvas pixels each frame pixel covers). Shapes then come out round.
static int tv_w = 640;
static int wide;
#define MAX_TV_W 720
static u16 col_at[MAX_TV_W];      // the first canvas pixel a frame pixel covers
static u8 col_wt[MAX_TV_W][3];    // how much of it and the next two (of 255)

static GXRModeObj *rmode;
static u32 *xfb[2];
static int cur;
static u32 *canvas, *shown;  // what is drawn, and what is on the TV
static u32 *saved, *mix;     // gfx_save's copy, and gfx_present_fade's frames

void gfx_init(void) {
    VIDEO_Init();
    rmode = VIDEO_GetPreferredMode(NULL);
    tv_w = rmode->fbWidth;
    gfx_h = rmode->xfbHeight;
    CONF_Init();
    wide = CONF_GetAspectRatio() == CONF_ASPECT_16_9 && tv_w <= MAX_TV_W;
    gfx_w = wide ? (tv_w * 4 / 3 + 1) & ~1 : tv_w;
    for (int x = 0; wide && x < tv_w; x++) {
        // frame pixel x covers canvas [x * gfx_w / tv_w, (x + 1) * gfx_w / tv_w), in 1/tv_w steps
        int from = x * gfx_w, to = (x + 1) * gfx_w, first = from / tv_w, left = 255;
        col_at[x] = (u16)first;
        for (int k = 0; k < 3; k++) {
            int lo = (first + k) * tv_w, hi = lo + tv_w;
            int part = (hi < to ? hi : to) - (lo > from ? lo : from);
            int wt = part > 0 ? part * 255 / gfx_w : 0;
            if (k == 2 || first + k + 1 >= gfx_w || hi >= to) wt = left;  // the rest, so they add up
            col_wt[x][k] = (u8)wt;
            left -= wt;
            if (left <= 0) break;
        }
    }
    for (int i = 0; i < 2; i++) xfb[i] = MEM_K0_TO_K1(SYS_AllocateFramebuffer(rmode));
    u32 **bufs[] = {&canvas, &shown, &saved, &mix};
    for (size_t i = 0; i < sizeof(bufs) / sizeof(*bufs); i++) {
        *bufs[i] = memalign(32, gfx_w * gfx_h * 4);
        if (!*bufs[i]) exit(1);  // without them there's no picture to say so with
        memset(*bufs[i], 0, gfx_w * gfx_h * 4);
    }
    VIDEO_Configure(rmode);
    VIDEO_ClearFrameBuffer(rmode, xfb[0], COLOR_BLACK);
    VIDEO_SetNextFramebuffer(xfb[0]);
    VIDEO_SetBlack(false);
    VIDEO_Flush();
    VIDEO_WaitVSync();
    if (rmode->viTVMode & VI_NON_INTERLACE) VIDEO_WaitVSync();
}

// RGB to the TV's Y'CbCr (BT.601), two pixels per 32-bit word
static inline u32 pair(u32 a, u32 b) {
    int r1 = (a >> 16) & 255, g1 = (a >> 8) & 255, b1 = a & 255;
    int r2 = (b >> 16) & 255, g2 = (b >> 8) & 255, b2 = b & 255;
    int y1 = (16 << 8) + 66 * r1 + 129 * g1 + 25 * b1;
    int y2 = (16 << 8) + 66 * r2 + 129 * g2 + 25 * b2;
    int r = r1 + r2, g = g1 + g2, bb = b1 + b2;
    int cb = (128 << 9) - 38 * r - 74 * g + 112 * bb;
    int cr = (128 << 9) + 112 * r - 94 * g - 18 * bb;
    return ((u32)(y1 >> 8) << 24) | ((u32)(cb >> 9) << 16) | ((u32)(y2 >> 8) << 8) | (u32)(cr >> 9);
}

// Frame pixel x of a canvas row: the row's pixel itself, or on 16:9 the average of the
// ones it covers
static inline u32 tv_pixel(const u32 *row, int x) {
    if (!wide) return row[x];
    const u8 *wt = col_wt[x];
    const u32 *p = &row[col_at[x]];
    u32 r = 0, g = 0, b = 0;
    for (int k = 0; k < 3; k++) {
        if (!wt[k]) continue;  // (a pixel it only just touches)
        r += ((p[k] >> 16) & 255) * wt[k];
        g += ((p[k] >> 8) & 255) * wt[k];
        b += (p[k] & 255) * wt[k];
    }
    return RGB(r / 255, g / 255, b / 255);
}

// Frame pixels [x0, x1) of row y (x0 and x1 even) from canvas row y
static void row_to_tv(const u32 *in, u32 *out, int y, int x0, int x1) {
    const u32 *row = &in[y * gfx_w];
    u32 *o = &out[(y * tv_w + x0) / 2];
    for (int x = x0; x < x1; x += 2) *o++ = pair(tv_pixel(row, x), tv_pixel(row, x + 1));
}

static void to_tv(const u32 *in) {
    cur ^= 1;
    u32 *out = xfb[cur];
    for (int y = 0; y < gfx_h; y++) row_to_tv(in, out, y, 0, tv_w);
    DCFlushRange(out, tv_w * gfx_h * 2);
    VIDEO_SetNextFramebuffer(out);
    VIDEO_Flush();
    VIDEO_WaitVSync();
}

void gfx_present(void) {
    to_tv(canvas);
    memcpy(shown, canvas, gfx_w * gfx_h * 4);
}

void gfx_present_fade(int frames) {
    int n = gfx_w * gfx_h;
    for (int f = 1; f < frames; f++) {
        u32 a = f * 256 / frames, b = 256 - a;
        for (int i = 0; i < n; i++) {
            u32 p = shown[i], q = canvas[i];
            // red and blue together, then green
            u32 rb = (((p & 0xff00ff) * b + (q & 0xff00ff) * a) >> 8) & 0xff00ff;
            u32 g = (((p & 0xff00) * b + (q & 0xff00) * a) >> 8) & 0xff00;
            mix[i] = rb | g;
        }
        to_tv(mix);
    }
    gfx_present();
}

static inline void blend(int x, int y, u32 c, int a) {
    if (x < 0 || y < 0 || x >= gfx_w || y >= gfx_h || a <= 0) return;
    u32 *p = &canvas[y * gfx_w + x];
    if (a >= 255) {
        *p = c;
        return;
    }
    u32 d = *p;
    int r = (((c >> 16) & 255) * a + ((d >> 16) & 255) * (255 - a)) / 255;
    int g = (((c >> 8) & 255) * a + ((d >> 8) & 255) * (255 - a)) / 255;
    int b = ((c & 255) * a + (d & 255) * (255 - a)) / 255;
    *p = RGB(r, g, b);
}

void gfx_save(void) { memcpy(saved, canvas, gfx_w * gfx_h * 4); }
void gfx_restore(void) { memcpy(canvas, saved, gfx_w * gfx_h * 4); }

static void clip(int *x, int *y, int *w, int *h) {
    if (*x < 0) *w += *x, *x = 0;
    if (*y < 0) *h += *y, *y = 0;
    if (*x + *w > gfx_w) *w = gfx_w - *x;
    if (*y + *h > gfx_h) *h = gfx_h - *y;
    *x &= ~1, *w = (*w + 2) & ~1;  // whole pixel pairs
    if (*x + *w > gfx_w) *w = gfx_w - *x;
}

void gfx_restore_rect(int x, int y, int w, int h) {
    clip(&x, &y, &w, &h);
    if (w <= 0 || h <= 0) return;
    for (int j = y; j < y + h; j++) memcpy(&canvas[j * gfx_w + x], &saved[j * gfx_w + x], w * 4);
}

void gfx_present_rect(int x, int y, int w, int h) {
    clip(&x, &y, &w, &h);
    if (w <= 0 || h <= 0) return;
    // the frame pixels that cover canvas [x, x + w), in whole pairs
    int x0 = (x * tv_w / gfx_w) & ~1, x1 = ((x + w) * tv_w / gfx_w + 2) & ~1;
    if (x1 > tv_w) x1 = tv_w;
    u32 *out = xfb[cur];  // straight onto the frame being shown
    for (int j = y; j < y + h; j++) {
        row_to_tv(canvas, out, j, x0, x1);
        DCFlushRange(&out[(j * tv_w + x0) / 2], (x1 - x0) * 2);
    }
}

void gfx_clear(u32 color) {
    for (int i = 0; i < gfx_w * gfx_h; i++) canvas[i] = color;
}

void gfx_rect(int x, int y, int w, int h, u32 color) {
    for (int j = y; j < y + h; j++)
        for (int i = x; i < x + w; i++) blend(i, j, color, 255);
}

void gfx_shade(int x, int y, int w, int h, u32 color, int alpha) {
    for (int j = y; j < y + h; j++)
        for (int i = x; i < x + w; i++) blend(i, j, color, alpha);
}

// coverage of a pixel at distance d from a circle's centre, radius r (smooth edge)
static int cover(float d, float r) {
    float a = r + 0.5f - d;
    if (a <= 0) return 0;
    if (a >= 1) return 255;
    return (int)(a * 255);
}

void gfx_image(const image *im, int x, int y) {
    const u8 *p = im->rgba;
    for (int j = 0; j < im->h; j++)
        for (int i = 0; i < im->w; i++, p += 4) blend(x + i, y + j, RGB(p[0], p[1], p[2]), p[3]);
}

// next character of UTF-8 text (only up to U+00FF is drawn; anything else shows as '?')
static unsigned next_char(const char **s) {
    const unsigned char *p = (const unsigned char *)*s;
    unsigned c = *p++;
    if (c >= 0xC0) {
        unsigned extra = c >= 0xF0 ? 3 : c >= 0xE0 ? 2 : 1;
        c &= 0x3F >> extra;
        while (extra-- && (*p & 0xC0) == 0x80) c = (c << 6) | (*p++ & 0x3F);
    }
    *s = (const char *)p;
    return c;
}

static const glyph *glyph_of(const font *f, unsigned c) {
    if (c < f->first || c > f->last) c = '?';
    return &f->g[c - f->first];
}

int gfx_text(const font *f, int x, int y, const char *s, u32 color) {
    int x0 = x;
    while (*s) {
        const glyph *g = glyph_of(f, next_char(&s));
        const u8 *px = f->px + g->off;
        for (int j = 0; j < g->h; j++)
            for (int i = 0; i < g->w; i++) blend(x + g->x + i, y + g->y + j, color, px[j * g->w + i]);
        x += g->adv;
    }
    return x - x0;
}

int gfx_text_width(const font *f, const char *s) {
    int w = 0;
    while (*s) w += glyph_of(f, next_char(&s))->adv;
    return w;
}

int gfx_text_fit(const font *f, int x, int y, const char *s, int max_w, u32 color) {
    if (gfx_text_width(f, s) <= max_w) return gfx_text(f, x, y, s, color);
    char buf[256];
    int n = strlen(s);
    if (n > 250) n = 250;
    int dots = gfx_text_width(f, "...");
    while (n > 0) {
        memcpy(buf, s, n);
        buf[n] = 0;
        if (gfx_text_width(f, buf) + dots <= max_w) break;
        do n--;
        while (n > 0 && (s[n] & 0xC0) == 0x80);
    }
    while (n > 0 && buf[n - 1] == ' ') buf[--n] = 0;
    memcpy(buf + n, "...", 4);  // n <= 250, buf holds 256
    return gfx_text(f, x, y, buf, color);
}

static int wrap(const font *f, int x, int y, const char *s, int max_w, int line_h, u32 color, int center, int draw) {
    char line[256];
    while (*s) {
        // take as many words as fit
        int best = 0, n = 0;
        while (s[n]) {
            int end = n;
            while (s[end] && s[end] != ' ') end++;
            if (end > 250) break;
            memcpy(line, s, end);
            line[end] = 0;
            if (best && gfx_text_width(f, line) > max_w) break;
            best = end;
            if (!s[end]) break;
            n = end + 1;
        }
        if (!best) best = strlen(s) < 250 ? strlen(s) : 250;
        memcpy(line, s, best);
        line[best] = 0;
        if (draw) gfx_text(f, center ? x - gfx_text_width(f, line) / 2 : x, y, line, color);
        y += line_h;
        s += best;
        while (*s == ' ') s++;
    }
    return y;
}

int gfx_text_wrap(const font *f, int x, int y, const char *s, int max_w, int line_h, u32 color, int center) {
    return wrap(f, x, y, s, max_w, line_h, color, center, 1);
}

int gfx_text_wrap_height(const font *f, const char *s, int max_w, int line_h) {
    return wrap(f, 0, 0, s, max_w, line_h, 0, 0, 0);
}

void gfx_arc(int cx, int cy, int r, int thick, float start, float len, u32 color) {
    float ro = r, ri = r - thick;
    for (int j = -r - 1; j <= r + 1; j++)
        for (int i = -r - 1; i <= r + 1; i++) {
            float d = sqrtf(i * i + j * j);
            int a = cover(d, ro);
            int inner = 255 - cover(d, ri);
            if (inner < a) a = inner;
            if (a <= 0) continue;
            float ang = atan2f(i, -j) * 57.29578f;  // 0 at 12 o'clock, clockwise
            if (ang < 0) ang += 360;
            float rel = ang - start;
            while (rel < 0) rel += 360;
            while (rel >= 360) rel -= 360;
            if (rel <= len) blend(cx + i, cy + j, color, a);
        }
}
