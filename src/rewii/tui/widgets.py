"""Reusable dialogs and widgets: confirm, either/or choice, pick-one options, checklist, message, the job
bar (progress with cancel), the file/folder picker, the cheat picker, and the tickable table the lists share."""

from __future__ import annotations

import asyncio
import os
import re
import sys
import threading
import traceback
from pathlib import Path
from typing import Any, Generic, Optional, TypeVar
from collections.abc import Callable, Iterable, Sequence

from rich.segment import Segment
from rich.style import Style
from rich.text import Text
from textual import events, on
from textual.app import ComposeResult
from textual.await_complete import AwaitComplete
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.content import Content
from textual.message import Message as TMessage
from textual.screen import ModalScreen
from textual.widgets import Button, DataTable, Input, Label, ProgressBar, Select, Static

from ..core.fileops import user_path
from ..core.drives import human_size  # noqa: F401 - the one human_size; panes import it from here
from ..core.progress import UNIT_BYTES, Cancelled, CancelToken, ProgressEvent
from . import glyphs


def cursor_key(table: DataTable) -> Optional[str]:
    """Row key under the cursor of a row-cursor table, or None when it is empty."""
    if not table.row_count:
        return None
    try:
        return table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value
    except Exception:  # noqa: BLE001 - cursor briefly out of range while a table refills
        return None


CHECKED, UNCHECKED = f"[{glyphs.CHECK}]", "[ ]"


def escape(text: str) -> str:
    """``text`` for a table cell, shown as it is: a table reads a cell as Rich markup, where
    ``[x]`` or ``[fixed]`` would be a style tag. (Rich's own escape also doubles a trailing
    backslash, which turned "E:\\" into "E:\\\\".)"""
    return re.sub(r"(\\*)\[(?=[a-z#/@])", lambda m: m.group(1) * 2 + "\\[", text)


def title(text: str, note: str = "") -> Content:
    """A dialog's bold title (and a dim note after it), as plain text: a game or file name
    like "Zelda [USA]" would lose its brackets as markup."""
    return Content.assemble((text, "bold"), *(("  ", (note, "dim")) if note else ()))


#: How a group heading in a list looks: bold and a quiet grey, so "Wii games" reads as a
#: label, not as one of the items (or as a link).
HEADING_STYLE = "bold #a0a4ab"


def heading_text(group: str, count: int) -> Text:
    t = Text.assemble((group, HEADING_STYLE))
    t.append(f" ({count})", style="#7d828a")
    return t


class MarkTable(DataTable):
    """A row table with a checkbox in front of every row, like a file explorer.

    Only the checkbox selects: click it (or press Space on a row). The checkbox in the
    header ticks or unticks every row shown. ``selected_keys()`` - what the buttons act
    on - is the ticked rows that are *currently shown*, in the order shown; rows hidden
    by a filter are never part of it. A :class:`MarkTable.MarksChanged` message is posted
    whenever the ticks change, and after every :meth:`fill` (so buttons that depend on
    the ticks are always put right).

    A single click on a row only highlights it; a double-click (or Enter) opens it
    (``RowSelected`` - the panes show its details). With ``open_on_click`` a single click
    opens it too, as in the file picker. Clicking a column header sorts by it.
    """

    BINDINGS = [Binding("space", "toggle_mark", "Select")]

    class MarksChanged(TMessage):
        def __init__(self, table: "MarkTable") -> None:
            super().__init__()
            self.table = table

        @property
        def control(self) -> "MarkTable":
            return self.table

    def __init__(self, *, open_on_click: bool = False, **kw: Any) -> None:
        kw.setdefault("cursor_type", "row")
        kw.setdefault("zebra_stripes", True)
        super().__init__(**kw)
        self.open_on_click = open_on_click
        self.marked: set[str] = set()
        self._mark_col: Any = None
        self.boxless: set[str] = set()  # rows without a checkbox (e.g. folders in a picker)
        self._sort: tuple[Any, bool] | None = None  # (column key, descending) - header clicks
        self._labels: dict[Any, str] = {}
        self._col_index: dict[Any, int] = {}
        self._rows: list[tuple[str, list[Any]]] = []
        self._groups: dict[str, str] = {}
        self._heading_rows: set[int] = set()
        self._stripe: dict[int, int] = {}  # row index -> 0/1: the items' stripes, counted per group
        self._members: dict[str, list[str]] = {}  # heading key -> the row keys under it

    def set_columns(self, *labels: str, checkboxes: bool = True, sort: int | None = None) -> None:
        """The columns (after the checkbox one, unless ``checkboxes`` is False). ``sort`` is
        the index of the column the list is sorted by at first (shown with ▲); None keeps
        the order the rows are given in until a header is clicked."""
        # two spare characters in every header: the sort arrow always has room to show
        padded = [f"{label}  " for label in labels]
        if checkboxes:
            keys = self.add_columns(Text(UNCHECKED), *padded)
            self._mark_col = keys[0]
            keys = keys[1:]
        else:
            self._mark_col = None
            keys = self.add_columns(*padded)
        self._labels = dict(zip(keys, labels))
        self._col_index = {k: i for i, k in enumerate(keys)}
        if sort is not None:
            self._sort = (keys[sort], False)
            self._show_arrows()

    def row_keys(self) -> list[str]:
        return [str(r.key.value) for r in self.ordered_rows]

    def current_key(self) -> Optional[str]:
        return cursor_key(self)

    def fill(
        self,
        rows: Iterable[tuple[str, Sequence[Any]]],
        boxless: Iterable[str] = (),
        groups: Optional[dict[str, str]] = None,
    ) -> None:
        """Replace the rows with ``(key, cells)`` pairs, keeping the highlight on the
        same row where possible. Ticks on rows that are no longer shown are dropped.
        Rows in ``boxless`` get no checkbox and can't be ticked.

        ``groups`` (row key -> group name) shows the rows under a heading per group, in the
        order the groups first appear; sorting then sorts within each group."""
        self._rows = []
        seen: set[str] = set()
        for key, cells in rows:
            if key not in seen:  # never crash on a repeated key
                seen.add(key)
                self._rows.append((key, list(cells)))
        self._groups = dict(groups or {})
        self.boxless = set(boxless)
        self.marked &= seen - self.boxless
        self._show_rows()

    GROUP_PREFIX = "\x00group:"
    GAP_PREFIX = "\x00gap:"

    def is_heading(self, key: Optional[str]) -> bool:
        return bool(key) and str(key).startswith(self.GROUP_PREFIX)

    def is_gap(self, key: Optional[str]) -> bool:
        """The blank row above a group heading (never highlighted, ticked or opened)."""
        return bool(key) and str(key).startswith(self.GAP_PREFIX)

    def _not_item(self, key: Optional[str]) -> bool:
        return self.is_heading(key) or self.is_gap(key)

    def item_keys(self) -> list[str]:
        """The row keys of the items, without group headings and the gaps between groups."""
        return [k for k in self.row_keys() if not self._not_item(k)]

    def _ordered(self) -> list[tuple[str, list[Any]]]:
        """The rows in display order: sorted by the chosen column (ties keep the order they
        were given in), then gathered under their group headings."""
        rows = list(self._rows)
        self._members = {}
        if self._sort is not None and self._sort[0] in self._col_index:
            col, desc = self._sort
            i = self._col_index[col]
            rows.sort(key=lambda r: self._sort_value(r[1][i] if i < len(r[1]) else ""), reverse=desc)
        if not self._groups:
            return rows
        order: list[str] = []
        for key, _cells in self._rows:  # groups in the order they were given
            g = self._groups.get(key, "")
            if g not in order:
                order.append(g)
        out: list[tuple[str, list[Any]]] = []
        width = len(self._labels)
        for n, g in enumerate(order):
            members = [r for r in rows if self._groups.get(r[0], "") == g]
            if g:
                key = f"{self.GROUP_PREFIX}{n}"
                if out:  # a blank row between groups
                    out.append((f"{self.GAP_PREFIX}{n}", [""] * width))
                self._members[key] = [k for k, _cells in members]
                out.append((key, [heading_text(g, len(members))] + [""] * (width - 1)))
            out += members
        return out

    def _group_box(self, heading: str) -> str:
        """A heading's checkbox: ticked when every item under it is."""
        keys = [k for k in self._members.get(heading, []) if k not in self.boxless]
        return CHECKED if keys and all(k in self.marked for k in keys) else UNCHECKED

    def _show_rows(self) -> None:
        keep, keep_row = self.current_key(), self.cursor_row
        self.clear()
        for key, cells in self._ordered():
            heading = self.is_heading(key)
            # never markup: a name like "game [fixed].iso" or the "[x]" box must show as it is
            cells = [escape(c) if isinstance(c, str) else c for c in cells]
            if self._mark_col is None:
                self.add_row(*cells, key=key)
            else:
                box = (
                    self._group_box(key)
                    if heading
                    else ""
                    if key in self.boxless or self.is_gap(key)
                    else CHECKED
                    if key in self.marked
                    else UNCHECKED
                )
                self.add_row(escape(box), *cells, key=key)
        shown = self.row_keys()
        # the stripes start again under each heading, so every group begins with the same shade
        self._stripe = {}
        self._heading_rows = {i for i, key in enumerate(shown) if self.is_heading(key)}
        n = 0
        for i, key in enumerate(shown):
            if self._not_item(key):
                n = 0
            else:
                self._stripe[i] = n % 2
                n += 1
        if shown:
            row = shown.index(keep) if keep in shown else min(keep_row, len(shown) - 1)
            self.move_cursor(row=row)
            self._off_heading(1)  # land on an item, not on a heading or gap
        self._marks_changed()

    def selected_keys(self) -> list[str]:
        """The ticked rows that are shown, in display order (empty when none are ticked)."""
        return [k for k in self.row_keys() if k in self.marked]

    def _items(self) -> list[str]:
        """The shown rows that can be ticked (not headings, not box-less rows)."""
        return [k for k in self.item_keys() if k not in self.boxless]

    def _marks_changed(self) -> None:
        keys = self._items()
        all_on = bool(keys) and all(k in self.marked for k in keys)
        if self._mark_col is not None:
            for h in self._members:
                if h in self.rows:
                    self.update_cell(h, self._mark_col, escape(self._group_box(h)))
        if self._mark_col is not None and self._mark_col in self.columns:
            self.columns[self._mark_col].label = Text(CHECKED if all_on else UNCHECKED)
            self.refresh()
        self.post_message(self.MarksChanged(self))

    def set_marks(self, keys: Iterable[str]) -> None:
        if self._mark_col is None:
            return
        shown = self._items()
        self.marked = {k for k in keys if k in shown}
        for k in shown:
            self.update_cell(k, self._mark_col, escape(CHECKED if k in self.marked else UNCHECKED))
        self._marks_changed()

    def clear_marks(self) -> None:
        self.set_marks([])

    def toggle(self, key: str) -> None:
        """Tick or untick a row; a group heading ticks (or unticks) everything under it."""
        if self._mark_col is None or key in self.boxless or self.is_gap(key):
            return
        if self.is_heading(key):
            keys = [k for k in self._members.get(key, []) if k not in self.boxless]
            on = self._group_box(key) != CHECKED
            self.marked = (self.marked | set(keys)) if on else (self.marked - set(keys))
            for k in keys:
                self.update_cell(k, self._mark_col, escape(CHECKED if on else UNCHECKED))
        else:
            self.marked.symmetric_difference_update({key})
            self.update_cell(key, self._mark_col, escape(CHECKED if key in self.marked else UNCHECKED))
        self._marks_changed()

    def _get_row_style(self, row_index: int, base_style: Style) -> Style:
        """Group headings are a band of their own (like the column headers), gaps are plain,
        and the items' stripes are counted within each group."""
        if row_index < 0 or not self._groups or not self.zebra_stripes:
            return super()._get_row_style(row_index, base_style)
        if row_index in self._heading_rows:
            return base_style + self.get_component_styles("datatable--header").rich_style
        if row_index not in self._stripe:  # a gap
            return base_style
        odd = self._stripe[row_index]
        return base_style + self.get_component_styles(f"datatable--{'odd' if odd else 'even'}-row").rich_style

    def _render_line_in_row(
        self, row_key: Any, line_no: int, base_style: Style, cursor_location: Any, hover_location: Any
    ) -> Any:
        """A gap between groups is drawn plain: no stripe, no hover or cursor highlight."""
        if not self.is_gap(row_key.value):
            return super()._render_line_in_row(row_key, line_no, base_style, cursor_location, hover_location)
        width = max(self.size.width, self.virtual_size.width)
        return [], [[Segment(" " * width, base_style + Style.from_meta({"gap": True}))]]

    # the keyboard cursor steps over group headings and gaps (they aren't items)
    def _off_heading(self, step: int) -> None:
        keys = self.row_keys()
        r = self.cursor_row
        if not (0 <= r < len(keys)) or not self._not_item(keys[r]):
            return
        for direction in (step, -step):
            nr = r + direction
            while 0 <= nr < len(keys) and self._not_item(keys[nr]):
                nr += direction
            if 0 <= nr < len(keys):
                self.move_cursor(row=nr)
                return

    def action_cursor_down(self) -> None:
        super().action_cursor_down()
        self._off_heading(1)

    def action_cursor_up(self) -> None:
        super().action_cursor_up()
        self._off_heading(-1)

    def action_page_down(self) -> None:
        super().action_page_down()
        self._off_heading(1)

    def action_page_up(self) -> None:
        super().action_page_up()
        self._off_heading(-1)

    def action_scroll_top(self) -> None:
        super().action_scroll_top()
        self._off_heading(1)  # the first item, not the first heading

    def action_scroll_bottom(self) -> None:
        super().action_scroll_bottom()
        self._off_heading(-1)

    def action_toggle_mark(self) -> None:
        key = self.current_key()
        if key is None:
            return
        self.toggle(key)
        if self.cursor_row + 1 < self.row_count:
            self.move_cursor(row=self.cursor_row + 1)
            self._off_heading(1)

    # ------------------------------------------------------------------ sorting
    @staticmethod
    def _sort_value(v: Any) -> tuple[int, Any]:
        """Numbers and sizes ("4.2 MB", "12 / 64.0 GB") sort as numbers, the rest as text."""
        text = v.plain if isinstance(v, Text) else str(v)
        m = re.match(r"\s*([\d.]+)\s*(B|KB|MB|GB|TB)\b", text)
        if m:
            mult = {"B": 1, "KB": 1e3, "MB": 1e6, "GB": 1e9, "TB": 1e12}[m.group(2)]
            return (0, float(m.group(1)) * mult)
        try:
            return (0, float(text))
        except ValueError:
            return (1, text.casefold())

    def _show_arrows(self) -> None:
        for key, label in self._labels.items():
            if key in self.columns:
                arrow = ("▼" if self._sort[1] else "▲") if self._sort and key == self._sort[0] else " "
                self.columns[key].label = Text(f"{label} {arrow}")

    def sort_by(self, col: Any) -> None:
        """Sort by this column; again to reverse it. The header shows ▲/▼."""
        desc = bool(self._sort and self._sort[0] == col and not self._sort[1])
        self._sort = (col, desc)
        self._show_arrows()
        if getattr(self, "_rows", None) is not None:
            self._show_rows()
        self.refresh()

    @on(DataTable.HeaderSelected)
    def _header(self, ev: DataTable.HeaderSelected) -> None:
        if ev.column_key != self._mark_col and ev.column_key in self._labels:
            ev.stop()
            self.sort_by(ev.column_key)

    def toggle_all(self) -> None:
        keys = self._items()
        self.set_marks([] if keys and all(k in self.marked for k in keys) else keys)

    async def _on_click(self, event: events.Click) -> None:
        meta = event.style.meta
        if self._mark_col is not None and meta.get("column") == 0 and not meta.get("out_of_bounds"):
            event.stop()
            event.prevent_default()  # the stock handler would also run and select the row
            row = meta.get("row")
            if row == -1:  # the header's checkbox
                self.toggle_all()
            elif isinstance(row, int) and 0 <= row < self.row_count:
                key = self.row_keys()[row]
                if self.is_gap(key):
                    return
                if self.is_heading(key):
                    self.toggle(key)  # ticks the group; the cursor stays where it is
                else:
                    self.move_cursor(row=row)
                    self.toggle(key)
            return
        row = meta.get("row")
        if meta.get("gap") or (
            isinstance(row, int) and 0 <= row < self.row_count and self._not_item(self.row_keys()[row])
        ):
            event.stop()  # a heading's name or a gap: nothing to open
            event.prevent_default()
            return
        if self.cursor_type == "row" and isinstance(row, int) and 0 <= row < self.row_count:
            # handled here, not by the stock table: that one selects a row only when the mouse
            # happened to hover it first, which felt random
            event.stop()
            event.prevent_default()
            self.move_cursor(row=row)
            if self.open_on_click or event.chain >= 2:  # a double-click opens it
                self.post_message(
                    DataTable.RowSelected(
                        self, self.cursor_row, self.coordinate_to_cell_key(self.cursor_coordinate).row_key
                    )
                )
            return
        # anything else (a header click): the table's own click handler runs next by itself -
        # calling it here as well handled every header click twice (sorting flipped back)


T = TypeVar("T")


class Dialog(ModalScreen[Optional[T]], Generic[T]):
    """What ReWii's dialogs share: Escape cancels (the result is None), and only the first
    answer counts - a second button press that was already queued when the dialog closed
    is ignored instead of closing whatever is under it."""

    _answered = False

    def dismiss(self, result: Optional[T] = None) -> AwaitComplete:
        if self._answered:
            return AwaitComplete.nothing()
        self._answered = True
        return super().dismiss(result)

    def key_escape(self) -> None:
        self.dismiss(None)


class Confirm(Dialog[bool]):
    """Yes/No dialog: True for yes, False for the "no" button, None for Escape.

    If ``type_to_confirm`` is set the user must type it first.
    """

    DEFAULT_CSS = """
    Confirm { align: center middle; }
    Confirm > Vertical { width: 72; max-width: 95%; height: auto; max-height: 95%; border: thick $warning; background: $surface; padding: 1 2; }
    Confirm.danger > Vertical { border: thick $error; }
    Confirm VerticalScroll { height: auto; max-height: 30; margin-bottom: 1; }
    Confirm Horizontal { height: auto; align-horizontal: right; }
    Confirm Button { margin-left: 1; }
    """

    def __init__(
        self,
        title: str,
        body: str,
        yes: str = "Continue",
        no: str = "Cancel",
        danger: bool = False,
        type_to_confirm: str | None = None,
    ) -> None:
        super().__init__(classes="danger" if danger else "")
        self.t, self.body, self.yes, self.no = title, body, yes, no
        self.danger = danger
        self.ttc = type_to_confirm

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label(title(self.t))
            with VerticalScroll():
                yield Static(self.body, id="body", markup=False)
            if self.ttc:
                yield Label("Type the text below to confirm:")
                yield Static(self.ttc, markup=False)
                yield Input(id="ttc")
            with Horizontal():
                yield Button(self.no, id="no")
                yield Button(self.yes, id="yes", variant="error" if self.danger else "primary", disabled=bool(self.ttc))

    @on(Input.Changed, "#ttc")
    def _typed(self, ev: Input.Changed) -> None:
        self.query_one("#yes", Button).disabled = ev.value.strip() != self.ttc

    @on(Button.Pressed)
    def _pressed(self, ev: Button.Pressed) -> None:
        self.dismiss(ev.button.id == "yes")


class Choice(Dialog[str]):
    """Either/or question with a real way out: returns "a", "b", or None (Cancel/Escape)."""

    DEFAULT_CSS = """
    Choice { align: center middle; }
    Choice > Vertical { width: 76; max-width: 95%; height: auto; max-height: 95%; border: thick $primary; background: $surface; padding: 1 2; }
    Choice VerticalScroll { height: auto; max-height: 30; margin-bottom: 1; }
    Choice Horizontal { height: auto; align-horizontal: right; }
    Choice Button { margin-left: 1; }
    """

    def __init__(self, title: str, body: str, a: str, b: str, cancel: str = "Cancel") -> None:
        super().__init__()
        self.t, self.body, self.a, self.b, self.cancel = title, body, a, b, cancel

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label(title(self.t))
            with VerticalScroll():
                yield Static(self.body, id="body", markup=False)
            with Horizontal():
                yield Button(self.cancel, id="cancel")
                yield Button(self.b, id="b")
                yield Button(self.a, id="a", variant="primary")

    @on(Button.Pressed)
    def _pressed(self, ev: Button.Pressed) -> None:
        self.dismiss(ev.button.id if ev.button.id in ("a", "b") else None)


class ChannelSetup(Dialog[tuple[str, str]]):
    """Create channels: what will be made, the loading screen to give them (a dropdown that
    starts on the last one used) and Create / Preview / Cancel. Returns ``("create", style)``
    or ``("preview", style)``, or None when cancelled. ``notes`` maps a style to a line shown
    under the dropdown while it is chosen (e.g. that cover art will be downloaded)."""

    DEFAULT_CSS = """
    ChannelSetup { align: center middle; }
    ChannelSetup > Vertical { width: 76; max-width: 95%; height: auto; max-height: 95%; border: thick $primary; background: $surface; padding: 1 2; }
    ChannelSetup VerticalScroll { height: auto; max-height: 24; margin-bottom: 1; }
    ChannelSetup .row { height: auto; margin-bottom: 1; }
    ChannelSetup .row Label { width: 22; color: $text-muted; }
    ChannelSetup Select { width: 34; }
    ChannelSetup #note { color: $text-muted; margin-bottom: 1; }
    ChannelSetup #buttons { height: auto; align-horizontal: right; }
    ChannelSetup Button { margin-left: 1; }
    """

    def __init__(
        self,
        body: str,
        styles: Sequence[tuple[str, str]] = (),
        style: str = "",
        notes: dict[str, str] | None = None,
        previewable: Sequence[str] = (),
    ) -> None:
        super().__init__()
        self.body, self.style_choices, self.style = body, list(styles), style
        self.notes, self.previewable = notes or {}, set(previewable)
        if self.style_choices and self.style not in {k for _l, k in self.style_choices}:
            self.style = self.style_choices[0][1]

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label(title("Create channels"))
            with VerticalScroll():
                yield Static(self.body, id="body", markup=False)
            if self.style_choices:
                with Horizontal(classes="row"):
                    yield Label("Loading screen style")
                    yield Select(self.style_choices, value=self.style, allow_blank=False, compact=True, id="style")
            yield Static(self.notes.get(self.style, ""), id="note", markup=False)
            with Horizontal(id="buttons"):
                yield Button("Cancel", id="cancel")
                if self.previewable:
                    yield Button("Preview…", id="preview", disabled=self.style not in self.previewable)
                yield Button("Create", id="create", variant="primary")

    def on_mount(self) -> None:
        self._show_note()

    def _show_note(self) -> None:
        note = self.notes.get(self.style, "")
        n = self.query_one("#note", Static)
        n.update(note)
        n.display = bool(note)
        for b in self.query("#preview").results(Button):
            b.disabled = self.style not in self.previewable

    @on(Select.Changed, "#style")
    def _style(self, ev: Select.Changed) -> None:
        if isinstance(ev.value, str):
            self.style = ev.value
            self._show_note()

    @on(Button.Pressed)
    def _pressed(self, ev: Button.Pressed) -> None:
        self.dismiss((ev.button.id, self.style) if ev.button.id in ("create", "preview") else None)


class Options(Dialog[str]):
    """Pick one of several answers, each a button with a line explaining it.
    Returns the chosen key, or None for Cancel/Escape."""

    DEFAULT_CSS = """
    Options { align: center middle; }
    Options > Vertical { width: 76; max-width: 95%; height: auto; max-height: 95%; border: thick $primary; background: $surface; padding: 1 2; }
    Options #body { margin-bottom: 1; }
    Options .opt { width: auto; margin-bottom: 0; }
    Options .why { color: $text-muted; margin: 0 0 1 2; }
    Options Horizontal { height: auto; align-horizontal: right; }
    """

    def __init__(self, title: str, body: str, options: Sequence[tuple[str, str, str]], cancel: str = "Cancel") -> None:
        """``options``: ``(key, button text, one-line explanation)`` each."""
        super().__init__()
        self.t, self.body, self.options, self.cancel = title, body, list(options), cancel

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label(title(self.t))
            if self.body:
                yield Static(self.body, id="body", markup=False)
            for i, (_key, text, why) in enumerate(self.options):
                yield Button(text, id=f"opt{i}", classes="opt")
                if why:
                    yield Static(why, classes="why", markup=False)
            with Horizontal():
                yield Button(self.cancel, id="cancel")

    @on(Button.Pressed)
    def _pressed(self, ev: Button.Pressed) -> None:
        bid = ev.button.id or ""
        self.dismiss(self.options[int(bid[3:])][0] if bid.startswith("opt") else None)


class NoDrive(Vertical):
    """What a section that works on the Wii's drive shows while no drive is chosen: why
    it's empty and the one button that fixes that."""

    DEFAULT_CSS = """
    NoDrive { height: auto; border: round $warning; padding: 1 2; margin-top: 1; display: none; }
    NoDrive .head { text-style: bold; margin-bottom: 1; }
    NoDrive Static { color: $text-muted; margin-bottom: 1; }
    """

    def __init__(self, what: str) -> None:
        super().__init__(id="nodrive")
        self.what = what

    def compose(self) -> ComposeResult:
        yield Label("No drive chosen yet", classes="head")
        yield Static(f"{self.what} Choose the Wii's USB drive first.", markup=False)
        yield Button("Choose drive", id="nodrive-go", variant="primary")


class Details(Dialog[str]):
    """What ReWii knows about one item (a game, an app, a WAD), with buttons for what can be
    done to *that* item in one row at the bottom - the way a file's Properties window works.
    Returns the key of the button pressed, or None (Close/Escape)."""

    DEFAULT_CSS = """
    Details { align: center middle; }
    Details > Vertical { width: 84; max-width: 95%; height: auto; max-height: 90%; border: thick $primary; background: $surface; padding: 1 2; }
    Details.error > Vertical { border: thick $error; }
    Details VerticalScroll { height: auto; max-height: 30; }
    Details Horizontal { height: auto; align-horizontal: right; margin-top: 1; }
    Details Horizontal Button { margin-left: 1; }
    """

    def __init__(
        self, title: str, body: str, actions: Sequence[tuple[str, str, str]] = (), error: bool = False
    ) -> None:
        """``actions``: ``(key, button text, tooltip)`` each."""
        super().__init__(classes="error" if error else "")
        self.t, self.body, self.actions = title, body, list(actions)

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label(title(self.t))
            with VerticalScroll():
                yield Static(self.body, markup=False)
            with Horizontal():
                for i, (_key, text, tip) in enumerate(self.actions):
                    yield Button(text, id=f"act{i}", tooltip=tip or None)
                yield Button("Close", id="close", variant="primary")

    @on(Button.Pressed)
    def _pressed(self, ev: Button.Pressed) -> None:
        bid = ev.button.id or ""
        self.dismiss(self.actions[int(bid[3:])][0] if bid.startswith("act") else None)


class Checklist(Dialog[list[str]]):
    """Tick any of a list of items; the highlighted one's explanation shows below.
    Returns the ticked keys (in list order), or None for Cancel/Escape.

    An item's label is one cell or several (with ``columns`` naming them); ``groups``
    (key -> heading) lists them under headings; a ``legend`` goes under the list."""

    DEFAULT_CSS = """
    Checklist { align: center middle; }
    Checklist > Vertical { width: 90; max-width: 98%; height: auto; max-height: 95%; border: thick $primary; background: $surface; padding: 1 2; }
    Checklist #body { margin-bottom: 1; }
    Checklist MarkTable { height: auto; max-height: 20; }
    Checklist #legend { height: auto; margin-top: 1; }
    Checklist #why { height: 3; color: $text-muted; margin-top: 1; }
    Checklist Horizontal { height: auto; align-horizontal: right; }
    Checklist Horizontal Button { margin-left: 1; }
    """

    def __init__(
        self,
        title: str,
        body: str,
        items: Sequence[tuple[str, Any, str, bool]],
        yes: str = "Continue",
        columns: Sequence[str] = ("Item",),
        legend: Any = None,
        groups: Optional[dict[str, str]] = None,
    ) -> None:
        """``items``: ``(key, label or list of cells, explanation, ticked at the start)`` each."""
        super().__init__()
        self.t, self.body, self.items, self.yes = title, body, list(items), yes
        self.columns, self.legend = list(columns), legend
        self.groups = groups
        self.why = {k: w for k, _label, w, _on in self.items}

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label(title(self.t, "Check the boxes; the top box selects all."))
            if self.body:
                yield Static(self.body, id="body", markup=False)
            yield MarkTable(id="list")
            if self.legend:
                yield Static(self.legend, id="legend")
            yield Static("", id="why", markup=False)
            with Horizontal():
                yield Button("Cancel", id="cancel")
                yield Button(self.yes, id="ok", variant="primary")

    def on_mount(self) -> None:
        t = self.query_one("#list", MarkTable)
        t.set_columns(*self.columns)
        t.fill(
            [(k, list(label) if isinstance(label, (list, tuple)) else [label]) for k, label, _w, _on in self.items],
            groups=self.groups,
        )
        t.set_marks([k for k, _label, _w, on_ in self.items if on_])
        t.focus()

    @on(DataTable.RowHighlighted, "#list")
    def _hl(self, ev: DataTable.RowHighlighted) -> None:
        self.query_one("#why", Static).update(self.why.get(str(ev.row_key.value), ""))

    @on(Button.Pressed)
    def _pressed(self, ev: Button.Pressed) -> None:
        if ev.button.id == "ok":
            ticked = set(self.query_one("#list", MarkTable).selected_keys())
            self.dismiss([k for k, *_ in self.items if k in ticked])
        else:
            self.dismiss(None)


class Message(Dialog[None]):
    DEFAULT_CSS = """
    Message { align: center middle; }
    Message > Vertical { width: 80; max-width: 95%; height: auto; max-height: 90%; border: thick $primary; background: $surface; padding: 1 2; }
    Message.error > Vertical { border: thick $error; }
    Message VerticalScroll { height: auto; max-height: 30; }
    Message Horizontal { height: auto; align-horizontal: right; margin-top: 1; }
    """

    def __init__(self, title: str, body: str, error: bool = False) -> None:
        super().__init__(classes="error" if error else "")
        self.t, self.body = title, body

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label(title(self.t))
            with VerticalScroll():
                yield Static(self.body, markup=False)
            with Horizontal():
                yield Button("OK", id="ok", variant="primary")

    def on_button_pressed(self) -> None:
        self.dismiss(None)


class JobBar(Horizontal):
    """The progress of the job running now, docked at the bottom of the window, so the
    rest of ReWii can still be used meanwhile. One job at a time (``busy``).

    :meth:`run` starts ``fn(progress, cancel)`` in a thread and returns a future that
    resolves to its result, or to ``JobFailed``/``Cancelled`` instances."""

    DEFAULT_CSS = """
    /* a banner: an accent line above and below the job's one line */
    JobBar { height: 3; background: $boost; border-top: solid $accent; border-bottom: solid $accent;
             padding: 0 1; display: none; }
    JobBar.-running { display: block; }
    JobBar #jtitle { width: auto; max-width: 40; text-style: bold; padding: 0 2 0 0; height: 1; }
    JobBar #jmsg { width: 1fr; color: $text-muted; padding: 0 1 0 0; height: 1; }
    JobBar ProgressBar { width: auto; height: 1; margin-right: 2; }
    JobBar #jcancel { width: 16; background: $error; color: $text; text-style: bold; }
    JobBar #jcancel:disabled { background: $panel; color: $text-muted; }
    """

    def __init__(self, **kw: Any) -> None:
        super().__init__(**kw)
        self.title_text = ""
        self.cancellable = True
        self.token: Optional[CancelToken] = None
        self._future: Optional[asyncio.Future[Any]] = None
        self._job_running = False

    @property
    def busy(self) -> bool:
        """True from :meth:`run` until the job's thread has ended - whether or not anyone
        is still waiting for its result."""
        return self._job_running

    async def wait(self) -> None:
        """Return once the running job (if any) has ended."""
        if self._future is not None:
            await asyncio.shield(self._future)

    def compose(self) -> ComposeResult:
        yield Label("", id="jtitle", markup=False)
        yield Static("", id="jmsg", markup=False)
        yield ProgressBar(id="jbar", show_eta=True)
        yield Button("Cancel", id="jcancel")

    def run(
        self, title: str, fn: Callable[[Callable[[ProgressEvent], None], CancelToken], Any], cancellable: bool = True
    ) -> "asyncio.Future[Any]":
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[Any] = loop.create_future()
        self._future, self.title_text, self.token = fut, title, CancelToken()
        self._job_running, self.cancellable = True, cancellable
        self.query_one("#jtitle", Label).update(title)
        self.query_one("#jmsg", Static).update("Starting…")
        self.query_one("#jbar", ProgressBar).update(total=None, progress=0)
        cancel = self.query_one("#jcancel", Button)
        cancel.label = "Cancel"
        cancel.disabled, cancel.display = False, cancellable
        self.add_class("-running")
        token = self.token

        def work() -> None:
            result: Any
            try:
                result = fn(self._progress, token)
            except Cancelled:
                result = Cancelled()
            except BaseException as e:  # noqa: BLE001 - shown to the user
                result = JobFailed(e, traceback.format_exc())
            try:
                self.app.call_from_thread(self._finish, fut, result)
            except Exception:  # noqa: BLE001 - the app is closing
                pass

        threading.Thread(target=work, daemon=True).start()
        return fut

    def on_unmount(self) -> None:
        """The app is closing with a job still running: stop it, and let whoever waits for
        it carry on (as if cancelled) instead of waiting forever."""
        if self.token is not None:
            self.token.cancel()
        self._job_running = False
        if self._future is not None and not self._future.done():
            self._future.set_result(Cancelled())

    def _finish(self, fut: "asyncio.Future[Any]", result: Any) -> None:
        self._job_running = False
        self.remove_class("-running")
        if not fut.done():
            fut.set_result(result)

    def _progress(self, ev: ProgressEvent) -> None:
        try:
            self.app.call_from_thread(self._update, ev)
        except RuntimeError:  # the app is closing; let the worker finish quietly
            pass

    def _update(self, ev: ProgressEvent) -> None:
        bar = self.query_one("#jbar", ProgressBar)
        if ev.total > 0:
            bar.update(total=ev.total, progress=ev.done)
        else:
            bar.update(total=None)
        if ev.message:
            sized = ev.unit == UNIT_BYTES and ev.total > 10_000_000
            extra = f"  ({human_size(ev.done)} / {human_size(ev.total)})" if sized else ""
            self.query_one("#jmsg", Static).update(ev.message + extra)

    @on(Button.Pressed, "#jcancel")
    def cancel(self) -> None:
        """Ask the job to stop (it does after its current step)."""
        if self.token is not None:
            self.token.cancel()
        self.query_one("#jmsg", Static).update("Stopping after the current step. What's finished is kept.")
        b = self.query_one("#jcancel", Button)
        b.label, b.disabled = "Cancelling…", True


class JobFailed:
    def __init__(self, exc: BaseException, tb: str) -> None:
        self.exc = exc
        self.tb = tb

    def __str__(self) -> str:
        return str(self.exc) or type(self.exc).__name__


def _roots() -> list[Path]:
    if sys.platform == "win32":
        # the OS's own list: probing A: to Z: can hang on an offline network drive
        return [Path(d) for d in os.listdrives()]  # type: ignore[attr-defined]  # Windows only
    roots: list[Path] = [Path.home(), Path("/")]
    for base in ("/media", "/run/media", "/mnt", "/Volumes"):
        b = Path(base)
        if b.exists():
            try:
                for p in b.iterdir():
                    if p.is_dir():
                        roots.append(p)
                        if base in ("/media", "/run/media"):
                            roots += [q for q in p.iterdir() if q.is_dir()]
            except OSError:
                pass
    return roots


def _clean_path(text: str) -> Path:
    return user_path(text.strip().strip('"'))


def _root_label(r: Path) -> str:
    if r == Path.home():
        return "Home"
    return str(r) if len(str(r)) < 14 else r.name


class PickPath(Dialog[list[Path]]):
    """File or folder picker that looks like the rest of ReWii's lists.

    Type or paste a path into the box (Enter goes there), or click through folders
    (Up goes back). Modes: a single file (default; click it); ``multiple`` files (tick
    them, then Select); ``folder`` (open it, then Select); ``either`` a matching file or
    a folder; ``any_path`` - anything that exists and isn't a folder, including device
    nodes such as ``/dev/sdb`` or ``\\\\.\\PhysicalDrive2`` that can only be typed.
    """

    DEFAULT_CSS = """
    PickPath { align: center middle; }
    PickPath > Vertical { width: 110; max-width: 98%; height: 92%; border: thick $primary; background: $surface; padding: 0 1; }
    PickPath #where { height: auto; margin: 1 0 0 0; }
    PickPath #where Button { min-width: 6; margin-right: 1; }
    PickPath #path { margin: 1 0 0 0; }
    PickPath MarkTable { height: 1fr; margin-top: 1; }
    PickPath #picked { height: auto; max-height: 3; color: $text-muted; }
    PickPath Horizontal#btns { height: 1; align-horizontal: right; margin: 1 0; }
    PickPath #btns Button { margin-left: 1; min-width: 10; }
    """

    BINDINGS = [("escape", "cancel", "Cancel"), ("backspace", "up", "Up")]

    def __init__(
        self,
        title: str,
        start: Path | None = None,
        exts: set[str] | None = None,
        folder: bool = False,
        multiple: bool = False,
        either: bool = False,
        any_path: bool = False,
    ) -> None:
        super().__init__()
        self.t = title
        try:
            ok = bool(start and start.is_dir())
        except OSError:
            ok = False
        self.cwd = start if ok and start else Path.home()
        self.exts = {e.lower() for e in exts} if exts else None
        self.folder = folder
        self.multiple = multiple and not folder
        self.either = either
        self.any_path = any_path
        self._root_paths: list[Path] = []
        self._entries: dict[str, Path] = {}

    def compose(self) -> ComposeResult:
        if self.folder:
            hint = "Open the folder you want, then press Select."
        elif self.multiple:
            hint = "Check the files you want (the top box selects all), then press Select. Click a folder to open it."
        elif self.either:
            hint = "Click a file to choose it, or open a folder and press Select to choose the folder."
        elif self.any_path:
            hint = "Click a file, or type a device path into the box and press Enter."
        else:
            hint = "Click the file you want. Click a folder to open it."
        self._root_paths = _roots()[:8]
        with Vertical():
            yield Static(title(self.t, f"\n{hint} You can also type or paste a path."))
            with Horizontal(id="where"):
                yield Button("↑ Up", id="up")
                for i, r in enumerate(self._root_paths):
                    yield Button(_root_label(r), id=f"root{i}", classes="root")
            yield Input(str(self.cwd), id="path", placeholder="Type or paste a folder or file, then press Enter")
            yield MarkTable(id="list", open_on_click=True)
            yield Static("", id="picked", markup=False)
            with Horizontal(id="btns"):
                yield Button("Cancel", id="cancel")
                if self.folder or self.multiple or self.either:
                    yield Button("Select", id="select", variant="primary")

    def on_mount(self) -> None:
        self.query_one("#list", MarkTable).set_columns("Name", "Size", "Modified", checkboxes=self.multiple)
        self._show(self.cwd)
        self.query_one("#list", MarkTable).focus()

    # ------------------------------------------------------------------ listing
    def _wanted(self, p: Path) -> bool:
        if self.folder:
            return False
        return not self.exts or p.suffix.lower() in self.exts or self.any_path

    def _show(self, folder: Path) -> None:
        try:
            items = sorted(folder.iterdir(), key=lambda p: p.name.lower())
        except OSError as e:
            self.app.notify(f"Can't open {folder}: {e.strerror or e}", severity="warning")
            return
        self.cwd = folder
        self.query_one("#path", Input).value = str(folder)
        dirs, files = [], []
        for p in items:
            if p.name.startswith(".") or p.name.lower() in ("$recycle.bin", "system volume information"):
                continue
            try:
                if p.is_dir():
                    dirs.append(p)
                elif p.is_file() and self._wanted(p):
                    files.append(p)
            except OSError:
                continue
        import datetime as _dt

        rows: list[tuple[str, list[Any]]] = []
        self._entries = {}
        for p in dirs:
            key = "d:" + p.name
            self._entries[key] = p
            rows.append((key, [f"{glyphs.FOLDER} {p.name}", "", ""]))
        for p in files:
            key = "f:" + p.name
            self._entries[key] = p
            try:
                st = p.stat()
                size, when = human_size(st.st_size), _dt.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d")
            except OSError:
                size, when = "?", ""
            rows.append((key, [p.name, size, when]))
        t = self.query_one("#list", MarkTable)
        t.marked.clear()  # another folder: a file of the same name there is a different file
        t.fill(rows, boxless=[k for k in self._entries if k.startswith("d:")])
        if t.row_count:
            t.move_cursor(row=0)
        self._update_picked()

    def _update_picked(self) -> None:
        if not self.multiple:
            return
        t = self.query_one("#list", MarkTable)
        names = [self._entries[k].name for k in t.selected_keys()]
        self.query_one("#picked", Static).update(f"Selected ({len(names)}): " + ", ".join(names) if names else "")

    @on(MarkTable.MarksChanged)
    def _marks(self) -> None:
        self._update_picked()

    @on(DataTable.RowSelected, "#list")
    def _open(self, ev: DataTable.RowSelected) -> None:
        p = self._entries.get(str(ev.row_key.value))
        if p is None:
            return
        if str(ev.row_key.value).startswith("d:"):
            self._show(p)
        elif not self.multiple and not self.folder:
            self.dismiss([p])

    def action_up(self) -> None:
        if self.focused is not self.query_one("#path", Input):  # there, Backspace edits the path
            self._up()

    @on(Button.Pressed, "#up")
    def _up(self) -> None:
        parent = self.cwd.parent
        if parent != self.cwd:
            self._show(parent)

    @on(Button.Pressed, ".root")
    def _root(self, ev: Button.Pressed) -> None:
        self._show(self._root_paths[int((ev.button.id or "root0")[4:])])

    # ------------------------------------------------------------------ choosing
    def _is_file(self, p: Path) -> bool:
        try:
            if self.any_path:
                return p.exists() and not p.is_dir()
            return p.is_file()
        except OSError:
            return False

    @staticmethod
    def _is_dir(p: Path) -> bool:
        try:
            return p.is_dir()
        except OSError:
            return False

    @on(Input.Submitted, "#path")
    def _typed(self, ev: Input.Submitted) -> None:
        p = _clean_path(ev.value)
        if self._is_dir(p):
            self._show(p)
        elif self._is_file(p) and not self.folder:
            self.dismiss([p])
        else:
            self.app.notify("Nothing found at that path", severity="warning")

    @on(Button.Pressed, "#cancel")
    def action_cancel(self) -> None:
        self.dismiss(None)

    @on(Button.Pressed, "#select")
    def _select(self) -> None:
        t = self.query_one("#list", MarkTable)
        if self.multiple:
            picked = [self._entries[k] for k in t.selected_keys()]
            if picked:
                self.dismiss(picked)
                return
            cur = self._entries.get(t.current_key() or "")
            if cur is not None and not self._is_dir(cur):
                self.dismiss([cur])
                return
            self.app.notify("Select the files you want first", severity="warning")
            return
        # Select means "this folder" (files are chosen by clicking them): the highlight sits
        # on the first row of every folder that is opened, which must not count as a choice
        typed = _clean_path(self.query_one("#path", Input).value)
        if self._is_dir(typed):
            self.dismiss([typed])
        else:
            self.app.notify("Choose a folder", severity="warning")


class CheatPicker(Dialog[tuple[list[int], dict[int, dict[str, str]]]]):
    """Tick cheats for one game. Returns ``(selected cheat indexes, values)`` or None.

    ``values`` given to the dialog are keyed by cheat index; the ones returned are keyed by
    the cheat's position in the returned selection, which is how ``cheats.build_gct``
    looks them up (two cheats can share a name).
    """

    DEFAULT_CSS = """
    CheatPicker { align: center middle; }
    CheatPicker > Vertical { width: 110; max-width: 98%; height: 90%; border: thick $primary; background: $surface; padding: 0 1; }
    CheatPicker MarkTable { height: 1fr; }
    CheatPicker #info { height: 6; color: $text-muted; }
    CheatPicker #vals { height: auto; max-height: 10; }
    CheatPicker Horizontal#btns { height: auto; align-horizontal: right; }
    CheatPicker #btns Button { margin-left: 1; }
    """

    def __init__(
        self, title: str, cheats: list, preselected: list[int], values: dict[int, dict[str, str]] | None = None
    ) -> None:
        super().__init__()
        self.t = title
        self.cheats = cheats
        self.pre = set(preselected) | set(values or {})
        self._typed: dict[tuple[int, str], str] = {  # (cheat index, placeholder) -> text
            (i, letter): v for i, vals in (values or {}).items() for letter, v in vals.items()
        }
        self._shown: list[tuple[int, str]] = []

    @staticmethod
    def _vid(i: int, letter: str) -> str:
        return f"v{i}_{ord(letter[:1] or '?')}"  # placeholders can be any character

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label(
                title(f"Cheats: {self.t}", f"Check the cheats you want. Cheats marked {glyphs.EDIT} need a value.")
            )
            yield MarkTable(id="list")
            yield Static("", id="info", markup=False)
            yield VerticalScroll(id="vals")
            with Horizontal(id="btns"):
                yield Button("Cancel", id="cancel")
                yield Button("Turn cheats off", id="none")
                yield Button("Save", id="save", variant="primary")

    async def on_mount(self) -> None:
        t = self.query_one("#list", MarkTable)
        t.set_columns("Cheat")
        t.fill([(str(i), [(f"{glyphs.EDIT} " if c.needs_values else "") + c.name]) for i, c in enumerate(self.cheats)])
        t.set_marks([str(i) for i in self.pre])
        t.focus()
        await self._refresh_values()

    def _ticked(self) -> list[int]:
        return sorted(int(k) for k in self.query_one("#list", MarkTable).selected_keys())

    @on(DataTable.RowHighlighted, "#list")
    def _hl(self, ev: DataTable.RowHighlighted) -> None:
        c = self.cheats[int(str(ev.row_key.value))]
        codes = "\n".join(f"{a} {b}" for a, b in c.codes[:4]) + ("\n…" if len(c.codes) > 4 else "")
        self.query_one("#info", Static).update((c.comment or "") + "\n" + codes)

    @on(MarkTable.MarksChanged, "#list")
    async def _ticks(self) -> None:
        await self._refresh_values()

    def _remember(self) -> None:
        for i, letter in self._shown:
            try:
                self._typed[(i, letter)] = self.query_one("#" + self._vid(i, letter), Input).value
            except Exception:  # noqa: BLE001 - not mounted (yet)
                pass

    async def _refresh_values(self) -> None:
        """Show one value box per placeholder of the ticked cheats, keeping what was typed."""
        sel = self._ticked()
        want = [(i, letter) for i in sel for letter in self.cheats[i].placeholders]
        if want == self._shown:
            return
        self._remember()
        box = self.query_one("#vals", VerticalScroll)
        await box.remove_children()
        self._shown = []
        widgets: list[Any] = []
        for i, letter in want:
            c = self.cheats[i]
            width = c.placeholders[letter]
            widgets.append(Label(f"{c.name}: value for {letter} ({width} hex digits)", markup=False))
            widgets.append(
                Input(
                    self._typed.get((i, letter), ""),
                    placeholder="0" * width,
                    id=self._vid(i, letter),
                    restrict=r"[0-9a-fA-F]*",
                    max_length=width,
                )
            )
        if widgets:
            await box.mount(*widgets)
        self._shown = want

    @on(Button.Pressed, "#cancel")
    def _c(self) -> None:
        self.dismiss(None)

    @on(Button.Pressed, "#none")
    def _n(self) -> None:
        self.dismiss(([], {}))

    @on(Button.Pressed, "#save")
    def _s(self) -> None:
        self._remember()
        sel = self._ticked()
        # keyed by position in the selected list, not by name: two cheats can share a name
        values: dict[int, dict[str, str]] = {}
        for pos, i in enumerate(sel):
            c = self.cheats[i]
            for letter in c.placeholders:
                v = self._typed.get((i, letter), "").strip()
                if not v:
                    self.app.notify(f"Enter a value for {c.name}", severity="warning")
                    return
                values.setdefault(pos, {})[letter] = v
        self.dismiss((sel, values))


class HowTo(Button):
    """The small "How do I…?" button in a section's title bar: opens Guides at one guide.
    Help lives in Guides; action screens only link to it."""

    def __init__(self, guide_id: str, **kw: Any) -> None:
        from ..core import guides as GD

        super().__init__("How do I…?", id="howto", **kw)
        self.guide_id = guide_id
        self.tooltip = f"Opens the guide “{GD.get(guide_id).title}”"

    def on_button_pressed(self, ev: Button.Pressed) -> None:
        ev.stop()
        self.app.show_guide(self.guide_id)  # type: ignore[attr-defined]


class TitleBar(Horizontal):
    """A section's title, with its "How do I…?" button on the right."""

    # "toolbar" gives the button the same flat one-line look as the other toolbar buttons
    DEFAULT_CSS = """
    TitleBar { height: auto; margin: 0 0 1 0; }
    TitleBar .title { width: 1fr; margin: 0; }
    TitleBar.toolbar HowTo { margin: 0; color: $accent; text-style: none; }
    TitleBar.toolbar HowTo:hover, TitleBar.toolbar HowTo:focus { text-style: bold; }
    """

    def __init__(self, title: str, guide_id: str) -> None:
        super().__init__(classes="toolbar")
        self._title, self._guide = title, guide_id

    def compose(self) -> ComposeResult:
        yield Label(self._title, classes="title")
        yield HowTo(self._guide)
