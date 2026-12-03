// ReWii's look on the TV: title bar with the sections as tabs, key hints along the bottom,
// buttons and table rows that the Wii Remote can point at or reach with the D-pad.
#ifndef REWII_SYNC_UI_H
#define REWII_SYNC_UI_H

#include "gfx.h"

// ReWii's colours (Textual's dark theme, as ReWii shows it)
#define C_BG RGB(0x12, 0x12, 0x12)
#define C_SIDEBAR RGB(0x1e, 0x1e, 0x1e)
#define C_BAR RGB(0x24, 0x2f, 0x38)
#define C_HEAD RGB(0x2d, 0x37, 0x40)
#define C_ROW_A RGB(0x27, 0x27, 0x27)
#define C_ROW_B RGB(0x1c, 0x1c, 0x1c)
#define C_BLUE RGB(0x01, 0x78, 0xd4)
#define C_ON_BLUE RGB(0xdd, 0xed, 0xf9)
#define C_ORANGE RGB(0xff, 0xa6, 0x2b)
#define C_TEXT RGB(0xe0, 0xe0, 0xe0)
#define C_MUTED RGB(0xa0, 0xa4, 0xab)
#define C_DIM RGB(0x6a, 0x6a, 0x6a)
#define C_BUTTON RGB(0x2b, 0x2b, 0x2b)
#define C_OFF RGB(0x17, 0x17, 0x17)
#define C_GREEN RGB(0x5c, 0xc9, 0x7d)
#define C_RED RGB(0xf0, 0x6a, 0x84)

#define BAR_H 40
#define FOOT_H 40
#define SIDE_W 0  // sections are tabs in the title bar, so pages get the full width

// What the pointer and the D-pad can land on
enum { W_SECTION, W_BUTTON, W_ROW, W_DIALOG };

// Things ui_wait reports
typedef enum {
    EV_REDRAW,    // the focus moved: draw again
    EV_ACTIVATE,  // A on the focused widget
    EV_PLUS,      // + (select all)
    EV_BACK,      // B
    EV_HOME,      // HOME
    EV_EDGE_UP,   // D-pad up/down with nothing further that way (scroll a list)
    EV_EDGE_DOWN,
} ui_ev;

void ui_init(void);

// Each draw lists its widgets again: ui_begin, then ui_add for each.
void ui_begin(void);
void ui_add(int kind, int id, int x, int y, int w, int h);
int ui_focused(int kind, int id);
void ui_focus(int kind, int id);  // move the focus (e.g. after scrolling)
int ui_focus_kind(void);
int ui_focus_id(void);
int ui_has(int kind, int id);  // is that widget on screen now

// Waits for something to happen, drawing the pointer over the screen drawn last.
ui_ev ui_wait(void);

// ReWii's frame: title bar (with the sections as tabs and where Sync reads from), and key hints
// ({"A", "Select", "+", "Select all", NULL}).
void ui_frame(const char *source, const char **sections, int current, const char **hints);
// A button; returns its width. Disabled buttons can still be focused, as in ReWii.
int ui_button(int id, int x, int y, const char *label, int enabled);
void ui_checkbox(int x, int y, int checked, int enabled, u32 on_color);
// A dialog box in the middle of the screen over a dimmed background; returns its inside x.
int ui_dialog(int w, int h, const char *title, int *y);

#endif
