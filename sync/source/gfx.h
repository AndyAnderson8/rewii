// A small software renderer: draw into an RGB canvas, then show it.
#ifndef REWII_SYNC_GFX_H
#define REWII_SYNC_GFX_H

#include <gccore.h>

#include "assets.h"

#define RGB(r, g, b) (((u32)(r) << 16) | ((u32)(g) << 8) | (u32)(b))

extern int gfx_w, gfx_h;  // canvas size (640 x 480, or 574 high on PAL)

void gfx_init(void);
void gfx_present(void);  // show the canvas on the TV
void gfx_present_fade(int frames);  // show it, cross-fading from what was shown before

// Keep what is drawn so far, and go back to it (to draw the pointer over a still screen)
void gfx_save(void);
void gfx_restore(void);
// Restore just a rectangle from what was kept, and put just a rectangle on the TV
// (cheap updates for the pointer)
void gfx_restore_rect(int x, int y, int w, int h);
void gfx_present_rect(int x, int y, int w, int h);

void gfx_clear(u32 color);
void gfx_rect(int x, int y, int w, int h, u32 color);
void gfx_shade(int x, int y, int w, int h, u32 color, int alpha);  // see-through
void gfx_round_rect(int x, int y, int w, int h, int r, u32 color);
void gfx_circle(int cx, int cy, int r, u32 color);
void gfx_gradient(int y, int h, u32 top, u32 bottom);  // full width
// part of a ring: start and length in degrees, clockwise from 12 o'clock
void gfx_arc(int cx, int cy, int r, int thick, float start, float len, u32 color);
void gfx_line(int x0, int y0, int x1, int y1, int thick, u32 color);  // round ends
void gfx_image(const image *im, int x, int y);

// Text with its baseline at y. Returns the width drawn.
int gfx_text(const font *f, int x, int y, const char *s, u32 color);
int gfx_text_width(const font *f, const char *s);
// Draws s cut with "..." to fit max_w.
int gfx_text_fit(const font *f, int x, int y, const char *s, int max_w, u32 color);
// Word-wraps s into lines no wider than max_w, starting at x, or centred on x when
// center is set. Returns the y below the last line.
int gfx_text_wrap(const font *f, int x, int y, const char *s, int max_w, int line_h, u32 color, int center);
// The height gfx_text_wrap would take.
int gfx_text_wrap_height(const font *f, const char *s, int max_w, int line_h);

#endif
