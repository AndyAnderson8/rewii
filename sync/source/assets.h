// Made by tools/mkassets.py. Don't edit.
#ifndef REWII_SYNC_ASSETS_H
#define REWII_SYNC_ASSETS_H
#include <gccore.h>

typedef struct { u16 w, h; const u8 *rgba; } image;
// one character: size of its picture, where it goes from the pen (y from the
// baseline), how far the pen moves, and where its picture starts in px
typedef struct { u8 w, h; s8 x, y; u8 adv; u32 off; } glyph;
typedef struct { u8 ascent, descent, first, last; const glyph *g; const u8 *px; } font;

extern const image logo, logo_small, pointer;
extern const font font_body;
extern const font font_bold;
extern const font font_small;
extern const font font_small_bold;
extern const font font_name;
extern const font font_heading;
extern const font font_title;

#endif
