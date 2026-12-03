#include "ui.h"

#include <stdlib.h>
#include <string.h>
#include <wiiuse/wpad.h>

#define MAX_W 64

typedef struct {
    int kind, id, x, y, w, h;
} widget;

static widget ws[MAX_W];
static int nws;
static int fkind = W_BUTTON, fid = -1;  // the focus
static int px = -1, py = -1;            // the pointer, or -1 when it's off the screen

void ui_init(void) {
    WPAD_Init();
    PAD_Init();
    WPAD_SetDataFormat(WPAD_CHAN_ALL, WPAD_FMT_BTNS_ACC_IR);
    WPAD_SetVRes(WPAD_CHAN_ALL, gfx_w, gfx_h);
}

void ui_begin(void) { nws = 0; }

void ui_add(int kind, int id, int x, int y, int w, int h) {
    if (nws < MAX_W) ws[nws++] = (widget){kind, id, x, y, w, h};
}

int ui_focused(int kind, int id) { return fkind == kind && fid == id; }
void ui_focus(int kind, int id) { fkind = kind, fid = id; }
int ui_focus_kind(void) { return fkind; }
int ui_focus_id(void) { return fid; }

int ui_has(int kind, int id) {
    for (int i = 0; i < nws; i++)
        if (ws[i].kind == kind && ws[i].id == id) return 1;
    return 0;
}

static widget *focused(void) {
    for (int i = 0; i < nws; i++)
        if (ws[i].kind == fkind && ws[i].id == fid) return &ws[i];
    return NULL;
}

// the nearest widget in a direction (dx, dy one of -1/0/1)
static widget *neighbour(widget *f, int dx, int dy) {
    int fx = f->x + f->w / 2, fy = f->y + f->h / 2;
    widget *best = NULL;
    int best_score = 1 << 30;
    for (int i = 0; i < nws; i++) {
        widget *c = &ws[i];
        if (c == f) continue;
        int cx = c->x + c->w / 2, cy = c->y + c->h / 2;
        int along, across;
        if (dy) {
            if (dy > 0 ? c->y < f->y + f->h - 2 : c->y + c->h > f->y + 2) continue;
            // the nearest line of widgets first (tabs, buttons, the next table row), then
            // the one closest across in it
            int gap = dy > 0 ? c->y - (f->y + f->h) : f->y - (c->y + c->h);
            along = (gap < 0 ? 0 : gap) * 10000, across = cx > fx ? cx - fx : fx - cx;
        } else {
            if (dx > 0 ? c->x < f->x + f->w - 2 : c->x + c->w > f->x + 2) continue;
            along = (cx - fx) * dx, across = cy > fy ? cy - fy : fy - cy;
        }
        int score = along + 3 * across;
        if (score < best_score) best_score = score, best = c;
    }
    return best;
}

static int hit(int x, int y) {
    for (int i = nws - 1; i >= 0; i--)
        if (x >= ws[i].x && x < ws[i].x + ws[i].w && y >= ws[i].y && y < ws[i].y + ws[i].h) return i;
    return -1;
}

ui_ev ui_wait(void) {
    if (!focused() && nws) fkind = ws[0].kind, fid = ws[0].id;
    gfx_save();
    int last_px = -2, last_py = -2;
    for (;;) {
        WPAD_ScanPads();
        PAD_ScanPads();
        u32 w = 0;
        u16 p = 0;
        int npx = -1, npy = -1;
        for (int c = 0; c < 4; c++) {
            w |= WPAD_ButtonsDown(c);
            p |= PAD_ButtonsDown(c);
            ir_t ir;
            WPAD_IR(c, &ir);
            if (npx < 0 && ir.valid) npx = ir.x, npy = ir.y;
        }
        px = npx, py = npy;
        // A first, so a press isn't lost while the pointer is still moving: with the pointer
        // on the screen, A acts on what it points at (or nothing), else on the focus
        if ((w & WPAD_BUTTON_A) || (p & PAD_BUTTON_A)) {
            if (px < 0) return EV_ACTIVATE;
            int i = hit(px, py);
            if (i >= 0) {
                fkind = ws[i].kind, fid = ws[i].id;
                return EV_ACTIVATE;
            }
        }
        // the pointer moves the focus to what it is over, when it moves: resting on a
        // widget, it mustn't undo the D-pad
        static int hover_x = -100, hover_y = -100;
        int moved = px >= 0 && (abs(px - hover_x) > 3 || abs(py - hover_y) > 3);
        if (moved) hover_x = px, hover_y = py;
        if (moved) {
            int i = hit(px, py);
            if (i >= 0 && !(ws[i].kind == fkind && ws[i].id == fid)) {
                fkind = ws[i].kind, fid = ws[i].id;
                return EV_REDRAW;
            }
        }
        if ((w & WPAD_BUTTON_PLUS) || (p & PAD_BUTTON_X)) return EV_PLUS;
        if ((w & WPAD_BUTTON_B) || (p & PAD_BUTTON_B)) return EV_BACK;
        if ((w & WPAD_BUTTON_HOME) || (p & PAD_BUTTON_START)) return EV_HOME;
        int dx = 0, dy = 0;
        if ((w & WPAD_BUTTON_UP) || (p & PAD_BUTTON_UP)) dy = -1;
        if ((w & WPAD_BUTTON_DOWN) || (p & PAD_BUTTON_DOWN)) dy = 1;
        if ((w & WPAD_BUTTON_LEFT) || (p & PAD_BUTTON_LEFT)) dx = -1;
        if ((w & WPAD_BUTTON_RIGHT) || (p & PAD_BUTTON_RIGHT)) dx = 1;
        if (dx || dy) {
            widget *f = focused();
            widget *n = f ? neighbour(f, dx, dy) : (nws ? &ws[0] : NULL);
            if (n) {
                fkind = n->kind, fid = n->id;
                return EV_REDRAW;
            }
            if (dy < 0) return EV_EDGE_UP;
            if (dy > 0) return EV_EDGE_DOWN;
        }
        if (px != last_px || py != last_py) {
            // put back what the pointer covered, draw it in its new place, and send just
            // those two patches to the TV
            int pw = pointer.w + 4, ph = pointer.h + 4;
            if (last_px >= 0) gfx_restore_rect(last_px - 4, last_py - 4, pw, ph);
            if (px >= 0) gfx_image(&pointer, px - 2, py - 2);
            if (last_px >= 0) gfx_present_rect(last_px - 4, last_py - 4, pw, ph);
            if (px >= 0) gfx_present_rect(px - 4, py - 4, pw, ph);
            last_px = px, last_py = py;
        }
        VIDEO_WaitVSync();
    }
}

void ui_frame(const char *source, const char **sections, int current, const char **hints) {
    gfx_clear(C_BG);
    // title bar
    gfx_rect(0, 0, gfx_w, BAR_H, C_BAR);
    gfx_image(&logo_small, 20, 9);
    gfx_text(&font_bold, 52, 27, "ReWii Sync", C_TEXT);
    if (source && *source) gfx_text(&font_small, gfx_w - 22 - gfx_text_width(&font_small, source), 26, source, C_MUTED);
    // sections, as tabs after the name
    int tx = 52 + gfx_text_width(&font_bold, "ReWii Sync") + 28;
    for (int i = 0; sections && sections[i]; i++) {
        int tw = gfx_text_width(&font_small_bold, sections[i]) + 28;
        int f = ui_focused(W_SECTION, i), cur = i == current;
        if (f) gfx_rect(tx, 6, tw, BAR_H - 6, C_HEAD);
        gfx_text(&font_small_bold, tx + 14, 26, sections[i], cur || f ? C_TEXT : C_MUTED);
        if (cur) gfx_rect(tx + 6, BAR_H - 3, tw - 12, 3, C_ORANGE);
        ui_add(W_SECTION, i, tx, 0, tw, BAR_H);
        tx += tw + 4;
    }
    // key hints
    int y = gfx_h - FOOT_H;
    gfx_rect(0, y, gfx_w, FOOT_H, C_BAR);
    int x = 22;
    for (int i = 0; hints && hints[i]; i += 2) {
        x += gfx_text(&font_small_bold, x, y + 25, hints[i], C_ORANGE) + 6;
        x += gfx_text(&font_small, x, y + 25, hints[i + 1], C_TEXT) + 22;
    }
}

int ui_button(int id, int x, int y, const char *label, int enabled) {
    int w = gfx_text_width(&font_small_bold, label) + 28, h = 28;
    int f = ui_focused(W_BUTTON, id);
    u32 bg = f ? C_BLUE : enabled ? C_BUTTON : C_OFF;
    u32 fg = f ? C_ON_BLUE : enabled ? C_TEXT : C_DIM;
    gfx_rect(x, y, w, h, bg);
    gfx_text(&font_small_bold, x + 14, y + 19, label, fg);
    ui_add(W_BUTTON, id, x, y, w, h);
    return w;
}

void ui_checkbox(int x, int y, int checked, int enabled, u32 on_color) {
    u32 edge = enabled ? C_MUTED : C_DIM;
    if (checked) {
        gfx_rect(x, y, 14, 14, on_color);
        gfx_line(x + 3, y + 7, x + 6, y + 10, 2, C_ON_BLUE);
        gfx_line(x + 6, y + 10, x + 11, y + 4, 2, C_ON_BLUE);
    } else {
        gfx_rect(x, y, 14, 1, edge);
        gfx_rect(x, y + 13, 14, 1, edge);
        gfx_rect(x, y, 1, 14, edge);
        gfx_rect(x + 13, y, 1, 14, edge);
    }
}

int ui_dialog(int w, int h, const char *title, int *y) {
    gfx_shade(0, 0, gfx_w, gfx_h, 0, 150);
    int x = (gfx_w - w) / 2, top = (gfx_h - h) / 2;
    gfx_rect(x - 2, top - 2, w + 4, h + 4, C_BLUE);
    gfx_rect(x, top, w, h, C_SIDEBAR);
    gfx_text(&font_bold, x + 20, top + 32, title, C_ORANGE);
    *y = top + 44;
    return x + 20;
}
