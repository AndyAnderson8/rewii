#include "gfx.h"

#include <malloc.h>
#include <math.h>
#include <string.h>

int gfx_w = 640, gfx_h = 480;

static GXRModeObj *rmode;
static u32 *xfb[2];
static int cur;
static u32 *canvas;

void gfx_init(void) {
    VIDEO_Init();
    rmode = VIDEO_GetPreferredMode(NULL);
    gfx_w = rmode->fbWidth;
    gfx_h = rmode->xfbHeight;
    for (int i = 0; i < 2; i++) xfb[i] = MEM_K0_TO_K1(SYS_AllocateFramebuffer(rmode));
    canvas = memalign(32, gfx_w * gfx_h * 4);
    VIDEO_Configure(rmode);
    VIDEO_ClearFrameBuffer(rmode, xfb[0], COLOR_BLACK);
    VIDEO_SetNextFramebuffer(xfb[0]);
    VIDEO_SetBlack(false);
    VIDEO_Flush();
    VIDEO_WaitVSync();
    if (rmode->viTVMode & VI_NON_INTERLACE) VIDEO_WaitVSync();
}

// RGB to the TV's Y'CbCr (BT.601), two pixels per 32-bit word
void gfx_present(void) {
    cur ^= 1;
    u32 *out = xfb[cur];
    const u32 *in = canvas;
    int pairs = gfx_w * gfx_h / 2;
    for (int i = 0; i < pairs; i++) {
        u32 a = in[2 * i], b = in[2 * i + 1];
        int r1 = (a >> 16) & 255, g1 = (a >> 8) & 255, b1 = a & 255;
        int r2 = (b >> 16) & 255, g2 = (b >> 8) & 255, b2 = b & 255;
        int y1 = (16 << 8) + 66 * r1 + 129 * g1 + 25 * b1;
        int y2 = (16 << 8) + 66 * r2 + 129 * g2 + 25 * b2;
        int r = r1 + r2, g = g1 + g2, bb = b1 + b2;
        int cb = (128 << 9) - 38 * r - 74 * g + 112 * bb;
        int cr = (128 << 9) + 112 * r - 94 * g - 18 * bb;
        out[i] = ((u32)(y1 >> 8) << 24) | ((u32)(cb >> 9) << 16) | ((u32)(y2 >> 8) << 8) | (u32)(cr >> 9);
    }
    DCFlushRange(out, gfx_w * gfx_h * 2);
    VIDEO_SetNextFramebuffer(out);
    VIDEO_Flush();
    VIDEO_WaitVSync();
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

void gfx_clear(u32 color) {
    for (int i = 0; i < gfx_w * gfx_h; i++) canvas[i] = color;
}

void gfx_rect(int x, int y, int w, int h, u32 color) {
    for (int j = y; j < y + h; j++)
        for (int i = x; i < x + w; i++) blend(i, j, color, 255);
}

// coverage of a pixel at distance d from a circle's centre, radius r (smooth edge)
static int cover(float d, float r) {
    float a = r + 0.5f - d;
    if (a <= 0) return 0;
    if (a >= 1) return 255;
    return (int)(a * 255);
}

void gfx_round_rect(int x, int y, int w, int h, int r, u32 color) {
    for (int j = 0; j < h; j++) {
        for (int i = 0; i < w; i++) {
            int dx = 0, dy = 0;
            if (i < r) dx = r - i;
            else if (i >= w - r) dx = i - (w - r - 1);
            if (j < r) dy = r - j;
            else if (j >= h - r) dy = j - (h - r - 1);
            if (dx && dy) blend(x + i, y + j, color, cover(sqrtf((dx - 0.5f) * (dx - 0.5f) + (dy - 0.5f) * (dy - 0.5f)), r));
            else blend(x + i, y + j, color, 255);
        }
    }
}

void gfx_circle(int cx, int cy, int r, u32 color) {
    for (int j = -r - 1; j <= r + 1; j++)
        for (int i = -r - 1; i <= r + 1; i++) blend(cx + i, cy + j, color, cover(sqrtf(i * i + j * j), r));
}

void gfx_image(const image *im, int x, int y) {
    const u8 *p = im->rgba;
    for (int j = 0; j < im->h; j++)
        for (int i = 0; i < im->w; i++, p += 4) blend(x + i, y + j, RGB(p[0], p[1], p[2]), p[3]);
}

static const glyph *glyph_of(const font *f, char ch) {
    unsigned c = (unsigned char)ch;
    if (c < f->first || c > f->last) c = '?';
    return &f->g[c - f->first];
}

int gfx_text(const font *f, int x, int y, const char *s, u32 color) {
    int x0 = x;
    for (; *s; s++) {
        const glyph *g = glyph_of(f, *s);
        const u8 *px = f->px + g->off;
        for (int j = 0; j < g->h; j++)
            for (int i = 0; i < g->w; i++) blend(x + g->x + i, y + g->y + j, color, px[j * g->w + i]);
        x += g->adv;
    }
    return x - x0;
}

int gfx_text_width(const font *f, const char *s) {
    int w = 0;
    for (; *s; s++) w += glyph_of(f, *s)->adv;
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
        n--;
    }
    while (n > 0 && buf[n - 1] == ' ') buf[--n] = 0;
    strcpy(buf + n, "...");
    return gfx_text(f, x, y, buf, color);
}

int gfx_text_wrap(const font *f, int x, int y, const char *s, int max_w, int line_h, u32 color) {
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
        gfx_text(f, x, y, line, color);
        y += line_h;
        s += best;
        while (*s == ' ') s++;
    }
    return y;
}
