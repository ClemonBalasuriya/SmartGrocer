"""
SmartGrocer - screen (page) implementations. See app.py's module docstring
for the testing caveat on this GUI layer.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
import threading
import tkinter as tk
from datetime import date
from tkinter import filedialog, messagebox, simpledialog, ttk

import customtkinter as ctk

from .. import association, forecasting, loyalty as loyalty_module, offers as offers_module, pos, promotions, reports
from .. import cash_drawer as cash_drawer_module
from .. import catalog_ext, customers_ext, purchase_orders, settings_store
from .. import expiry as expiry_module
from .. import waste as waste_module
from .. import shelf as shelf_module
from .. import customers as customers_module
from .. import receipts as receipts_module
from .. import suppliers as suppliers_module
from .. import staff as staff_module
from .. import stock_take as stock_take_module
from .. import mobile_scan
from .. import netclient
from .. import netserver
from .. import offline_sync
from .. import rag_insights
from .. import audit
from .. import notifications
from .. import db as db_module
from .. import import_products
from . import theme
from .theme import tree_clear, tree_insert


def make_treeview(parent, columns: list[str], widths: dict[str, int] | None = None, rows: int = 16) -> ttk.Treeview:
    widths = widths or {}
    frame = ctk.CTkFrame(parent, fg_color="transparent")
    tree = ttk.Treeview(frame, columns=columns, show="headings", height=rows)
    for col in columns:
        tree.heading(col, text=col)
        tree.column(col, width=widths.get(col, 120), anchor="w")
    vsb = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
    tree.configure(yscrollcommand=vsb.set)
    tree.grid(row=0, column=0, sticky="nsew")
    vsb.grid(row=0, column=1, sticky="ns")
    frame.grid_rowconfigure(0, weight=1)
    frame.grid_columnconfigure(0, weight=1)
    theme.configure_stripes(tree)
    tree._row_counter = 0
    tree.master_frame = frame  # convenience handle so callers can .pack()/.grid() `frame`

    def _tree_mousewheel(event):
        try:
            if tree.yview() == (0.0, 1.0):
                return None  # All rows fit; propagate scroll to parent container
        except Exception:
            pass
        if hasattr(event, "delta") and event.delta:
            accum = getattr(tree, "_tree_wheel_accum", 0.0) + event.delta
            rows_to_scroll = int(accum / 40.0)
            if rows_to_scroll != 0:
                tree._tree_wheel_accum = accum - (rows_to_scroll * 40.0)
                tree.yview_scroll(-rows_to_scroll, "units")
            else:
                tree._tree_wheel_accum = accum
            return "break"
        elif getattr(event, "num", None) == 4:
            tree.yview_scroll(-2, "units")
            return "break"
        elif getattr(event, "num", None) == 5:
            tree.yview_scroll(2, "units")
            return "break"

    tree.bind("<MouseWheel>", _tree_mousewheel)
    tree.bind("<Button-4>", _tree_mousewheel)
    tree.bind("<Button-5>", _tree_mousewheel)
    vsb.bind("<MouseWheel>", _tree_mousewheel)
    vsb.bind("<Button-4>", _tree_mousewheel)
    vsb.bind("<Button-5>", _tree_mousewheel)
    return tree


PRIMARY_BTN = dict(
    fg_color=theme.TEAL, hover_color=theme.TEAL_HOVER,
    text_color=theme.TEXT_ON_TEAL, corner_radius=8,
)
SUCCESS_BTN = dict(
    fg_color=theme.SUCCESS_GREEN, hover_color=theme.SUCCESS_GREEN_HOVER,
    text_color="#FFFFFF", corner_radius=8,
)
DANGER_BTN = dict(
    fg_color=theme.DANGER_RED, hover_color=theme.DANGER_RED_HOVER,
    text_color="#FFFFFF", corner_radius=8,
)
SECONDARY_BTN = dict(
    fg_color=theme.CARD_BG, hover_color=theme.CARD_BG_ALT,
    text_color=theme.TEXT_DARK, border_width=1, border_color=theme.BORDER,
    corner_radius=8,
)
WARNING_BTN = dict(
    fg_color=theme.ACCENT_AMBER, hover_color=theme.ACCENT_AMBER_HOVER,
    text_color="#FFFFFF", corner_radius=8,
)


def styled_button(parent, text, command, kind="primary", **kwargs):
    """Create a consistently-styled button. Kinds: primary, success, danger, secondary, warning."""
    style = {
        "primary": PRIMARY_BTN,
        "success": SUCCESS_BTN,
        "danger": DANGER_BTN,
        "secondary": SECONDARY_BTN,
        "warning": WARNING_BTN,
    }.get(kind, PRIMARY_BTN)
    merged = {**style, **kwargs}
    return ctk.CTkButton(parent, text=text, command=command, **merged)



def fit_dialog(dialog, width: int, height: int) -> None:
    """Size a popup dialog to fit the screen, and center it.

    Clamps the width/height guessed at each call site below to the actual
    screen size (minus room for the taskbar/title bar) so a dialog can
    never open taller or wider than the screen itself - the original bug
    report here ("need to maximize to see the Save button").

    This does NOT try to measure or compensate for Windows display scaling
    (125%/150%/175%, common on real laptops) making CustomTkinter render
    every label/entry/button bigger than the pixel guess below assumes -
    an earlier version of this function tried to fix that by measuring the
    dialog's rendered size after the fact and resizing again, which turned
    out to be unreliable in practice. The real, reliable fix for that is
    structural instead: every dialog's fields are packed into a
    CTkScrollableFrame (`body`/`scroll` in each call site below) with
    fill="both", expand=True, while its Save/action button(s) are packed
    directly onto `dialog` afterwards, OUTSIDE that scrollable frame.
    Tkinter's pack() always gives a plain (non-expanding) widget its full
    requested size first and only lets an expand=True widget grow into
    whatever's left over - so the button is always fully visible no matter
    how tall Windows renders the fields above it; a shorter window (from
    a small screen, high scaling, or both at once) just means more of the
    form scrolls, never that the button loses its space. See
    open_login_dialog in app.py for the first, most-commented example of
    this pattern."""
    screen_w = dialog.winfo_screenwidth()
    screen_h = dialog.winfo_screenheight()
    max_w = max(300, screen_w - 80)
    max_h = max(300, screen_h - 120)  # leaves room for the taskbar + title bar
    w = min(width, max_w)
    h = min(height, max_h)
    x = max(0, (screen_w - w) // 2)
    y = max(0, (screen_h - h) // 2 - 20)
    dialog.geometry(f"{w}x{h}+{x}+{y}")
    dialog.minsize(min(w, 300), min(h, 300))
    dialog.lift()
    dialog.focus_force()
    # CustomTkinter does some of its own window setup a few milliseconds
    # after a CTkToplevel is created (e.g. fixing the titlebar color on
    # Windows), which can steal focus/stacking back to the main window
    # right after this dialog opens - re-asserting once that's had time to
    # run keeps it on top and focused instead of appearing to vanish.
    dialog.after(120, dialog.lift)
    dialog.after(120, dialog.focus_force)


class SearchableDropdown(ctk.CTkButton):
    """Drop-in replacement for `ctk.CTkOptionMenu(values=[...], variable=a_var,
    width=...)` for any list that can grow past a screenful - a category
    list, the customer list, a product/supplier picker, the staff list.
    CTkOptionMenu's own dropdown has no scrollbar: past a certain length it
    just becomes a stack of buttons taller than the screen, with no way to
    reach whatever doesn't fit. This opens a small popup instead with its
    own scrollable list AND a search box that filters it as you type -
    which also makes picking one item out of a long list faster than
    scanning it by eye.

    Supports enough of CTkOptionMenu's interface to swap in directly at
    any of this app's call sites: construct with the same `values`/
    `variable`/`width` arguments, `.pack()`/`.grid()` it the same way, and
    `.configure(values=new_list)` still works afterwards (e.g. when
    on_show() repopulates it from the database)."""

    _ARROW = "  ▾"

    def __init__(self, parent, values: list[str], variable: tk.StringVar,
                 width: int = 200, placeholder: str = "(none)", label: str | None = None, **kwargs):
        self._values: list[str] = list(values)
        self._variable = variable
        self._placeholder = placeholder
        # What this list IS (e.g. "Category", "Staff") - shown as a bold
        # header inside the popup, so it doesn't open as a nameless box.
        self._label = label or placeholder
        self._popup: ctk.CTkFrame | None = None
        self._global_click_bound = False
        super().__init__(
            parent, text=self._display_text(), width=width, anchor="w",
            fg_color=theme.CARD_BG, hover_color=theme.CARD_BG_ALT, text_color=theme.NAVY_DARK,
            border_width=1, border_color=theme.BORDER, corner_radius=8,
            command=self._toggle_popup, **kwargs,
        )
        self._variable.trace_add("write", lambda *_a: self._sync_label())

    def _display_text(self) -> str:
        return (self._variable.get() or self._placeholder) + self._ARROW

    def _sync_label(self) -> None:
        # Guard against firing after the underlying Tk widget is gone (the
        # variable can outlive it briefly during dialog teardown).
        if self.winfo_exists():
            super().configure(text=self._display_text())

    def configure(self, **kwargs):
        if "values" in kwargs:
            self._values = list(kwargs.pop("values"))
            if self._popup is not None and self._popup.winfo_exists():
                self._populate_list(self._filter_var.get())
        return super().configure(**kwargs)

    def _toggle_popup(self) -> None:
        if self._popup is not None and self._popup.winfo_exists():
            self._close_popup()
        else:
            self._open_popup()

    def _open_popup(self) -> None:
        # A real CTkToplevel, positioned under the button - a plain child
        # widget placed on top of the main window (an earlier version of
        # this) turned out to render behind/under the rest of the screen
        # in practice, so back to its own small window, which is guaranteed
        # to draw on top of everything regardless of the app's own widget
        # stacking. What actually needed fixing (see the click-outside
        # handling further down) was WHEN it closes, not WHAT it is: a
        # plain "close this on focus-out" used before could destroy the
        # popup as a side effect of the very click that was selecting an
        # item in it, before that item's own click had a chance to
        # register - which is what made clicking a list item look like it
        # silently did nothing.
        popup = ctk.CTkToplevel(self)
        popup.withdraw()
        # No OS title-bar text - the bold header packed into the popup
        # below (self._label) is the one and only name shown for this
        # list. An earlier version also set this to self._label, which on
        # Windows drew the same word a second time in the title bar right
        # above that header - two labels for the same thing on screen.
        popup.title("")
        # NOT overrideredirect(True) (an earlier version of this used it,
        # for a cleaner borderless "dropdown" look) - on Windows, a
        # window shown that way is never handed proper window-manager
        # focus/activation, which turned out to be why mouse-wheel
        # scrolling never reached anything inside it no matter which
        # widget or binding was tried (clicks still worked, because
        # Windows routes those by cursor position regardless; wheel
        # input is routed by which window actually has focus, and this
        # kind of window can never really get it). "-toolwindow" is the
        # closest fully-window-manager-owned equivalent: a slim title
        # bar and no taskbar entry, still not overrideredirect - Windows
        # only, so it's wrapped in case this ever runs elsewhere.
        try:
            popup.wm_attributes("-toolwindow", True)
        except tk.TclError:
            pass
        popup.attributes("-topmost", True)
        # Same background the app's other popup dialogs (Login, Receive
        # Stock, ...) use directly on the dialog window itself, rather
        # than a separate white bordered "card" floating on some other
        # background - so this reads as one more dialog in the same
        # family as those, not a visually different kind of popup.
        popup.configure(fg_color=theme.BG_LIGHT)
        self._popup = popup
        # Windows' own native title-bar close button doesn't run any of
        # this app's code by default - Tk just destroys the window
        # directly, bypassing _close_popup() entirely. That left a stale
        # reference in self._popup (harmless - _toggle_popup and
        # _on_global_click both check winfo_exists(), which correctly
        # reports a destroyed widget as gone) but ALSO left the app-wide
        # "<Button-1>" click-outside binding (below) permanently attached
        # with self._global_click_bound stuck True, since the cleanup
        # that unbinds it only lives in _close_popup(). Routing the
        # window's close button through the same _close_popup() this
        # app's own controls already use - instead of Tk's default
        # handling - makes every way of closing this popup go through
        # exactly one path, so nothing gets left stuck behind.
        popup.protocol("WM_DELETE_WINDOW", self._close_popup)

        x = self.winfo_rootx()
        y = self.winfo_rooty() + self.winfo_height()
        popup_w = max(self.winfo_width(), 240)
        popup_h = 280
        screen_h = self.winfo_screenheight()
        if y + popup_h > screen_h - 40:  # flip above the button rather than run off the bottom
            y = max(0, self.winfo_rooty() - popup_h)
        popup.geometry(f"{popup_w}x{popup_h}+{x}+{y}")

        # The title bar (above) has no text - this bold header naming the
        # list is the one and only name shown, the same way every other
        # dialog in this app opens with a name for what it is. Closing the
        # popup itself is left to Windows' own native title-bar close
        # button (above) plus clicking away/Escape (below) - an earlier
        # version also drew a second, plain "x" as ordinary app content
        # right here, which just meant two close buttons doing the same
        # thing side by side; removing Windows' native one instead was
        # tried and reverted (see README), since reaching past Tk into the
        # raw Win32 API for that risked corrupting how the popup itself
        # rendered - so this one was the one to drop instead.
        ctk.CTkLabel(popup, text=self._label, font=ctk.CTkFont(size=13, weight="bold"),
                     text_color=theme.NAVY_DARK).pack(anchor="w", padx=10, pady=(10, 0))

        self._filter_var = tk.StringVar()
        search_entry = ctk.CTkEntry(popup, textvariable=self._filter_var, placeholder_text="Type to filter...")
        search_entry.pack(fill="x", padx=10, pady=(4, 6))
        self._filter_var.trace_add("write", lambda *_a: self._populate_list(self._filter_var.get()))
        search_entry.bind("<Escape>", lambda e: self._close_popup())
        search_entry.bind("<Return>", lambda e: self._select_first_match())

        # A plain ttk.Treeview instead of a CTkScrollableFrame full of
        # buttons - CustomTkinter's scrollable frame reimplements
        # scrolling on its own canvas, which (as documented elsewhere in
        # this file/README) only ever reliably wires up wheel/trackpad
        # scrolling for its own bare background, and reaching it from
        # outside a popup window like this one turned out not to work
        # either. A ttk.Treeview is a native, standard Tk widget with
        # mousewheel scrolling built in by Tk itself - no custom event
        # wiring needed at all, which is exactly what every OTHER
        # scrollable list in this app (make_treeview) already relies on.
        list_holder = ctk.CTkFrame(popup, fg_color="transparent")
        list_holder.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        list_holder.grid_rowconfigure(0, weight=1)
        list_holder.grid_columnconfigure(0, weight=1)

        tree = ttk.Treeview(list_holder, columns=["value"], show="", height=8, selectmode="none")
        tree.column("value", anchor="w")
        vsb = ttk.Scrollbar(list_holder, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=vsb.set)
        tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        tree.tag_configure("current", background=theme.CARD_BG_ALT)
        theme.configure_stripes(tree)
        self._list_frame = tree

        # Tk's own default mouse-wheel binding for a Treeview moves it
        # only ONE row per wheel notch, which feels much slower than
        # normal scrolling elsewhere in Windows (most apps move 3+ lines
        # per notch, matching the Windows mouse setting for it). Bound
        # directly on `tree` (fires before Tk's own slower default, which
        # is attached to the widget CLASS rather than this specific
        # widget) and returning "break" stops that default from ALSO
        # firing right after and scrolling a second time.
        def _fast_scroll(event):
            if getattr(event, "num", None) == 4:
                tree.yview_scroll(-2, "units")
            elif getattr(event, "num", None) == 5:
                tree.yview_scroll(2, "units")
            elif hasattr(event, "delta") and event.delta:
                accum = getattr(tree, "_fast_wheel_accum", 0.0) + event.delta
                rows = int(accum / 40.0)
                if rows != 0:
                    tree._fast_wheel_accum = accum - (rows * 40.0)
                    tree.yview_scroll(-rows, "units")
                else:
                    tree._fast_wheel_accum = accum
            return "break"

        tree.bind("<MouseWheel>", _fast_scroll)
        tree.bind("<Button-4>", _fast_scroll)  # Linux scroll up
        tree.bind("<Button-5>", _fast_scroll)  # Linux scroll down
        # selectmode="none" plus this click binding (rather than relying
        # on the Treeview's own row-selection/<<TreeviewSelect>>) is
        # deliberate: highlighting the CURRENT value's row further down in
        # _populate_list would otherwise itself count as a "selection" and
        # fire that same event the instant the list is drawn, closing the
        # popup on open before anyone clicked anything.
        tree.bind("<ButtonRelease-1>", self._on_tree_click)

        self._populate_list("")
        popup.deiconify()
        popup.lift()
        # Forces real OS-level input focus onto this brand-new window
        # immediately - without this, the very first click on a
        # just-created window can be swallowed by Windows just activating
        # the window rather than delivering the click to the button under
        # the cursor (this popup is destroyed and rebuilt every time it
        # opens, so every click on it is that "first click").
        popup.focus_force()
        search_entry.focus_set()

        # Closes as soon as a click lands anywhere outside the popup - same
        # as any normal dropdown/combobox - checked by walking UP from
        # whatever widget the click actually landed on. Deliberately NOT a
        # "close on focus-out" (an earlier version used that): that closed
        # the popup as an immediate side effect of a click landing on one
        # of ITS OWN list buttons (which also shifts focus away from the
        # search box), destroying the button out from under its own click
        # before the selection could register. Checking what was actually
        # clicked, instead of merely that focus moved, avoids that - a
        # click on the popup's own widgets (including re-clicking this
        # button itself) is recognized as "inside" and left alone.
        #
        # A later version tried closing on window-focus changes instead
        # (Tk's <Deactivate> event, plus polling focus_get() as a
        # fallback for switching to a different application entirely),
        # hoping to catch clicks Windows sometimes swallows for window
        # activation without ever delivering to Tk (see the note in
        # README about that). In practice that back-fired much worse: on
        # this machine it kept reading the popup's OWN brand-new-window
        # setup as an immediate loss of focus, closing it a moment after
        # every single open - a box you can't even use is a worse bug
        # than a close button that sometimes needs a second click. Back
        # to plain click detection; the popup's own "x" (above) and
        # Escape (below) are always guaranteed to close it regardless.
        root = self.winfo_toplevel()
        root.bind_all("<Button-1>", self._on_global_click)
        self._global_click_bound = True

    def _on_global_click(self, event) -> None:
        if self._popup is None or not self._popup.winfo_exists():
            return
        widget = event.widget
        while widget is not None:
            if widget == self._popup or widget == self:
                return  # click landed inside the popup (or re-clicked the button itself) - leave it
            widget = getattr(widget, "master", None)
        self._close_popup()

    def _populate_list(self, filter_text: str) -> None:
        tree = self._list_frame
        tree.delete(*tree.get_children())
        filter_text = filter_text.strip().lower()
        matches = [v for v in self._values if filter_text in v.lower()] if filter_text else list(self._values)
        self._current_matches = matches
        if not matches:
            tree.insert("", "end", values=("No matches",))
            return
        current = self._variable.get()
        for value in matches:
            tree.insert("", "end", values=(value,), tags=("current",) if value == current else ())

    def _on_tree_click(self, event) -> None:
        row = self._list_frame.identify_row(event.y)
        if not row or not self._current_matches:
            return
        values = self._list_frame.item(row, "values")
        if values:
            self._select(values[0])

    def _select_first_match(self) -> None:
        matches = getattr(self, "_current_matches", [])
        if matches:
            self._select(matches[0])

    def _select(self, value: str) -> None:
        self._variable.set(value)
        self._close_popup()

    def _close_popup(self) -> None:
        popup, self._popup = self._popup, None
        if self._global_click_bound:
            try:
                self.winfo_toplevel().unbind_all("<Button-1>")
            except Exception:  # noqa: BLE001 - window may already be gone during teardown
                pass
            self._global_click_bound = False
        if popup is not None and popup.winfo_exists():
            popup.destroy()


class SuggestionBox:
    """Attaches a live-updating suggestion dropdown to an existing
    CTkEntry + StringVar the cashier is actively typing free text into -
    the customer phone box and the add-item barcode/name boxes on the POS
    screen. Deliberately separate from SearchableDropdown above: that one
    IS the input (a button that opens a picker on click, no typing of its
    own); this one sits underneath a real text entry and just previews
    what the typed-so-far text currently matches, refreshing on every
    keystroke. Enter in the entry itself is left completely alone - it
    still does whatever it always did (look the typed text up directly) -
    so this is a pure shortcut: click a suggestion, or arrow down into the
    list and press Enter there, to jump straight to the same outcome
    without finishing typing an exact phone number/code/name.

    `fetch_fn(query) -> list[(display_text, payload)]` computes matches
    for the current text; `on_select(payload)` runs when one is picked."""

    def __init__(self, entry: ctk.CTkEntry, variable: tk.StringVar, fetch_fn, on_select, min_chars: int = 1):
        self._entry = entry
        self._variable = variable
        self._fetch_fn = fetch_fn
        self._on_select = on_select
        self._min_chars = min_chars
        self._popup: ctk.CTkToplevel | None = None
        self._list_frame: ttk.Treeview | None = None
        self._matches: list[tuple[str, object]] = []
        self._global_click_bound = False
        # Selecting a suggestion clears the entry (matching this app's own
        # convention of emptying a box right after it's done its job) -
        # that clear itself fires this same trace, which would otherwise
        # immediately reopen the popup on an empty query. This flag skips
        # that one, single reopen.
        self._suppress_next = False
        # Pending debounce timer id (see _on_text_changed) - None when no
        # query is currently scheduled.
        self._debounce_id: str | None = None

        variable.trace_add("write", lambda *_a: self._on_text_changed())
        entry.bind("<Down>", self._focus_list)
        entry.bind("<Escape>", lambda e: self._close_popup())
        entry.bind("<FocusOut>", self._on_entry_focus_out)
        # Also show it the moment the box is CLICKED, not only after the
        # first keystroke - the customer phone box in particular wants its
        # default "Walk-in" entry visible on a plain click, before typing
        # anything (min_chars=0 there lets an empty query still fetch and
        # render something). For a box with min_chars=1 this is a no-op
        # while the box is still empty (_on_text_changed just closes an
        # already-closed popup), so it's safe to wire up unconditionally.
        #
        # Deliberately bound to an actual click (<Button-1>), NOT
        # <FocusIn> - an earlier version used <FocusIn> here, which broke
        # closing this popup at all: picking a suggestion, and a
        # successful identify_customer() lookup, both clear this box and
        # call entry.focus_set() themselves right after closing it (to
        # leave the cursor ready for the next lookup) - and focus_set()
        # itself raises <FocusIn>, which immediately reopened the very
        # popup that closing code had just closed, showing "Walk-in"
        # again every single time. A real mouse click doesn't happen as a
        # side effect of our own code calling focus_set(), so binding
        # here instead means this only reopens when the cashier actually
        # clicks the box again, and a deliberate close (selection, Escape,
        # clicking away) actually stays closed.
        #
        # Deferred via after_idle rather than called directly: this click
        # is often the SAME click that's still in the middle of giving
        # the box its actual keyboard focus (Tk processes a widget's own
        # bindings before its class's default "focus %W" binding for the
        # same click), and _open_popup() below registers a fresh
        # root.bind_all("<Button-1>", ...) of its own the instant it
        # opens - if that happens WHILE this same original click is still
        # being dispatched, Tk applies that brand-new global binding to
        # the tail end of that very click's own dispatch, so the popup's
        # own "did this click land outside me?" check runs immediately
        # against the click that just opened it, and it closed itself on
        # the spot ("pop and disappear" again, this time only on boxes
        # that can open on a bare click rather than needing a keystroke
        # first). after_idle lets this click finish being handled first
        # (focus and all), then opens the popup fresh on its own turn.
        entry.bind("<Button-1>", lambda e: self._entry.after_idle(self._on_text_changed), add="+")

    def _on_text_changed(self) -> None:
        if self._suppress_next:
            self._suppress_next = False
            self._cancel_debounce()
            self._close_popup()
            return
        query = self._variable.get().strip()
        if len(query) < self._min_chars:
            self._cancel_debounce()
            self._close_popup()
            return
        # Debounced rather than querying/rendering on every single
        # keystroke: a barcode scanner "types" a whole code (often 8-13
        # digits) far faster than anyone could by hand, and each one of
        # those characters used to run its own synchronous DB query and
        # popup render right here - a burst of work that visibly lagged
        # behind the actual, near-instant scan, which is what showed up
        # as a scan seeming slow to register. Waiting for a short pause
        # collapses a whole fast-typed/scanned burst into one query.
        # <Return> (bound separately on the entry, not through this
        # class at all) always reads the fully-typed value directly and
        # immediately - so accuracy never depends on whether this timer
        # has fired yet, only the live preview's snappiness does.
        self._cancel_debounce()
        self._debounce_id = self._entry.after(120, self._run_query)

    def _cancel_debounce(self) -> None:
        if self._debounce_id is not None:
            try:
                self._entry.after_cancel(self._debounce_id)
            except Exception:  # noqa: BLE001 - entry may already be gone during teardown
                pass
            self._debounce_id = None

    def _run_query(self) -> None:
        self._debounce_id = None
        query = self._variable.get().strip()
        if len(query) < self._min_chars:
            self._close_popup()
            return
        try:
            matches = self._fetch_fn(query)
        except Exception:  # noqa: BLE001 - a bad suggestion query should never break typing
            matches = []
        self._matches = matches
        if not matches:
            self._close_popup()
            return
        self._render(matches)

    def _render(self, matches) -> None:
        if self._popup is None or not self._popup.winfo_exists():
            self._open_popup()
        tree = self._list_frame
        tree.delete(*tree.get_children())
        for display, _payload in matches:
            tree.insert("", "end", values=(display,))

    def _open_popup(self) -> None:
        # Same small-borderless-utility-window recipe as SearchableDropdown
        # above (see its own comments for why: "-toolwindow" instead of
        # overrideredirect so it still gets real focus/wheel input on
        # Windows, closed on an outside click rather than plain focus-out).
        popup = ctk.CTkToplevel(self._entry)
        popup.withdraw()
        popup.title("")
        try:
            popup.wm_attributes("-toolwindow", True)
        except tk.TclError:
            pass
        popup.attributes("-topmost", True)
        popup.configure(fg_color=theme.BG_LIGHT)
        popup.protocol("WM_DELETE_WINDOW", self._close_popup)
        self._popup = popup

        # Placed below the box normally, above it if there's not enough
        # room below - but a fixed 170px height for the "above" case could
        # still reach past the TOP of the screen on a box positioned high
        # up (e.g. this app's scrollable body scrolled so the box sits
        # near the top of the window), which clamped the popup down to
        # y=0 and let it cover the very box it belongs to - exactly what
        # made it impossible to see what was being typed. This instead
        # measures the actual room available above and below the box and
        # never asks for more popup height than genuinely fits on
        # whichever side has more of it, so it always ends up fully
        # beside the box, never on top of it, wherever that box happens
        # to be on screen.
        x = self._entry.winfo_rootx()
        entry_y = self._entry.winfo_rooty()
        entry_h = self._entry.winfo_height()
        popup_w = max(self._entry.winfo_width(), 260)
        screen_h = self._entry.winfo_screenheight()
        margin = 10
        desired_h = 170
        min_h = 60
        space_below = screen_h - (entry_y + entry_h) - margin
        space_above = entry_y - margin
        if space_below >= min_h and space_below >= space_above:
            y = entry_y + entry_h
            popup_h = max(min_h, min(desired_h, space_below))
        else:
            popup_h = max(min_h, min(desired_h, space_above))
            y = entry_y - popup_h
        popup.geometry(f"{popup_w}x{popup_h}+{x}+{y}")

        list_holder = ctk.CTkFrame(popup, fg_color="transparent")
        list_holder.pack(fill="both", expand=True, padx=4, pady=4)
        list_holder.grid_rowconfigure(0, weight=1)
        list_holder.grid_columnconfigure(0, weight=1)
        tree = ttk.Treeview(list_holder, columns=["value"], show="", height=6, selectmode="browse")
        tree.column("value", anchor="w")
        vsb = ttk.Scrollbar(list_holder, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=vsb.set)
        tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        theme.configure_stripes(tree)
        self._list_frame = tree

        tree.bind("<ButtonRelease-1>", self._on_tree_click)
        tree.bind("<Return>", self._on_tree_return)
        tree.bind("<Escape>", lambda e: self._close_and_refocus())
        tree.bind("<Up>", self._on_tree_up_from_top)

        # Without its own wheel handler, scrolling over this list did
        # nothing here and fell straight through to whatever's bound
        # globally instead - which, on this screen, is the CTkScrollableFrame
        # the whole POS/Checkout page sits in (CustomTkinter wires that up
        # with bind_all, which really does mean EVERY widget in the app,
        # popups included, not just its own frame). So scrolling this
        # dropdown scrolled the page underneath it at the same time. Same
        # fix as SearchableDropdown's own list above: handle the wheel here
        # and "break" so it stops right here instead of reaching bind_all.
        def _popup_scroll(event):
            if getattr(event, "num", None) == 4:
                tree.yview_scroll(-2, "units")
            elif getattr(event, "num", None) == 5:
                tree.yview_scroll(2, "units")
            elif hasattr(event, "delta") and event.delta:
                accum = getattr(tree, "_popup_wheel_accum", 0.0) + event.delta
                rows = int(accum / 40.0)
                if rows != 0:
                    tree._popup_wheel_accum = accum - (rows * 40.0)
                    tree.yview_scroll(-rows, "units")
                else:
                    tree._popup_wheel_accum = accum
            return "break"

        tree.bind("<MouseWheel>", _popup_scroll)
        tree.bind("<Button-4>", _popup_scroll)  # Linux scroll up
        tree.bind("<Button-5>", _popup_scroll)  # Linux scroll down

        popup.deiconify()

        # Showing a brand-new Toplevel window can itself steal the actual
        # OS/window-manager input focus away from the entry, even though
        # nothing here ever calls focus on the popup or its list - some
        # window managers (particularly Windows, and particularly for a
        # "-topmost" utility window like this one) hand a newly-mapped
        # window the focus automatically. Reclaim it immediately so the
        # cashier keeps typing right where they were without noticing
        # anything happened - and, just as importantly, so anything that
        # asks Tk "which widget actually has the focus right now"
        # (POSScreen's scanner routing, self.focus_get() in
        # _current_focus_target) keeps seeing this entry as focused
        # instead of seeing this popup (or nothing at all).
        self._entry.focus_set()

        root = self._entry.winfo_toplevel()
        root.bind_all("<Button-1>", self._on_global_click)
        self._global_click_bound = True

    def _focus_list(self, event=None):
        if self._popup is None or not self._popup.winfo_exists():
            return None
        children = self._list_frame.get_children()
        if children:
            self._list_frame.focus_set()
            self._list_frame.selection_set(children[0])
            self._list_frame.focus(children[0])
        return "break"

    def _on_tree_up_from_top(self, event) -> str | None:
        sel = self._list_frame.selection()
        children = self._list_frame.get_children()
        if sel and children and sel[0] == children[0]:
            self._entry.focus_set()
            return "break"
        return None

    def _on_tree_click(self, event) -> None:
        row = self._list_frame.identify_row(event.y)
        if row:
            self._select_row(row)

    def _on_tree_return(self, event) -> None:
        sel = self._list_frame.selection()
        if sel:
            self._select_row(sel[0])

    def _select_row(self, row) -> None:
        idx = self._list_frame.index(row)
        if not (0 <= idx < len(self._matches)):
            return
        _display, payload = self._matches[idx]
        self._suppress_next = True
        self._variable.set("")
        self._close_popup()
        self._entry.focus_set()
        self._on_select(payload)

    def close(self) -> None:
        """Force this box's popup shut right now, regardless of why -
        <Return> in the entry deliberately isn't wired to anything in this
        class (see the class docstring), so a caller that commits on Enter
        needs to close a still-open popup itself rather than leaving it
        sitting there looking like it's still offering choices after the
        typed/scanned code has already been accepted."""
        self._close_popup()

    def suppress_next_change(self) -> None:
        """Call this immediately before anything OUTSIDE this box's own
        typing/selection flow sets its variable - e.g. resetting the
        customer phone box back to blank when this screen first shows, or
        after a completed sale. Without it, that .set("") is
        indistinguishable from the user's own typing, so it fires this
        box's normal "text changed" handling exactly like a keystroke
        would - which, for a box with min_chars=0, means popping its
        default suggestion (e.g. "Walk-in") open with nobody having
        clicked or typed anything. That's what made the customer box's
        list appear to open and immediately vanish right as this screen
        loads: on_show() resetting the box to "" opened it, and then
        moving focus to the search box a moment later (also part of
        on_show()) closed it again - all without the cashier doing
        anything. This skips exactly that one, external, non-typing
        change."""
        self._suppress_next = True

    def _on_global_click(self, event) -> None:
        if self._popup is None or not self._popup.winfo_exists():
            return
        widget = event.widget
        while widget is not None:
            # A click landing back on the entry itself - e.g. clicking to
            # move the cursor while the list is open - must NOT count as
            # "clicked away", same as SearchableDropdown's own `widget ==
            # self` check above. Missing this was the actual cause of the
            # list "popping and disappearing" the instant it opened: on
            # some platforms just creating the popup Toplevel generates a
            # stray click/focus event that this walk-up saw as landing
            # outside both the popup and the entry, and closed on the spot.
            if widget == self._popup or widget == self._entry:
                return
            widget = getattr(widget, "master", None)
        self._close_popup()

    def _on_entry_focus_out(self, event) -> None:
        # A click/arrow-down into the popup's own list moves focus AWAY
        # from the entry, which would otherwise close this immediately as
        # a plain focus-out - give it a moment to land first, same
        # reasoning SearchableDropdown's own comments give for not closing
        # on bare focus-out.
        self._entry.after(150, self._close_if_focus_elsewhere)

    def _close_if_focus_elsewhere(self) -> None:
        if self._popup is None or not self._popup.winfo_exists():
            return
        focused = self._entry.focus_get()
        w = focused
        while w is not None:
            # Same fix as _on_global_click above: focus landing back on
            # the entry itself (the normal case - just showing/creating
            # the popup Toplevel can flash a spurious FocusOut on the
            # entry even though nothing else ever actually took focus) is
            # NOT "focus moved elsewhere". Without this, that spurious
            # FocusOut's 150ms timer fired, found focus back on the entry
            # (not nested inside the popup), and closed the just-opened
            # popup immediately - the "pop and disappear" bug.
            if w == self._popup or w == self._entry:
                return
            w = getattr(w, "master", None)
        self._close_popup()

    def _close_and_refocus(self) -> None:
        self._close_popup()
        self._entry.focus_set()

    def _close_popup(self) -> None:
        # Also cancels any debounced query still waiting to fire (see
        # _on_text_changed) - otherwise a deliberate close via Escape,
        # clicking away, or picking a suggestion could get silently
        # reopened ~120ms later by a stale timer left over from
        # whatever was typed just before the close.
        self._cancel_debounce()
        popup, self._popup = self._popup, None
        if self._global_click_bound:
            try:
                self._entry.winfo_toplevel().unbind_all("<Button-1>")
            except Exception:  # noqa: BLE001 - window may already be gone during teardown
                pass
            self._global_click_bound = False
        if popup is not None and popup.winfo_exists():
            popup.destroy()


def run_in_background(widget: ctk.CTkBaseClass, work_fn, on_done, on_error=None):
    """Run a slow, DB-heavy computation (forecasting, association-rule
    mining - anything that can take seconds over a
    real transaction history) off the Tkinter main thread, so the window
    stays responsive instead of freezing mid-click.

    `work_fn` takes no arguments and must open its OWN sqlite connection
    (sqlite3 connections aren't safe to share across threads) - screens
    pass a closure that does `db_module.get_conn(app.db_path)` and closes
    it before returning. `on_done`/`on_error` run back on the main thread
    via `widget.after(0, ...)`, so they can touch widgets safely."""

    def worker():
        try:
            result = work_fn()
        except Exception as e:  # noqa: BLE001 - surface any failure to the cashier, don't crash the thread silently
            widget.after(0, lambda: (on_error or (lambda err: messagebox.showerror("Error", str(err))))(e))
            return
        widget.after(0, lambda: on_done(result))

    threading.Thread(target=worker, daemon=True).start()


class BaseScreen(ctk.CTkFrame):
    def __init__(self, parent, app):
        super().__init__(parent, fg_color=theme.BG_MAIN)
        self.app = app

    @property
    def conn(self):
        return self.app.conn

    def on_show(self):
        pass

    def header(self, text: str, subtitle: str = ""):
        """Professional page header with teal left accent bar.

        Used by every screen once (first call in __init__) to give a
        consistent, branded title bar across all pages.
        """
        hdr = ctk.CTkFrame(self, fg_color=theme.CARD_BG,
                            corner_radius=0, border_width=0, height=64)
        hdr.pack(fill="x")
        hdr.pack_propagate(False)

        # Teal accent bar on the left
        ctk.CTkFrame(hdr, width=4, fg_color=theme.TEAL, corner_radius=0).pack(
            side="left", fill="y")

        text_col = ctk.CTkFrame(hdr, fg_color="transparent")
        text_col.pack(side="left", padx=(16, 0), pady=12)

        ctk.CTkLabel(text_col, text=text,
                     font=ctk.CTkFont(family="Segoe UI", size=18, weight="bold"),
                     text_color=theme.TEXT_DARK).pack(anchor="w")
        if subtitle:
            ctk.CTkLabel(text_col, text=subtitle,
                         font=ctk.CTkFont(family="Segoe UI", size=11),
                         text_color=theme.TEXT_MUTED).pack(anchor="w")

        # Crisp bottom border
        ctk.CTkFrame(self, height=1, fg_color=theme.BORDER, corner_radius=0).pack(fill="x")




    def _open_phone_capture_dialog(self, on_captured, *, title="Scan Barcode with Phone",
                                    instruction="Scan the product's barcode", continuous=False,
                                    on_closed=None):
        """Open a small phone-scanner dialog that hands decoded barcode/QR
        text to on_captured(code) - used to fill in a text field (like the
        new-product barcode field in Inventory, or the search box in POS)
        from the phone's camera. Reuses the same background server the
        till's own Phone Scanner feature uses (POSScreen.open_phone_scanner_
        dialog), so if that's already running for cart scanning, this
        borrows it and hands it back exactly as it was - the till keeps
        working normally either way. Lives on BaseScreen (not just one
        screen) since any screen with a barcode-ish field can use it -
        `title`/`instruction` let a caller scanning something other than a
        product (a customer's membership QR, say) say so instead of the
        default product-barcode wording.

        continuous=False (the default) is the original one-shot behaviour:
        capture exactly one code, hand it to on_captured, and close. Some
        callers want to add a whole run of items one after another without
        re-opening this each time (Inventory's "Add / Scan Item" bulk-add
        flow, say) - continuous=True keeps this dialog open and calls
        on_captured(code) for EVERY scan instead, showing a running "Last
        scanned" line so the cashier can see each one land without looking
        away from the phone. Either way, this returns a restore() function
        - safe to call more than once, and safe even after this popup
        already closed itself - that gives the phone scanner's on_scan
        handler back and closes this popup if it's still open. A caller
        using continuous=True should call the returned restore() from ITS
        OWN close handler too (not just rely on this popup's own Done
        button), so that a scan arriving after the CALLER's own fields are
        gone can't try to act on them.

        on_closed, if given, fires exactly once, however this popup ends up
        closing (its own Done button, its window-close X, or the caller
        invoking the returned restore() itself) - a continuous=True caller
        that released its OWN window's modal grab to let this popup and its
        window both be clickable at once (see start_phone_scan in
        open_add_product_dialog for why that's needed) uses this to grab
        its window back the moment this one goes away, rather than leaving
        the caller's window stuck non-modal forever after."""
        if getattr(self.app, "mobile_scan_server", None) is None:
            self.app.mobile_scan_server = mobile_scan.MobileScanServer(lambda code: {"unknown": True})
        server = self.app.mobile_scan_server
        if not server.running:
            try:
                server.start()
            except OSError as e:
                messagebox.showerror("Could not start phone scanner", str(e))
                if on_closed is not None:
                    try:
                        on_closed()
                    except Exception:
                        pass
                return lambda: None

        previous_on_scan = server.on_scan
        state = {"restored": False}

        def restore():
            if not state["restored"]:
                state["restored"] = True
                server.on_scan = previous_on_scan
                if on_closed is not None:
                    try:
                        on_closed()
                    except Exception:
                        pass
            try:
                dialog.destroy()
            except Exception:
                pass  # already closed (or never got this far) - nothing to clean up

        def captured(code):
            if continuous:
                self.after(0, lambda: (
                    on_captured(code),
                    last_scanned_label.configure(text=f"✓ Scanned: {code}", text_color=theme.SUCCESS_GREEN),
                ))
            else:
                restore()
                self.after(0, lambda: on_captured(code))
            return {"name": code, "added": True}

        server.on_scan = captured

        dialog = ctk.CTkToplevel(self)
        dialog.title(title)
        fit_dialog(dialog, 400, 660 if continuous else 620)
        dialog.configure(fg_color=theme.BG_LIGHT)
        if not continuous:
            # One-shot capture (e.g. POS's search box, or Inventory before
            # continuous mode existed): the window this fills in is closed
            # or out of focus anyway the instant a code lands, so a modal
            # grab here was harmless.
            #
            # continuous=True is different, and grabbing here was an
            # actual bug, not just an inconvenience: this popup is meant
            # to stay open across a WHOLE RUN of scans (see the docstring
            # above), and the caller's own window is what shows each
            # scanned item's Save/Add-Stock button and its quantity/detail
            # fields - grab_set() made THIS popup the only clickable
            # window on screen, so there was no way to actually click that
            # Save button without closing this one first. That's exactly
            # the "every item I have to link the phone again" complaint -
            # closing this to click Save, then reopening "Scan with Phone"
            # (which shows the link screen again, even though it's really
            # the same still-running connection) for every single item.
            # Leaving this non-modal, like the till's own always-open
            # phone-scanner dialog (open_phone_scanner_dialog) already
            # does for the same reason, lets both windows stay up at once:
            # click the popup to scan the next item, click the caller's
            # window to fill in details and hit Save, without ever closing
            # either one until "Done".
            dialog.grab_set()
        dialog.protocol("WM_DELETE_WINDOW", restore)

        body = ctk.CTkScrollableFrame(dialog, fg_color="transparent")
        body.pack(fill="both", expand=True)

        ctk.CTkLabel(body, text=instruction, font=ctk.CTkFont(size=14, weight="bold"),
                     text_color=theme.NAVY_DARK).pack(pady=(16, 6))

        try:
            from PIL import Image
            import io
            png_bytes = mobile_scan.generate_qr_png_bytes(server.url)
            qr_img = Image.open(io.BytesIO(png_bytes))
            ctk_qr = ctk.CTkImage(light_image=qr_img, dark_image=qr_img, size=(200, 200))
            ctk.CTkLabel(body, image=ctk_qr, text="").pack(pady=6)
        except Exception:
            pass

        ctk.CTkLabel(body, text="Open this address on the phone (or scan the QR above):",
                     text_color=theme.TEXT_MUTED, font=ctk.CTkFont(size=11)).pack(pady=(6, 0))
        ctk.CTkLabel(body, text=server.url, font=ctk.CTkFont(size=13, weight="bold"),
                     text_color=theme.ACCENT_BLUE).pack(pady=(0, 12))
        ctk.CTkLabel(body, text="Pairing code:", text_color=theme.TEXT_MUTED, font=ctk.CTkFont(size=11)).pack()
        ctk.CTkLabel(body, text=server.pairing_code, font=ctk.CTkFont(size=28, weight="bold"),
                     text_color=theme.NAVY_DARK).pack(pady=(2, 12))

        if continuous:
            last_scanned_label = ctk.CTkLabel(body, text="Nothing scanned yet.",
                                               font=ctk.CTkFont(size=12, weight="bold"),
                                               text_color=theme.TEXT_MUTED)
            last_scanned_label.pack(pady=(0, 4))
            main_instruction = ("Point the camera at each item's barcode in turn - every one you "
                                 "scan fills it in and checks the catalog automatically, without "
                                 "coming back to this screen. Keep going through as many items as "
                                 "you like; tap Done below when you're finished scanning.")
        else:
            main_instruction = ("Point the camera at the barcode - it fills in the field "
                                 "automatically as soon as it's read, and this window closes on "
                                 "its own.")

        ctk.CTkLabel(
            body,
            text=main_instruction +
                 " (First-time on a new phone: it'll show a one-time \"Connection not private\" "
                 "warning - tap Advanced/Show Details then Proceed/visit this website. Also, if "
                 "Windows pops up a Firewall permission prompt the first time this runs on this "
                 "PC - it can appear behind this window - click \"Allow access\": until it's "
                 "allowed, the phone can't connect at all. Only needed once, ever.)",
            text_color=theme.TEXT_MUTED, font=ctk.CTkFont(size=11), wraplength=340, justify="left",
        ).pack(padx=20, pady=(0, 14))

        styled_button(dialog, "Done" if continuous else "Cancel", restore, kind="secondary", width=140).pack(pady=(0, 16))

        return restore


# --------------------------------------------------------------------------- #
# Dashboard
# --------------------------------------------------------------------------- #

class DashboardScreen(BaseScreen):
    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.header("📊 Executive Dashboard", subtitle="Real-time overview of today's trading activity and KPI metrics")

        # Everything below goes in a scrollable frame so smaller screens
        # can still reach every section without cutting anything off.
        body = ctk.CTkScrollableFrame(self, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=0, pady=0)

        # ---- Section: KPI Cards -------------------------------------------
        section_label = ctk.CTkLabel(body, text="KEY PERFORMANCE INDICATORS",
                                      font=ctk.CTkFont(size=10, weight="bold"),
                                      text_color=theme.TEXT_MUTED)
        section_label.pack(anchor="w", padx=16, pady=(14, 6))

        self.cards_frame = ctk.CTkFrame(body, fg_color="transparent")
        self.cards_frame.pack(fill="x", padx=12, pady=(0, 6))
        self.card_labels: dict[str, ctk.CTkLabel] = {}

        # (key, label, icon, accent_color)
        specs = [
            ("today_sales_total",       "Today's Sales",          "💰", theme.TEAL),
            ("today_invoice_count",      "Invoices Today",         "🧾", theme.INFO_BLUE),
            ("today_gross_margin_pct",   "Gross Margin %",         "📊", theme.SUCCESS_GREEN),
            ("low_stock_count",          "Low Stock Alerts",       "📦", theme.ACCENT_AMBER),
            ("expiring_within_7_days",   "Expiring in 7 Days",     "⏰", theme.DANGER_RED),
            ("historical_waste_value_lkr","Total Waste (LKR)",     "♻️",  theme.TEXT_MUTED),
        ]
        for i, (key, label, icon, accent) in enumerate(specs):
            card = ctk.CTkFrame(self.cards_frame, corner_radius=12, fg_color=theme.CARD_BG,
                                border_width=1, border_color=theme.BORDER)
            card.grid(row=i // 3, column=i % 3, padx=8, pady=8, sticky="nsew")
            self.cards_frame.grid_columnconfigure(i % 3, weight=1)

            # Coloured top accent strip
            ctk.CTkFrame(card, height=4, fg_color=accent, corner_radius=0).pack(fill="x")

            inner = ctk.CTkFrame(card, fg_color="transparent")
            inner.pack(fill="both", padx=16, pady=(10, 14))

            icon_row = ctk.CTkFrame(inner, fg_color="transparent")
            icon_row.pack(fill="x")
            ctk.CTkLabel(icon_row, text=icon, font=ctk.CTkFont(size=20)).pack(side="left")
            ctk.CTkLabel(icon_row, text=label, font=ctk.CTkFont(size=11),
                         text_color=theme.TEXT_MUTED).pack(side="left", padx=(8, 0))

            value_lbl = ctk.CTkLabel(inner, text="—",
                                      font=ctk.CTkFont(family="Segoe UI", size=28, weight="bold"),
                                      text_color=accent)
            value_lbl.pack(anchor="w", pady=(6, 0))
            self.card_labels[key] = value_lbl

        # ---- Section: Top Seller ------------------------------------------
        top_row = ctk.CTkFrame(body, fg_color="transparent")
        top_row.pack(fill="x", padx=12, pady=(4, 8))
        ts_card = ctk.CTkFrame(top_row, corner_radius=12, fg_color=theme.CARD_BG,
                                border_width=1, border_color=theme.BORDER)
        ts_card.pack(fill="x")
        ts_inner = ctk.CTkFrame(ts_card, fg_color="transparent")
        ts_inner.pack(fill="x", padx=16, pady=12)
        ctk.CTkLabel(ts_inner, text="🏆  TOP SELLER (30 days)",
                     font=ctk.CTkFont(size=10, weight="bold"), text_color=theme.TEXT_MUTED).pack(side="left")
        self.top_seller_label = ctk.CTkLabel(ts_inner, text="—",
                                              font=ctk.CTkFont(size=14, weight="bold"),
                                              text_color=theme.CHARCOAL_DARK)
        self.top_seller_label.pack(side="left", padx=(16, 0))

        # ---- Section: Insights -------------------------------------------
        ctk.CTkLabel(body, text="SMART INSIGHTS",
                     font=ctk.CTkFont(size=10, weight="bold"),
                     text_color=theme.TEXT_MUTED).pack(anchor="w", padx=16, pady=(8, 6))

        insights_frame = ctk.CTkFrame(body, corner_radius=12, fg_color=theme.CARD_BG,
                                       border_width=1, border_color=theme.BORDER)
        insights_frame.pack(fill="x", padx=12, pady=(0, 10))
        self.insights_container = ctk.CTkFrame(insights_frame, fg_color="transparent")
        self.insights_container.pack(fill="x", padx=12, pady=12)

        # ---- Section: Ask AI ---------------------------------------------
        ctk.CTkLabel(body, text="ASK AI ASSISTANT",
                     font=ctk.CTkFont(size=10, weight="bold"),
                     text_color=theme.TEXT_MUTED).pack(anchor="w", padx=16, pady=(8, 6))

        ask_frame = ctk.CTkFrame(body, corner_radius=12, fg_color=theme.CARD_BG,
                                  border_width=1, border_color=theme.BORDER)
        ask_frame.pack(fill="x", padx=12, pady=(0, 10))

        ask_hdr = ctk.CTkFrame(ask_frame, fg_color=theme.CHARCOAL_DARK, corner_radius=0)
        ask_hdr.pack(fill="x")
        ctk.CTkLabel(ask_hdr,
                     text="💬  Ask a question about your shop's data",
                     font=ctk.CTkFont(size=12, weight="bold"),
                     text_color=theme.TEXT_ON_DARK).pack(anchor="w", padx=14, pady=10)

        ask_body = ctk.CTkFrame(ask_frame, fg_color="transparent")
        ask_body.pack(fill="x", padx=14, pady=10)
        ctk.CTkLabel(
            ask_body,
            text='Try: "What do I need to buy?"  ·  "What is fast moving?"  ·  '
                 '"What promotion should I give?"  ·  "How much did I sell today?"',
            font=ctk.CTkFont(size=11), text_color=theme.TEXT_MUTED, wraplength=900, justify="left",
        ).pack(anchor="w", pady=(0, 8))
        ask_row = ctk.CTkFrame(ask_body, fg_color="transparent")
        ask_row.pack(fill="x")
        self.ask_entry = ctk.CTkEntry(ask_row, placeholder_text="Type your question here - English or සිංහල...",
                                       height=38, corner_radius=8, border_color=theme.BORDER)
        self.ask_entry.pack(side="left", fill="x", expand=True, padx=(0, 10))
        self.ask_entry.bind("<Return>", lambda _event: self.ask_question())
        self.ask_btn = styled_button(ask_row, "  Ask  ", self.ask_question, kind="primary",
                                      height=38, width=90)
        self.ask_btn.pack(side="left")

        # Answer card - hidden until a question is answered
        self.ask_answer_card = ctk.CTkFrame(ask_body, corner_radius=8, fg_color=theme.BG_MAIN)
        self.ask_answer_accent = ctk.CTkFrame(self.ask_answer_card, width=4, fg_color=theme.TEAL,
                                               corner_radius=0)
        self.ask_answer_accent.pack(side="left", fill="y")
        ask_answer_inner = ctk.CTkFrame(self.ask_answer_card, fg_color="transparent")
        ask_answer_inner.pack(side="left", fill="both", expand=True, padx=(12, 14), pady=12)
        self.ask_answer_icon = ctk.CTkLabel(ask_answer_inner, text="",
                                             font=ctk.CTkFont(size=16), text_color=theme.TEXT_DARK)
        self.ask_answer_icon.pack(side="left", anchor="n", padx=(0, 10))
        self.ask_answer_label = ctk.CTkLabel(
            ask_answer_inner, text="", font=ctk.CTkFont(size=12), text_color=theme.TEXT_DARK,
            wraplength=820, justify="left", anchor="w",
        )
        self.ask_answer_label.pack(side="left", fill="both", expand=True)
        # Not packed here on purpose - shown for the first time in ask_question()/done().

        # ---- Bottom action row -------------------------------------------
        btn_row = ctk.CTkFrame(body, fg_color="transparent")
        btn_row.pack(fill="x", padx=12, pady=(0, 16))
        styled_button(btn_row, "↺  Refresh", self.refresh, kind="secondary",
                      height=36).pack(side="left", padx=(0, 8))
        styled_button(btn_row, "⚠  Rebuild Demo Data", self.rebuild_demo_data,
                      kind="danger", height=36).pack(side="left")



    def on_show(self):
        self.refresh()

    def refresh(self):
        kpis = reports.dashboard_kpis(self.conn)
        self.card_labels["today_sales_total"].configure(text=f"{kpis['today_sales_total']:,.0f}")
        self.card_labels["today_invoice_count"].configure(text=str(kpis["today_invoice_count"]))
        self.card_labels["today_gross_margin_pct"].configure(text=f"{kpis['today_gross_margin_pct']}%")
        self.card_labels["low_stock_count"].configure(text=str(kpis["low_stock_count"]))
        self.card_labels["expiring_within_7_days"].configure(text=str(kpis["expiring_within_7_days"]))
        self.card_labels["historical_waste_value_lkr"].configure(text=f"{kpis['historical_waste_value_lkr']:,.0f}")
        self.top_seller_label.configure(text=f"Top seller (30d): {kpis['top_seller_30d'] or '-'}")

        for w in self.insights_container.winfo_children():
            w.destroy()

        cards = rag_insights.dashboard_insights(self.conn)
        try:   # 3.2: expired stock still on the shelf comes first
            gone = waste_module.summary(self.conn)
            if gone["count"]:
                cards = [{"kind": "expiry", "text": (
                    f"{gone['count']} expired batch(es) are still in stock (LKR {gone['value']:,.0f} at cost). "
                    "Take them off the shelf today: Inventory > Expired Stock.")}] + list(cards)
        except Exception:  # noqa: BLE001 - an alert must never break the dashboard
            pass
        try:   # 3.3: shelf checks (older packs behind newer, two prices, till signals)
            sh = shelf_module.summary(self.conn)
            if sh["count"]:
                cards = list(cards)
                cards.insert(1 if cards and cards[0].get("kind") == "expiry" else 0, {"kind": "stock", "text": (
                    f"{sh['count']} item(s) to check on the shelf (older packs behind newer ones, or two printed "
                    f"prices{', ' + str(sh['till_signals']) + ' flagged by the till' if sh['till_signals'] else ''}). "
                    "Inventory > Shelf Check.")})
        except Exception:  # noqa: BLE001
            pass

        # Kind → action hint mapping for actionable insight types
        _action_hints = {
            "expiry":   "→  Open Promotions & Expiry screen to apply discounts",
            "stock":    "→  Open Inventory and use Receive Stock (GRN) to reorder",
            "festival": "→  Build stock of Snacks, Beverages, Bakery & Dairy now",
        }
        # Kind → human-readable badge label
        _kind_labels = {
            "festival": "🎉 UPCOMING FESTIVAL",
            "expiry":   "⏰ EXPIRY ALERT",
            "stock":    "📦 LOW STOCK",
            "ok":       "✅ ALL CLEAR",
        }

        for card in cards:
            icon, accent = theme.insight_style(card["kind"])
            kind_label = _kind_labels.get(card["kind"], card["kind"].upper())

            # Split text into title (first sentence) + body (rest)
            raw_text = card["text"]
            dot_idx = raw_text.find(". ")
            if dot_idx > 0 and dot_idx < 120:
                title_text = raw_text[: dot_idx + 1]
                body_text = raw_text[dot_idx + 2 :]
            else:
                title_text = raw_text
                body_text = ""

            row = ctk.CTkFrame(
                self.insights_container, corner_radius=10,
                fg_color=theme.BG_LIGHT,
                border_width=1, border_color=theme.BORDER,
            )
            row.pack(fill="x", pady=5)

            # Thick colored left accent stripe
            ctk.CTkFrame(row, width=6, fg_color=accent, corner_radius=0).pack(side="left", fill="y")

            inner = ctk.CTkFrame(row, fg_color="transparent")
            inner.pack(side="left", fill="both", expand=True, padx=(14, 16), pady=12)

            # Top row: icon + kind badge (right-aligned)
            top_row = ctk.CTkFrame(inner, fg_color="transparent")
            top_row.pack(fill="x")
            ctk.CTkLabel(
                top_row, text=icon,
                font=ctk.CTkFont(size=18), text_color=accent,
            ).pack(side="left", padx=(0, 8))
            ctk.CTkLabel(
                top_row, text=kind_label,
                font=ctk.CTkFont(family="Segoe UI", size=9, weight="bold"),
                text_color=accent,
            ).pack(side="right")

            # Title line (bold)
            ctk.CTkLabel(
                inner, text=title_text,
                font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
                text_color=theme.TEXT_DARK,
                wraplength=760, justify="left", anchor="w",
            ).pack(fill="x", pady=(4, 0))

            # Body text (smaller, if there is any)
            if body_text:
                ctk.CTkLabel(
                    inner, text=body_text,
                    font=ctk.CTkFont(family="Segoe UI", size=11),
                    text_color=theme.TEXT_MUTED,
                    wraplength=760, justify="left", anchor="w",
                ).pack(fill="x", pady=(2, 0))

            # Action hint for actionable card types
            hint = _action_hints.get(card["kind"])
            if hint:
                ctk.CTkLabel(
                    inner, text=hint,
                    font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"),
                    text_color=accent,
                    anchor="w",
                ).pack(anchor="w", pady=(6, 0))

    def ask_question(self):
        question = self.ask_entry.get().strip()
        if not question:
            return
        self.ask_btn.configure(state="disabled", text="Thinking...")

        def work():
            # This runs on a background thread (see run_in_background's
            # docstring) - sqlite3 connections can't cross threads, so this
            # opens its own rather than reusing self.conn. Reusing self.conn
            # here previously raised "SQLite objects created in a thread can
            # only be used in that same thread" on every single question,
            # which is what made the Ask-a-question box look completely
            # broken - it wasn't the RAG logic, it was this thread handoff.
            conn = db_module.get_conn(self.app.db_path)
            try:
                # 3.4: Sinhala and English (falls back to the English question box)
                from ..intelligence import assistant
                return assistant.answer(conn, question)
            finally:
                conn.close()

        def show_answer(text: str, kind: str):
            icon, accent = theme.insight_style(kind)
            self.ask_answer_icon.configure(text=icon)
            self.ask_answer_accent.configure(fg_color=accent)
            self.ask_answer_label.configure(text=text)
            if not self.ask_answer_card.winfo_ismapped():
                self.ask_answer_card.pack(fill="x", padx=16, pady=(10, 14))

        def done(result: dict):
            self.ask_btn.configure(state="normal", text="Ask")
            show_answer(result["text"], result["intent"] or "unmatched")

        def on_error(exc: Exception):
            self.ask_btn.configure(state="normal", text="Ask")
            show_answer(f"Sorry, something went wrong answering that: {exc}", "error")

        run_in_background(self, work, done, on_error)

    def rebuild_demo_data(self):
        if not messagebox.askyesno(
            "Rebuild demo data",
            "This deletes all current data (sales, stock, invoices) and regenerates the "
            "~9-month synthetic dataset. Use this to reset the demo, not on a shop's real data. Continue?",
        ):
            return
        from .. import data_generator
        self.app.conn.close()
        data_generator.build_demo_database()
        self.app.conn = db_module.get_conn()
        messagebox.showinfo("Done", "Synthetic demo data rebuilt.")
        self.refresh()


# --------------------------------------------------------------------------- #
# POS / Checkout
# --------------------------------------------------------------------------- #

def prompt_split_payment(parent, total: float) -> list[tuple[str, float]] | None:
    """Modal dialog for a mixed-tender sale (e.g. part cash, part card, part
    credit) - matches the sample POS system's "Mix Payment" button. Returns
    a list of (method, amount) tuples that sum to `total`, or None if the
    cashier cancelled."""
    result: dict = {"payments": None}
    dialog = ctk.CTkToplevel(parent)
    dialog.title("Split / Mixed Payment")
    fit_dialog(dialog, 480, 430)
    dialog.configure(fg_color=theme.BG_LIGHT)
    dialog.grab_set()

    # Fields go in a scrollable body, packed BEFORE the button row below -
    # guarantees the buttons their own space regardless of Windows display
    # scaling; see open_login_dialog in app.py for the full reasoning.
    body = ctk.CTkScrollableFrame(dialog, fg_color="transparent")
    body.pack(fill="both", expand=True)

    ctk.CTkLabel(body, text=f"Total to collect: LKR {total:,.2f}",
                 font=ctk.CTkFont(size=14, weight="bold"), text_color=theme.NAVY_DARK).pack(pady=(16, 10))

    method_vars: dict[str, tk.StringVar] = {}
    ref_vars: dict[str, tk.StringVar] = {}
    labels = {"cash": "Cash", "card": "Card", "bank": "Bank transfer", "qr": "LankaQR", "cheque": "Cheque",
              "credit": "Credit"}
    for method in ["cash", "card", "bank", "qr", "cheque", "credit"]:
        row = ctk.CTkFrame(body, fg_color="transparent")
        row.pack(fill="x", padx=12, pady=4)
        ctk.CTkLabel(row, text=labels[method] + ":", width=100, anchor="w",
                     text_color=theme.TEXT_DARK).pack(side="left")
        v = tk.StringVar(value="0")
        ctk.CTkEntry(row, textvariable=v, width=100).pack(side="left")
        method_vars[method] = v
        if method in ("card", "bank", "qr", "cheque"):
            r = tk.StringVar(value="")
            ctk.CTkEntry(row, textvariable=r, width=130, placeholder_text="reference / slip no").pack(
                side="left", padx=(6, 0))
            ref_vars[method] = r

    def submit():
        try:
            payments = [(m, float(v.get()), ref_vars[m].get().strip() if m in ref_vars else "")
                        for m, v in method_vars.items() if float(v.get() or 0) > 0]
        except ValueError:
            messagebox.showerror("Invalid amount", "Enter numbers only.")
            return
        if not payments:
            messagebox.showerror("Nothing entered", "Enter at least one payment amount.")
            return
        paid_sum = round(sum(p[1] for p in payments), 2)
        if abs(paid_sum - total) > 0.01:
            messagebox.showerror("Amount mismatch",
                                  f"Payments total LKR {paid_sum:,.2f}, expected LKR {total:,.2f}.")
            return
        result["payments"] = payments
        dialog.destroy()

    btn_row = ctk.CTkFrame(dialog, fg_color="transparent")
    btn_row.pack(pady=20)
    styled_button(btn_row, "Confirm", submit, kind="success").pack(side="left", padx=6)
    styled_button(btn_row, "Cancel", dialog.destroy, kind="secondary").pack(side="left", padx=6)

    dialog.wait_window()
    return result["payments"]


class POSScreen(BaseScreen):
    def __init__(self, parent, app):
        super().__init__(parent, app)

        # ====================================================================
        # HEADER BAR — full-width dark bar (no scrolling, always visible)
        # ====================================================================
        pos_hdr = ctk.CTkFrame(self, fg_color=theme.CHARCOAL_DARK, corner_radius=0, height=58)
        pos_hdr.pack(fill="x")
        pos_hdr.pack_propagate(False)

        # Left side: icon + title + offline badge
        hdr_left = ctk.CTkFrame(pos_hdr, fg_color="transparent")
        hdr_left.pack(side="left", padx=18, pady=0, fill="y")
        ctk.CTkLabel(hdr_left, text="🛒",
                     font=ctk.CTkFont(family="Segoe UI", size=22),
                     text_color=theme.TEAL).pack(side="left", padx=(0, 8))
        title_col = ctk.CTkFrame(hdr_left, fg_color="transparent")
        title_col.pack(side="left")
        ctk.CTkLabel(title_col, text="POINT OF SALE",
                     font=ctk.CTkFont(family="Segoe UI", size=15, weight="bold"),
                     text_color=theme.TEXT_ON_DARK).pack(anchor="w")
        ctk.CTkLabel(title_col, text="Balasuriya Group · SmartGrocer",
                     font=ctk.CTkFont(family="Segoe UI", size=9),
                     text_color="#64748B").pack(anchor="w")

        self.offline_badge = ctk.CTkLabel(hdr_left, text="",
                                           font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"),
                                           text_color=theme.DANGER_RED)
        self.offline_badge.pack(side="left", padx=(18, 0))

        # Right side: cashier pill chip
        hdr_right = ctk.CTkFrame(pos_hdr, fg_color=theme.CHARCOAL_MED, corner_radius=20,
                                 border_width=1, border_color=theme.BORDER_DARK)
        hdr_right.pack(side="right", padx=16, pady=10)
        hdr_right_inner = ctk.CTkFrame(hdr_right, fg_color="transparent")
        hdr_right_inner.pack(padx=14, pady=5)
        ctk.CTkLabel(hdr_right_inner, text="CASHIER:",
                     font=ctk.CTkFont(family="Segoe UI", size=9, weight="bold"),
                     text_color="#64748B").pack(side="left", padx=(0, 6))
        self.cashier_label = ctk.CTkLabel(hdr_right_inner, text="Not logged in",
                                           font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
                                           text_color="#CBD5E1")
        self.cashier_label.pack(side="left")

        # Teal accent divider
        ctk.CTkFrame(self, height=2, fg_color=theme.TEAL, corner_radius=0).pack(fill="x")

        # ====================================================================
        # TWO-COLUMN BODY — left (search/input) | right (cart/checkout)
        # No CTkScrollableFrame as the root container — both panels use
        # fill+expand inside a grid row. Same split layout as Square / Shopify.
        # ====================================================================
        self.cart: list[dict] = []

        body_row = ctk.CTkFrame(self, fg_color=theme.BG_MAIN, corner_radius=0)
        body_row.pack(fill="both", expand=True)
        body_row.grid_columnconfigure(0, weight=0)   # left panel: fixed width
        body_row.grid_columnconfigure(1, weight=1)   # right panel: fills rest
        body_row.grid_rowconfigure(0, weight=1)

        # ====================================================================
        # LEFT PANEL — product discovery & entry (scrollable)
        # ====================================================================
        left_panel = ctk.CTkScrollableFrame(body_row, fg_color=theme.BG_MAIN,
                                             corner_radius=0, width=490)
        left_panel.grid(row=0, column=0, sticky="nsew")
        left_panel.grid_columnconfigure(0, weight=1)

        # ── PRODUCT SEARCH CARD ──────────────────────────────────────────────
        search_card = ctk.CTkFrame(left_panel, fg_color=theme.CARD_BG, corner_radius=12,
                                    border_width=1, border_color=theme.BORDER)
        search_card.pack(fill="x", padx=12, pady=(12, 0))

        search_hdr = ctk.CTkFrame(search_card, fg_color=theme.CHARCOAL_MED, corner_radius=0,
                                   height=36)
        search_hdr.pack(fill="x")
        search_hdr.pack_propagate(False)
        ctk.CTkLabel(search_hdr, text="🔍  PRODUCT SEARCH",
                     font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"),
                     text_color=theme.TEXT_ON_DARK).pack(side="left", padx=14, pady=0, fill="y")

        search_body = ctk.CTkFrame(search_card, fg_color="transparent")
        search_body.pack(fill="x", padx=12, pady=10)

        ctk.CTkLabel(search_body, text="Scan / Search:", text_color=theme.TEXT_MUTED,
                     font=ctk.CTkFont(family="Segoe UI", size=10)).grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(search_body, text="Category:", text_color=theme.TEXT_MUTED,
                     font=ctk.CTkFont(family="Segoe UI", size=10)).grid(row=0, column=1, padx=(12, 0), sticky="w")

        self.search_var = tk.StringVar()
        self.search_entry = ctk.CTkEntry(search_body, textvariable=self.search_var, width=220,
                                          height=34, corner_radius=8,
                                          placeholder_text="Barcode or product name\u2026",
                                          font=ctk.CTkFont(family="Segoe UI", size=11))
        self.search_entry.grid(row=1, column=0, sticky="ew")
        self.search_entry.bind("<Return>", lambda e: self.do_search())

        self._search_debounce_id: str | None = None
        self.search_var.trace_add("write", lambda *a: self._on_search_changed())
        self.search_entry.bind("<FocusIn>", lambda e: self._mark_focus("search"))
        self.search_entry.bind("<Button-1>", lambda e: self._mark_focus("search"), add="+")
        self.search_entry.bind("<KeyRelease>", lambda e: self._mark_focus("search"), add="+")

        self.category_var = tk.StringVar(value="All categories")
        self.category_menu = SearchableDropdown(
            search_body, values=["All categories"], variable=self.category_var,
            width=150, label="Category")
        self.category_menu.grid(row=1, column=1, padx=(12, 0), sticky="ew")
        self.category_var.trace_add("write", lambda *a: self._on_search_changed())

        ctk.CTkLabel(search_body, text="Qty:", text_color=theme.TEXT_MUTED,
                     font=ctk.CTkFont(family="Segoe UI", size=10)).grid(row=2, column=0, sticky="w", pady=(8, 0))
        qty_row = ctk.CTkFrame(search_body, fg_color="transparent")
        qty_row.grid(row=3, column=0, columnspan=2, sticky="ew")
        self.qty_var = tk.StringVar(value="1")
        ctk.CTkEntry(qty_row, textvariable=self.qty_var, width=70, height=34,
                     corner_radius=8, font=ctk.CTkFont(family="Segoe UI", size=11)).pack(side="left")
        styled_button(qty_row, "\uff0b  Add to Cart", self.add_selected_to_cart,
                      kind="primary", height=34, width=160,
                      font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold")).pack(side="left", padx=(10, 0))

        search_body.grid_columnconfigure(0, weight=1)
        search_body.grid_columnconfigure(1, weight=1)

        self.search_status_label = ctk.CTkLabel(
            search_card, text="", text_color=theme.DANGER_RED,
            font=ctk.CTkFont(family="Segoe UI", size=10),
            wraplength=440, justify="left")
        self.search_status_label.pack(fill="x", padx=14, pady=(0, 4), anchor="w")

        results_wrap = ctk.CTkFrame(search_card, fg_color=theme.BG_MAIN, corner_radius=8)
        results_wrap.pack(fill="x", padx=12, pady=(0, 12))
        self.results_tree = make_treeview(
            results_wrap, ["Code", "Name", "Cash Price", "Stock"],
            {"Code": 80, "Name": 210, "Cash Price": 90, "Stock": 70},
            rows=5)
        self.results_tree.master_frame.configure(height=130)
        self.results_tree.master_frame.grid_propagate(False)
        self.results_tree.master_frame.pack(fill="x")
        self.results_tree.bind("<Double-1>", lambda e: self.add_selected_to_cart())

        self._search_results: list = []

        # ── SALE SETTINGS CARD ──────────────────────────────────────────────
        sale_card = ctk.CTkFrame(left_panel, fg_color=theme.CARD_BG, corner_radius=12,
                                  border_width=1, border_color=theme.BORDER)
        sale_card.pack(fill="x", padx=12, pady=(10, 0))

        sale_hdr = ctk.CTkFrame(sale_card, fg_color=theme.CHARCOAL_MED, corner_radius=0, height=36)
        sale_hdr.pack(fill="x")
        sale_hdr.pack_propagate(False)
        ctk.CTkLabel(sale_hdr, text="\u2699  SALE SETTINGS",
                     font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"),
                     text_color=theme.TEXT_ON_DARK).pack(side="left", padx=14, fill="y")

        sale_body = ctk.CTkFrame(sale_card, fg_color="transparent")
        sale_body.pack(fill="x", padx=12, pady=10)

        ctk.CTkLabel(sale_body, text="Price Tier:", text_color=theme.TEXT_MUTED,
                     font=ctk.CTkFont(family="Segoe UI", size=10)).grid(row=0, column=0, sticky="w")
        self.tier_var = tk.StringVar(value="cash")
        ctk.CTkOptionMenu(sale_body, values=["cash", "credit", "wholesale"], variable=self.tier_var,
                          height=32, fg_color=theme.BG_MAIN, text_color=theme.TEXT_DARK,
                          button_color=theme.TEAL, button_hover_color=theme.TEAL_HOVER,
                          corner_radius=6, font=ctk.CTkFont(family="Segoe UI", size=10),
                          dropdown_font=ctk.CTkFont(family="Segoe UI", size=10)
                          ).grid(row=1, column=0, sticky="ew")

        ctk.CTkLabel(sale_body, text="Payment:", text_color=theme.TEXT_MUTED,
                     font=ctk.CTkFont(family="Segoe UI", size=10)).grid(row=0, column=1, padx=(12, 0), sticky="w")
        self.payment_var = tk.StringVar(value="cash")
        ctk.CTkOptionMenu(sale_body, values=["cash", "card", "cheque", "credit", "split"],
                          variable=self.payment_var, height=32,
                          fg_color=theme.BG_MAIN, text_color=theme.TEXT_DARK,
                          button_color=theme.TEAL, button_hover_color=theme.TEAL_HOVER,
                          corner_radius=6, font=ctk.CTkFont(family="Segoe UI", size=10),
                          dropdown_font=ctk.CTkFont(family="Segoe UI", size=10)
                          ).grid(row=1, column=1, padx=(12, 0), sticky="ew")

        ctk.CTkLabel(sale_body, text="Customer (phone):", text_color=theme.TEXT_MUTED,
                     font=ctk.CTkFont(family="Segoe UI", size=10)).grid(row=2, column=0, columnspan=2,
                                                                          sticky="w", pady=(8, 0))
        cust_row = ctk.CTkFrame(sale_body, fg_color="transparent")
        cust_row.grid(row=3, column=0, columnspan=2, sticky="ew")
        self.customer_lookup_var = tk.StringVar()
        self.customer_lookup_entry = ctk.CTkEntry(cust_row, textvariable=self.customer_lookup_var,
                                                   width=160, height=32, corner_radius=8,
                                                   placeholder_text="Phone number\u2026",
                                                   font=ctk.CTkFont(family="Segoe UI", size=11))
        self.customer_lookup_entry.pack(side="left")
        self.customer_lookup_entry.bind("<Return>", lambda e: self.identify_customer(self.customer_lookup_var.get()))
        self.customer_lookup_entry.bind("<FocusIn>", lambda e: self._mark_focus("customer"))
        self.customer_lookup_entry.bind("<Button-1>", lambda e: self._mark_focus("customer"), add="+")
        self.customer_lookup_entry.bind("<KeyRelease>", lambda e: self._mark_focus("customer"), add="+")

        self.customer_found_label = ctk.CTkLabel(cust_row, text="Walk-in",
                                                  font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
                                                  text_color=theme.TEXT_MUTED)
        self.customer_found_label.pack(side="left", padx=(10, 0))

        def _customer_suggestions(q: str):
            if not q:
                return [("\U0001f6b6 Walk-in (not a loyalty customer)", None)]
            return [(f"{c['phone']} \u2014 {c['name']}", c) for c in customers_module.search_customers(self.conn, q)]

        def _on_customer_suggestion(payload):
            self.identify_customer(payload["phone"] if payload is not None else "")

        self.customer_suggestion_box = SuggestionBox(
            self.customer_lookup_entry, self.customer_lookup_var,
            fetch_fn=_customer_suggestions, on_select=_on_customer_suggestion, min_chars=0)

        self.customer_var = tk.StringVar(value="Walk-in")
        self.customer_var.trace_add("write", lambda *a: self._on_customer_changed())

        ctk.CTkLabel(sale_body, text="Redeem points:", text_color=theme.TEXT_MUTED,
                     font=ctk.CTkFont(family="Segoe UI", size=10)).grid(row=4, column=0,
                                                                          sticky="w", pady=(8, 0))
        self.loyalty_points_var = tk.StringVar(value="0")
        ctk.CTkEntry(sale_body, textvariable=self.loyalty_points_var, width=120, height=32,
                     placeholder_text="0", font=ctk.CTkFont(family="Segoe UI", size=11)
                     ).grid(row=5, column=0, sticky="ew")
        ctk.CTkLabel(sale_body, text="Voucher code:", text_color=theme.TEXT_MUTED,
                     font=ctk.CTkFont(family="Segoe UI", size=10)).grid(row=4, column=1,
                                                                          sticky="w", padx=(8, 0), pady=(8, 0))
        self.voucher_code_var = tk.StringVar(value="")
        ctk.CTkEntry(sale_body, textvariable=self.voucher_code_var, width=140, height=32,
                     placeholder_text="SG-XXXXX-XXXXXX", font=ctk.CTkFont(family="Segoe UI", size=11)
                     ).grid(row=5, column=1, sticky="ew", padx=(8, 0))

        sale_body.grid_columnconfigure(0, weight=1)
        sale_body.grid_columnconfigure(1, weight=1)

        # ── QUICK ADD CARD ───────────────────────────────────────────────────
        quick_card = ctk.CTkFrame(left_panel, fg_color=theme.CARD_BG, corner_radius=12,
                                   border_width=1, border_color=theme.BORDER)
        quick_card.pack(fill="x", padx=12, pady=(10, 0))

        qi_hdr = ctk.CTkFrame(quick_card, fg_color=theme.CHARCOAL_MED, corner_radius=0, height=36)
        qi_hdr.pack(fill="x")
        qi_hdr.pack_propagate(False)
        ctk.CTkLabel(qi_hdr, text="\u26a1  QUICK ADD  \u2014  Top Sellers",
                     font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"),
                     text_color=theme.TEXT_ON_DARK).pack(side="left", padx=14, fill="y")

        self.quick_items_frame = ctk.CTkFrame(quick_card, fg_color="transparent")
        self.quick_items_frame.pack(fill="x", padx=10, pady=10)
        self.tier_var.trace_add("write", lambda *a: self._refresh_quick_items())

        # ── ADD ITEM DIRECTLY CARD ───────────────────────────────────────────
        add_card = ctk.CTkFrame(left_panel, fg_color=theme.CARD_BG, corner_radius=12,
                                 border_width=1, border_color=theme.BORDER)
        add_card.pack(fill="x", padx=12, pady=(10, 12))

        add_hdr = ctk.CTkFrame(add_card, fg_color=theme.CHARCOAL_MED, corner_radius=0, height=36)
        add_hdr.pack(fill="x")
        add_hdr.pack_propagate(False)
        ctk.CTkLabel(add_hdr, text="\U0001f4e5  ADD ITEM DIRECTLY",
                     font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"),
                     text_color=theme.TEXT_ON_DARK).pack(side="left", padx=14, fill="y")

        add_body = ctk.CTkFrame(add_card, fg_color="transparent")
        add_body.pack(fill="x", padx=12, pady=10)

        ctk.CTkLabel(add_body, text="Barcode:", text_color=theme.TEXT_MUTED,
                     font=ctk.CTkFont(family="Segoe UI", size=10)).grid(row=0, column=0, sticky="w")
        self.cart_add_barcode_var = tk.StringVar()
        self.cart_add_barcode_entry = ctk.CTkEntry(add_body, textvariable=self.cart_add_barcode_var,
                                                    width=130, height=32, corner_radius=8,
                                                    font=ctk.CTkFont(family="Segoe UI", size=11))
        self.cart_add_barcode_entry.grid(row=1, column=0, sticky="ew")
        self.cart_add_barcode_entry.bind("<Return>", lambda e: self.add_item_by_barcode())
        self.cart_add_barcode_entry.bind("<FocusIn>", lambda e: self._mark_focus("barcode"))
        self.cart_add_barcode_entry.bind("<Button-1>", lambda e: self._mark_focus("barcode"), add="+")
        self.cart_add_barcode_entry.bind("<KeyRelease>", lambda e: self._mark_focus("barcode"), add="+")
        SuggestionBox(
            self.cart_add_barcode_entry, self.cart_add_barcode_var,
            fetch_fn=lambda q: [(f"{p['code']} \u2014 {p['name_en']}", p) for p in pos.search_products_by_code(self.conn, q)],
            on_select=self._add_product_from_suggestion(self.cart_add_barcode_entry))

        ctk.CTkLabel(add_body, text="Item Name:", text_color=theme.TEXT_MUTED,
                     font=ctk.CTkFont(family="Segoe UI", size=10)).grid(row=0, column=1, padx=(12, 0), sticky="w")
        self.cart_add_name_var = tk.StringVar()
        self.cart_add_name_entry = ctk.CTkEntry(add_body, textvariable=self.cart_add_name_var,
                                                 width=150, height=32, corner_radius=8,
                                                 font=ctk.CTkFont(family="Segoe UI", size=11))
        self.cart_add_name_entry.grid(row=1, column=1, padx=(12, 0), sticky="ew")
        self.cart_add_name_entry.bind("<Return>", lambda e: self.add_item_by_name())
        self.cart_add_name_entry.bind("<FocusIn>", lambda e: self._mark_focus("name"))
        self.cart_add_name_entry.bind("<Button-1>", lambda e: self._mark_focus("name"), add="+")
        self.cart_add_name_entry.bind("<KeyRelease>", lambda e: self._mark_focus("name"), add="+")
        SuggestionBox(
            self.cart_add_name_entry, self.cart_add_name_var,
            fetch_fn=lambda q: [(f"{p['name_en']} ({p['code']})", p) for p in pos.search_products(self.conn, q)],
            on_select=self._add_product_from_suggestion(self.cart_add_name_entry))

        ctk.CTkLabel(add_body, text="Qty:", text_color=theme.TEXT_MUTED,
                     font=ctk.CTkFont(family="Segoe UI", size=10)).grid(row=0, column=2, padx=(12, 0), sticky="w")
        self.cart_add_qty_var = tk.StringVar(value="1")
        ctk.CTkEntry(add_body, textvariable=self.cart_add_qty_var, width=50,
                     height=32, corner_radius=8,
                     font=ctk.CTkFont(family="Segoe UI", size=11)).grid(row=1, column=2, padx=(12, 0), sticky="ew")
        styled_button(add_body, "\uff0b Add", self._add_item_from_whichever_box_has_text,
                      kind="primary", height=32, width=70,
                      font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold")
                      ).grid(row=1, column=3, padx=(8, 0), sticky="ew")

        self.cart_add_status_label = ctk.CTkLabel(
            add_body, text="", text_color=theme.DANGER_RED,
            font=ctk.CTkFont(family="Segoe UI", size=10),
            wraplength=440, justify="left")
        self.cart_add_status_label.grid(row=2, column=0, columnspan=4, sticky="w", pady=(4, 0))

        self.cart_add_barcode_var.trace_add("write", self._on_cart_add_changed)
        self.cart_add_name_var.trace_add("write", self._on_cart_add_changed)

        add_body.grid_columnconfigure(0, weight=2)
        add_body.grid_columnconfigure(1, weight=3)
        add_body.grid_columnconfigure(2, weight=1)
        add_body.grid_columnconfigure(3, weight=1)

        # ====================================================================
        # RIGHT PANEL — cart + checkout (fills remaining horizontal space)
        # ====================================================================
        right_panel = ctk.CTkFrame(body_row, fg_color=theme.BG_MAIN, corner_radius=0)
        right_panel.grid(row=0, column=1, sticky="nsew")
        right_panel.grid_rowconfigure(0, weight=1)   # cart treeview grows with window
        right_panel.grid_rowconfigure(1, weight=0)   # edit-qty strip
        right_panel.grid_rowconfigure(2, weight=0)   # summary checkout bar
        right_panel.grid_rowconfigure(3, weight=0)   # action buttons row
        right_panel.grid_columnconfigure(0, weight=1)

        # ── CART CARD (fills available height) ──────────────────────────────
        cart_card = ctk.CTkFrame(right_panel, fg_color=theme.CARD_BG, corner_radius=12,
                                  border_width=1, border_color=theme.BORDER)
        cart_card.grid(row=0, column=0, sticky="nsew", padx=10, pady=(12, 0))
        cart_card.grid_rowconfigure(1, weight=1)
        cart_card.grid_columnconfigure(0, weight=1)

        cart_hdr = ctk.CTkFrame(cart_card, fg_color=theme.CHARCOAL_DARK, corner_radius=0, height=36)
        cart_hdr.grid(row=0, column=0, sticky="ew")
        cart_hdr.grid_columnconfigure(0, weight=1)
        cart_hdr.grid_propagate(False)
        self.cart_hdr_label = ctk.CTkLabel(cart_hdr, text="\U0001f6d2  CART  \u2014  0 items",
                     font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"),
                     text_color=theme.TEXT_ON_DARK)
        self.cart_hdr_label.grid(row=0, column=0, sticky="w", padx=14)
        ctk.CTkLabel(cart_hdr, text="Del=remove  +/\u2212=qty  F2=checkout",
                     font=ctk.CTkFont(family="Segoe UI", size=8),
                     text_color="#475569").grid(row=0, column=1, sticky="e", padx=14)

        cart_inner = ctk.CTkFrame(cart_card, fg_color="transparent")
        cart_inner.grid(row=1, column=0, sticky="nsew", padx=4, pady=4)
        cart_inner.grid_rowconfigure(0, weight=1)
        cart_inner.grid_columnconfigure(0, weight=1)

        self.cart_tree = make_treeview(
            cart_inner, ["Item", "Qty", "Unit Price", "Discount", "Line Total"],
            {"Item": 260, "Qty": 60, "Unit Price": 90, "Discount": 90, "Line Total": 100},
            rows=12)
        self.cart_tree.master_frame.grid(row=0, column=0, sticky="nsew")
        self.cart_tree.master_frame.grid_rowconfigure(0, weight=1)
        self.cart_tree.master_frame.grid_columnconfigure(0, weight=1)
        self.cart_tree.bind("<<TreeviewSelect>>", lambda e: self._on_cart_line_selected())

        # ── EDIT-QTY STRIP ──────────────────────────────────────────────────
        eq_wrap = ctk.CTkFrame(right_panel, fg_color=theme.CARD_BG, corner_radius=0,
                                border_width=1, border_color=theme.BORDER)
        eq_wrap.grid(row=1, column=0, sticky="ew", padx=10, pady=(4, 0))
        eq_row = ctk.CTkFrame(eq_wrap, fg_color="transparent")
        eq_row.pack(fill="x", padx=14, pady=8)
        ctk.CTkLabel(eq_row, text="Selected qty:",
                     text_color=theme.TEXT_MUTED,
                     font=ctk.CTkFont(family="Segoe UI", size=10)).pack(side="left")
        self.cart_edit_qty_var = tk.StringVar()
        ctk.CTkEntry(eq_row, textvariable=self.cart_edit_qty_var, width=65, height=30,
                     corner_radius=6, font=ctk.CTkFont(family="Segoe UI", size=11)
                     ).pack(side="left", padx=6)
        styled_button(eq_row, "\u270e Update Qty", self.update_selected_line_qty,
                      kind="secondary", height=30,
                      font=ctk.CTkFont(family="Segoe UI", size=10)).pack(side="left")
        styled_button(eq_row, "\u20a8 Change Price", self.change_selected_line_price,
                      kind="secondary", height=30,
                      font=ctk.CTkFont(family="Segoe UI", size=10)).pack(side="left", padx=(6, 0))
        styled_button(eq_row, "\u2715 Remove", self.remove_selected_line,
                      kind="danger", height=30,
                      font=ctk.CTkFont(family="Segoe UI", size=10)).pack(side="left", padx=6)
        styled_button(eq_row, "\U0001f5d1 Clear All", self.clear_cart,
                      kind="secondary", height=30,
                      font=ctk.CTkFont(family="Segoe UI", size=10)).pack(side="left")

        # ── CHECKOUT SUMMARY BAR ─────────────────────────────────────────────
        summary_bar = ctk.CTkFrame(right_panel, fg_color=theme.CHARCOAL_DARK,
                                    corner_radius=0, height=110)
        summary_bar.grid(row=2, column=0, sticky="ew", padx=10, pady=(6, 0))
        summary_bar.grid_propagate(False)
        summary_bar.grid_columnconfigure(0, weight=1)
        summary_bar.grid_columnconfigure(1, weight=0)

        sb_left = ctk.CTkFrame(summary_bar, fg_color="transparent")
        sb_left.grid(row=0, column=0, sticky="w", padx=20, pady=8)

        self.total_label = ctk.CTkLabel(sb_left, text="Net Total: LKR 0.00",
                                         font=ctk.CTkFont(family="Segoe UI", size=14, weight="bold"),
                                         text_color=theme.TEXT_ON_DARK)
        self.total_label.pack(anchor="w")

        disc_row = ctk.CTkFrame(sb_left, fg_color="transparent")
        disc_row.pack(anchor="w", pady=(6, 0))
        ctk.CTkLabel(disc_row, text="Manual Discount:",
                     text_color="#94A3B8",
                     font=ctk.CTkFont(family="Segoe UI", size=10)).pack(side="left")
        self.discount_mode_var = tk.StringVar(value="LKR")
        self.discount_mode_var.trace_add("write", lambda *a: self._update_payable_label())
        self.discount_mode_menu = ctk.CTkOptionMenu(
            disc_row, values=["LKR", "%"], variable=self.discount_mode_var,
            width=65, height=28, fg_color=theme.CHARCOAL_MED,
            button_color=theme.CHARCOAL_HOVER, text_color=theme.TEXT_ON_DARK,
            corner_radius=6, state="disabled",
            font=ctk.CTkFont(family="Segoe UI", size=10),
            dropdown_font=ctk.CTkFont(family="Segoe UI", size=10))
        self.discount_mode_menu.pack(side="left", padx=(8, 0))
        self.manual_discount_var = tk.StringVar(value="0")
        self.manual_discount_var.trace_add("write", lambda *a: self._update_payable_label())
        self.manual_discount_entry = ctk.CTkEntry(
            disc_row, textvariable=self.manual_discount_var, width=90, height=28,
            corner_radius=6, fg_color=theme.CHARCOAL_MED, text_color=theme.TEXT_ON_DARK,
            border_color=theme.BORDER_DARK, state="disabled",
            font=ctk.CTkFont(family="Segoe UI", size=11))
        self.manual_discount_entry.pack(side="left", padx=(6, 0))

        sb_right = ctk.CTkFrame(summary_bar, fg_color="transparent")
        sb_right.grid(row=0, column=1, sticky="e", padx=20, pady=10)

        self.payable_label = ctk.CTkLabel(
            sb_right, text="TOTAL: LKR 0.00",
            font=ctk.CTkFont(family="Segoe UI", size=20, weight="bold"),
            text_color=theme.SUCCESS_GREEN)
        self.payable_label.pack(anchor="e")

        styled_button(sb_right, "\u2714  CHECKOUT", self.checkout, kind="success",
                      width=200, height=42,
                      font=ctk.CTkFont(family="Segoe UI", size=13, weight="bold")
                      ).pack(anchor="e", pady=(6, 0))

        # ── SECONDARY ACTION BUTTONS ─────────────────────────────────────────
        bottom_bar = ctk.CTkFrame(right_panel, fg_color=theme.BG_MAIN, corner_radius=0)
        bottom_bar.grid(row=3, column=0, sticky="ew", padx=10, pady=(4, 10))
        for col in range(5):
            bottom_bar.grid_columnconfigure(col, weight=1, uniform="bb")
        styled_button(bottom_bar, "\u23f8  Hold", self.hold_invoice, kind="secondary",
                      height=34, font=ctk.CTkFont(family="Segoe UI", size=10)
                      ).grid(row=0, column=0, sticky="ew", padx=(0, 3))
        styled_button(bottom_bar, "\u25b6  Resume", self.resume_invoice, kind="secondary",
                      height=34, font=ctk.CTkFont(family="Segoe UI", size=10)
                      ).grid(row=0, column=1, sticky="ew", padx=3)
        styled_button(bottom_bar, "\u21a9  Return", self.open_return_dialog, kind="danger",
                      height=34, font=ctk.CTkFont(family="Segoe UI", size=10)
                      ).grid(row=0, column=2, sticky="ew", padx=3)
        styled_button(bottom_bar, "\U0001f5a8  Reprint", self.open_reprint_dialog, kind="secondary",
                      height=34, font=ctk.CTkFont(family="Segoe UI", size=10)
                      ).grid(row=0, column=3, sticky="ew", padx=3)
        styled_button(bottom_bar, "\u2297  Void Sale", self.open_void_dialog, kind="danger",
                      height=34, font=ctk.CTkFont(family="Segoe UI", size=10)
                      ).grid(row=0, column=4, sticky="ew", padx=(3, 0))

        # Track which entry box had focus last (for phone scanner routing)
        self._mark_focus("search")

        # ── KEYBOARD SHORTCUTS ───────────────────────────────────────────────
        # Industry-standard POS keyboard shortcuts for speed:
        #   F1          → focus search box (most common action)
        #   F2          → proceed to checkout
        #   F3          → hold invoice
        #   F4          → resume held invoice
        #   Delete      → remove selected cart line
        #   Escape      → clear search box, refocus search
        #   + / =       → increment qty on selected cart line by 1
        #   - / _       → decrement qty on selected cart line by 1
        #   F5          → refresh quick-add tiles
        self.after(100, self._setup_keyboard_shortcuts)

    # ── KEYBOARD SHORTCUT HANDLERS ───────────────────────────────────────────

    def _setup_keyboard_shortcuts(self) -> None:
        """Binds POS shortcuts to the root window safely (avoiding CTkBaseClass.bind_all).
        Guards all actions so they only execute if POSScreen is currently visible."""
        try:
            root = self.winfo_toplevel()
        except Exception:
            return

        def _pos_only(fn):
            def handler(event=None):
                if not self.winfo_ismapped():
                    return None
                return fn()
            return handler

        root.bind("<F1>", _pos_only(lambda: self.search_entry.focus_set()), add="+")
        root.bind("<F2>", _pos_only(lambda: self.checkout()), add="+")
        root.bind("<F3>", _pos_only(lambda: self.hold_invoice()), add="+")
        root.bind("<F4>", _pos_only(lambda: self.resume_invoice()), add="+")
        root.bind("<Delete>", _pos_only(self._kb_delete), add="+")
        root.bind("<Escape>", _pos_only(self._kb_escape), add="+")
        root.bind("<equal>", _pos_only(lambda: self._kb_adjust_qty(+1)), add="+")
        root.bind("<plus>", _pos_only(lambda: self._kb_adjust_qty(+1)), add="+")
        root.bind("<KP_Add>", _pos_only(lambda: self._kb_adjust_qty(+1)), add="+")
        root.bind("<minus>", _pos_only(lambda: self._kb_adjust_qty(-1)), add="+")
        root.bind("<underscore>", _pos_only(lambda: self._kb_adjust_qty(-1)), add="+")
        root.bind("<KP_Subtract>", _pos_only(lambda: self._kb_adjust_qty(-1)), add="+")
        root.bind("<F5>", _pos_only(self._refresh_quick_items), add="+")

    def _kb_delete(self) -> None:
        """Delete key: remove the currently selected cart line — only fires
        when an entry box doesn't consume the Delete key itself (i.e. the
        cart tree has focus or no focused widget is an entry)."""
        try:
            focused = self.focus_get()
            if focused and str(focused).endswith(".entry"):
                return  # let Delete work normally inside text boxes
        except Exception:
            pass
        self.remove_selected_line()

    def _kb_escape(self) -> None:
        """Escape: clear the search box and re-focus it for the next scan."""
        self.search_var.set("")
        tree_clear(self.results_tree)
        self._search_results = []
        self.search_status_label.configure(text="")
        self.search_entry.focus_set()

    def _kb_adjust_qty(self, delta: int) -> None:
        """+ or - key: increment/decrement the quantity of the selected cart
        line by `delta`. Respects offer discounts (re-prices the line). The
        +/- keys are only wired here so they still type normally in entry
        boxes — the guard below catches that."""
        try:
            focused = self.focus_get()
            if focused and str(focused).endswith(".entry"):
                return  # let +/- type into text boxes normally
        except Exception:
            pass
        sel = self.cart_tree.selection()
        if not sel:
            return
        idx = int(sel[0])
        if not (0 <= idx < len(self.cart)):
            return
        line = self.cart[idx]
        new_qty = max(1, line["qty"] + delta)
        p = self.conn.execute("SELECT category FROM products WHERE id=?", (line["product_id"],)).fetchone()
        category = p["category"] if p else None
        discount, offer_name = offers_module.line_discount_amount(
            self.conn, line["product_id"], category, new_qty, line["unit_price"], self._current_is_loyalty())
        line["qty"] = new_qty
        line["discount"] = discount
        line["offer_name"] = offer_name
        self.refresh_cart()
        # Re-select the same row after refresh
        if idx < len(self.cart):
            self.cart_tree.selection_set(str(idx))
            self.cart_tree.focus(str(idx))

    def on_show(self):
        if isinstance(self.app.conn, offline_sync.OfflineConnection) and not self.app.conn.is_online:
            pending = self.app.conn.pending_count
            self.offline_badge.configure(
                text=f"\u26a0 OFFLINE - {pending} queued, will sync automatically" if pending
                     else "\u26a0 OFFLINE - sales queue locally until reconnected"
            )
        else:
            self.offline_badge.configure(text="")

        # No dropdown to refresh any more - just make sure whoever was
        # attached to the sale (if not Walk-in) is still a real, active
        # customer before trusting that name for pricing/quick-items.
        if self.customer_var.get() != "Walk-in":
            still_active = self.conn.execute(
                "SELECT id FROM customers WHERE active=1 AND name=?", (self.customer_var.get(),)
            ).fetchone()
            if still_active is None:
                self.customer_var.set("Walk-in")

        categories = ["All categories"] + pos.list_categories(self.conn)
        self.category_menu.configure(values=categories)
        if self.category_var.get() not in categories:
            self.category_var.set("All categories")

        if self.app.logged_in:
            staff = self.conn.execute("SELECT name FROM staff WHERE id=?", (self.app.current_staff_id,)).fetchone()
            self.cashier_label.configure(text=staff["name"] if staff else "Unknown",
                                          text_color=theme.TEAL)
        else:
            self.cashier_label.configure(text="Not logged in",
                                          text_color="#94A3B8")


        # The checkout discount (LKR or %) is Admin/Owner only - re-checked
        # every time this screen shows, since login/logout happens from the
        # sidebar and app.py's refresh_current_frame() re-runs on_show()
        # right after (see the comment there). A plain cashier gets both
        # controls disabled and any leftover value cleared, rather than a
        # discount silently surviving past the Admin who set it logging out.
        discount_state = "normal" if self._is_admin() else "disabled"
        self.discount_mode_menu.configure(state=discount_state)
        self.manual_discount_entry.configure(state=discount_state)
        if not self._is_admin():
            self.manual_discount_var.set("0")

        self._refresh_quick_items()
        self._update_customer_found_label()
        self.customer_suggestion_box.suppress_next_change()
        self.customer_lookup_var.set("")
        # Most USB/Bluetooth barcode scanners are "keyboard wedge" devices -
        # they just type the code + Enter into whatever field has focus, no
        # driver needed. Focusing the search box here means a cashier can
        # scan the moment this screen appears without clicking into it first.
        self.search_entry.focus_set()

    def _selected_customer_row(self):
        name = self.customer_var.get()
        row = self.conn.execute("SELECT * FROM customers WHERE name=?", (name,)).fetchone()
        return row

    def _current_is_loyalty(self) -> bool:
        return customers_module.is_loyalty_member(self._selected_customer_row())

    def _current_role(self) -> str | None:
        if not self.app.logged_in:
            return None
        row = self.conn.execute(
            "SELECT role FROM staff WHERE id=?", (self.app.current_staff_id,)
        ).fetchone()
        return row["role"] if row else None

    def _is_owner(self) -> bool:
        return self._current_role() == "owner"

    def _is_admin(self) -> bool:
        """True when the logged-in person may use this screen's manager buttons
        (SCREEN_PRIVILEGE["pos"] in permissions.py - the Owner can change who has it)."""
        return self.app.logged_in and permissions_module.can(
            self.conn, self.app.current_staff_id, permissions_module.SCREEN_PRIVILEGE["pos"])

    def _on_customer_changed(self):
        self._update_customer_found_label()
        self._reprice_cart()
        self._refresh_quick_items()

    def _update_customer_found_label(self):
        """Keeps the "suitable place" the matched name shows in - right
        next to the phone-number box, inline - in sync with customer_var,
        whichever of the (several) ways it can change just happened: a
        successful phone lookup, a held invoice being resumed with its
        own customer, or this screen resetting a no-longer-active
        customer back to Walk-in in on_show(). No separate loyalty tag
        alongside it any more - loyalty status is still tracked
        internally (_current_is_loyalty(), used for offer pricing), it
        just isn't its own label on screen. The phone number shows
        alongside the name too - looked up fresh from the customer's own
        record (not the lookup box, which is cleared right after a
        successful identify_customer()) so it's right even when the
        customer got attached some other way, like resuming a held
        invoice."""
        name = self.customer_var.get()
        if name == "Walk-in":
            self.customer_found_label.configure(text="Walk-in", text_color=theme.TEXT_MUTED)
            return
        row = self._selected_customer_row()
        phone = row["phone"] if row is not None else ""
        points = loyalty_module.balance(self.conn, row["id"] ) if row is not None else 0
        identity = f"→ {name} ({phone})" if phone else f"→ {name}"
        text = f"{identity}  |  {points:,} pts"
        self.customer_found_label.configure(text=text, text_color=theme.SUCCESS_GREEN)

    def _reprice_cart(self):
        """Recompute every cart line's offer discount for whichever
        customer is now selected - a loyalty-only offer switches on/off
        with them, so a line added before the customer was identified
        needs re-pricing too, not just lines added afterward. Leaves qty
        and unit_price alone; only the discount/offer_name can change."""
        if not self.cart:
            return
        is_loyalty = self._current_is_loyalty()
        for line in self.cart:
            p = self.conn.execute("SELECT category FROM products WHERE id=?", (line["product_id"],)).fetchone()
            category = p["category"] if p else None
            discount, offer_name = offers_module.line_discount_amount(
                self.conn, line["product_id"], category, line["qty"], line["unit_price"], is_loyalty)
            line["discount"] = discount
            line["offer_name"] = offer_name
        self.refresh_cart()

    def identify_customer(self, raw_text: str):
        """The one way a customer gets attached to a sale - a phone number
        IS their loyalty ID (see customers.py), so this single box does
        what used to take a separate name dropdown plus a separate "Find"
        button. Looks the number up, sets customer_var to their name
        (which shows it in customer_found_label and re-prices the cart via
        _on_customer_changed), and offers to register them on the spot if
        the number doesn't match anyone yet. Clearing the box and pressing
        Enter puts the sale back to an anonymous Walk-in one."""
        phone = (raw_text or "").strip()
        if not phone:
            self.customer_var.set("Walk-in")
            return

        row = customers_ext.find_by_member_code(self.conn, phone)   # 3.0: member card QR / number
        if row is not None:
            self.customer_var.set(row["name"])
            return
        row = customers_module.find_customer_by_phone(self.conn, phone)
        if row is None:
            self.customer_found_label.configure(text="Not found", text_color=theme.DANGER_RED)
            if not messagebox.askyesno(
                "No loyalty account found",
                f"No loyalty customer is registered with the phone number '{phone}'.\n\n"
                "Register them now?",
            ):
                return
            row = open_customer_registration_dialog(
                self, self.conn, prefill_phone=phone, allow_credit_limit=self._is_admin())
            if row is None:
                return  # cashier cancelled the registration dialog

        self.customer_var.set(row["name"])
        self.customer_suggestion_box.suppress_next_change()
        self.customer_lookup_var.set("")
        self.customer_lookup_entry.focus_set()

    def _refresh_quick_items(self):
        for w in self.quick_items_frame.winfo_children():
            w.destroy()
        # A loyalty customer's own most-bought items make a more useful
        # quick-add list than the shop-wide top sellers once one's been
        # identified at checkout - falls back to the shop-wide list for a
        # Walk-in sale, or a loyalty customer with no purchase history yet.
        #
        # "Top sellers" is a ROLLING window (days=30 below), not a fixed
        # snapshot - every call to this method re-runs best_sellers/
        # customer_top_items against the database as of right now, so the
        # list naturally shifts as sales happen and the 30-day window
        # moves forward. This already runs every time it plausibly needs
        # to (screen open, customer identified/cleared, price tier
        # changed) - that refresh-on-relevant-change behaviour must keep
        # working; don't replace it with something that only computes the
        # list once and caches it.
        customer_row = self._selected_customer_row()
        rows = []
        # 8 (not 12) at 4 per row - two rows instead of three. Enough to
        # be a genuinely quick tap for the handful of things that come up
        # most, without eating the vertical space a third row took.
        quick_items_shown = 8
        if customer_row is not None and customers_module.is_loyalty_member(customer_row):
            rows = reports.customer_top_items(self.conn, customer_row["id"], top_n=quick_items_shown)
        if not rows:
            rows = reports.best_sellers(self.conn, days=30, top_n=quick_items_shown)
        tier_field = {"cash": "cash_price", "credit": "credit_price", "wholesale": "wholesale_price"}[self.tier_var.get()]
        cols = 4
        for i, r in enumerate(rows):
            product_id = r["product_id"]
            p = self.conn.execute("SELECT * FROM products WHERE id=?", (product_id,)).fetchone()
            if p is None:
                continue
            price = p[tier_field]
            name_short = p["name_en"][:18] + ("…" if len(p["name_en"]) > 18 else "")
            btn = styled_button(
                self.quick_items_frame,
                f"{name_short}\nLKR {price:,.2f}",
                lambda pid=product_id: self._quick_add(pid), kind="secondary",
                font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"), height=56,
            )
            btn.grid(row=i // cols, column=i % cols, padx=3, pady=3, sticky="nsew")
        for c in range(cols):
            self.quick_items_frame.grid_columnconfigure(c, weight=1)

    def _quick_add(self, product_id: int):
        p = self.conn.execute("SELECT * FROM products WHERE id=?", (product_id,)).fetchone()
        if p is None:
            return
        tier_field = {"cash": "cash_price", "credit": "credit_price", "wholesale": "wholesale_price"}[self.tier_var.get()]
        unit_price = p[tier_field]
        discount, offer_name = offers_module.line_discount_amount(
            self.conn, product_id, p["category"], 1.0, unit_price, self._current_is_loyalty())
        self.cart.append({"product_id": product_id, "name": p["name_en"], "qty": 1.0, "unit_price": unit_price,
                           "discount": discount, "offer_name": offer_name})
        self.refresh_cart()

    def handle_phone_scan(self, code: str) -> dict:
        """Called from the phone-scanner's own background HTTP thread
        (see mobile_scan.MobileScanServer) - never the Tkinter thread, so
        this opens its own database connection rather than touching
        self.conn, and hands the actual UI update back to the main thread
        via .after() instead of touching any widget here directly.
        Routing to a specific box (_route_scanned_code) happens over
        there, on the main thread; this only needs its own DB lookup for
        the immediate "added"/"unknown" reply shown on the phone itself,
        which is right for the overwhelmingly common case (a product
        barcode) even though _route_scanned_code might land the code
        somewhere other than the cart if a different box has the cursor."""
        conn = db_module.get_conn(self.app.db_path)
        try:
            product, _qty = catalog_ext.lookup_scan(conn, code)
        finally:
            conn.close()
        self.after(0, lambda: self._route_scanned_code(code))
        return {"name": product["name_en"], "added": True} if product is not None else {"unknown": True}

    def _mark_focus(self, name: str) -> None:
        """Called by every box's own <FocusIn>/<Button-1>/<KeyRelease>
        binding to record which one most recently had a click or
        keystroke land in it - the fallback _current_focus_target (below)
        uses if Tk's own focus_get() can't be matched to one of these
        boxes at the exact moment a scan arrives."""
        self._last_focused_input = name

    def _current_focus_target(self) -> str:
        """Which of this screen's own boxes a scan should land in, checked
        FRESH at the moment the scan arrives via Tkinter's own
        focus_get(), rather than trusted from _last_focused_input's cached
        <FocusIn>-binding value. That cached flag turned out not to be
        reliable enough to trust on its own - cashiers reported a scan
        landing in the barcode box even right after clicking into the
        search box, which means that click's <FocusIn> either didn't fire
        or fired too late/was overwritten before the scan arrived. Asking
        Tk directly "which widget actually has the keyboard cursor right
        now" sidesteps that entirely, since it's the same live truth Tk
        itself uses to decide where a keystroke would go.

        focus_get() usually returns a CTkEntry's own small internal entry
        widget rather than the CTkEntry object itself, so this can't just
        compare focus_get()'s result to self.search_entry etc. directly -
        instead it compares Tk's own widget PATH NAMES (e.g.
        ".!ctkframe.!ctkentry.!entry"), which is a plain string and is
        always exactly the parent's path plus ".something" for any
        descendant, no matter what CustomTkinter's internal wrapper
        structure looks like. That sidesteps needing to guess whether
        some internal widget's own .master attribute actually points back
        to the CTkEntry we created, the way SuggestionBox's click/focus
        checks above do - a guess that isn't safe to make twice over."""
        try:
            focused = self.focus_get()
        except Exception:  # noqa: BLE001 - focus_get() can raise mid-teardown/dialog-transition
            focused = None
        if focused is not None:
            focused_path = str(focused)
            for widget, name in (
                (self.cart_add_barcode_entry, "barcode"),
                (self.cart_add_name_entry, "name"),
                (self.customer_lookup_entry, "customer"),
                (self.search_entry, "search"),
            ):
                widget_path = str(widget)
                if focused_path == widget_path or focused_path.startswith(widget_path + "."):
                    return name
        # Nothing on this screen currently has the focus at all (e.g. the
        # very first scan right after this screen opened, before clicking
        # anywhere, or the desktop window not being the active window at
        # all right now) - fall back to whichever box a click or
        # keystroke most recently landed in (see the <Button-1>/
        # <KeyRelease> bindings added alongside each box's <FocusIn>
        # above), defaulting to "search" if that's never fired either.
        return getattr(self, "_last_focused_input", "search")

    def _route_scanned_code(self, code: str) -> None:
        """Where a scan from the ONE linked phone scanner actually lands -
        whichever of this screen's own boxes currently has the keyboard
        cursor (_current_focus_target, above), the same way a real USB/
        Bluetooth barcode scanner would just type into whatever's
        focused. Defaults to the search box, since on_show focuses it the
        moment this screen opens - so scanning right after walking up to
        the till, before clicking anywhere, shows the match in the results
        table above rather than adding anything on its own (see
        do_search)."""
        target = self._current_focus_target()
        if target == "barcode":
            self.cart_add_barcode_var.set(code)
            self.add_item_by_barcode()
        elif target == "name":
            self.cart_add_name_var.set(code)
            self.add_item_by_name()
        elif target == "customer":
            self.customer_lookup_var.set(code)
            self.identify_customer(code)
        else:
            self.search_var.set(code)
            self.do_search()

    def open_phone_scanner_dialog(self):
        if getattr(self.app, "mobile_scan_server", None) is None:
            self.app.mobile_scan_server = mobile_scan.MobileScanServer(self.handle_phone_scan)
        server = self.app.mobile_scan_server
        # The background scanner server is shared by the whole app (one
        # phone, one connection, whichever screen is using it) - Inventory's
        # "Add / Scan Item" -> "Scan with Phone" (and any other screen using
        # _open_phone_capture_dialog) borrows it for a while and points
        # on_scan at itself, then hands it back when done. If THIS dialog
        # is opened when the server already existed (created by one of
        # those screens first, not by POS), the `is None` check above never
        # runs, so on_scan could still be pointed at whatever that other
        # screen left it as (its own placeholder, say) instead of this
        # screen's handle_phone_scan - a scan would silently do nothing at
        # all here (no fill-in for search/add-by-barcode, nothing routed by
        # _route_scanned_code) with no error shown anywhere, exactly the
        # "linked but scanning doesn't do anything here anymore" symptom
        # reported. Setting it here unconditionally, every time this dialog
        # opens, makes the till reclaim its own scanner regardless of what
        # any other screen did with it beforehand.
        server.on_scan = self.handle_phone_scan
        if not server.running:
            try:
                server.start()
            except OSError as e:
                messagebox.showerror("Could not start phone scanner", str(e))
                return

        dialog = ctk.CTkToplevel(self)
        dialog.title("Link Phone Scanner")
        fit_dialog(dialog, 400, 700)
        dialog.configure(fg_color=theme.BG_LIGHT)
        # Deliberately NOT dialog.grab_set() - this used to be modal, which
        # silently broke the cursor-routing feature this dialog itself
        # describes ("click into whichever box you want a scan to fill"):
        # a grab traps every click inside the dialog, so the cashier
        # physically couldn't click into the customer/name/search boxes
        # behind it to change where a scan should land - whatever box was
        # focused before the dialog opened (almost always "Add item -
        # barcode", the box used most) was the only place a scan could
        # ever go, no matter what the phone actually scanned next. Leaving
        # it non-modal lets the cashier click other boxes on the POS
        # screen while this stays open (or leave it open the whole shift -
        # it's just a QR code and a pairing code, nothing on it needs to
        # block the rest of the till). Clicking the main window brings it
        # to the front like any other ordinary window, exactly as needed
        # to click into a POS box; clicking the dialog again (or its
        # taskbar entry) brings the QR/pairing code back if it's needed
        # again.

        # Scrollable, same reasoning as the POS screen itself: this has a
        # fair amount stacked vertically (QR code, address, pairing code,
        # two blocks of instructions) and a resizable Toplevel is easy to
        # leave too short on a smaller screen with nothing below the fold
        # reachable otherwise.
        body = ctk.CTkScrollableFrame(dialog, fg_color="transparent")
        body.pack(fill="both", expand=True)

        ctk.CTkLabel(body, text="Scan this with your phone's camera app", font=ctk.CTkFont(size=13, weight="bold"),
                     text_color=theme.NAVY_DARK).pack(pady=(16, 6))

        try:
            from PIL import Image
            import io
            png_bytes = mobile_scan.generate_qr_png_bytes(server.url)
            qr_img = Image.open(io.BytesIO(png_bytes))
            ctk_qr = ctk.CTkImage(light_image=qr_img, dark_image=qr_img, size=(220, 220))
            ctk.CTkLabel(body, image=ctk_qr, text="").pack(pady=6)
        except Exception:
            pass  # the URL/code below still work even if the QR image can't be rendered here

        ctk.CTkLabel(body, text="or open this address in the phone's browser:",
                     text_color=theme.TEXT_MUTED, font=ctk.CTkFont(size=11)).pack(pady=(6, 0))
        ctk.CTkLabel(body, text=server.url, font=ctk.CTkFont(size=13, weight="bold"),
                     text_color=theme.ACCENT_BLUE).pack(pady=(0, 12))

        ctk.CTkLabel(body, text="Then enter this pairing code once on the phone:",
                     text_color=theme.TEXT_MUTED, font=ctk.CTkFont(size=11)).pack()
        ctk.CTkLabel(body, text=server.pairing_code, font=ctk.CTkFont(size=30, weight="bold"),
                     text_color=theme.NAVY_DARK).pack(pady=(2, 14))

        warning_card = ctk.CTkFrame(body, fg_color=theme.CARD_BG_ALT, corner_radius=8)
        warning_card.pack(fill="x", padx=20, pady=(0, 10))
        ctk.CTkLabel(
            warning_card,
            text="The FIRST time you open that address, the phone will warn "
                 "\"Connection not private\" / \"Not Secure\" - that's expected, not a "
                 "problem: it's this PC talking to your phone directly, not the "
                 "internet. On Android/Chrome tap Advanced, then \"Proceed\". On "
                 "iPhone/Safari tap Show Details, then \"visit this website\". You "
                 "only need to do this once per phone.\n\n"
                 "Also, the FIRST time this Phone Scanner screen is opened on this "
                 "PC, Windows itself may pop up \"Windows Defender Firewall has "
                 "blocked some features of this app\" (it may appear behind this "
                 "window - check the taskbar if nothing seems to happen). Click "
                 "\"Allow access\", with both Private and Public networks ticked. "
                 "Until that's allowed, the phone can't reach this PC at all, and "
                 "every scan attempt will simply fail to connect no matter how good "
                 "the barcode looks - this only needs doing once, ever, on this PC.",
            text_color=theme.TEXT_DARK, font=ctk.CTkFont(size=11), wraplength=320, justify="left",
        ).pack(padx=12, pady=10)

        ctk.CTkLabel(
            body,
            text="Both devices must be on the same Wi-Fi. Once linked, this is the only "
                 "scanner button this screen needs: a scan lands wherever the cursor "
                 "already is - the search box, the barcode/name boxes above the "
                 "checkout list, or the customer phone box - exactly like typing it "
                 "there yourself would. Click into whichever box you want a scan to "
                 "fill before scanning; with nothing clicked into yet it goes to the "
                 "search box by default, which adds an exact barcode match straight to "
                 "the cart. Scans keep landing wherever the cursor is even while this "
                 "window is closed - close it and keep ringing up items at the same "
                 "time.",
            text_color=theme.TEXT_MUTED, font=ctk.CTkFont(size=11), wraplength=320, justify="left",
        ).pack(padx=20, pady=(0, 14))

        def stop_server():
            server.stop()
            dialog.destroy()

        styled_button(dialog, "Unlink Phone Scanner", stop_server, kind="danger", width=200).pack(pady=(0, 16))

    def _selected_category(self) -> str | None:
        category = self.category_var.get()
        return None if category in ("", "All categories") else category

    def _on_search_changed(self, *_args) -> None:
        """Bound to search_var's and category_var's write trace, so this
        runs after every keystroke in the search box or every change of the
        category filter - the results list fills in live with whatever
        matches so far, instead of waiting for Enter or a click on
        "Search". No popup here even when nothing matches yet - a popup on
        every keystroke while someone is still mid-word would be unusable;
        do_search (Enter/Search/scanner) still shows one when a *finished*
        search comes up empty.

        Debounced rather than querying/rebuilding the results table on
        every single keystroke: a barcode scanner "types" a whole code
        (often 8-13 digits) far faster than anyone could by hand, and each
        one of those characters used to run its own synchronous DB query
        and full table rebuild right here - a burst of work that visibly
        lagged behind the actual, near-instant scan, which is what showed
        up as a scan seeming slow to register. <Return> (do_search, bound
        separately) always reads the fully-typed value directly and
        immediately, so accuracy never depends on this timer having
        fired - only the live preview's snappiness does."""
        self.search_status_label.configure(text="")  # a fresh keystroke/scan retires any stale "not found" line
        if self._search_debounce_id is not None:
            try:
                self.search_entry.after_cancel(self._search_debounce_id)
            except Exception:  # noqa: BLE001 - widget may already be gone during teardown
                pass
        self._search_debounce_id = self.search_entry.after(120, self._run_search_query)

    def _on_cart_add_changed(self, *_args) -> None:
        """Bound to both cart_add_barcode_var's and cart_add_name_var's
        write trace - retires any stale "Not found" line under the "Add
        item" row the moment either box's text changes at all (typing,
        deleting, a suggestion picked, or a fresh scan overwriting it),
        the same way _on_search_changed already does for the search box's
        own status line above. Unlike that one, there's no live results
        table to keep in sync here - add_item_by_barcode/add_item_by_name
        only look anything up once, on Enter/the Add button/a scan - so
        this needs no debounce, it's just clearing a label."""
        self.cart_add_status_label.configure(text="")

    def _run_search_query(self) -> None:
        self._search_debounce_id = None
        query = self.search_var.get().strip()
        category = self._selected_category()
        if not query and not category:
            self._search_results = []
            tree_clear(self.results_tree)
            return
        self._search_results = pos.search_products(self.conn, query, category=category)
        tree_clear(self.results_tree)
        for p in self._search_results:
            stock = pos.get_stock_on_hand(self.conn, p["id"])
            tree_insert(self.results_tree, (p["code"], p["name_en"], f"{p['cash_price']:.2f}", f"{stock:.0f}"),
                        iid=str(p["id"]))

    def do_search(self):
        """Run the search and show results. If exactly ONE product matches
        (typical for a barcode scan that produces a unique code), add it
        to the cart immediately — this is the standard behavior on all
        professional POS systems when a scanner lands in the search box.
        With multiple matches, show them in the results table for the
        cashier to pick from. With no match, show the not-found hint."""
        query = self.search_var.get().strip()
        if not query:
            self.search_status_label.configure(text="")
            return

        self._search_results = pos.search_products(self.conn, query, category=self._selected_category())

        # ── AUTO-ADD on exact / single match ────────────────────────────────
        # If the search yields exactly one result (overwhelmingly common for
        # a barcode scan), add it to the cart immediately and clear the box —
        # the cashier doesn't need to select it from the table first.
        if len(self._search_results) == 1:
            self._add_product_to_cart(self._search_results[0]["id"])
            self.search_var.set("")
            self.qty_var.set("1")
            self.search_status_label.configure(text="")
            tree_clear(self.results_tree)
            self._search_results = []
            return

        tree_clear(self.results_tree)
        for p in self._search_results:
            stock = pos.get_stock_on_hand(self.conn, p["id"])
            tree_insert(self.results_tree, (p["code"], p["name_en"], f"{p['cash_price']:.2f}", f"{stock:.0f}"),
                        iid=str(p["id"]))
        if not self._search_results:
            self.search_status_label.configure(
                text=f"Not found: '{query}' isn't in the catalog. If you just added this item, check "
                     "Inventory's Code column for the exact code and compare it with what you're "
                     "scanning/typing here - they must match exactly.",
            )
        else:
            self.search_status_label.configure(text="")

    def add_selected_to_cart(self):
        sel = self.results_tree.selection()
        if not sel:
            messagebox.showwarning("No item selected", "Search and select an item first.")
            return
        self._add_product_to_cart(int(sel[0]))

    def _cart_add_qty(self) -> float | None:
        """Shared quantity read for both add-item boxes: returns None (and
        shows the error itself) on anything invalid, so a caller can just
        bail out on a None result."""
        try:
            qty = float(self.cart_add_qty_var.get() or "1")
        except ValueError:
            messagebox.showerror("Invalid quantity", "Quantity must be a number.")
            return None
        if qty <= 0:
            messagebox.showerror("Invalid quantity", "Quantity must be greater than zero.")
            return None
        return qty

    def add_item_by_barcode(self):
        """The "Add item - barcode" box right above the checkout list: an
        exact-code lookup only (typed, scanned by a USB/BT scanner, or
        routed here by the linked phone scanner - see
        _route_scanned_code), at this row's shared quantity."""
        code = self.cart_add_barcode_var.get().strip()
        if not code:
            self.cart_add_status_label.configure(text="")
            return
        qty = self._cart_add_qty()
        if qty is None:
            return
        # 3.0: also understands pack barcodes (a case adds 12) and scale labels (weight inside).
        product, per_scan = catalog_ext.lookup_scan(self.conn, code)
        if product is not None and per_scan != 1.0:
            qty = round(qty * per_scan, 3)
        if product is None:
            # A quiet inline line, not a popup - see cart_add_status_label's
            # own comment above for why a blocking dialog here would stall
            # every scan after this one during a continuous scanning run.
            self.cart_add_status_label.configure(text=f"Not found: no product matches barcode '{code}'.")
            return
        gs1 = expiry_module.parse_gs1(code)   # 3.2: the item's own QR code says it has expired
        if gs1 and gs1.get("expiry") and gs1["expiry"] < date.today().isoformat():
            if not messagebox.askyesno(
                    "Expired item",
                    f"The QR code on this {product['name_en']} says it expired on {gs1['expiry']}.\n\n"
                    "Do not sell expired food. Add it to the bill anyway?", icon="warning"):
                self.cart_add_status_label.configure(text=f"Not added: {product['name_en']} expired {gs1['expiry']}.")
                self.cart_add_barcode_var.set("")
                return
        self.cart_add_status_label.configure(text="")
        self._add_product_to_cart(product["id"], qty, gs1=gs1)
        self.cart_add_barcode_var.set("")
        self.cart_add_qty_var.set("1")
        self.cart_add_barcode_entry.focus_set()

    def add_item_by_name(self):
        """The "Add item - or item name" box right above the checkout
        list: a name/code search, same matching do_search() uses - exactly
        one match adds straight to the cart at this row's quantity; more
        than one drops the matches into the results list at the top of the
        screen (leaving the quantity for the cashier to apply after
        picking one there, since a single number can't be presumed to
        apply to whichever of several different items they end up
        choosing)."""
        query = self.cart_add_name_var.get().strip()
        if not query:
            self.cart_add_status_label.configure(text="")
            return
        qty = self._cart_add_qty()
        if qty is None:
            return

        matches = pos.search_products(self.conn, query, category=self._selected_category())
        if len(matches) == 1:
            self.cart_add_status_label.configure(text="")
            self._add_product_to_cart(matches[0]["id"], qty)
            self.cart_add_name_var.set("")
            self.cart_add_qty_var.set("1")
            self.cart_add_name_entry.focus_set()
            return
        if not matches:
            # Quiet inline line rather than a popup - same reasoning as
            # add_item_by_barcode just above.
            self.cart_add_status_label.configure(text=f"Not found: no product matches '{query}'.")
            return
        self.cart_add_status_label.configure(text="")

        self.search_var.set(query)
        self.do_search()
        self.cart_add_name_var.set("")
        messagebox.showinfo(
            "Multiple matches",
            f"{len(matches)} products match '{query}' - pick the right one from the results list above.",
        )

    def _add_item_from_whichever_box_has_text(self):
        """The single shared "Add" button next to the barcode/name pair -
        prefers the barcode box (an exact code is unambiguous) when both
        somehow have text, otherwise uses whichever one does."""
        if self.cart_add_barcode_var.get().strip():
            self.add_item_by_barcode()
        elif self.cart_add_name_var.get().strip():
            self.add_item_by_name()

    def _add_product_from_suggestion(self, entry: ctk.CTkEntry):
        """Returns a SuggestionBox on_select callback for either add-item
        box: picking a suggestion is already an unambiguous, specific
        product, so this adds it directly at the row's current quantity
        rather than re-running a fresh search on the display text."""
        def _select(product_row: sqlite3.Row) -> None:
            qty = self._cart_add_qty()
            if qty is None:
                return
            self._add_product_to_cart(product_row["id"], qty)
            self.cart_add_qty_var.set("1")
            entry.focus_set()
        return _select

    def _ask_pack_price(self, product, choices) -> float | None:
        """3.3: packs of this item are on the shelf at more than one printed
        price (old and new stock). Ask which price is on the pack in the
        customer's hand - one tap. None = cancelled."""
        win = ctk.CTkToplevel(self)
        win.title("Which price is on the pack?")
        win.configure(fg_color=theme.BG_LIGHT)
        win.grab_set()
        picked = {"price": None}
        ctk.CTkLabel(win, text=f"{product['name_en']}\nWhich price is printed on the customer's pack?",
                     font=("Segoe UI", 15, "bold"), justify="left").pack(padx=20, pady=(16, 10), anchor="w")

        def choose(price):
            picked["price"] = price
            win.destroy()
        for c in choices:
            styled_button(win, c["label"], lambda pr=c["price"]: choose(pr),
                          kind="primary" if c is choices[-1] else "secondary").pack(fill="x", padx=20, pady=4)
        styled_button(win, "Cancel", win.destroy, kind="secondary").pack(pady=(10, 16))
        win.bind("<Escape>", lambda _e: win.destroy())
        self.wait_window(win)
        return picked["price"]

    def _add_product_to_cart(self, product_id: int, qty: float | None = None, gs1: dict | None = None):
        """Shared by the manual 'select a result + Add to Cart' flow, an
        exact-barcode scan into the search box, and the code/barcode box
        right above the checkout list - all add the same way. qty defaults
        to whatever's in the search section's own Qty box when the caller
        doesn't have a quantity of its own to pass (so a scanner reading a
        multi-pack barcode there still respects a cashier-entered quantity
        if they typed one first)."""
        if qty is None:
            try:
                qty = float(self.qty_var.get())
            except ValueError:
                messagebox.showerror("Invalid quantity", "Quantity must be a number.")
                return
        p = self.conn.execute("SELECT * FROM products WHERE id=?", (product_id,)).fetchone()
        if p is None:
            return
        tier_field = {"cash": "cash_price", "credit": "credit_price", "wholesale": "wholesale_price"}[self.tier_var.get()]
        unit_price = p[tier_field]
        hints = {}
        name = p["name_en"]
        if gs1 and (gs1.get("lot") or gs1.get("expiry")):
            # the pack's own QR code says which batch it is (3.3)
            hints = {"expiry_hint": gs1.get("expiry"), "lot_hint": gs1.get("lot")}
        else:
            try:
                choices = pos.price_choices(self.conn, product_id, self.tier_var.get())
            except Exception:  # noqa: BLE001 - never block a sale over this
                choices = []
            if len(choices) > 1:
                price = self._ask_pack_price(p, choices)
                if price is None:
                    return
                hints = {"pack_price": price}
                unit_price = min(unit_price, price)
                name = f"{p['name_en']} (pack LKR {price:,.0f})"
            elif len(choices) == 1 and choices[0]["price"] < unit_price:
                unit_price = choices[0]["price"]     # every pack in stock shows a lower printed price
        try:   # 3.4: stock reserved for customer orders / nothing left -> offer a swap
            from .. import stock_ext
            from ..intelligence import insights_ext
            in_cart = sum(c["qty"] for c in self.cart if c["product_id"] == product_id)
            into_reserved = stock_ext.selling_into_reserved(self.conn, product_id, in_cart + qty)
            if into_reserved > 0 and stock_ext.reserved(self.conn, product_id) > 0 and not self.__dict__.get("_loading_order", False):
                if not messagebox.askyesno("Reserved stock", (
                        f"{into_reserved:g} of these are reserved for a customer order. Sell them anyway?")):
                    return
            if pos.get_stock_on_hand(self.conn, product_id) <= 0:
                subs = insights_ext.substitutes(self.conn, product_id)
                if subs:
                    self.cart_add_status_label.configure(text=(
                        f"{p['name_en']} shows no stock. Similar items in stock: "
                        + ", ".join(f"{x['name']} (LKR {x['price']:,.0f})" for x in subs)))
        except Exception:  # noqa: BLE001 - advice only, never block a sale
            pass
        discount, offer_name = offers_module.line_discount_amount(
            self.conn, product_id, p["category"], qty, unit_price, self._current_is_loyalty())
        self.cart.append({"product_id": product_id, "name": name, "qty": qty, "unit_price": unit_price,
                           "discount": discount, "offer_name": offer_name, **hints})
        self.refresh_cart()

    def refresh_cart(self):
        self._apply_customer_prices()
        try:   # 3.4: the bill in progress survives a crash or power cut (reliability.py)
            from .. import reliability
            reliability.save_cart(self.app.data_dir_for_recovery(), self.cart,
                                  {"customer": self.customer_var.get(), "tier": self.tier_var.get()})
        except Exception:  # noqa: BLE001
            pass
        tree_clear(self.cart_tree)
        total = 0.0
        total_qty = sum(line["qty"] for line in self.cart)
        for i, line in enumerate(self.cart):
            discount = line.get("discount", 0.0)
            line_total = line["qty"] * line["unit_price"] - discount
            total += line_total
            # A brief tooltip-style label isn't available on a plain
            # Treeview cell, so the offer's name only shows up as the
            # amount here - the offer that produced it is one glance away
            # on the Offers screen if a cashier or the Owner needs to
            # check "why did this get 15% off".
            discount_text = f"-{discount:.2f}" if discount else "-"
            tree_insert(
                self.cart_tree,
                (line["name"], line["qty"], f"{line['unit_price']:.2f}", discount_text, f"{line_total:.2f}"),
                iid=str(i),
            )
        # Update cart header badge with live item / qty count
        n = len(self.cart)
        if n == 0:
            badge = "🛒  CART  —  empty"
        elif total_qty == n:
            badge = f"🛒  CART  —  {n} item{'s' if n != 1 else ''}"
        else:
            badge = f"🛒  CART  —  {n} line{'s' if n != 1 else ''}, {total_qty:.0f} units"
        self.cart_hdr_label.configure(text=badge)
        # Scroll to last row so cashier sees the item just added
        if self.cart:
            self.cart_tree.see(str(len(self.cart) - 1))
        promo = self._promotion_preview()
        self.total_label.configure(text=f"Net Total: LKR {total - promo:,.2f}"
                                   + (f"   (promotions -{promo:,.2f})" if promo else ""))
        self._update_payable_label()

    def _manual_discount_amount(self, total: float) -> float:
        """Turns whatever's typed in the Admin-only discount box into an
        LKR amount off `total`, honoring whichever mode (flat LKR or %)
        is currently selected. Shared by the live Payable preview and the
        real calculation at checkout() so the two can never disagree -
        an invalid/blank box is silently treated as no discount rather
        than erroring here (checkout() does the actual validation before
        the sale is posted)."""
        try:
            raw = float(self.manual_discount_var.get() or "0")
        except ValueError:
            return 0.0
        if raw <= 0:
            return 0.0
        if self.discount_mode_var.get() == "%":
            return total * raw / 100.0
        return raw

    def _update_payable_label(self):
        """Keeps the "Payable" figure (Net Total minus the manual discount
        typed in beside it) live as either one changes, so a cashier sees
        the actual amount to collect before hitting Checkout rather than
        finding out only after confirming payment."""
        total = sum(line["qty"] * line["unit_price"] - line.get("discount", 0.0) for line in self.cart)
        promo = self._promotion_preview()
        total -= promo
        payable = max(0.0, total - self._manual_discount_amount(total))
        self.payable_label.configure(text=f"TOTAL: LKR {payable:,.2f}")
        display = getattr(self.app, "customer_display", None)
        if display is not None:
            try:
                display.show_cart(self.cart, payable, promo + sum(ln.get("discount", 0.0) for ln in self.cart))
            except Exception:  # the window was closed
                self.app.customer_display = None

    def _promotion_preview(self) -> float:
        """Savings from promotion rules (promotions_engine) for the cart as
        it stands - the same calculation checkout makes."""
        if not self.cart:
            return 0.0
        try:
            from .. import promotions_engine
            row = self._selected_customer_row() if hasattr(self, "customer_var") else None
            cid = row["id"] if row is not None else None
            lines = []
            for line in self.cart:
                p = self.conn.execute("SELECT category FROM products WHERE id=?", (line["product_id"],)).fetchone()
                lines.append(promotions_engine.Line(product_id=line["product_id"], qty=line["qty"],
                                                    unit_price=line["unit_price"],
                                                    category=p["category"] if p else None,
                                                    discount=line.get("discount", 0.0)))
            promotions_engine.evaluate(self.conn, lines, customer_id=cid,
                                       tier=loyalty_module.customer_tier(self.conn, cid))
            return round(sum(ln.extra for ln in lines), 2)
        except Exception:
            return 0.0

    def _apply_customer_prices(self):
        """A customer with special prices (Customers -> Special Prices) sees
        them on screen as soon as they are chosen; checkout charges the same
        prices (pos.create_invoice reads customer_prices too)."""
        row = self._selected_customer_row() if hasattr(self, "customer_var") else None
        cid = row["id"] if row is not None else None
        special = pos._customer_prices(self.conn, cid, [ln["product_id"] for ln in self.cart]) if cid else {}
        for line in self.cart:
            if line.get("price_override") is not None or line.get("pack_price") is not None:
                continue
            if line["product_id"] in special:
                line.setdefault("tier_price", line["unit_price"])
                line["unit_price"] = special[line["product_id"]]
            elif "tier_price" in line:
                line["unit_price"] = line.pop("tier_price")

    def change_selected_line_price(self):
        """Change the price of one line (damaged pack, price-match). Needs
        the sale.price_override permission or a manager's PIN, and a reason;
        both are kept on the invoice line."""
        sel = self.cart_tree.selection()
        if not sel:
            messagebox.showwarning("No line selected", "Select a line in the checkout list first.")
            return
        line = self.cart[int(sel[0])]
        new_price = simpledialog.askfloat("Change price", f"New unit price for {line['name']} (LKR):",
                                          parent=self, minvalue=0.0, initialvalue=line["unit_price"])
        if new_price is None:
            return
        reason = simpledialog.askstring("Reason", "Why is the price changed? (kept on the invoice)", parent=self)
        if not reason or not reason.strip():
            messagebox.showwarning("Reason needed", "A reason is needed to change a price.")
            return
        staff_id = self.app.current_staff_id
        if not permissions_module.can(self.conn, staff_id, "sale.price_override"):
            if not ask_manager_approval(self, self.conn, "sale.price_override", for_staff_id=staff_id,
                                        details=f"{line['name']}: {line['unit_price']:.2f} -> {new_price:.2f}"):
                return
        line.setdefault("list_price", line["unit_price"])
        line["unit_price"] = round(new_price, 2)
        line["price_override"] = round(new_price, 2)
        line["override_reason"] = reason.strip()
        self.refresh_cart()

    def _on_cart_line_selected(self):
        sel = self.cart_tree.selection()
        if not sel:
            return
        idx = int(sel[0])
        if 0 <= idx < len(self.cart):
            self.cart_edit_qty_var.set(str(self.cart[idx]["qty"]))

    def remove_selected_line(self):
        sel = self.cart_tree.selection()
        if not sel:
            return
        idx = int(sel[0])
        del self.cart[idx]
        self.cart_edit_qty_var.set("")
        self.refresh_cart()

    def update_selected_line_qty(self):
        """Changes the quantity of a line already sitting in the checkout
        list, without removing and re-adding it. Re-runs the same
        offer-discount calculation _add_product_to_cart does, since some
        offers scale with quantity."""
        sel = self.cart_tree.selection()
        if not sel:
            messagebox.showwarning("No line selected", "Select a line in the checkout list first.")
            return
        try:
            qty = float(self.cart_edit_qty_var.get())
        except ValueError:
            messagebox.showerror("Invalid quantity", "Quantity must be a number.")
            return
        if qty <= 0:
            messagebox.showerror("Invalid quantity", "Quantity must be greater than zero - "
                                                        "use Remove Selected Line to take an item off the sale.")
            return
        idx = int(sel[0])
        line = self.cart[idx]
        p = self.conn.execute("SELECT category FROM products WHERE id=?", (line["product_id"],)).fetchone()
        category = p["category"] if p else None
        discount, offer_name = offers_module.line_discount_amount(
            self.conn, line["product_id"], category, qty, line["unit_price"], self._current_is_loyalty())
        line["qty"] = qty
        line["discount"] = discount
        line["offer_name"] = offer_name
        self.cart_edit_qty_var.set("")
        self.refresh_cart()

    def clear_cart(self):
        self.cart = []
        self.cart_edit_qty_var.set("")
        self.manual_discount_var.set("0")
        self.refresh_cart()

    def checkout(self):
        if not self.cart:
            messagebox.showwarning("Empty cart", "Add at least one item before checking out.")
            return
        if not self.app.logged_in:
            messagebox.showwarning(
                "Not logged in", "Log in from the sidebar (Login / Open Day) before ringing up a sale."
            )
            return
        staff_id = self.app.current_staff_id
        customer_row = self._selected_customer_row()
        cart_lines = [pos.CartLine(product_id=c["product_id"], qty=c["qty"], discount=c.get("discount", 0.0),
                                   unit_price=c.get("price_override"), override_reason=c.get("override_reason", ""),
                                   pack_price=c.get("pack_price"), expiry_hint=c.get("expiry_hint"),
                                   lot_hint=c.get("lot_hint"))
                      for c in self.cart]
        net_total = sum(c["qty"] * c["unit_price"] - c.get("discount", 0.0) for c in self.cart)
        net_total -= self._promotion_preview()

        try:
            raw_discount = round(float(self.manual_discount_var.get() or "0"), 2)
        except ValueError:
            messagebox.showerror("Invalid discount", "Discount must be a number.")
            return
        if raw_discount < 0:
            messagebox.showerror("Invalid discount", "Discount can't be negative.")
            return
        discount_mode = self.discount_mode_var.get()
        if discount_mode == "%" and raw_discount > 100:
            messagebox.showerror("Invalid discount", "Discount % can't be more than 100.")
            return
        manual_discount = round(net_total * raw_discount / 100.0, 2) if discount_mode == "%" else raw_discount
        # Admin/Owner only, checked here too (not just the disabled entry
        # box) - the box only ever reaches this point non-zero if it was
        # left over from an Admin session, so this is a backstop, not the
        # main gate.
        if manual_discount > 0 and not self._is_admin():
            if not ask_manager_approval(self, self.conn, "sale.discount", for_staff_id=self.app.current_staff_id,
                                        details=f"discount LKR {manual_discount:,.2f}"):
                return
        if manual_discount > net_total + 1e-6:
            messagebox.showerror("Invalid discount", "Discount can't be more than the sale's total.")
            return
        discount_reason = ""
        if manual_discount > 0:
            # 3.0: the bill discount is stored on the invoice with its reason
            # (pos spreads it over the lines so returns refund the real price).
            discount_reason = simpledialog.askstring(
                "Discount reason", f"Reason for the LKR {manual_discount:,.2f} discount (kept on the invoice):",
                parent=self) or ""
            net_total = round(net_total - manual_discount, 2)

        try:
            redeem_points = int(self.loyalty_points_var.get().strip() or "0")
        except ValueError:
            messagebox.showerror("Invalid loyalty points", "Loyalty points must be a whole number.")
            return
        if redeem_points < 0:
            messagebox.showerror("Invalid loyalty points", "Loyalty points cannot be negative.")
            return
        voucher_code = self.voucher_code_var.get().strip() or None
        try:
            points_value, voucher_value = pos.quote_redemptions(
                self.conn, customer_row["id"] if customer_row else None, redeem_points, voucher_code,
                round(net_total, 2))
        except ValueError as e:
            messagebox.showerror("Points / voucher", str(e))
            return
        due_now = round(net_total - points_value - voucher_value, 2)

        payment_choice = self.payment_var.get()
        payments = None
        payment_type = payment_choice
        cash_paid = None
        if payment_choice == "split":
            payments = prompt_split_payment(self, due_now)
            if payments is None:
                return  # cashier cancelled the split-payment dialog
        elif payment_choice == "credit":
            cash_paid = 0.0

        sale_kwargs = dict(
            staff_id=staff_id, cart=cart_lines, price_tier=self.tier_var.get(),
            payment_type=payment_type, customer_name=customer_row["name"] if customer_row else "Walk-in",
            customer_id=customer_row["id"] if customer_row else None, cash_paid=cash_paid, payments=payments,
            loyalty_points_redeem=redeem_points, voucher_code=voucher_code,
            bill_discount=manual_discount, discount_reason=discount_reason,
            apply_promotions=True,
        )
        warnings = pos.price_warnings(self.conn, cart_lines, self.tier_var.get())
        if warnings and not messagebox.askyesno(
                "Price check", "\n".join(warnings[:8]) + "\n\nContinue with this sale?", parent=self):
            return
        try:
            try:
                result = pos.create_invoice(self.conn, **sale_kwargs)
            except pos.PriceRuleError as e:
                if not permissions_module.can(self.conn, staff_id, "sale.below_cost") and not ask_manager_approval(
                        self, self.conn, "sale.below_cost", for_staff_id=staff_id, details=str(e)[:200]):
                    return
                result = pos.create_invoice(self.conn, price_approved=True, **sale_kwargs)
        except pos.InsufficientStockError as e:
            messagebox.showerror("Insufficient stock", str(e))
            return
        except customers_module.CreditLimitExceededError as e:
            messagebox.showerror("Credit limit exceeded", str(e))
            return
        except ValueError as e:
            messagebox.showerror("Cannot complete sale", str(e))
            return

        self.loyalty_points_var.set("0")
        self.voucher_code_var.set("")
        display = getattr(self.app, "customer_display", None)
        if display is not None:
            try:
                display.show_change(result.cash_paid, result.balance)
            except Exception:
                self.app.customer_display = None

        # ── POST-SALE: save receipt then show cash-tendered / confirmation ──
        try:
            receipt_path = receipts_module.save_receipt(self.conn, result.invoice_id)
        except Exception:
            receipt_path = None
        if printing_module.is_configured():
            print_receipt_for(self, self.conn, result.invoice_id)
        order_id = self.__dict__.get("_order_to_close")
        if order_id:   # 3.4: this bill was a customer order - release its reservation
            try:
                from .. import stock_ext
                stock_ext.close_order(self.conn, order_id, invoice_id=result.invoice_id)
            except ValueError:
                pass
            self._order_to_close = None
        self._show_sale_complete(result, manual_discount, payment_choice, receipt_path)
        self.clear_cart()
        tree_clear(self.results_tree)
        self.customer_suggestion_box.suppress_next_change()
        self.customer_lookup_var.set("")
        self.customer_var.set("Walk-in")
        self._refresh_quick_items()

    def _show_sale_complete(self, result, manual_discount: float, payment_choice: str, receipt_path) -> None:
        """Professional post-checkout dialog.
        - For CASH: shows total, lets cashier enter amount tendered, displays
          change in large green text — updated live as they type.
        - For all other payments: a clean confirmation card with invoice#,
          total, and a 'Next Customer' button to dismiss.
        Uses a Toplevel (not messagebox) so it can be styled properly."""
        payable = result.net_total

        dialog = ctk.CTkToplevel(self)
        dialog.title("Sale Complete")
        dialog.configure(fg_color=theme.CHARCOAL_DARK)
        fit_dialog(dialog, 420, 380 if payment_choice == "cash" else 280)
        dialog.grab_set()
        dialog.resizable(False, False)

        # Header
        hdr = ctk.CTkFrame(dialog, fg_color=theme.SUCCESS_GREEN, corner_radius=0, height=52)
        hdr.pack(fill="x")
        hdr.pack_propagate(False)
        ctk.CTkLabel(hdr, text="✔  SALE COMPLETE",
                     font=ctk.CTkFont(family="Segoe UI", size=15, weight="bold"),
                     text_color="#FFFFFF").pack(expand=True)

        body = ctk.CTkFrame(dialog, fg_color=theme.CHARCOAL_MED, corner_radius=0)
        body.pack(fill="both", expand=True, padx=0, pady=0)

        # Invoice details
        info_row = ctk.CTkFrame(body, fg_color="transparent")
        info_row.pack(fill="x", padx=24, pady=(16, 0))
        ctk.CTkLabel(info_row, text=f"Invoice:  {result.invoice_no}",
                     font=ctk.CTkFont(family="Segoe UI", size=11),
                     text_color="#94A3B8").pack(side="left")
        if manual_discount > 0:
            ctk.CTkLabel(info_row, text=f"  |  Discount: LKR {manual_discount:,.2f}",
                         font=ctk.CTkFont(family="Segoe UI", size=11),
                         text_color="#94A3B8").pack(side="left")

        # Total payable (large)
        ctk.CTkLabel(body, text=f"LKR {payable:,.2f}",
                     font=ctk.CTkFont(family="Segoe UI", size=32, weight="bold"),
                     text_color=theme.SUCCESS_GREEN).pack(pady=(8, 0))
        ctk.CTkLabel(body, text=f"Payment: {payment_choice.upper()}",
                     font=ctk.CTkFont(family="Segoe UI", size=11),
                     text_color="#64748B").pack()

        if payment_choice == "cash":
            # CASH TENDERED section
            ctk.CTkFrame(body, height=1, fg_color="#334155", corner_radius=0).pack(fill="x", padx=20, pady=(12, 8))

            ctk.CTkLabel(body, text="Amount Tendered  (LKR):",
                         font=ctk.CTkFont(family="Segoe UI", size=11),
                         text_color="#94A3B8").pack(anchor="w", padx=24)

            tendered_var = tk.StringVar()
            tendered_entry = ctk.CTkEntry(body, textvariable=tendered_var,
                                          width=200, height=42, corner_radius=8,
                                          font=ctk.CTkFont(family="Segoe UI", size=18, weight="bold"),
                                          fg_color=theme.CHARCOAL_DARK, text_color=theme.TEXT_ON_DARK,
                                          border_color=theme.TEAL, border_width=2)
            tendered_entry.pack(pady=(4, 0))
            tendered_entry.focus_set()

            change_label = ctk.CTkLabel(body, text="Change:  LKR 0.00",
                                         font=ctk.CTkFont(family="Segoe UI", size=20, weight="bold"),
                                         text_color="#64748B")
            change_label.pack(pady=(10, 0))

            def _update_change(*_):
                try:
                    given = float(tendered_var.get() or "0")
                    change = given - payable
                    if change >= 0:
                        change_label.configure(
                            text=f"Change:  LKR {change:,.2f}",
                            text_color=theme.SUCCESS_GREEN)
                    else:
                        change_label.configure(
                            text=f"Short by:  LKR {abs(change):,.2f}",
                            text_color=theme.DANGER_RED)
                except ValueError:
                    change_label.configure(text="Change:  LKR 0.00", text_color="#64748B")

            tendered_var.trace_add("write", _update_change)
            tendered_entry.bind("<Return>", lambda e: dialog.destroy())

        btn_row = ctk.CTkFrame(body, fg_color="transparent")
        btn_row.pack(fill="x", padx=24, pady=(16, 20))
        styled_button(btn_row, "→  Next Customer", dialog.destroy, kind="success",
                      width=180, height=40,
                      font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold")).pack(side="right")
        if receipt_path:
            ctk.CTkLabel(btn_row, text=f"Receipt: {receipt_path.name if hasattr(receipt_path, 'name') else str(receipt_path)}",
                         font=ctk.CTkFont(family="Segoe UI", size=9),
                         text_color="#475569", wraplength=220).pack(side="left")

        dialog.wait_window()

    def hold_invoice(self):
        if not self.cart:
            messagebox.showwarning("Empty cart", "Nothing to hold.")
            return
        if not self.app.logged_in:
            messagebox.showwarning("Not logged in", "Log in from the sidebar before holding a cart.")
            return
        staff_id = self.app.current_staff_id
        customer_row = self._selected_customer_row()
        cart_lines = [pos.CartLine(product_id=c["product_id"], qty=c["qty"], discount=c.get("discount", 0.0),
                                   pack_price=c.get("pack_price"), expiry_hint=c.get("expiry_hint"),
                                   lot_hint=c.get("lot_hint"))
                      for c in self.cart]
        try:
            pos.hold_cart(self.conn, staff_id=staff_id, cart=cart_lines, price_tier=self.tier_var.get(),
                           customer_id=customer_row["id"] if customer_row else None)
        except ValueError as e:  # e.g. offline_sync.OfflineWriteBlocked - this till can't reach the Main Till
            messagebox.showwarning("Can't hold this cart right now", str(e))
            return
        messagebox.showinfo("Held", "Cart held. Use 'Resume Held' to bring it back later.")
        self.clear_cart()

    def resume_invoice(self):
        held = pos.list_held_invoices(self.conn)
        if not held:
            messagebox.showinfo("No held invoices", "There are no held invoices right now.")
            return

        dialog = ctk.CTkToplevel(self)
        dialog.title("Resume Held Invoice")
        fit_dialog(dialog, 460, 320)
        dialog.configure(fg_color=theme.BG_LIGHT)
        dialog.grab_set()

        tree = make_treeview(dialog, ["Held At", "Customer", "Note"],
                              {"Held At": 150, "Customer": 140, "Note": 140})
        tree.master_frame.pack(fill="both", expand=True, padx=12, pady=12)
        for h in held:
            tree_insert(tree, (h["held_at"], h["customer_name"], h["note"] or ""), iid=str(h["id"]))

        def do_resume():
            sel = tree.selection()
            if not sel:
                return
            held_id = int(sel[0])
            cart_lines, tier, customer_id = pos.resume_held_invoice(self.conn, held_id)
            self.tier_var.set(tier)
            if customer_id:
                crow = customers_module.get_customer(self.conn, customer_id)
                if crow:
                    self.on_show()
                    self.customer_var.set(crow["name"])
            # Re-price fresh rather than trusting the flat discount amount
            # stored when this was held - an offer may have started,
            # ended, or been switched off in the meantime, exactly like
            # _reprice_cart above.
            is_loyalty = self._current_is_loyalty()
            tier_field = {"cash": "cash_price", "credit": "credit_price", "wholesale": "wholesale_price"}[tier]
            new_cart = []
            for line in cart_lines:
                p = self.conn.execute("SELECT * FROM products WHERE id=?", (line.product_id,)).fetchone()
                if p is None:
                    continue
                unit_price = p[tier_field]
                hints = {k: getattr(line, k) for k in ("pack_price", "expiry_hint", "lot_hint")
                         if getattr(line, k) is not None}
                name = p["name_en"]
                if line.pack_price is not None:
                    unit_price = min(unit_price, line.pack_price)
                    name = f"{p['name_en']} (pack LKR {line.pack_price:,.0f})"
                discount, offer_name = offers_module.line_discount_amount(
                    self.conn, line.product_id, p["category"], line.qty, unit_price, is_loyalty)
                new_cart.append({"product_id": line.product_id, "name": name, "qty": line.qty,
                                  "unit_price": unit_price, "discount": discount, "offer_name": offer_name, **hints})
            self.cart = new_cart
            pos.delete_held_invoice(self.conn, held_id)
            self.refresh_cart()
            dialog.destroy()

        styled_button(dialog, "Resume Selected", do_resume, kind="primary").pack(pady=10)

    def open_return_dialog(self):
        dialog = ctk.CTkToplevel(self)
        dialog.title("Return / Refund")
        fit_dialog(dialog, 500, 460)
        dialog.configure(fg_color=theme.BG_LIGHT)
        dialog.grab_set()

        ctk.CTkLabel(dialog, text="Invoice No:", text_color=theme.TEXT_DARK).pack(anchor="w", padx=16, pady=(16, 0))
        inv_row = ctk.CTkFrame(dialog, fg_color="transparent")
        inv_row.pack(fill="x", padx=16)
        inv_var = tk.StringVar()
        ctk.CTkEntry(inv_row, textvariable=inv_var, width=200).pack(side="left")

        tree = make_treeview(dialog, ["Item", "Returnable Qty", "Unit Price"],
                              {"Item": 230, "Returnable Qty": 120, "Unit Price": 100})
        tree.master_frame.pack(fill="both", expand=True, padx=16, pady=10)

        state = {"invoice_id": None, "items": []}

        def load():
            inv = self.conn.execute(
                "SELECT id FROM invoices WHERE invoice_no=? AND voided=0", (inv_var.get().strip(),)
            ).fetchone()
            if not inv:
                messagebox.showerror("Not found", "No such invoice (or it was voided).")
                return
            state["invoice_id"] = inv["id"]
            state["items"] = pos.returnable_items(self.conn, inv["id"])
            tree_clear(tree)
            for it in state["items"]:
                tree_insert(tree, (it["name_en"], f"{it['returnable_qty']:.2f}", f"{it['unit_price']:.2f}"),
                            iid=str(it["invoice_item_id"]))
            if not state["items"]:
                messagebox.showinfo("Nothing left to return", "Every line on this invoice is already fully returned.")

        styled_button(inv_row, "Load Invoice", load, kind="secondary").pack(side="left", padx=8)

        qty_row = ctk.CTkFrame(dialog, fg_color="transparent")
        qty_row.pack(fill="x", padx=16, pady=6)
        ctk.CTkLabel(qty_row, text="Return qty (selected line):", text_color=theme.TEXT_DARK).pack(side="left")
        return_qty_var = tk.StringVar(value="1")
        ctk.CTkEntry(qty_row, textvariable=return_qty_var, width=80).pack(side="left", padx=8)

        reason_row = ctk.CTkFrame(dialog, fg_color="transparent")
        reason_row.pack(fill="x", padx=16, pady=4)
        ctk.CTkLabel(reason_row, text="Reason:", text_color=theme.TEXT_DARK).pack(side="left")
        reason_var = tk.StringVar()
        ctk.CTkEntry(reason_row, textvariable=reason_var, width=260).pack(side="left", padx=8)

        def do_return():
            sel = tree.selection()
            if not sel or state["invoice_id"] is None:
                messagebox.showwarning("Select a line", "Load an invoice and select a line to return.")
                return
            item_id = int(sel[0])
            item = next((it for it in state["items"] if it["invoice_item_id"] == item_id), None)
            if item is None:
                return
            try:
                qty = float(return_qty_var.get())
            except ValueError:
                messagebox.showerror("Invalid quantity", "Enter a number.")
                return
            if qty <= 0 or qty > item["returnable_qty"] + 1e-6:
                messagebox.showerror("Invalid quantity", f"Max returnable is {item['returnable_qty']:.2f}.")
                return
            if not self._is_admin() and not ask_manager_approval(
                    dialog, self.conn, "sale.return", for_staff_id=self.app.current_staff_id,
                    details=f"return on invoice {inv_var.get().strip()}"):
                return
            try:
                refund = pos.return_items(
                    self.conn, state["invoice_id"], [(item["product_id"], item["batch_id"], qty)],
                    reason=reason_var.get().strip(), staff_id=self.app.current_staff_id,
                )
            except ValueError as e:
                messagebox.showerror("Can't process this return", str(e))
                return
            note = self.conn.execute(
                "SELECT note_no FROM credit_notes WHERE invoice_id=? ORDER BY id DESC LIMIT 1", (state["invoice_id"],)
            ).fetchone()
            messagebox.showinfo("Returned", f"Refunded LKR {refund:,.2f}"
                                + (f" - credit note {note['note_no']}" if note else ""))
            load()

        styled_button(dialog, "Process Return", do_return, kind="danger").pack(pady=14)

    def open_reprint_dialog(self):
        """Re-saves and re-opens the receipt file for any past invoice by
        its invoice number - covers a first print that failed, was closed
        before Ctrl+P, or a customer asking for a copy later. Works for a
        voided invoice too - the receipt just reflects whatever the
        invoice record still says, same as build_receipt_text always did."""
        dialog = ctk.CTkToplevel(self)
        dialog.title("Reprint Receipt")
        fit_dialog(dialog, 380, 170)
        dialog.configure(fg_color=theme.BG_LIGHT)
        dialog.grab_set()

        ctk.CTkLabel(dialog, text="Invoice No:", text_color=theme.TEXT_DARK).pack(anchor="w", padx=16, pady=(16, 0))
        inv_row = ctk.CTkFrame(dialog, fg_color="transparent")
        inv_row.pack(fill="x", padx=16, pady=(0, 10))
        inv_var = tk.StringVar()
        entry = ctk.CTkEntry(inv_row, textvariable=inv_var, width=220)
        entry.pack(side="left")
        entry.focus_set()

        def do_reprint():
            inv = self.conn.execute(
                "SELECT id FROM invoices WHERE invoice_no=?", (inv_var.get().strip(),)
            ).fetchone()
            if not inv:
                messagebox.showerror("Not found", "No invoice with that number.")
                return
            print_receipt_for(dialog, self.conn, inv["id"], duplicate=True)
            messagebox.showinfo("Reprinted", "Duplicate receipt sent for printing.")
            dialog.destroy()

        entry.bind("<Return>", lambda e: do_reprint())
        styled_button(dialog, "Reprint", do_reprint, kind="primary").pack(pady=(4, 16))

    def open_void_dialog(self):
        """Fully reverses a completed sale - restores its stock and undoes
        any credit-account charge it made (pos.void_invoice does the
        actual work). Unlike Return/Refund, which can take back just some
        of an invoice's items, this cancels the whole sale outright and
        can't itself be undone - so it's Owner-only and needs a reason
        typed in, logged to the audit trail like every other Owner-only
        action in this app."""
        if not self._is_owner() and not ask_manager_approval(
                self, self.conn, "sale.void", for_staff_id=self.app.current_staff_id,
                details="open void dialog", owner_only=True):
            return

        dialog = ctk.CTkToplevel(self)
        dialog.title("Void Sale")
        fit_dialog(dialog, 440, 320)
        dialog.configure(fg_color=theme.BG_LIGHT)
        dialog.grab_set()

        ctk.CTkLabel(dialog, text="Invoice No:", text_color=theme.TEXT_DARK).pack(anchor="w", padx=16, pady=(16, 0))
        inv_row = ctk.CTkFrame(dialog, fg_color="transparent")
        inv_row.pack(fill="x", padx=16)
        inv_var = tk.StringVar()
        ctk.CTkEntry(inv_row, textvariable=inv_var, width=200).pack(side="left")

        summary_label = ctk.CTkLabel(dialog, text="", text_color=theme.TEXT_DARK, justify="left")
        summary_label.pack(anchor="w", padx=16, pady=(12, 0))

        state = {"invoice_id": None, "invoice_no": None}

        def load():
            inv = self.conn.execute(
                "SELECT * FROM invoices WHERE invoice_no=?", (inv_var.get().strip(),)
            ).fetchone()
            state["invoice_id"] = None
            if not inv:
                messagebox.showerror("Not found", "No invoice with that number.")
                summary_label.configure(text="")
                return
            if inv["voided"]:
                messagebox.showinfo("Already voided", "This invoice was already voided.")
                summary_label.configure(text="")
                return
            state["invoice_id"] = inv["id"]
            state["invoice_no"] = inv["invoice_no"]
            summary_label.configure(
                text=f"Date: {inv['datetime']}\nCustomer: {inv['customer_name']}\n"
                     f"Net total: LKR {inv['net_total']:,.2f}"
            )

        styled_button(inv_row, "Load Invoice", load, kind="secondary").pack(side="left", padx=8)

        reason_row = ctk.CTkFrame(dialog, fg_color="transparent")
        reason_row.pack(fill="x", padx=16, pady=(20, 4))
        ctk.CTkLabel(reason_row, text="Reason:", text_color=theme.TEXT_DARK).pack(side="left")
        reason_var = tk.StringVar()
        ctk.CTkEntry(reason_row, textvariable=reason_var, width=260).pack(side="left", padx=8)

        def do_void():
            if state["invoice_id"] is None:
                messagebox.showwarning("Load an invoice", "Load a valid, not-already-voided invoice first.")
                return
            if not reason_var.get().strip():
                messagebox.showwarning("Reason required", "Enter a reason for voiding this sale.")
                return
            if not messagebox.askyesno(
                "Void this sale?",
                f"This reverses invoice {state['invoice_no']} completely - its stock is restored and "
                "any credit charge it made is undone. This cannot be undone. Continue?",
            ):
                return
            pos.void_invoice(self.conn, state["invoice_id"], staff_id=self.app.current_staff_id,
                             reason=reason_var.get().strip())
            audit.record(
                self.conn, actor_staff_id=self.app.current_staff_id, action="invoice.void",
                details=f"{state['invoice_no']} - {reason_var.get().strip()}",
            )
            messagebox.showinfo("Voided", f"Invoice {state['invoice_no']} has been voided.")
            dialog.destroy()

        styled_button(dialog, "Void Sale", do_void, kind="danger").pack(pady=14)


# --------------------------------------------------------------------------- #
# Inventory
# --------------------------------------------------------------------------- #

class _AddProductCtx:
    """Bag of widgets/state shared by InventoryScreen.open_add_product_dialog
    and its _addproduct_* helper methods below - not a domain object, just
    named-attribute storage so those helpers don't each have to share a
    dozen+ separate bare local variables via closures. open_add_product_dialog
    builds one of these (assigning straight into it as each widget/var is
    created) instead of one 700+ line method holding all the dialog's
    behavior as nested functions - the widgets are still built once, in
    order, the same as before; only where the behavior *lives* has moved."""


class InventoryScreen(BaseScreen):
    """Product catalog + stock levels. Everyone can view it; adding a new
    item, receiving stock, and editing an item's details all need Admin or
    Owner (a cashier rings up sales, but shouldn't be the one deciding what
    goes in the catalog or how much stock is on hand). Removing an item
    from the catalog is Owner-only and, like staff, never actually deletes
    it - see pos.deactivate_product for why (stock_batches/invoice_items
    reference it) - it's marked inactive and its stock is zeroed instead,
    and the Owner can restore it (same button, it toggles) if it comes back
    into stock later. All of these actions are written to the Activity Log."""

    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.header("📦 Inventory & Stock Control", subtitle="Monitor stock levels, manage batches, and configure pricing tiers")

        self.hint = ctk.CTkLabel(
            self, text="", font=ctk.CTkFont(size=12), text_color=theme.TEXT_MUTED, wraplength=760, justify="left",
        )
        self.hint.pack(anchor="w", padx=12, pady=(0, 8))

        btn_row = ctk.CTkFrame(self, fg_color="transparent")
        btn_row.pack(fill="x", padx=12)
        styled_button(btn_row, "Refresh", self.refresh, kind="secondary").pack(side="left")
        styled_button(btn_row, "Export CSV", self.export, kind="secondary").pack(side="left", padx=8)
        self.import_btn = styled_button(
            btn_row, "Import Item List (CSV)", self.open_import_dialog, kind="secondary",
        )
        self.import_btn.pack(side="left", padx=8)
        # "Add / Scan Item" alone now covers what used to be two separate
        # buttons - it already told a brand-new barcode apart from an
        # existing one automatically; the "Don't have the barcode? Pick
        # from list" link (see open_add_product_dialog) covers the one
        # thing the old standalone "Receive Stock (GRN)" button could do
        # that this couldn't - restocking a product without scanning/typing
        # its code - so that separate button/dialog was retired rather than
        # kept as a second, overlapping way to do the same thing.
        self.add_btn = styled_button(btn_row, "Add / Scan Item", self.open_add_product_dialog, kind="primary")
        self.add_btn.pack(side="left", padx=8)
        self.edit_btn = styled_button(btn_row, "Edit Item", self.open_edit_product_dialog, kind="secondary")
        self.edit_btn.pack(side="left", padx=8)
        self.remove_btn = styled_button(btn_row, "Remove / Restore Item", self.toggle_product_active, kind="danger")
        self.remove_btn.pack(side="left", padx=8)
        self.stock_take_btn = styled_button(
            btn_row, "Stock Take", self.open_stock_take_dialog, kind="secondary",
        )
        self.stock_take_btn.pack(side="left", padx=8)

        btn_row2 = ctk.CTkFrame(self, fg_color="transparent")
        btn_row2.pack(fill="x", padx=12, pady=(6, 0))
        styled_button(btn_row2, "Receive Delivery (GRN)", lambda: open_delivery_dialog(self),
                      kind="primary").pack(side="left")
        styled_button(btn_row2, "Write Off / Correct Stock", self._open_write_off_for_selected,
                      kind="danger").pack(side="left", padx=8)
        styled_button(btn_row2, "Extra Barcodes", self._open_barcodes_for_selected,
                      kind="secondary").pack(side="left", padx=8)
        # 3.2: expired stock still in the shop -> remove from shelf
        styled_button(btn_row2, "Expired Stock", lambda: open_expired_stock_dialog(self),
                      kind="danger").pack(side="left", padx=8)
        styled_button(btn_row2, "Shelf-life Defaults", lambda: open_shelf_life_defaults_dialog(self),
                      kind="secondary").pack(side="left", padx=8)
        # 3.3: customers pick from the back / old and new prices side by side
        styled_button(btn_row2, "Shelf Check", lambda: open_shelf_check_dialog(self),
                      kind="primary").pack(side="left", padx=8)
        # 3.4 (gui/screens_ext.py)
        btn_row3 = ctk.CTkFrame(self, fg_color="transparent")
        btn_row3.pack(fill="x", padx=12, pady=(6, 0))
        from . import screens_ext
        for label, fn in (("Store Room / Transfers", screens_ext.open_locations_dialog),
                          ("Customer Orders", screens_ext.open_orders_dialog),
                          ("Consignment", screens_ext.open_consignment_dialog)):
            styled_button(btn_row3, label, lambda f=fn: f(self), kind="secondary").pack(side="left", padx=(0, 8))

        btn_row3 = ctk.CTkFrame(self, fg_color="transparent")
        btn_row3.pack(fill="x", padx=12, pady=(6, 0))
        for label, cmd in (("Bulk Price Update", lambda: open_bulk_price_dialog(self)),
                           ("Price History", self._show_price_history),
                           ("Pack Units / Case Barcodes", self._open_units_for_selected),
                           ("Stock Levels & Min Price", self._open_levels_for_selected),
                           ("Brand / Sub-category", self._open_brand_for_selected),
                           ("Import Excel / CSV", lambda: open_import_dialog(self)),
                           ("Adjustment Requests", lambda: open_adjustment_requests(self)),
                           ("Turnover & Ageing", lambda: open_turnover_report(self)),
                           ("Print Labels", lambda: open_labels_dialog(self))):
            styled_button(btn_row3, label, cmd, kind="secondary").pack(side="left", padx=(0, 6))

        tree_frame = ctk.CTkFrame(self, fg_color="transparent")
        tree_frame.pack(fill="both", expand=True, padx=12, pady=10)
        self.tree = make_treeview(
            tree_frame, ["Code", "Name", "Category", "On Hand", "Reorder Level", "Status"],
            {"Code": 90, "Name": 260, "Category": 150, "On Hand": 90, "Reorder Level": 100, "Status": 100},
        )
        self.tree.master_frame.pack(fill="both", expand=True)

    def on_show(self):
        self.refresh()

    def _current_role(self) -> str | None:
        if not self.app.logged_in:
            return None
        row = self.conn.execute(
            "SELECT role FROM staff WHERE id=?", (self.app.current_staff_id,)
        ).fetchone()
        return row["role"] if row else None

    def _is_admin(self) -> bool:
        """True when the logged-in person may use this screen's manager buttons
        (SCREEN_PRIVILEGE["inventory"] in permissions.py - the Owner can change who has it)."""
        return self.app.logged_in and permissions_module.can(
            self.conn, self.app.current_staff_id, permissions_module.SCREEN_PRIVILEGE["inventory"])

    def _is_owner(self) -> bool:
        return self._current_role() == "owner"

    def _actor_label(self) -> str:
        row = self.conn.execute(
            "SELECT name, role FROM staff WHERE id=?", (self.app.current_staff_id,)
        ).fetchone()
        return f"{row['role'].capitalize()} {row['name']}" if row else "Someone"

    def refresh(self):
        is_admin = self._is_admin()
        is_owner = self._is_owner()
        self.hint.configure(
            text="Logged in as " + ("Owner" if is_owner else "Admin")
            + " - you can add/receive items and edit their details below; "
            + ("you can also remove or restore an item." if is_owner else "removing/restoring one is Owner-only.")
            if is_admin else
            "Only Admin/Owner can add items, receive stock, or edit an item's details "
            "(Owner-only to remove/restore one) - log in from the sidebar first. Anyone can view stock levels."
        )
        self.add_btn.configure(state="normal" if is_admin else "disabled")
        self.edit_btn.configure(state="normal" if is_admin else "disabled")
        self.remove_btn.configure(state="normal" if is_owner else "disabled")
        self.import_btn.configure(state="normal" if is_admin else "disabled")
        self.stock_take_btn.configure(state="normal" if is_admin else "disabled")

        raw = self.conn.execute(
            """SELECT p.id, p.code, p.name_en, p.category, p.reorder_level, p.active,
                      p.price_verified, COALESCE(SUM(b.qty_remaining),0) on_hand
               FROM products p LEFT JOIN stock_batches b ON b.product_id = p.id
               GROUP BY p.id ORDER BY p.active DESC, p.category, p.name_en"""
        ).fetchall()
        self._rows = []
        tree_clear(self.tree)
        for r in raw:
            if not r["active"]:
                status, tag = "REMOVED", "inactive"
            elif not r["price_verified"]:
                # Set by a bulk item-list import (see import_products.py) when no
                # real sale gave us this item's actual price - flagged ahead of a
                # plain low-stock warning so it gets checked before it's sold.
                status, tag = "CHECK PRICE", "needs_price"
            elif r["on_hand"] < r["reorder_level"]:
                status, tag = "LOW STOCK", "low"
            else:
                status, tag = "OK", None
            self._rows.append(dict(r) | {"status": status})
            tree_insert(self.tree, (r["code"], r["name_en"], r["category"], f"{r['on_hand']:.0f}",
                                     r["reorder_level"], status), tag=tag, iid=str(r["id"]))

    def export(self):
        path = reports.export_csv(self._rows, db_module.ensure_output_dir() / "inventory_stock_summary.csv") \
            if hasattr(self, "_rows") else None
        if path:
            messagebox.showinfo("Exported", f"Saved to {path}")

    def open_import_dialog(self):
        """Bulk-load a real item-list CSV (code, name, category, prices - see
        import_products.py's own docstring for the exact shape) into the
        products table. Meant for the shop's own real item list - built once
        from a real POS export via scripts/build_real_catalog.py and shipped
        at smartgrocer/data/real_catalog.csv, or a newer CSV built the same
        way later. Safe to run more than once: an item already in the
        catalog (matched by its code) gets its details refreshed rather than
        being duplicated, and nothing about stock already received or past
        sales is touched."""
        if not self._is_admin():
            messagebox.showwarning("Admin required", "Log in as Admin or Owner (sidebar) to import items.")
            return
        default_dir = str(import_products.DEFAULT_CSV_PATH.parent)
        path = filedialog.askopenfilename(
            title="Choose an item-list CSV to import",
            initialdir=default_dir,
            filetypes=[("CSV files", "*.csv"), ("All files", "*.*")],
        )
        if not path:
            return
        if not messagebox.askyesno(
            "Import item list",
            "This will add any new item codes in that file to your catalog, and "
            "update the name/category/price of any item you already have (its "
            "stock on hand and sales history are not touched). Continue?",
        ):
            return

        def work():
            # run_in_background() runs this on a background thread - sqlite3
            # connections can't be shared across threads, so this opens its
            # own connection (see run_in_background's docstring) instead of
            # reusing self.conn, which would raise "SQLite objects created
            # in a thread can only be used in that same thread" every time.
            conn = db_module.get_conn(self.app.db_path)
            try:
                return import_products.import_from_csv(conn, path)
            finally:
                conn.close()

        def done(summary: dict):
            self.refresh()
            msg = f"Added {summary['inserted']} new item(s), updated {summary['updated']}."
            if summary["needs_price_review"]:
                msg += (
                    "\n\n" + str(summary["needs_price_review"]) + " item(s) had no real "
                    "price on record, so a placeholder price was used - look for "
                    "'CHECK PRICE' in the list below and fix the price (Edit Item) "
                    "before selling them."
                )
            if summary["skipped"]:
                msg += "\n\n" + str(summary["skipped"]) + " row(s) in the file were skipped (bad data)."
            messagebox.showinfo("Import finished", msg)

        def on_error(exc: Exception):
            messagebox.showerror("Import failed", str(exc))

        run_in_background(self, work, done, on_error)

    def _selected_product_id_or_warn(self):
        sel = self.tree.selection()
        if not sel:
            messagebox.showwarning("No item selected", "Select an item in the list first.")
            return None
        return int(sel[0])

    def _show_price_history(self):
        pid = self._selected_product_id_or_warn()
        if pid is None:
            return
        p = self.conn.execute("SELECT name_en FROM products WHERE id=?", (pid,)).fetchone()
        rows = catalog_ext.price_history(self.conn, pid)
        lines = [p["name_en"], "-" * 60] + [
            f"{r['changed_at'][:16]}  {r['field']:<16}{(r['old_value'] or 0):>10,.2f} -> {(r['new_value'] or 0):>10,.2f}"
            f"  {r['reason'] or ''}" for r in rows] or ["No price changes yet."]
        show_text_report(self, "Price history", "\n".join(lines))

    def _open_units_for_selected(self):
        pid = self._selected_product_id_or_warn()
        if pid is None or not self._is_admin():
            return
        units = catalog_ext.list_units(self.conn, pid)
        current = "\n".join(f"  {u['unit_name']}: {u['factor']:g} each, barcode {u['barcode'] or '-'}" for u in units)
        raw = simpledialog.askstring(
            "Pack units", (f"Current packs:\n{current}\n\n" if units else "") +
            "Add a pack as: name, how many items, barcode\n(e.g. case, 12, 4791234567890)", parent=self)
        if not raw:
            return
        try:
            name, factor, *barcode = [x.strip() for x in raw.split(",")]
            catalog_ext.add_unit(self.conn, pid, name, float(factor), barcode[0] if barcode else None)
        except ValueError as e:
            messagebox.showerror("Not saved", str(e) or "Use: name, number, barcode", parent=self)

    def _open_levels_for_selected(self):
        pid = self._selected_product_id_or_warn()
        if pid is None or not self._is_admin():
            return
        p = self.conn.execute("SELECT * FROM products WHERE id=?", (pid,)).fetchone()
        raw = simpledialog.askstring(
            "Stock levels", "Reorder level, maximum stock, minimum selling price (comma separated):",
            initialvalue=f"{p['reorder_level']}, {p['max_stock']:g}, {p['min_price']:g}", parent=self)
        if not raw:
            return
        try:
            r, mx, mn = [float(x) for x in raw.split(",")]
            catalog_ext.set_stock_levels(self.conn, pid, reorder_level=int(r), max_stock=mx, min_price=mn)
        except ValueError as e:
            messagebox.showerror("Not saved", str(e) or "Enter three numbers.", parent=self)
            return
        self.refresh()

    def _open_brand_for_selected(self):
        pid = self._selected_product_id_or_warn()
        if pid is None or not self._is_admin():
            return
        raw = simpledialog.askstring("Brand / sub-category", "Brand, sub-category (either may be blank):",
                                     parent=self)
        if raw is None:
            return
        brand, _, sub = raw.partition(",")
        try:
            catalog_ext.set_brand(self.conn, pid, brand.strip() or None)
            catalog_ext.set_subcategory(self.conn, pid, sub.strip() or None)
        except ValueError as e:
            messagebox.showerror("Not saved", str(e), parent=self)

    def _open_write_off_for_selected(self):
        if not self.app.logged_in:
            messagebox.showwarning("Not logged in", "Log in first.")
            return
        product_id = self._selected_product_id_or_warn()
        if product_id is not None:
            open_write_off_dialog(self, product_id)

    def _open_barcodes_for_selected(self):
        if not self._is_admin():
            messagebox.showwarning("Admin required", "Log in as Admin or Owner to change barcodes.")
            return
        product_id = self._selected_product_id_or_warn()
        if product_id is not None:
            open_barcodes_dialog(self, product_id)

    def open_edit_product_dialog(self):
        if not self._is_admin():
            messagebox.showwarning("Admin required", "Log in as Admin or Owner (sidebar) to edit an item.")
            return
        sel = self.tree.selection()
        if not sel:
            messagebox.showwarning("No item selected", "Select an item in the list first.")
            return
        product_id = int(sel[0])
        product = self.conn.execute("SELECT * FROM products WHERE id=?", (product_id,)).fetchone()
        if product is None:
            return

        dialog = ctk.CTkToplevel(self)
        dialog.title(f"Edit Item - {product['code']}")
        fit_dialog(dialog, 420, 620)
        dialog.configure(fg_color=theme.BG_LIGHT)
        dialog.grab_set()

        scroll = ctk.CTkScrollableFrame(dialog, fg_color="transparent")
        scroll.pack(fill="both", expand=True, padx=4, pady=4)

        ctk.CTkLabel(
            scroll, text=f"Barcode/code: {product['code']} (can't be changed here)",
            font=ctk.CTkFont(size=11), text_color=theme.TEXT_MUTED,
        ).pack(anchor="w", padx=12, pady=(12, 6))

        def field(label, value):
            ctk.CTkLabel(scroll, text=label).pack(anchor="w", padx=12, pady=(8, 0))
            var = tk.StringVar(value=str(value))
            ctk.CTkEntry(scroll, textvariable=var, width=360).pack(padx=12)
            return var

        name_var = field("Name:", product["name_en"])
        name_si_var = field("Name (Sinhala, optional):", product["name_si"] or "")
        category_var = field("Category:", product["category"])
        unit_var = field("Unit:", product["unit"])
        cost_var = field("Cost price:", product["cost_price"])
        cash_var = field("Cash price:", product["cash_price"])
        credit_var = field("Credit price:", product["credit_price"])
        wholesale_var = field("Wholesale price:", product["wholesale_price"])
        pack_var = field("Pack size:", product["pack_size"])
        reorder_var = field("Reorder level:", product["reorder_level"])
        shelf_var = field("Shelf life in days (blank = not set; used when a delivery has no expiry date):",
                          product["shelf_life_days"] or "")

        flags_row = ctk.CTkFrame(scroll, fg_color="transparent")
        flags_row.pack(anchor="w", padx=12, pady=(12, 0))
        perishable_var = tk.BooleanVar(value=bool(product["is_perishable"]))
        staple_var = tk.BooleanVar(value=bool(product["is_staple"]))
        child_var = tk.BooleanVar(value=bool(product["child_target"]))
        ctk.CTkCheckBox(flags_row, text="Perishable", variable=perishable_var).pack(side="left")
        ctk.CTkCheckBox(flags_row, text="Staple item", variable=staple_var).pack(side="left", padx=12)
        ctk.CTkCheckBox(flags_row, text="Child-target item", variable=child_var).pack(side="left")

        def save():
            try:
                pos.update_product(
                    self.conn, product_id,
                    name_en=name_var.get(), name_si=name_si_var.get(), category=category_var.get(),
                    unit=unit_var.get(), cost_price=float(cost_var.get()), cash_price=float(cash_var.get()),
                    credit_price=float(credit_var.get()), wholesale_price=float(wholesale_var.get()),
                    pack_size=int(float(pack_var.get())), reorder_level=int(float(reorder_var.get())),
                    is_perishable=perishable_var.get(), is_staple=staple_var.get(), child_target=child_var.get(),
                )
                shelf = shelf_var.get().strip()
                expiry_module.set_shelf_life(self.conn, product_id, int(float(shelf)) if shelf else None)
            except ValueError as e:
                messagebox.showerror("Cannot save", str(e))
                return
            # 3.3: a price rise while old packs (with the old printed price) are still in the shop
            try:
                old_price = float(product["cash_price"])
                new_price = float(self.conn.execute("SELECT cash_price FROM products WHERE id=?",
                                                    (product_id,)).fetchone()[0])
                unmarked = self.conn.execute(
                    "SELECT COALESCE(SUM(qty_remaining),0) FROM stock_batches WHERE product_id=? AND qty_remaining>0 "
                    "AND marked_price IS NULL", (product_id,)).fetchone()[0]
                if new_price > old_price + 0.005 and unmarked > 0 and messagebox.askyesno(
                        "Old packs in the shop", (
                            f"{unmarked:g} unit(s) are already in the shop. Do their packs show the OLD price "
                            f"LKR {old_price:,.2f} printed on them?\n\nYes = keep selling those at LKR {old_price:,.2f} "
                            f"until they are sold (the new price applies to new stock).\nNo = LKR {new_price:,.2f} "
                            "for everything (e.g. loose items with no printed price).")):
                    pos.keep_old_price_for_stock(self.conn, product_id, old_price)
            except Exception:  # noqa: BLE001 - the product itself is already saved
                pass
            audit.record(
                self.conn, actor_staff_id=self.app.current_staff_id, action="product.edit",
                details=f"{product['code']} - {name_var.get().strip()}",
            )
            dialog.destroy()
            self.refresh()

        dialog.bind("<Return>", lambda e: save())
        # On `dialog`, not `scroll` - so Save is always visible without
        # having to scroll all the way down through a long form to reach it.
        styled_button(dialog, "Save", save, kind="primary", width=140).pack(pady=18)

    def toggle_product_active(self):
        if not self._is_owner():
            messagebox.showwarning("Owner required", "Only the Owner can remove or restore an item (sidebar login).")
            return
        sel = self.tree.selection()
        if not sel:
            messagebox.showwarning("No item selected", "Select an item in the list first.")
            return
        product_id = int(sel[0])
        product = self.conn.execute("SELECT * FROM products WHERE id=?", (product_id,)).fetchone()
        if product is None:
            return

        if product["active"]:
            if not messagebox.askyesno(
                "Remove item?",
                f"Remove \"{product['name_en']}\" from the catalog? Its stock on hand will be set to 0 - "
                "past sales/GRN history for it is kept, and you can restore it later from here.",
            ):
                return
            pos.deactivate_product(self.conn, product_id)
            audit.record(
                self.conn, actor_staff_id=self.app.current_staff_id, action="product.deactivate",
                details=f"{product['code']} - {product['name_en']}",
            )
        else:
            pos.reactivate_product(self.conn, product_id)
            audit.record(
                self.conn, actor_staff_id=self.app.current_staff_id, action="product.reactivate",
                details=f"{product['code']} - {product['name_en']}",
            )
        self.refresh()

    def _add_supplier_on_the_fly(self, parent_dialog, suppliers_list: list, supplier_names: list,
                                  dropdown, var: tk.StringVar) -> None:
        """A small "New Supplier" popup usable from inside another dialog
        (Receive Stock / Add / Scan Item) - the point is a delivery from a
        supplier that isn't registered yet shouldn't force abandoning
        whatever's already been typed on this item just to go add it on
        the Suppliers screen first. Mutates suppliers_list/supplier_names
        IN PLACE (append, not reassignment) so the caller's own closures
        over those same list objects see the new supplier immediately,
        and refreshes the dropdown + selects the new supplier."""
        popup = ctk.CTkToplevel(parent_dialog)
        popup.title("New Supplier")
        fit_dialog(popup, 340, 280)
        popup.configure(fg_color=theme.BG_LIGHT)
        popup.grab_set()

        ctk.CTkLabel(popup, text="Supplier name:").pack(anchor="w", padx=16, pady=(16, 0))
        name_var = tk.StringVar()
        name_entry = ctk.CTkEntry(popup, textvariable=name_var)
        name_entry.pack(fill="x", padx=16)

        ctk.CTkLabel(popup, text="Phone (optional):").pack(anchor="w", padx=16, pady=(10, 0))
        phone_var = tk.StringVar()
        ctk.CTkEntry(popup, textvariable=phone_var).pack(fill="x", padx=16)

        def save_supplier():
            name = name_var.get().strip()
            if not name:
                messagebox.showerror("Invalid input", "Supplier name cannot be blank.")
                return
            if any(s["name"] == name for s in suppliers_list):
                messagebox.showerror("Invalid input", f"A supplier named '{name}' already exists.")
                return
            new_id = suppliers_module.add_supplier(self.conn, name, phone_var.get())
            suppliers_list.append({"id": new_id, "name": name, "phone": phone_var.get().strip(),
                                    "address": "", "active": 1})
            supplier_names.append(name)
            dropdown.configure(values=supplier_names)
            var.set(name)
            popup.destroy()

        popup.bind("<Return>", lambda e: save_supplier())
        styled_button(popup, "Add Supplier", save_supplier, kind="primary", width=140).pack(pady=18)
        popup.after(150, name_entry.focus_set)

    def open_add_product_dialog(self):
        """One entry point for "put an item into the store" - covers
        everything the old separate "Add / Scan Item" and "Receive Stock
        (GRN)" buttons used to split between them, since both really just
        meant "stock came in, record it":

        - Scan/type a code that's NOT in the catalog yet -> this is a
          brand-new product, so the full details form appears (name,
          category, prices, etc.) to register it for the first time.
        - Scan/type a code that IS already in the catalog -> there's
          nothing to ask except how much came in, so it shows the
          existing product's name/category/current stock and asks for
          the quantity.
        - Don't have a barcode handy at all (e.g. going off a supplier's
          paper invoice, not scanning each item)? "Don't have the
          barcode? Pick from list" opens a searchable list of every
          product already in the catalog and fills the code field for
          you, landing on exactly the same existing-product path above -
          this is what the standalone GRN dialog used to be for.

        Supplier and Payment (Cash/Cheque/Not paid yet) sit above both of
        those paths, not inside either one - a whole bulk-add session is
        normally one delivery from one supplier, paid one way, whether
        the items in it are restocks or brand-new products, so picking
        both once for "the first item" carries forward automatically for
        every item after it (a successful Save keeps them as they were;
        only the explicit Clear button resets them) instead of asking
        again for every single line.

        The barcode field itself can still be filled by typing on the
        keyboard, by a USB/Bluetooth barcode scanner (it just types the
        digits into whichever field has focus, so the field is
        auto-focused for that), or by scanning it with a phone via the
        same phone-scanner feature used at the till - and as it's typed
        or scanned, a live dropdown suggests matching products by code,
        so you can stop partway through and click the right one instead
        of finishing the whole code. Picking a suggestion, or pressing
        Enter after the code (typed or scanned) is complete, both land on
        the same result - see _addproduct_use_code.

        This method's job is just to BUILD the dialog's widgets, in order,
        into a shared `ctx` (_AddProductCtx) - the actual behavior (what
        happens on a scan, a save, a reset, etc.) lives in the
        `_addproduct_*` methods right after this one, each taking `ctx` so
        they can all reach the same widgets/state without needing a
        dozen+ separate parameters."""
        if not self._is_admin():
            messagebox.showwarning("Admin required", "Log in as Admin or Owner (sidebar) to add an item.")
            return
        ctx = _AddProductCtx()
        ctx.dialog = ctk.CTkToplevel(self)
        ctx.dialog.title("Add / Scan Item")
        fit_dialog(ctx.dialog, 440, 820)  # a bit taller - Payment now always shows, not just for a restock
        ctx.dialog.configure(fg_color=theme.BG_LIGHT)
        ctx.dialog.grab_set()

        # Holds the function _open_phone_capture_dialog hands back once the
        # phone is linked in continuous mode (see the "Scan with Phone"
        # button below) - calling it hands the till's phone-scanner
        # connection back to whatever was using it before and closes that
        # small popup if it's still open. Needs calling from HERE too (not
        # just that popup's own Done button) so that closing THIS whole
        # dialog while the phone is still linked can't leave a scan
        # arriving later trying to act on fields that no longer exist.
        ctx.phone_scan_restore = {"fn": None}

        ctx.dialog.protocol("WM_DELETE_WINDOW", lambda: self._addproduct_close_dialog(ctx))

        ctx.body = ctk.CTkScrollableFrame(ctx.dialog, fg_color="transparent")
        ctx.body.pack(fill="both", expand=True)

        ctx.session_count = {"n": 0}
        ctx.session_label = ctk.CTkLabel(
            ctx.body, text="", text_color=theme.SUCCESS_GREEN, font=ctk.CTkFont(size=12, weight="bold"),
        )
        ctx.session_label.pack(anchor="w", padx=16, pady=(10, 0))

        def field(parent, label, initial=""):
            ctk.CTkLabel(parent, text=label).pack(anchor="w", padx=16, pady=(10, 0))
            var = tk.StringVar(value=initial)
            entry = ctk.CTkEntry(parent, textvariable=var)
            entry.pack(fill="x", padx=16)
            return var, entry

        ctk.CTkLabel(ctx.body, text="Barcode / Code:").pack(anchor="w", padx=16, pady=(12, 0))
        code_row = ctk.CTkFrame(ctx.body, fg_color="transparent")
        code_row.pack(fill="x", padx=16)
        ctx.code_var = tk.StringVar()
        ctx.code_entry = ctk.CTkEntry(code_row, textvariable=ctx.code_var)
        ctx.code_entry.pack(side="left", fill="x", expand=True)

        # Live suggestions as this box is typed/scanned into - matches by
        # CODE PREFIX only (not name; see search_products_by_code's own
        # docstring for why a barcode box keeps that distinction), same
        # widget/behavior already proven on the POS screen's own barcode
        # box. A USB/Bluetooth scanner "types" the whole code far faster
        # than this can react to each character, so this is debounced
        # (SuggestionBox handles that) - either way, pressing Enter after
        # a full code (typed or scanned) is untouched by this and still
        # proceeds immediately via check_code below, exactly as before.
        ctx.code_suggestions = SuggestionBox(
            ctx.code_entry, ctx.code_var,
            fetch_fn=lambda q: [(f"{p['code']} — {p['name_en']}", p) for p in pos.search_products_by_code(self.conn, q)],
            on_select=lambda product: self._addproduct_use_code(ctx, product["code"]),
        )

        styled_button(
            code_row, "Scan with Phone", lambda: self._addproduct_start_phone_scan(ctx),
            kind="secondary", width=130,
        ).pack(side="left", padx=(8, 0))

        styled_button(
            ctx.body, "Don't have the barcode? Pick from list",
            lambda: self._addproduct_pick_from_list(ctx), kind="secondary",
        ).pack(anchor="w", padx=16, pady=(4, 0))

        ctx.status_label = ctk.CTkLabel(
            ctx.body, text="Type, scan with a USB/Bluetooth scanner, tap \"Scan with Phone\", or pick "
                           "from the list above - a suggestion list appears as you go, but nothing "
                           "happens until you press Enter or click a suggestion.",
            text_color=theme.TEXT_MUTED, font=ctk.CTkFont(size=11), wraplength=380, justify="left",
        )
        ctx.status_label.pack(anchor="w", padx=16, pady=(6, 6))

        # Supplier - shared by both paths below, since either one creates a
        # stock batch (an opening batch for a brand-new product, a restock
        # batch for one that already exists) that can record who it came
        # from - what the standalone "Receive Stock (GRN)" dialog used to
        # be a separate button for. Optional either way - "(none)" if
        # you'd rather skip it.
        ctx.suppliers_list = suppliers_module.list_suppliers(self.conn)
        ctx.supplier_names = ["(none)"] + [s["name"] for s in ctx.suppliers_list]
        ctk.CTkLabel(ctx.body, text="Supplier (optional):").pack(anchor="w", padx=16, pady=(0, 0))
        supplier_row = ctk.CTkFrame(ctx.body, fg_color="transparent")
        supplier_row.pack(fill="x", padx=16, pady=(0, 6))
        ctx.supplier_var = tk.StringVar(value=ctx.supplier_names[0])
        supplier_dropdown = SearchableDropdown(
            supplier_row, values=ctx.supplier_names, variable=ctx.supplier_var, width=290, label="Supplier")
        supplier_dropdown.pack(side="left")
        styled_button(
            supplier_row, "+ New", lambda: self._add_supplier_on_the_fly(
                ctx.dialog, ctx.suppliers_list, ctx.supplier_names, supplier_dropdown, ctx.supplier_var),
            kind="secondary", width=80,
        ).pack(side="left", padx=(8, 0))

        # Payment - shared by both paths below, same as Supplier just
        # above, and for the same reason: a whole delivery/session of
        # items usually comes in paid the SAME way (all cash, or one
        # cheque/credit arrangement covering the lot), whether some of
        # those items are restocks of things already in the catalog or
        # brand-new products being registered for the first time. Not
        # every delivery is paid cash on the spot: sometimes it's a
        # cheque (handed over now, but the money only actually leaves the
        # bank once it clears - worth a reminder of the date/amount),
        # sometimes the stock is taken on credit and only settled later,
        # e.g. once it's been sold. What the standalone "Receive Stock
        # (GRN)" dialog's own Payment section used to cover, and now also
        # applies to a brand-new product's opening stock, which used to
        # have no way to record any of this at all.
        ctk.CTkLabel(ctx.body, text="Payment:").pack(anchor="w", padx=16, pady=(6, 0))
        ctx.payment_var = tk.StringVar(value="Cash")
        ctx.cheque_fields = ctk.CTkFrame(ctx.body, fg_color="transparent")
        ctx.cheque_number_var = tk.StringVar()
        ctx.cheque_date_var = tk.StringVar()

        ctk.CTkOptionMenu(
            ctx.body, values=["Cash", "Cheque", "Not paid yet (credit)"],
            variable=ctx.payment_var, command=lambda *_a: self._addproduct_on_payment_changed(ctx),
        ).pack(fill="x", padx=16)
        ctk.CTkLabel(ctx.cheque_fields, text="Cheque number:").pack(anchor="w", pady=(6, 0))
        ctk.CTkEntry(ctx.cheque_fields, textvariable=ctx.cheque_number_var).pack(fill="x")
        ctk.CTkLabel(ctx.cheque_fields, text="Cheque date (YYYY-MM-DD):").pack(anchor="w", pady=(6, 0))
        ctk.CTkEntry(ctx.cheque_fields, textvariable=ctx.cheque_date_var).pack(fill="x")

        # --- Existing-product path: just ask how much stock came in. ---
        ctx.existing_frame = ctk.CTkFrame(ctx.body, fg_color="transparent")
        ctx.existing_info = ctk.CTkLabel(ctx.existing_frame, text="", text_color=theme.NAVY_DARK,
                                          font=ctk.CTkFont(size=13, weight="bold"), wraplength=380, justify="left")
        ctx.existing_info.pack(anchor="w", padx=16, pady=(4, 8))
        ctx.qty_received_var, _ = field(ctx.existing_frame, "Quantity received:", "10")
        ctx.existing_cost_var, _ = field(ctx.existing_frame, "Cost price (per unit, blank = use last cost):")
        ctx.existing_expiry_var, _ = field(ctx.existing_frame, "Expiry date (YYYY-MM-DD) - or scan the QR code:")
        # 3.2: when the pack shows no expiry, a manufacture date or a period
        # can be given instead (expiry.py decides the date and records how).
        ctx.existing_mfg_var, _ = field(ctx.existing_frame, "Manufacture date (YYYY-MM-DD, optional):")
        ctk.CTkLabel(ctx.existing_frame, text="No date on the pack? Keeps for about:").pack(anchor="w", padx=16, pady=(10, 0))
        ctx.existing_period_var = tk.StringVar(value="(no period)")
        ctk.CTkOptionMenu(ctx.existing_frame, values=["(no period)", *expiry_module.PERIODS],
                          variable=ctx.existing_period_var).pack(fill="x", padx=16)
        ctx.existing_lot_var = tk.StringVar()
        # 3.3: the price printed on these packs (MRP) - the till never charges more
        ctx.existing_marked_var, _ = field(ctx.existing_frame, "Price printed on the packs (MRP, optional):")
        ctx.raise_price_var = tk.BooleanVar(value=True)
        ctk.CTkCheckBox(ctx.existing_frame, variable=ctx.raise_price_var,
                        text="If this printed price is HIGHER than the shelf price, make it the new shelf price\n"
                             "(packs already in the shop keep selling at their old price)").pack(anchor="w", padx=16, pady=(6, 0))

        # --- New-product path: the full catalog-entry form. ---
        ctx.new_frame = ctk.CTkFrame(ctx.body, fg_color="transparent")
        ctx.name_en_var, _ = field(ctx.new_frame, "Product name (English):")
        ctx.name_si_var, _ = field(ctx.new_frame, "Product name (Sinhala, optional):")
        ctx.category_var, _ = field(ctx.new_frame, "Category:")
        ctx.unit_var, _ = field(ctx.new_frame, "Unit (e.g. pcs, kg, g, L):", "pcs")
        ctx.cost_var, _ = field(ctx.new_frame, "Cost price (what you pay):")
        ctx.cash_var, _ = field(ctx.new_frame, "Cash selling price:")
        ctx.credit_var, _ = field(ctx.new_frame, "Credit selling price (blank = same as cash):")
        ctx.wholesale_var, _ = field(ctx.new_frame, "Wholesale price (blank = same as cost):")
        ctx.pack_size_var, _ = field(ctx.new_frame, "Pack size (units per pack):", "1")
        ctx.reorder_var, _ = field(ctx.new_frame, "Reorder level (low-stock alert threshold):", "10")
        ctx.initial_qty_var, _ = field(ctx.new_frame, "Opening stock quantity (optional):", "0")
        ctx.expiry_var, _ = field(ctx.new_frame, "Expiry date (YYYY-MM-DD, optional - needed for perishables):")
        ctx.mfg_var, _ = field(ctx.new_frame, "Manufacture date (YYYY-MM-DD, optional):")
        ctx.shelf_life_var, _ = field(ctx.new_frame, "Shelf life in days (optional - e.g. 7 for milk, 365 for rice):")
        ctk.CTkLabel(ctx.new_frame, text="No date on the pack? Keeps for about:").pack(anchor="w", padx=16, pady=(10, 0))
        ctx.period_var = tk.StringVar(value="(no period)")
        ctk.CTkOptionMenu(ctx.new_frame, values=["(no period)", *expiry_module.PERIODS],
                          variable=ctx.period_var).pack(fill="x", padx=16)
        ctx.lot_var = tk.StringVar()
        ctx.marked_var, _ = field(ctx.new_frame, "Price printed on the packs (MRP, optional):")
        flags_row = ctk.CTkFrame(ctx.new_frame, fg_color="transparent")
        flags_row.pack(fill="x", padx=16, pady=(14, 0))
        ctx.perishable_var = tk.BooleanVar(value=False)
        ctx.staple_var = tk.BooleanVar(value=False)
        ctx.child_var = tk.BooleanVar(value=False)
        ctk.CTkCheckBox(flags_row, text="Perishable", variable=ctx.perishable_var).pack(side="left")
        ctk.CTkCheckBox(flags_row, text="Staple item", variable=ctx.staple_var).pack(side="left", padx=12)
        ctk.CTkCheckBox(flags_row, text="Child-target item", variable=ctx.child_var).pack(side="left")

        button_row = ctk.CTkFrame(ctx.dialog, fg_color="transparent")
        button_row.pack(pady=16)
        ctx.save_btn = styled_button(button_row, "Save", lambda: None, kind="primary", width=160)
        ctx.save_btn.pack(side="left")
        styled_button(
            button_row, "Clear", lambda: self._addproduct_reset_form(
                ctx, keep_supplier=False,
                message="Cleared. Type, scan with a USB/Bluetooth scanner, tap \"Scan with Phone\", or "
                        "pick from the list above - a suggestion list appears as you go, but nothing "
                        "happens until you press Enter or click a suggestion.",
            ), kind="secondary", width=90,
        ).pack(side="left", padx=(8, 0))
        styled_button(button_row, "Done", lambda: self._addproduct_close_dialog(ctx), kind="secondary", width=100).pack(
            side="left", padx=(8, 0))

        ctx.state = {"mode": None, "product": None}

        for _required_var in (ctx.name_en_var, ctx.category_var, ctx.cash_var):
            _required_var.trace_add("write", lambda *_a: self._addproduct_update_save_button_state(ctx))

        # Deliberately ONLY <Return> - typing/scanning into this box (with
        # the live suggestion dropdown previewing matches as it goes) never
        # proceeds to the existing/new-product view on its own; nothing
        # happens until you explicitly commit, either by pressing Enter
        # after a typed/scanned code or by clicking a suggestion (that
        # calls check_code itself, via _addproduct_use_code, since picking
        # one off the list is just as deliberate a choice as pressing
        # Enter). This used to also run on <FocusOut> (clicking/tabbing
        # away from the box), which meant just glancing at another field
        # mid-typing - or the suggestion popup itself briefly taking focus
        # - could flip the whole dialog over to "new product" for a
        # still-incomplete code. Removed for exactly that reason - nothing
        # here reacts until you say it's ready.
        ctx.code_entry.bind("<Return>", lambda event: self._addproduct_check_code(ctx))
        ctx.save_btn.configure(state="disabled")
        ctx.dialog.after(150, ctx.code_entry.focus_set)
        ctx.dialog.after(150, lambda: self._addproduct_refresh_scroll_region(ctx))

    def _addproduct_close_dialog(self, ctx) -> None:
        if ctx.phone_scan_restore["fn"] is not None:
            ctx.phone_scan_restore["fn"]()
        ctx.dialog.destroy()

    def _addproduct_update_session_label(self, ctx) -> None:
        if ctx.session_count["n"] == 0:
            ctx.session_label.configure(text="")
        elif ctx.session_count["n"] == 1:
            ctx.session_label.configure(text="1 item added so far - keep scanning/typing to add more.")
        else:
            ctx.session_label.configure(
                text=f"{ctx.session_count['n']} items added so far - keep scanning/typing to add more."
            )

    def _addproduct_use_code(self, ctx, code: str) -> None:
        """Common landing point for every way this dialog can learn a
        product's code other than typing the whole thing by hand -
        a phone scan, a live suggestion picked while typing/scanning,
        or "Pick from list". Just sets the code and re-checks it, same
        as pressing Enter after typing would - except guarded the same
        way a scan already was: a code for a NEW (not-yet-in-the-
        catalog) product shows a full details form the cashier is
        meant to fill in and Save, and swapping code_var out from
        under that mid-fill would hide new_frame and make the
        in-progress item look like it just vanished - no error, no
        chance to fix a mistake. An "existing product" match has
        nothing typed to lose (just a quantity that resets on save
        anyway) so those keep going straight through."""
        if ctx.state["mode"] == "new":
            ctx.status_label.configure(
                text="Still filling in the previous (new) item - click Save or Clear before "
                     "using another code.",
                text_color=theme.DANGER_RED,
            )
            return
        # This is an external, non-typing change to code_var (the user
        # already finished choosing, they didn't just type this) -
        # without suppressing it, setting it back to the real code
        # would look exactly like a fresh keystroke to the suggestion
        # box below and pop it open again a moment later, showing the
        # same single match right after it was already picked. See
        # SuggestionBox.suppress_next_change's own docstring.
        ctx.code_suggestions.suppress_next_change()
        ctx.code_var.set(code)
        self._addproduct_check_code(ctx)

    def _addproduct_start_phone_scan(self, ctx) -> None:
        def on_scanned(scanned):
            self._addproduct_use_code(ctx, scanned)

        # continuous=True: this keeps the phone linked and this
        # dialog's own barcode field being filled in for every scan
        # that follows, not just the first - that's what lets one
        # phone-scanner session add a whole delivery's worth of items
        # in a row (each one checked, filled in, and saved via the
        # normal Save button, same as typing the code by hand would)
        # instead of needing "Scan with Phone" tapped again per item.
        #
        # THIS dialog holds a modal grab (see ctx.dialog.grab_set() in
        # open_add_product_dialog), and Tk's grab is application-wide,
        # not per-window - so with it still held, the little phone-link
        # popup we're about to open would be completely unclickable
        # behind it. Release it here so BOTH windows are usable while
        # the phone is linked (click the popup to see the QR again,
        # click back here to fill in a quantity/details and hit Save) -
        # exactly what "one link, add every item" needs. on_closed grabs
        # it back the moment the popup goes away (its own Done button,
        # its X, or this dialog's own _addproduct_close_dialog calling
        # phone_scan_restore["fn"] first) so this dialog goes back to
        # blocking the rest of the app once the phone step is done, same
        # as before.
        ctx.dialog.grab_release()

        def _regrab():
            if ctx.dialog.winfo_exists():
                try:
                    ctx.dialog.grab_set()
                except Exception:
                    pass

        ctx.phone_scan_restore["fn"] = self._open_phone_capture_dialog(
            on_scanned, continuous=True,
            title="Scan Items to Add",
            instruction="Scan each item's barcode, one after another",
            on_closed=_regrab,
        )

    def _addproduct_pick_from_list(self, ctx) -> None:
        """For restocking without a barcode in hand at all - e.g.
        working off a supplier's paper invoice by product name rather
        than scanning each item. Picking one here just fills in its
        code and runs it through check_code(), landing on exactly the
        same existing-product path as if that code had been scanned -
        this is what the standalone "Receive Stock (GRN)" dialog used
        to be the only way to do."""
        if ctx.state["mode"] == "new":
            ctx.status_label.configure(
                text="Still filling in the previous (new) item - click Save or Clear before "
                     "picking another one.",
                text_color=theme.DANGER_RED,
            )
            return
        catalog = self.conn.execute(
            "SELECT id, code, name_en FROM products WHERE active=1 ORDER BY name_en"
        ).fetchall()
        if not catalog:
            messagebox.showinfo("No products yet", "The catalog is empty - nothing to pick from yet.")
            return
        labels = [f"{p['code']} - {p['name_en']}" for p in catalog]

        popup = ctk.CTkToplevel(ctx.dialog)
        popup.title("Pick a Product")
        fit_dialog(popup, 380, 220)
        popup.configure(fg_color=theme.BG_LIGHT)
        popup.grab_set()

        ctk.CTkLabel(popup, text="Product:").pack(anchor="w", padx=16, pady=(16, 0))
        pick_var = tk.StringVar(value=labels[0])
        SearchableDropdown(popup, values=labels, variable=pick_var, width=340, label="Product").pack(padx=16)

        def choose():
            idx = labels.index(pick_var.get())
            chosen_code = catalog[idx]["code"]
            popup.destroy()
            self._addproduct_use_code(ctx, chosen_code)

        popup.bind("<Return>", lambda e: choose())
        styled_button(popup, "Use This Product", choose, kind="primary", width=160).pack(pady=18)

    def _addproduct_resolve_supplier_id(self, ctx) -> int | None:
        if ctx.supplier_var.get() == "(none)":
            return None
        match = next((s for s in ctx.suppliers_list if s["name"] == ctx.supplier_var.get()), None)
        return match["id"] if match else None

    def _addproduct_on_payment_changed(self, ctx) -> None:
        if ctx.payment_var.get() == "Cheque":
            ctx.cheque_fields.pack(fill="x", padx=16, pady=(4, 6))
        else:
            ctx.cheque_fields.pack_forget()
        # Same stale-scroll-canvas glitch check_code() guards against
        # below (see _addproduct_refresh_scroll_region) - showing/hiding
        # the cheque fields changes ctx.body's content height too.
        self._addproduct_refresh_scroll_region(ctx)

    def _addproduct_new_ready(self, ctx) -> bool:
        """Whether the new-product form currently has everything
        pos.add_product actually requires - a name, a category, and a
        cash price above zero. Backs the "Save New Product" button's
        enabled state below, so a blank/incomplete form can't be
        clicked at all - it used to be clickable the whole time, only
        failing afterwards with an error message from pos.add_product
        once Save was actually pressed."""
        if not ctx.name_en_var.get().strip():
            return False
        if not ctx.category_var.get().strip():
            return False
        try:
            return float(ctx.cash_var.get() or 0) > 0
        except ValueError:
            return False

    def _addproduct_update_save_button_state(self, ctx) -> None:
        """Re-checked live as the required new-product fields are
        typed into, so Save unlocks the moment the form is actually
        complete rather than needing another action to notice."""
        if ctx.state["mode"] == "new":
            ctx.save_btn.configure(state="normal" if self._addproduct_new_ready(ctx) else "disabled")

    def _addproduct_reset_form(self, ctx, keep_supplier: bool = True, message: str | None = None) -> None:
        """Blank every field back to its default, ready for the next
        item, without closing the dialog. keep_supplier=True (used
        right after a successful save) leaves the Supplier dropdown -
        and now Payment (method, cheque number/date) too - exactly as
        they were: bulk-adding is usually one delivery, one supplier,
        paid one way, whether that next item is a restock of
        something already in the catalog or a brand-new product, so
        the user shouldn't have to re-pick "Cash" (or re-enter the
        same cheque details) for every single line of the same
        delivery. The explicit Clear button passes keep_supplier=False
        for a genuine start-over instead, which does reset both.
        `message`, when given, replaces the status line (used by
        Clear); left out, the status line is untouched (used right
        after a save, so the green "added!" confirmation isn't
        immediately overwritten by this same reset)."""
        if not keep_supplier:
            ctx.supplier_var.set(ctx.supplier_names[0])
            ctx.payment_var.set("Cash")
            ctx.cheque_number_var.set("")
            ctx.cheque_date_var.set("")
            ctx.cheque_fields.pack_forget()
        ctx.code_var.set("")
        ctx.qty_received_var.set("10")
        ctx.existing_cost_var.set("")
        ctx.existing_expiry_var.set("")
        ctx.existing_mfg_var.set("")
        ctx.existing_period_var.set("(no period)")
        ctx.existing_lot_var.set("")
        ctx.existing_marked_var.set("")
        ctx.marked_var.set("")
        ctx.mfg_var.set("")
        ctx.shelf_life_var.set("")
        ctx.period_var.set("(no period)")
        ctx.lot_var.set("")
        ctx.state.pop("gs1", None)
        ctx.name_en_var.set("")
        ctx.name_si_var.set("")
        ctx.category_var.set("")
        ctx.unit_var.set("pcs")
        ctx.cost_var.set("")
        ctx.cash_var.set("")
        ctx.credit_var.set("")
        ctx.wholesale_var.set("")
        ctx.pack_size_var.set("1")
        ctx.reorder_var.set("10")
        ctx.initial_qty_var.set("0")
        ctx.expiry_var.set("")
        ctx.perishable_var.set(False)
        ctx.staple_var.set(False)
        ctx.child_var.set(False)
        if message is not None:
            ctx.status_label.configure(text=message, text_color=theme.TEXT_MUTED)
        self._addproduct_check_code(ctx, keep_status=True)
        ctx.code_entry.focus_set()

    def _addproduct_save_existing(self, ctx) -> None:
        code = ctx.code_var.get().strip()
        product = pos.get_product_by_code(self.conn, code)
        if product is None:
            ctx.status_label.configure(
                text="That barcode no longer matches a product - re-check it.",
                text_color=theme.DANGER_RED,
            )
            self._addproduct_check_code(ctx)
            return
        payment_choice = ctx.payment_var.get()
        method = {"Cash": "cash", "Cheque": "cheque", "Not paid yet (credit)": "credit"}[payment_choice]
        supplier_id = self._addproduct_resolve_supplier_id(ctx)
        if method != "cash" and supplier_id is None:
            ctx.status_label.configure(
                text="A cheque or credit purchase needs a supplier selected above - who is it owed to?",
                text_color=theme.DANGER_RED,
            )
            return
        try:
            marked = float(ctx.existing_marked_var.get()) if ctx.existing_marked_var.get().strip() else None
            new_batch = pos.receive_stock(
                self.conn, product_id=product["id"],
                qty=float(ctx.qty_received_var.get() or 0),
                cost_price=float(ctx.existing_cost_var.get()) if ctx.existing_cost_var.get().strip() else None,
                expiry_date=ctx.existing_expiry_var.get().strip() or None,
                supplier_id=supplier_id, payment_method=method,
                cheque_number=ctx.cheque_number_var.get(), cheque_date=ctx.cheque_date_var.get().strip() or None,
                mfg_date=ctx.existing_mfg_var.get().strip() or None,
                expiry_period_days=expiry_module.PERIODS.get(ctx.existing_period_var.get()),
                lot_no=ctx.existing_lot_var.get().strip() or None,
                expiry_source=self._addproduct_expiry_source(ctx, ctx.existing_expiry_var.get()),
                marked_price=marked,
            )
            price_note = ""
            if marked is not None and marked > float(product["cash_price"]) + 0.005 and ctx.raise_price_var.get():
                kept = pos.raise_price_with_new_stock(self.conn, product["id"], marked, new_batch)
                price_note = (f" Shelf price is now LKR {marked:,.2f}"
                              + (f"; the {kept:g} older pack(s) keep LKR {float(product['cash_price']):,.2f}." if kept else "."))
            rotation = shelf_module.rotation_note(self.conn, product["id"], new_batch) or ""
        except ValueError as e:
            # A plain in-dialog message rather than messagebox.showerror
            # here - on this specific dialog, a popped-up messagebox was
            # reported to leave the "Add / Scan Item" window looking
            # like it had closed/gone back to the main page once the
            # messagebox was dismissed (very likely a Windows focus/
            # z-order quirk between a native modal dialog and this
            # CTkToplevel, not an actual close - but confusing either
            # way). Everything already typed stays exactly as it was;
            # only the status line changes color/text to show the error.
            ctx.status_label.configure(text=str(e), text_color=theme.DANGER_RED)
            return
        except Exception as e:  # noqa: BLE001 - anything unexpected still leaves everything you typed in place
            ctx.status_label.configure(
                text=f"Something went wrong and this wasn't saved: {e} - nothing you entered "
                     "was lost, fix the problem (or click Clear to start over) and try again.",
                text_color=theme.DANGER_RED,
            )
            return
        self.refresh()
        ctx.session_count["n"] += 1
        self._addproduct_update_session_label(ctx)
        ctx.status_label.configure(
            text=f"Added {ctx.qty_received_var.get()} {product['unit']} to '{product['name_en']}'.{price_note} "
                 + (f"\n{rotation}\n" if rotation else "")
                 + "Ready for the next item - scan/type its code, or click Done to finish.",
            text_color=theme.ACCENT_AMBER_HOVER if rotation else theme.SUCCESS_GREEN,
        )
        self._addproduct_reset_form(ctx)

    def _addproduct_save_new(self, ctx) -> None:
        new_name = ctx.name_en_var.get().strip()
        payment_choice = ctx.payment_var.get()
        method = {"Cash": "cash", "Cheque": "cheque", "Not paid yet (credit)": "credit"}[payment_choice]
        supplier_id = self._addproduct_resolve_supplier_id(ctx)
        initial_qty = float(ctx.initial_qty_var.get() or 0)
        if method != "cash" and initial_qty > 0 and supplier_id is None:
            ctx.status_label.configure(
                text="A cheque or credit purchase needs a supplier selected above - who is it owed to?",
                text_color=theme.DANGER_RED,
            )
            return
        try:
            pos.add_product(
                self.conn,
                code=ctx.code_var.get(),
                name_en=ctx.name_en_var.get(),
                name_si=ctx.name_si_var.get(),
                category=ctx.category_var.get(),
                unit=ctx.unit_var.get() or "pcs",
                cost_price=float(ctx.cost_var.get() or 0),
                cash_price=float(ctx.cash_var.get() or 0),
                credit_price=float(ctx.credit_var.get()) if ctx.credit_var.get().strip() else None,
                wholesale_price=float(ctx.wholesale_var.get()) if ctx.wholesale_var.get().strip() else None,
                pack_size=int(ctx.pack_size_var.get() or 1),
                reorder_level=int(ctx.reorder_var.get() or 0),
                is_perishable=ctx.perishable_var.get(),
                is_staple=ctx.staple_var.get(),
                child_target=ctx.child_var.get(),
                initial_qty=initial_qty,
                expiry_date=ctx.expiry_var.get().strip() or None,
                supplier_id=supplier_id, payment_method=method,
                cheque_number=ctx.cheque_number_var.get(), cheque_date=ctx.cheque_date_var.get().strip() or None,
                shelf_life_days=int(ctx.shelf_life_var.get()) if ctx.shelf_life_var.get().strip() else None,
                mfg_date=ctx.mfg_var.get().strip() or None,
                expiry_period_days=expiry_module.PERIODS.get(ctx.period_var.get()),
                lot_no=ctx.lot_var.get().strip() or None,
                expiry_source=self._addproduct_expiry_source(ctx, ctx.expiry_var.get()),
                marked_price=float(ctx.marked_var.get()) if ctx.marked_var.get().strip() else None,
            )
        except ValueError as e:
            # See the matching comment in _addproduct_save_existing() above -
            # a native messagebox popup on THIS dialog was reported to
            # leave the window looking like it had closed/gone back to
            # the main page after being dismissed, so this stays an
            # in-dialog message instead; nothing typed is lost either way.
            ctx.status_label.configure(text=str(e), text_color=theme.DANGER_RED)
            return
        except Exception as e:  # noqa: BLE001 - anything unexpected still leaves everything you typed in place
            ctx.status_label.configure(
                text=f"Something went wrong and this wasn't saved: {e} - nothing you entered "
                     "was lost, fix the problem (or click Clear to start over) and try again.",
                text_color=theme.DANGER_RED,
            )
            return
        self.refresh()
        ctx.session_count["n"] += 1
        self._addproduct_update_session_label(ctx)
        ctx.status_label.configure(
            text=f"'{new_name}' was added to the catalog. "
                 f"Ready for the next item - scan/type its code, or click Done to finish.",
            text_color=theme.SUCCESS_GREEN,
        )
        self._addproduct_reset_form(ctx)

    def _addproduct_refresh_scroll_region(self, ctx) -> None:
        """ctx.body (the whole form above the buttons) is a
        CTkScrollableFrame, and on Windows in particular its inner
        canvas can fail to notice that the content changed height the
        instant a child frame (existing_frame/new_frame/cheque_fields)
        gets pack_forget()'d or pack()'d back mid-dialog - the widgets
        are all really there and correctly configured (the Save
        button's own text/state proves the code above ran fine), but
        the canvas's scroll region goes stale and the visible area can
        render as a totally blank page until something else forces a
        redraw (resizing the window, scrolling, etc). That's the
        reported "Add / Scan Item goes blank" - a rendering glitch in
        the scroll container, not a crash and not lost data. Forcing
        an idle-task flush plus a fresh scrollregion recompute after
        every visibility change fixes that. Best-effort and silent:
        _parent_canvas is a private CustomTkinter attribute that has
        been stable across the 5.x line but isn't guaranteed forever,
        so if a future version renames it this just quietly does
        nothing rather than breaking the dialog over a cosmetic fix."""
        try:
            ctx.dialog.update_idletasks()
            canvas = ctx.body._parent_canvas
            canvas.configure(scrollregion=canvas.bbox("all"))
        except Exception:  # noqa: BLE001
            pass

    def _addproduct_read_gs1(self, ctx, code: str) -> str:
        """3.2: a scanned GS1 QR / DataMatrix code carries the item's GTIN and
        often its expiry, manufacture date and lot. Fill those in and put the
        plain product code back in the code box. Returns the code to look up."""
        info = expiry_module.parse_gs1(code)
        if info is None:
            return code
        plain = info["gtin"]
        for cand in expiry_module.gtin_candidates(info["gtin"]):
            if pos.get_product_by_code(self.conn, cand) is not None:
                plain = cand
                break
        else:
            plain = expiry_module.gtin_candidates(info["gtin"])[1] if len(expiry_module.gtin_candidates(info["gtin"])) > 1 else plain
        ctx.state["gs1"] = info
        for var_name, key in (("existing_expiry_var", "expiry"), ("expiry_var", "expiry"),
                              ("existing_mfg_var", "production"), ("mfg_var", "production"),
                              ("existing_lot_var", "lot"), ("lot_var", "lot")):
            if info.get(key):
                getattr(ctx, var_name).set(info[key])
        ctx.code_var.set(plain)
        return plain

    @staticmethod
    def _addproduct_expiry_source(ctx, typed_expiry: str) -> str | None:
        info = ctx.state.get("gs1")
        if info and info.get("expiry") and info["expiry"] == (typed_expiry or "").strip():
            return "qr"
        return None

    def _addproduct_check_code(self, ctx, keep_status: bool = False) -> None:
        """keep_status=True is used right after a successful save (via
        _addproduct_reset_form): the code field is now blank again, but we
        don't want to stomp on the green "added!" confirmation
        ctx.status_label just showed - it should stay up until the user
        starts on the next item."""
        try:
            # The live suggestion list (code_suggestions) never closes
            # itself on <Return> by design - only on a click/Escape/
            # focus-out, or picking one - so a code committed by
            # pressing Enter (typed or scanned) would otherwise leave
            # that popup sitting there looking like it's still
            # offering choices after this already acted on one.
            # Always close it the moment this dialog is about to act
            # on whatever's in the box.
            ctx.code_suggestions.close()
            code = ctx.code_var.get().strip()
            code = self._addproduct_read_gs1(ctx, code)
            if not code:
                ctx.existing_frame.pack_forget()
                ctx.new_frame.pack_forget()
                ctx.save_btn.configure(state="disabled")
                if not keep_status:
                    ctx.status_label.configure(
                        text="Type, scan with a USB/Bluetooth scanner, tap \"Scan with Phone\", "
                             "or pick from the list above - a suggestion list appears as you go, "
                             "but nothing happens until you press Enter or click a suggestion.",
                        text_color=theme.TEXT_MUTED,
                    )
                ctx.state["mode"] = None
                ctx.state["product"] = None
                return
            # Everything below this point does real work (a DB lookup,
            # then hiding one frame and showing another) with no
            # safety net of its own - unlike every button click in
            # this dialog (Save, Add Stock, etc), which is wrapped in
            # its own try/except and reports a problem via
            # status_label. Before this try/except existed, an
            # unexpected error partway through (e.g. right after
            # new_frame.pack_forget() but before existing_frame.pack()
            # ran) left BOTH frames hidden - the whole dialog looking
            # like it had simply gone blank, with no error shown
            # anywhere to explain why. Wrapping the whole thing means
            # that instead always ends in a real error message, never
            # silent blankness.
            try:
                product = pos.get_product_by_code(self.conn, code)
            except Exception as e:  # noqa: BLE001
                ctx.existing_frame.pack_forget()
                ctx.new_frame.pack_forget()
                ctx.save_btn.configure(state="disabled")
                ctx.status_label.configure(
                    text=f"Couldn't look up that code: {e} - try again, or click Clear to start over.",
                    text_color=theme.DANGER_RED,
                )
                ctx.state["mode"] = None
                ctx.state["product"] = None
                return
            try:
                self._addproduct_apply_code_lookup_result(ctx, code, product)
            except Exception as e:  # noqa: BLE001
                ctx.existing_frame.pack_forget()
                ctx.new_frame.pack_forget()
                ctx.save_btn.configure(state="disabled")
                ctx.status_label.configure(
                    text=f"Something went wrong showing that item: {e} - try again, or click Clear "
                         "to start over. Nothing was saved.",
                    text_color=theme.DANGER_RED,
                )
                ctx.state["mode"] = None
                ctx.state["product"] = None
        finally:
            # Runs on every path through the above (blank code, a
            # found product, a new one, or either error branch) so a
            # stale-canvas blank page can never survive to be the last
            # thing check_code leaves on screen.
            self._addproduct_refresh_scroll_region(ctx)

    def _addproduct_apply_code_lookup_result(self, ctx, code: str, product) -> None:
        if product is not None:
            ctx.save_btn.configure(state="normal")
            ctx.state["mode"] = "existing"
            ctx.new_frame.pack_forget()
            # A NEW product deserves fresh per-item fields, not
            # whatever was typed for the LAST existing product checked
            # here - otherwise a quantity/cost/expiry typed for one
            # item could silently carry over and get applied to a
            # completely different one if the phone scans the next
            # item before this one's Save is clicked (continuous
            # scanning means that next scan can arrive at any moment,
            # not just after the cashier is done with this one).
            # Guarded on the product actually changing so check_code
            # re-firing for the SAME still-unsaved code (e.g. a
            # redundant FocusOut) doesn't wipe out mid-typed values.
            # Payment is deliberately NOT reset here (see
            # _addproduct_reset_form) - it's a whole-delivery choice,
            # not a per-item one, so switching to a different
            # not-yet-saved item mid-session should keep whatever was
            # already picked.
            if ctx.state["product"] != product["id"]:
                ctx.qty_received_var.set("10")
                ctx.existing_cost_var.set("")
                ctx.existing_expiry_var.set("")
            ctx.state["product"] = product["id"]
            on_hand = pos.get_stock_on_hand(self.conn, product["id"])
            ctx.existing_info.configure(
                text=f"Already in the catalog: {product['name_en']} ({product['category']}) - "
                     f"{on_hand:.0f} {product['unit']} in stock now. Just enter how many more came in."
            )
            ctx.existing_frame.pack(fill="x")
            ctx.status_label.configure(text=f"Found an existing product for code '{code}'.", text_color=theme.TEXT_MUTED)
            ctx.save_btn.configure(text="Add Stock", command=lambda: self._addproduct_save_existing(ctx))
        else:
            ctx.state["mode"] = "new"
            ctx.state["product"] = None
            ctx.existing_frame.pack_forget()
            ctx.new_frame.pack(fill="x")
            ctx.status_label.configure(text=f"Code '{code}' isn't in the catalog yet - fill in the new "
                                             f"product's details below. Save New Product unlocks once "
                                             f"the name, category, and cash price are filled in.",
                                        text_color=theme.TEXT_MUTED)
            ctx.save_btn.configure(text="Save New Product", command=lambda: self._addproduct_save_new(ctx))
            self._addproduct_update_save_button_state(ctx)

    # _open_phone_capture_dialog moved to BaseScreen - POSScreen's search box
    # uses it too now, not just this dialog's barcode field.

    def open_stock_take_dialog(self):
        """Physical stock count, one category at a time - see stock_take.py.
        Admin/Owner only, same bar as every other stock-affecting action on
        this screen."""
        if not self._is_admin():
            messagebox.showwarning("Admin/Owner only", "Log in as Admin or Owner to run a stock take.")
            return

        categories = pos.list_categories(self.conn)
        if not categories:
            messagebox.showinfo("No products", "There are no active products to count yet.")
            return

        dialog = ctk.CTkToplevel(self)
        dialog.title("Stock Take")
        fit_dialog(dialog, 640, 640)
        dialog.configure(fg_color=theme.BG_LIGHT)
        dialog.grab_set()

        top = ctk.CTkFrame(dialog, fg_color="transparent")
        top.pack(fill="x", padx=16, pady=(16, 8))
        ctk.CTkLabel(top, text="Category:", text_color=theme.TEXT_DARK).pack(side="left")
        category_var = tk.StringVar(value=categories[0])

        ctk.CTkLabel(
            dialog,
            text="Counted quantity is pre-filled with what the system currently expects - overtype "
                 "any row that's actually different on the shelf. A row you leave unchanged is "
                 "recorded as matching the system exactly, so count every row you can see.",
            text_color=theme.TEXT_MUTED, font=ctk.CTkFont(size=11), wraplength=600, justify="left",
        ).pack(anchor="w", padx=16, pady=(0, 8))

        body = ctk.CTkScrollableFrame(dialog, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=16, pady=(0, 8))

        state = {"rows": []}  # [(product_id, system_qty, unit_cost, counted_var), ...]

        def load_category():
            for w in body.winfo_children():
                w.destroy()
            state["rows"] = []
            products = stock_take_module.products_for_count(self.conn, category_var.get())
            header = ctk.CTkFrame(body, fg_color="transparent")
            header.pack(fill="x", pady=(0, 4))
            ctk.CTkLabel(header, text="Product", width=260, anchor="w",
                         font=ctk.CTkFont(weight="bold")).pack(side="left")
            ctk.CTkLabel(header, text="System Qty", width=90, anchor="w",
                         font=ctk.CTkFont(weight="bold")).pack(side="left")
            ctk.CTkLabel(header, text="Counted Qty", width=90, anchor="w",
                         font=ctk.CTkFont(weight="bold")).pack(side="left")
            for p in products:
                row = ctk.CTkFrame(body, fg_color="transparent")
                row.pack(fill="x", pady=2)
                ctk.CTkLabel(row, text=p["name_en"], width=260, anchor="w").pack(side="left")
                ctk.CTkLabel(row, text=f"{p['system_qty']:g}", width=90, anchor="w").pack(side="left")
                counted_var = tk.StringVar(value=f"{p['system_qty']:g}")
                ctk.CTkEntry(row, textvariable=counted_var, width=80).pack(side="left")
                state["rows"].append((p["product_id"], p["system_qty"], p["cost_price"], counted_var))
            if not products:
                ctk.CTkLabel(body, text="No active products in this category.",
                             text_color=theme.TEXT_MUTED).pack(pady=10)

        ctk.CTkOptionMenu(
            top, values=categories, variable=category_var, command=lambda _c: load_category(),
        ).pack(side="left", padx=8)
        load_category()

        apply_var = tk.BooleanVar(value=True)
        ctk.CTkCheckBox(
            dialog, text="Apply these counts to stock now (otherwise just record the variance report)",
            variable=apply_var,
        ).pack(anchor="w", padx=16, pady=(0, 4))

        def save_and_finish():
            counts = []
            for product_id, system_qty, unit_cost, counted_var in state["rows"]:
                try:
                    counted = float(counted_var.get().strip())
                except ValueError:
                    messagebox.showerror("Invalid number", "Every counted quantity must be a number.")
                    return
                if counted < 0:
                    messagebox.showerror("Invalid number", "Counted quantity can't be negative.")
                    return
                counts.append((product_id, system_qty, counted, unit_cost))
            if not counts:
                messagebox.showwarning("Nothing to count", "No products in this category.")
                return

            staff_row = self.conn.execute(
                "SELECT name FROM staff WHERE id=?", (self.app.current_staff_id,)
            ).fetchone()
            stock_take_id = stock_take_module.start_session(
                self.conn, self.app.current_staff_id, category_var.get(),
            )
            stock_take_module.save_counts(self.conn, stock_take_id, counts)
            summary = stock_take_module.finish_session(
                self.conn, stock_take_id, apply_adjustments=apply_var.get(),
                actor_staff_id=self.app.current_staff_id,
                actor_name=staff_row["name"] if staff_row else "Someone",
            )
            messagebox.showinfo(
                "Stock take saved",
                f"{summary['lines_counted']} item(s) counted, {summary['lines_with_variance']} with a "
                f"variance.\nNet variance LKR {summary['total_variance_value']:,.2f} "
                f"(shortfall LKR {summary['shortfall_value']:,.2f}).\n\n"
                + ("Stock has been adjusted to match the count." if apply_var.get()
                   else "Stock was NOT changed - this was recorded as a report only.")
                + "\n\nSee Reports > Stock Take History for the full record."
            )
            dialog.destroy()
            self.refresh()

        styled_button(dialog, "Save Stock Take", save_and_finish, kind="success").pack(pady=14)


# --------------------------------------------------------------------------- #
# Promotions & Expiry
# --------------------------------------------------------------------------- #

class PromotionsScreen(BaseScreen):
    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.header("🏷️ Promotions & Expiry Urgency", subtitle="Rank expiring stock batches and launch promotional markdowns to prevent waste")

        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x", padx=12)
        styled_button(top, "Refresh", self.refresh, kind="secondary").pack(side="left")
        legend = ctk.CTkFrame(top, fg_color="transparent")
        legend.pack(side="left", padx=20)
        for label, color in [("Overdue", theme.ALERT_COLORS["overdue"]),
                              ("≤ 3 days", theme.ALERT_COLORS["critical_3day"]),
                              ("≤ 7 days", theme.ALERT_COLORS["warning_7day"])]:
            swatch = ctk.CTkFrame(legend, width=14, height=14, fg_color=color, corner_radius=3)
            swatch.pack(side="left", padx=(10, 4))
            swatch.pack_propagate(False)
            ctk.CTkLabel(legend, text=label, font=ctk.CTkFont(size=11), text_color=theme.TEXT_MUTED).pack(side="left")

        tree_frame = ctk.CTkFrame(self, fg_color="transparent")
        tree_frame.pack(fill="both", expand=True, padx=12, pady=10)
        columns = ["Product", "Qty", "Expiry", "Days Left", "Alert", "Urgency",
                   "Discount %", "Suggested Price", "Est. Clearance"]
        widths = {"Product": 220, "Qty": 60, "Expiry": 90, "Days Left": 80, "Alert": 100,
                  "Urgency": 80, "Discount %": 90, "Suggested Price": 110, "Est. Clearance": 110}
        self.tree = make_treeview(tree_frame, columns, widths)
        self.tree.master_frame.pack(fill="both", expand=True)

    def on_show(self):
        self.refresh()

    def refresh(self):
        rows = promotions.compute_promotions(self.conn)
        tree_clear(self.tree)
        for r in rows:
            tree_insert(self.tree, (
                r["name"], f"{r['qty_remaining']:.0f}", r["expiry_date"], r["days_to_expiry"],
                r["alert_tier"] or "-", r["urgency"], f"{r['suggested_discount_pct']}%",
                f"{r['suggested_price']:.2f}", r["projected_clearance_date"] or "-",
            ), tag=r["alert_tier"])


# --------------------------------------------------------------------------- #
# Forecasting
# --------------------------------------------------------------------------- #

class ForecastingScreen(BaseScreen):
    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.header("📈 Demand Forecasting & Planning", subtitle="AI-powered sales prediction, model selection, and automated purchase list generation")

        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x", padx=12)
        ctk.CTkLabel(top, text="Product:", text_color=theme.TEXT_DARK).pack(side="left")
        products = self.conn.execute("SELECT id, name_en FROM products WHERE active=1 ORDER BY name_en").fetchall()
        self._products = products
        names = [p["name_en"] for p in products]
        self.product_var = tk.StringVar(value=names[0] if names else "")
        SearchableDropdown(top, values=names, variable=self.product_var, width=280, label="Product").pack(
            side="left", padx=8)
        self.run_forecast_btn = styled_button(top, "Run Forecast", self.run_forecast)
        self.run_forecast_btn.pack(side="left", padx=8)
        self.purchase_list_btn = styled_button(top, "Generate Purchase List (all products)", self.run_purchase_list,
                                                kind="secondary")
        self.purchase_list_btn.pack(side="left", padx=20)

        self.status_label = ctk.CTkLabel(self, text="", text_color=theme.TEXT_MUTED)
        self.status_label.pack(anchor="w", padx=12, pady=(6, 0))

        self.chart_frame = ctk.CTkFrame(self, fg_color="transparent", height=280)
        self.chart_frame.pack(fill="x", padx=12, pady=10)

        tree_frame = ctk.CTkFrame(self, fg_color="transparent")
        tree_frame.pack(fill="both", expand=True, padx=12)
        self.tree = make_treeview(tree_frame, ["Model / Date", "Value"], {"Model / Date": 260, "Value": 140})
        self.tree.master_frame.pack(fill="both", expand=True)

    def run_forecast(self):
        idx = [p["name_en"] for p in self._products].index(self.product_var.get())
        product = self._products[idx]
        self.status_label.configure(text="Running rolling-origin cross-validation... (this can take a few seconds)")
        self.run_forecast_btn.configure(state="disabled")

        def work():
            conn = db_module.get_conn(self.app.db_path)
            try:
                return forecasting.select_best_model(conn, product["id"])
            finally:
                conn.close()

        run_in_background(self, work, self._on_forecast_done, self._on_forecast_error)

    def _on_forecast_error(self, err):
        self.run_forecast_btn.configure(state="normal")
        messagebox.showerror("Forecast failed", str(err))

    def _on_forecast_done(self, result):
        self.run_forecast_btn.configure(state="normal")
        tree_clear(self.tree)
        if not result["model_scores"] and result["forecast"] is None:
            self.status_label.configure(text="Not enough sales history for this product yet (need 30+ days).")
            return

        for name, score in sorted(result["model_scores"].items(), key=lambda kv: kv[1]):
            marker = "  <- selected" if name == result["best_model"] else ""
            tree_insert(self.tree, (f"nRMSE: {name}{marker}", f"{score:.3f}"))
        if result.get("future_dates") is not None:
            for d, v in zip(result["future_dates"], result["forecast"]):
                tree_insert(self.tree, (d.date().isoformat(), f"{v:.1f}"))

        self.status_label.configure(
            text=f"Best model: {result['best_model']}  |  anomalies excluded from training: {len(result['anomalies'])}"
        )
        self._draw_chart(result)

    def _draw_chart(self, result):
        for w in self.chart_frame.winfo_children():
            w.destroy()
        try:
            from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
            from matplotlib.figure import Figure
        except ImportError:
            return
        fig = Figure(figsize=(9, 3), dpi=100)
        ax = fig.add_subplot(111)
        series = result["series"].tail(60)
        ax.plot(series.index, series.values, label="Actual (last 60 days)", color="#1a73e8")
        if result.get("future_dates") is not None:
            ax.plot(result["future_dates"], result["forecast"], label=f"Forecast ({result['best_model']})",
                    color="#e06666", linestyle="--", marker="o")
        ax.legend(fontsize=8)
        ax.tick_params(labelsize=7)
        fig.autofmt_xdate()
        canvas = FigureCanvasTkAgg(fig, master=self.chart_frame)
        canvas.draw()
        canvas.get_tk_widget().pack(fill="both", expand=True)

    def run_purchase_list(self):
        self.status_label.configure(
            text="Generating purchase list across all products - this runs a forecast per product "
                 "and can take a while; the rest of the app stays usable meanwhile."
        )
        self.purchase_list_btn.configure(state="disabled")

        def work():
            conn = db_module.get_conn(self.app.db_path)
            try:
                return forecasting.generate_purchase_list(conn)
            finally:
                conn.close()

        run_in_background(self, work, self._on_purchase_list_done, self._on_purchase_list_error)

    def _on_purchase_list_error(self, err):
        self.purchase_list_btn.configure(state="normal")
        messagebox.showerror("Purchase list failed", str(err))

    def _on_purchase_list_done(self, rows):
        self.purchase_list_btn.configure(state="normal")
        tree_clear(self.tree)
        self.tree.configure(columns=["Product", "On Hand", "Forecast Demand", "Suggested Reorder", "Model"])
        for col in ["Product", "On Hand", "Forecast Demand", "Suggested Reorder", "Model"]:
            self.tree.heading(col, text=col)
        for r in rows:
            tree_insert(self.tree, (r["name"], r["on_hand"], r["forecast_demand_next_period"],
                                     r["suggested_reorder_qty"], r["best_model"]))
        path = reports.export_csv(rows, db_module.ensure_output_dir() / "purchase_list.csv")
        self.status_label.configure(text=f"{len(rows)} products need reordering. Exported to {path}")


# --------------------------------------------------------------------------- #
# Bundles
# --------------------------------------------------------------------------- #

class BundlesScreen(BaseScreen):
    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.header("🛍️ Bundle Recommendations", subtitle="Real pairings, ranked by the profit they already earn - not just how often they're bought together")

        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x", padx=12)
        self.compute_btn = styled_button(top, "Compute Bundles", self.compute)
        self.compute_btn.pack(side="left")
        self.status_label = ctk.CTkLabel(
            top, text="min support 2%, min confidence 30%, min lift 1.1 — ranked by real profit potential",
            text_color=theme.TEXT_MUTED)
        self.status_label.pack(side="left", padx=16)

        tree_frame = ctk.CTkFrame(self, fg_color="transparent")
        tree_frame.pack(fill="both", expand=True, padx=12, pady=10)
        # Lift/confidence stay visible (they're why a pairing is trusted as
        # real, not noise) but the list itself is ranked - and the columns
        # most worth a glance - by real profit: Co-Purchases x margin per
        # bundle is literally how Est. Profit is computed (association.py's
        # bundle_profit_potential), so a cashier/owner can see the "why" of
        # the ranking, not just trust a sorted list.
        columns = ["Bundle", "Co-Purchases", "Confidence", "Lift", "Bundle Price", "Savings", "Est. Profit"]
        widths = {"Bundle": 270, "Co-Purchases": 95, "Confidence": 90, "Lift": 65,
                  "Bundle Price": 95, "Savings": 85, "Est. Profit": 110}
        self.tree = make_treeview(tree_frame, columns, widths)
        self.tree.master_frame.pack(fill="both", expand=True)

    def compute(self):
        self.compute_btn.configure(state="disabled")
        self.status_label.configure(text="Mining association rules over your sales history...")

        def work():
            conn = db_module.get_conn(self.app.db_path)
            try:
                return association.get_bundle_recommendations(conn)
            finally:
                conn.close()

        def on_done(rows):
            self.compute_btn.configure(state="normal")
            tree_clear(self.tree)
            for r in rows:
                bundle_name = " + ".join(r["antecedent"] + r["consequent"])
                tree_insert(self.tree, (bundle_name, r["co_occurrences"], r["confidence"], r["lift"],
                                         f"{r['bundle_price_lkr']:.2f}", f"{r['savings_lkr']:.2f}",
                                         f"{r['realized_profit_lkr']:,.2f}"))
            self.status_label.configure(
                text=f"{len(rows)} bundle recommendations, ranked by real profit potential (highest first)")

        def on_error(err):
            self.compute_btn.configure(state="normal")
            messagebox.showerror("Bundle computation failed", str(err))

        run_in_background(self, work, on_done, on_error)


# --------------------------------------------------------------------------- #
# Reports
# --------------------------------------------------------------------------- #

REPORT_OPTIONS = ["Daily Sales Summary", "Best Sellers (30d)", "Stock Summary", "Low Stock Alert",
                   "Waste Summary", "Cashier Daily Statement", "Credit Outstanding",
                   "Returns Summary (30d)", "Supplier Summary", "Cash Sessions (Day Open/Close)",
                   "Stock Take History"]
# A numbered picker, same idea as the sample POS system's own Report Name
# list (01 .. NN) - still backed by the plain REPORT_OPTIONS names above
# for every actual comparison below; _strip_report_number is the only
# place that ever has to know about the "01  " prefix.
NUMBERED_REPORT_OPTIONS = [f"{i + 1:02d}  {name}" for i, name in enumerate(REPORT_OPTIONS)]


def _strip_report_number(choice: str) -> str:
    return choice.split("  ", 1)[1] if "  " in choice else choice


class ReportsScreen(BaseScreen):
    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.header("📑 Business Reports & Analytics", subtitle="Financial statements, sales breakdowns, cashier reconciliations, and data exports")

        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x", padx=12)
        self.report_var = tk.StringVar(value=NUMBERED_REPORT_OPTIONS[0])
        ctk.CTkOptionMenu(top, values=NUMBERED_REPORT_OPTIONS, variable=self.report_var, width=240,
                          command=self._on_report_change).pack(side="left")
        styled_button(top, "Run Report", self.run_report).pack(side="left", padx=8)
        styled_button(top, "Export CSV", self.export, kind="secondary").pack(side="left", padx=8)
        styled_button(top, "Backup Database", self.backup, kind="secondary").pack(side="left", padx=20)
        styled_button(top, "Tax / VAT Settings", lambda: open_tax_settings_dialog(self),
                      kind="secondary").pack(side="left", padx=8)
        styled_button(top, "Encrypted Backup", lambda: open_encrypted_backup_dialog(self),
                      kind="secondary").pack(side="left", padx=8)

        drawer_row = ctk.CTkFrame(self, fg_color="transparent")
        drawer_row.pack(fill="x", padx=12, pady=(6, 0))
        ctk.CTkLabel(drawer_row, text="Cash drawer:", text_color=theme.TEXT_MUTED).pack(side="left", padx=(0, 6))
        styled_button(drawer_row, "Cash In / Out", lambda: open_cash_movement_dialog(self),
                      kind="secondary").pack(side="left", padx=4)
        styled_button(drawer_row, "Hand Over Shift", lambda: open_shift_handover_dialog(self),
                      kind="secondary").pack(side="left", padx=4)
        styled_button(drawer_row, "X Report", lambda: open_x_report(self), kind="secondary").pack(side="left", padx=4)
        styled_button(drawer_row, "Past Z Reports", lambda: open_z_report_picker(self),
                      kind="secondary").pack(side="left", padx=4)
        ctk.CTkLabel(drawer_row, text="   Reports:", text_color=theme.TEXT_MUTED).pack(side="left", padx=(12, 6))
        styled_button(drawer_row, "Export (Excel / PDF / CSV)", lambda: open_export_dialog(self),
                      kind="primary").pack(side="left", padx=4)

        self.cashier_row = ctk.CTkFrame(self, fg_color="transparent")
        ctk.CTkLabel(self.cashier_row, text="Staff:", text_color=theme.TEXT_DARK).pack(side="left", padx=(12, 4))
        staff_names = [r["name"] for r in self.conn.execute("SELECT name FROM staff").fetchall()] or ["Admin"]
        self.cashier_staff_var = tk.StringVar(value=staff_names[0])
        SearchableDropdown(
            self.cashier_row, values=staff_names, variable=self.cashier_staff_var, width=200, label="Staff",
        ).pack(side="left")
        ctk.CTkLabel(self.cashier_row, text="Date (YYYY-MM-DD):", text_color=theme.TEXT_DARK).pack(
            side="left", padx=(16, 4))
        self.cashier_date_var = tk.StringVar(value=date.today().isoformat())
        ctk.CTkEntry(self.cashier_row, textvariable=self.cashier_date_var, width=120).pack(side="left")
        # hidden until "Cashier Daily Statement" is selected - see _on_report_change

        self.date_row = ctk.CTkFrame(self, fg_color="transparent")
        ctk.CTkLabel(self.date_row, text="Date (YYYY-MM-DD):", text_color=theme.TEXT_DARK).pack(
            side="left", padx=(12, 4))
        self.report_date_var = tk.StringVar(value=date.today().isoformat())
        ctk.CTkEntry(self.date_row, textvariable=self.report_date_var, width=120).pack(side="left")
        # hidden until "Daily Sales Summary" is selected - see _on_report_change

        self.summary_label = ctk.CTkLabel(self, text="", text_color=theme.NAVY_DARK,
                                           font=ctk.CTkFont(size=14, weight="bold"))
        self.summary_label.pack(anchor="w", padx=12, pady=(8, 0))

        tree_frame = ctk.CTkFrame(self, fg_color="transparent")
        tree_frame.pack(fill="both", expand=True, padx=12, pady=10)
        self.tree = make_treeview(tree_frame, ["A", "B", "C", "D"], {})
        self.tree.master_frame.pack(fill="both", expand=True)
        self._rows: list[dict] = []
        self._on_report_change(self.report_var.get())

    def _on_report_change(self, choice: str):
        choice = _strip_report_number(choice)
        self.cashier_row.pack_forget()
        self.date_row.pack_forget()
        if choice == "Cashier Daily Statement":
            self.cashier_row.pack(fill="x", pady=(6, 0), before=self.summary_label)
        elif choice == "Daily Sales Summary":
            self.date_row.pack(fill="x", pady=(6, 0), before=self.summary_label)

    def _set_columns(self, columns: list[str]):
        self.tree.configure(columns=columns)
        for c in columns:
            self.tree.heading(c, text=c)
            self.tree.column(c, width=140)

    def run_report(self):
        choice = _strip_report_number(self.report_var.get())
        tree_clear(self.tree)
        self.summary_label.configure(text="")

        if choice == "Daily Sales Summary":
            try:
                day = date.fromisoformat(self.report_date_var.get().strip())
            except ValueError:
                messagebox.showerror("Invalid date", "Use YYYY-MM-DD format.")
                return
            rows = [dict(r) for r in reports.daily_sales_summary(self.conn, day)]
            self._set_columns(["name_en", "qty", "revenue"])
            total = sum(r["revenue"] for r in rows)
            self.summary_label.configure(
                text=f"{day.isoformat()}: {len(rows)} product(s) sold, LKR {total:,.2f} total revenue"
            )
        elif choice == "Best Sellers (30d)":
            rows = [dict(r) for r in reports.best_sellers(self.conn)]
            self._set_columns(["name_en", "category", "qty", "revenue"])
        elif choice == "Stock Summary":
            rows = reports.stock_summary(self.conn)
            self._set_columns(["code", "name_en", "category", "on_hand", "reorder_level"])
        elif choice == "Low Stock Alert":
            rows = reports.low_stock_alert(self.conn)
            self._set_columns(["code", "name_en", "on_hand", "reorder_level"])
        elif choice == "Cashier Daily Statement":
            staff_row = self.conn.execute(
                "SELECT id FROM staff WHERE name=?", (self.cashier_staff_var.get(),)
            ).fetchone()
            try:
                day = date.fromisoformat(self.cashier_date_var.get().strip())
            except ValueError:
                messagebox.showerror("Invalid date", "Use YYYY-MM-DD format.")
                return
            statement = reports.cashier_daily_statement(self.conn, staff_row["id"] if staff_row else 1, day)
            rows = [{"payment_type": k, "count": v["count"], "total": v["total"]}
                    for k, v in statement["by_payment_type"].items()]
            self._set_columns(["payment_type", "count", "total"])
            self.summary_label.configure(
                text=f"{statement['staff_name']} — {statement['date']}: "
                     f"{statement['invoice_count']} invoices, LKR {statement['grand_total']:,.2f} total"
            )
        elif choice == "Credit Outstanding":
            rows = reports.credit_outstanding_summary(self.conn)
            self._set_columns(["name", "phone", "credit_limit", "credit_balance", "available_credit"])
        elif choice == "Returns Summary (30d)":
            rows = reports.returns_summary(self.conn)
            self._set_columns(["name_en", "category", "events", "qty", "refunded"])
        elif choice == "Supplier Summary":
            rows = suppliers_module.supplier_summary(self.conn)
            self._set_columns(["name", "batches_received", "qty_received", "value_received"])
        elif choice == "Cash Sessions (Day Open/Close)":
            rows = [dict(r) for r in cash_drawer_module.session_history(self.conn)]
            self._set_columns(["staff_name", "opened_at", "closed_at", "opening_float",
                                "counted_cash", "expected_cash", "variance"])
        elif choice == "Stock Take History":
            rows = stock_take_module.session_history(self.conn)
            self._set_columns(["category", "staff_name", "started_at", "status",
                                "lines_counted", "lines_with_variance", "total_variance_value",
                                "shortfall_value"])
        else:
            rows = reports.waste_summary(self.conn)
            self._set_columns(["name_en", "category", "events", "qty", "value_lost"])

        columns = self.tree["columns"]
        for r in rows:
            tree_insert(self.tree, [r.get(c, "") for c in columns])
        self._rows = rows

    def export(self):
        if not self._rows:
            messagebox.showwarning("Nothing to export", "Run a report first.")
            return
        path = reports.export_csv(self._rows, db_module.ensure_output_dir() / "report_export.csv")
        messagebox.showinfo("Exported", f"Saved to {path}")

    def backup(self):
        try:
            path = reports.backup_database(self.app.db_path, db_module.ensure_output_dir() / "backups")
        except (OSError, ValueError, sqlite3.Error) as e:
            messagebox.showerror("Backup failed", f"The backup could not be made: {e}")
            return
        messagebox.showinfo("Backup complete", f"Saved and checked:\n{path}\n\n"
                            "Copy the backups folder to a USB drive or cloud folder regularly.")


# --------------------------------------------------------------------------- #
# Customers (credit accounts)
# --------------------------------------------------------------------------- #

def open_customer_registration_dialog(
    parent, conn, *, prefill_phone: str = "", allow_credit_limit: bool = True
) -> sqlite3.Row | None:
    """Shared 'Add Customer' flow: the Customers screen's own "Add
    Customer" button, and the POS screen's on-the-spot registration when a
    phone number typed at checkout doesn't match anyone yet. Phone is
    required - it's this customer's loyalty ID (see customers.py), what
    they'll be identified by at every future checkout, so a customer with
    no phone on file could never be found again. Blocks until the dialog
    closes (a short modal form - fine to use Tkinter's own wait_window
    here) and returns the newly created customer row, or None if
    cancelled.

    allow_credit_limit controls whether the person registering this
    customer gets to choose their credit limit at all - callers pass their
    own _is_admin() here. A Cashier registering someone (at the till, or
    from this screen) always gets the shop's own default credit limit
    (customers_module.get_default_credit_limit) with no way to type a
    different number - letting any cashier hand out an arbitrary credit
    limit on the spot was the actual gap being closed, not just a UI
    nicety. Admin/Owner still sees the normal editable field, pre-filled
    with that same default as a starting point they're free to change."""
    result: dict = {"row": None}
    default_limit = customers_module.get_default_credit_limit(conn)
    dialog = ctk.CTkToplevel(parent)
    dialog.title("Register Loyalty Customer")
    fit_dialog(dialog, 380, 360)
    dialog.configure(fg_color=theme.BG_LIGHT)
    dialog.grab_set()

    body = ctk.CTkScrollableFrame(dialog, fg_color="transparent")
    body.pack(fill="both", expand=True)

    ctk.CTkLabel(
        body, text="Registering makes them a loyalty member - found at future checkouts by the "
                    "phone number below, and eligible for loyalty-only offers.",
        text_color=theme.TEXT_MUTED, font=ctk.CTkFont(size=11), wraplength=320, justify="left",
    ).pack(padx=16, pady=(12, 0))

    fields = {}
    for label, key, default in [("Name:", "name", ""), ("Phone:", "phone", prefill_phone),
                                 ("Address:", "address", "")]:
        ctk.CTkLabel(body, text=label).pack(anchor="w", padx=16, pady=(12, 0))
        v = tk.StringVar(value=default)
        ctk.CTkEntry(body, textvariable=v, width=320).pack(padx=16)
        fields[key] = v

    if allow_credit_limit:
        ctk.CTkLabel(body, text="Credit Limit:").pack(anchor="w", padx=16, pady=(12, 0))
        credit_limit_var = tk.StringVar(value=f"{default_limit:g}")
        ctk.CTkEntry(body, textvariable=credit_limit_var, width=320).pack(padx=16)
    else:
        credit_limit_var = None
        ctk.CTkLabel(
            body,
            text=f"Credit limit: LKR {default_limit:,.2f} (the shop's default for a new customer - "
                 "only Admin/Owner can set a different one, either here or later from the "
                 "Customers screen's \"Edit Credit Limit\").",
            text_color=theme.TEXT_MUTED, font=ctk.CTkFont(size=11), wraplength=320, justify="left",
        ).pack(anchor="w", padx=16, pady=(12, 0))

    def save():
        name = fields["name"].get().strip()
        phone = fields["phone"].get().strip()
        if not name:
            messagebox.showerror("Missing name", "Customer name is required.")
            return
        if not phone:
            messagebox.showerror("Missing phone", "Phone number is required - it's how this customer "
                                                    "gets identified at checkout.")
            return
        if credit_limit_var is not None:
            try:
                limit = float(credit_limit_var.get() or 0)
            except ValueError:
                messagebox.showerror("Invalid credit limit", "Enter a number.")
                return
        else:
            limit = default_limit
        try:
            customer_id = customers_module.add_customer(conn, name, phone, fields["address"].get(), limit)
        except ValueError as e:
            messagebox.showerror("Can't register customer", str(e))
            return
        result["row"] = customers_module.get_customer(conn, customer_id)
        dialog.destroy()

    dialog.protocol("WM_DELETE_WINDOW", dialog.destroy)
    dialog.bind("<Return>", lambda e: save())
    styled_button(dialog, "Save", save, kind="primary", width=140).pack(pady=18)

    parent.wait_window(dialog)
    return result["row"]


class CustomersScreen(BaseScreen):
    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.header("👥 Customers & Credit Accounts", subtitle="Manage loyalty profiles, outstanding credit ledgers, and credit limits")

        self.hint = ctk.CTkLabel(
            self, text="", text_color=theme.TEXT_MUTED, font=ctk.CTkFont(size=11),
            wraplength=760, justify="left",
        )
        self.hint.pack(anchor="w", padx=12, pady=(0, 6))

        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x", padx=12)
        styled_button(top, "Refresh", self.refresh, kind="secondary").pack(side="left")
        styled_button(top, "Add Customer", self.open_add_dialog, kind="primary").pack(side="left", padx=8)
        styled_button(top, "Settle Credit", self.open_settle_dialog, kind="success").pack(side="left", padx=8)
        styled_button(top, "View Statement", self.open_statement_dialog, kind="secondary").pack(side="left", padx=8)
        # Both Admin/Owner-only - see refresh() below, which disables these
        # for a Cashier rather than hiding them, same as InventoryScreen
        # does for its own admin-only buttons.
        self.edit_limit_btn = styled_button(
            top, "Edit Credit Limit", self.open_edit_credit_limit_dialog, kind="secondary")
        self.edit_limit_btn.pack(side="left", padx=8)
        self.default_limit_btn = styled_button(
            top, "Default Credit Limit", self.open_default_credit_limit_dialog, kind="secondary")
        self.default_limit_btn.pack(side="left", padx=8)
        self.loyalty_settings_btn = styled_button(
            top, "Loyalty Settings", self.open_loyalty_settings_dialog, kind="secondary")
        self.loyalty_settings_btn.pack(side="left", padx=8)
        self.issue_voucher_btn = styled_button(
            top, "Issue Voucher", self.open_issue_voucher_dialog, kind="secondary")
        self.issue_voucher_btn.pack(side="left", padx=8)
        self.void_voucher_btn = styled_button(
            top, "Void Voucher", self.open_void_voucher_dialog, kind="secondary")
        self.void_voucher_btn.pack(side="left", padx=8)

        row2 = ctk.CTkFrame(self, fg_color="transparent")
        row2.pack(fill="x", padx=12, pady=(6, 0))
        styled_button(row2, "Edit Details (birthday, category, consent)", self.open_details_dialog,
                      kind="secondary").pack(side="left")
        styled_button(row2, "Special Prices", self.open_special_prices_dialog, kind="secondary").pack(side="left", padx=8)
        styled_button(row2, "Member Card", self.print_member_card, kind="secondary").pack(side="left")
        styled_button(row2, "Customer Summary", self.show_summary, kind="secondary").pack(side="left", padx=8)
        # 3.2: personal data requests (Personal Data Protection Act No. 9 of 2022)
        row3 = ctk.CTkFrame(self, fg_color="transparent")
        row3.pack(fill="x", padx=12, pady=(6, 0))
        styled_button(row3, "Export Customer's Data", self.export_customer_data, kind="secondary").pack(side="left")
        styled_button(row3, "Erase Customer's Details", self.erase_customer, kind="danger").pack(side="left", padx=8)
        styled_button(row3, "Privacy Notice", self.show_privacy_notice, kind="secondary").pack(side="left")
        from . import screens_ext   # 3.4
        for label, fn in (("Referral / WhatsApp", screens_ext.open_customer_extras),
                          ("Feedback", screens_ext.open_feedback_dialog)):
            styled_button(row3, label, lambda f=fn: f(self), kind="secondary").pack(side="left", padx=(8, 0))

        tree_frame = ctk.CTkFrame(self, fg_color="transparent")
        tree_frame.pack(fill="both", expand=True, padx=12, pady=10)
        self.tree = make_treeview(
            tree_frame, ["Name", "Phone", "Segment", "Tier", "Points", "Credit Limit", "Balance Owed",
                         "Available Credit"],
            {"Name": 200, "Phone": 120, "Segment": 100, "Tier": 80, "Points": 80, "Credit Limit": 100,
             "Balance Owed": 100, "Available Credit": 120},
        )
        self.tree.master_frame.pack(fill="both", expand=True)

    def on_show(self):
        self.refresh()

    def _current_role(self) -> str | None:
        if not self.app.logged_in:
            return None
        row = self.conn.execute(
            "SELECT role FROM staff WHERE id=?", (self.app.current_staff_id,)
        ).fetchone()
        return row["role"] if row else None

    def _is_admin(self) -> bool:
        """True when the logged-in person may use this screen's manager buttons
        (SCREEN_PRIVILEGE["customers"] in permissions.py - the Owner can change who has it)."""
        return self.app.logged_in and permissions_module.can(
            self.conn, self.app.current_staff_id, permissions_module.SCREEN_PRIVILEGE["customers"])

    def refresh(self):
        is_admin = self._is_admin()
        self.hint.configure(
            text="Anyone can register a new loyalty customer (they get the shop's default credit "
                 "limit below), settle a payment, or view a statement. Changing a customer's own "
                 "credit limit, or the shop's default for new customers, is Admin/Owner-only "
                 "- log in from the sidebar first."
            if not is_admin else
            "As Admin/Owner, you can also set a different credit limit for a customer while "
            "registering them, change an existing customer's limit, or change the shop's default."
        )
        self.edit_limit_btn.configure(state="normal" if is_admin else "disabled")
        self.default_limit_btn.configure(state="normal" if is_admin else "disabled")
        self.loyalty_settings_btn.configure(state="normal" if is_admin else "disabled")
        self.issue_voucher_btn.configure(state="normal" if is_admin else "disabled")
        self.void_voucher_btn.configure(state="normal" if is_admin else "disabled")
        tree_clear(self.tree)
        try:  # 3.1 customer segments (intelligence layer); the list still shows without them
            from ..intelligence import segments as segments_module
            seg_map = {r["customer_id"]: r["segment"] for r in segments_module.segment_customers(self.conn)}
        except Exception:
            seg_map = {}
        for c in customers_module.list_customers(self.conn):
            available = round(c["credit_limit"] - c["credit_balance"], 2)
            tag = "overdue" if c["credit_limit"] > 0 and c["credit_balance"] >= c["credit_limit"] else None
            tree_insert(
                self.tree,
                (c["name"], c["phone"] or "", seg_map.get(c["id"], ""),
                 (c["tier"] or "").capitalize() if "tier" in c.keys() else "",
                 f"{loyalty_module.balance(self.conn, c['id']):,}", f"{c['credit_limit']:,.2f}",
                 f"{c['credit_balance']:,.2f}", f"{available:,.2f}"),
                tag=tag, iid=str(c["id"]),
            )

    def _need_customer(self):
        cid = self._selected_customer_id()
        if cid is None:
            messagebox.showwarning("No customer selected", "Select a customer in the list first.", parent=self)
        return cid

    def open_details_dialog(self):
        cid = self._need_customer()
        if cid is None:
            return
        c = self.conn.execute("SELECT * FROM customers WHERE id=?", (cid,)).fetchone()
        dialog = ctk.CTkToplevel(self)
        dialog.title(f"Details - {c['name']}")
        fit_dialog(dialog, 400, 400)
        dialog.configure(fg_color=theme.BG_LIGHT)
        dialog.grab_set()
        ctk.CTkLabel(dialog, text="Category", text_color=theme.TEXT_DARK).pack(pady=(14, 0))
        cat_var = tk.StringVar(value=c["category"] or "Retail")
        ctk.CTkOptionMenu(dialog, values=list(customers_ext.CATEGORIES), variable=cat_var, width=260).pack()
        ctk.CTkLabel(dialog, text="Birthday (YYYY-MM-DD or MM-DD)", text_color=theme.TEXT_DARK).pack(pady=(10, 0))
        bday_var = tk.StringVar(value=c["birthday"] or "")
        ctk.CTkEntry(dialog, textvariable=bday_var, width=260).pack()
        ctk.CTkLabel(dialog, text="Email", text_color=theme.TEXT_DARK).pack(pady=(10, 0))
        email_var = tk.StringVar(value=c["email"] or "")
        ctk.CTkEntry(dialog, textvariable=email_var, width=260).pack()
        consent_var = tk.IntVar(value=c["marketing_consent"] or 0)
        ctk.CTkCheckBox(dialog, text="Agrees to receive offers by SMS / email", variable=consent_var).pack(pady=12)

        def save():
            try:
                customers_ext.update_details(self.conn, cid, category=cat_var.get(), birthday=bday_var.get(),
                                             email=email_var.get(), marketing_consent=bool(consent_var.get()))
            except ValueError as e:
                messagebox.showerror("Not saved", str(e), parent=dialog)
                return
            dialog.destroy()
            self.refresh()

        styled_button(dialog, "Save", save, kind="success").pack(pady=6)

    def open_special_prices_dialog(self):
        cid = self._need_customer()
        if cid is None:
            return
        if not self._is_admin():
            messagebox.showwarning("Permission required", "Special prices need Admin / Manager access.", parent=self)
            return
        c = self.conn.execute("SELECT name FROM customers WHERE id=?", (cid,)).fetchone()
        dialog = ctk.CTkToplevel(self)
        dialog.title(f"Special prices - {c['name']}")
        fit_dialog(dialog, 520, 520)
        dialog.configure(fg_color=theme.BG_LIGHT)
        dialog.grab_set()
        tree = make_treeview(dialog, ["Code", "Item", "Normal", "Special"],
                             {"Code": 90, "Item": 200, "Normal": 80, "Special": 80}, rows=12)
        tree.master_frame.pack(fill="both", expand=True, padx=10, pady=10)

        def load():
            tree_clear(tree)
            for r in customers_ext.special_prices(self.conn, cid):
                tree.insert("", "end", iid=str(r["product_id"]), values=(
                    r["code"], r["name_en"], f"{r['cash_price']:,.2f}", f"{r['price']:,.2f}"))

        row = ctk.CTkFrame(dialog, fg_color="transparent")
        row.pack(pady=6)
        code_var, price_var = tk.StringVar(), tk.StringVar()
        ctk.CTkEntry(row, textvariable=code_var, width=120, placeholder_text="item code").pack(side="left")
        ctk.CTkEntry(row, textvariable=price_var, width=90, placeholder_text="price").pack(side="left", padx=6)

        def add():
            p = pos.get_product_by_code(self.conn, code_var.get().strip())
            try:
                if p is None:
                    raise ValueError("No product with that code.")
                customers_ext.set_special_price(self.conn, cid, p["id"], float(price_var.get()))
            except ValueError as e:
                messagebox.showerror("Not saved", str(e), parent=dialog)
                return
            code_var.set("")
            price_var.set("")
            load()

        def remove():
            sel = tree.selection()
            if sel:
                customers_ext.set_special_price(self.conn, cid, int(sel[0]), None)
                load()

        styled_button(row, "Add / Change", add, kind="primary").pack(side="left")
        styled_button(row, "Remove Selected", remove, kind="danger").pack(side="left", padx=6)
        load()

    def export_customer_data(self):
        cid = self._need_customer()
        if cid is None:
            return
        if not permissions_module.can(self.conn, self.app.current_staff_id, "customer.erase"):
            messagebox.showwarning("Owner required", "Only the Owner (or a role given this right) can export "
                                   "a customer's personal data.", parent=self)
            return
        import json
        path = filedialog.asksaveasfilename(parent=self, defaultextension=".json", title="Save customer data",
                                            initialfile=f"customer_{cid}_data.json", filetypes=[("JSON", "*.json")])
        if not path:
            return
        data = customers_ext.export_customer_data(self.conn, cid)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False, default=str)
        audit.record(self.conn, actor_staff_id=self.app.current_staff_id, action="customer.export",
                     details=f"customer #{cid} data exported")
        messagebox.showinfo("Saved", f"Saved to {path}.\nGive it to the customer only after checking who they are.",
                            parent=self)

    def erase_customer(self):
        cid = self._need_customer()
        if cid is None:
            return
        c = self.conn.execute("SELECT name FROM customers WHERE id=?", (cid,)).fetchone()
        if not messagebox.askyesno(
                "Erase customer's details",
                f"Erase the personal details of {c['name']}?\n\nName, phone, address, email, birthday, member "
                "number and special prices are removed for good. Past bills stay (for tax records) but no longer "
                "show who bought. Loyalty points are lost.\n\nThis cannot be undone.", icon="warning", parent=self):
            return
        reason = simpledialog.askstring("Reason", "Reason (e.g. 'customer asked on 20 Dec'):", parent=self) or ""
        try:
            customers_ext.erase_customer(self.conn, cid, staff_id=self.app.current_staff_id, reason=reason)
        except (ValueError, PermissionError) as e:
            messagebox.showerror("Not erased", str(e), parent=self)
            return
        messagebox.showinfo("Done", "The customer's personal details were erased.", parent=self)
        self.refresh()

    def show_privacy_notice(self):
        show_text_report(self, "Privacy notice (print for the counter)", customers_ext.privacy_notice(self.conn))

    def print_member_card(self):
        cid = self._need_customer()
        if cid is None:
            return
        text = customers_ext.member_card_text(self.conn, cid)
        code = customers_ext.ensure_member_code(self.conn, cid)
        if printing_module.is_configured():
            try:
                from .. import vouchers_print
                printing_module.send(printing_module.receipt_bytes(text, cut=False) + vouchers_print.qr_bytes(code)
                                     + printing_module.receipt_bytes("\n", cut=True), printing_module.load_config())
                return
            except Exception as e:
                messagebox.showwarning("Not printed", str(e), parent=self)
        show_text_report(self, "Member card", text)

    def show_summary(self):
        cid = self._need_customer()
        if cid is None:
            return
        c = self.conn.execute("SELECT * FROM customers WHERE id=?", (cid,)).fetchone()
        sm = customers_ext.customer_summary(self.conn, cid)
        lines = [c["name"], "-" * 40, f"Visits          : {sm['visits']}",
                 f"Lifetime spend  : LKR {sm['lifetime_spend']:,.2f}", f"Last 12 months  : LKR {sm['spend_12m']:,.2f}",
                 f"Last visit      : {(sm['last_visit'] or '-')[:16]}", f"Tier            : {(sm['tier'] or '-').capitalize()}",
                 f"Points          : {sm['points']:,}", f"Member code     : {c['member_code'] or '(none yet)'}",
                 f"Offers by SMS   : {'yes' if c['marketing_consent'] else 'no'}"]
        show_text_report(self, "Customer summary", "\n".join(lines))

    def _selected_customer_id(self):
        sel = self.tree.selection()
        return int(sel[0]) if sel else None

    def open_loyalty_settings_dialog(self):
        if not self._is_admin():
            messagebox.showwarning("Permission required", "Loyalty settings require Admin or Owner access.")
            return
        cfg = loyalty_module.settings(self.conn)
        dialog = ctk.CTkToplevel(self)
        dialog.title("Loyalty Settings")
        fit_dialog(dialog, 440, 520)
        dialog.grab_set()

        body = ctk.CTkFrame(dialog, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=20, pady=16)
        enabled_var = tk.BooleanVar(value=bool(cfg["loyalty_enabled"]))
        ctk.CTkCheckBox(body, text="Enable loyalty points", variable=enabled_var).pack(anchor="w", pady=(0, 10))

        fields = {}
        for key, label, value in (
            ("points_per_lkr", "Points earned per LKR:", cfg["loyalty_points_per_lkr"]),
            ("min_purchase", "Minimum purchase (LKR):", cfg["loyalty_min_purchase"]),
            ("points_per_redemption", "Points required per redemption:", cfg["loyalty_points_per_redemption"]),
            ("redemption_value", "LKR value per redemption:", cfg["loyalty_redemption_value_lkr"]),
            ("max_redeem", "Maximum redemption per invoice (LKR):", cfg["loyalty_max_redeem_lkr"]),
            ("expiry_days", "Points expiry days (0 = never):", cfg["loyalty_points_expiry_days"]),
        ):
            ctk.CTkLabel(body, text=label).pack(anchor="w", pady=(6, 2))
            var = tk.StringVar(value=str(value))
            ctk.CTkEntry(body, textvariable=var).pack(fill="x")
            fields[key] = var

        def save():
            try:
                loyalty_module.update_settings(
                    self.conn,
                    enabled=enabled_var.get(),
                    points_per_lkr=float(fields["points_per_lkr"].get()),
                    min_purchase=float(fields["min_purchase"].get()),
                    points_per_redemption=float(fields["points_per_redemption"].get()),
                    redemption_value_lkr=float(fields["redemption_value"].get()),
                    max_redeem_lkr=float(fields["max_redeem"].get()),
                    points_expiry_days=int(fields["expiry_days"].get()),
                )
            except (ValueError, TypeError) as e:
                messagebox.showerror("Invalid loyalty settings", str(e), parent=dialog)
                return
            dialog.destroy()
            messagebox.showinfo("Loyalty settings saved", "The loyalty rules have been updated.")

        styled_button(body, "Save", save, kind="primary").pack(pady=(16, 0))

    def open_issue_voucher_dialog(self):
        if not self._is_admin():
            messagebox.showwarning("Permission required", "Voucher actions require Admin or Owner access.")
            return
        customer_id = self._selected_customer_id()
        if customer_id is None:
            messagebox.showwarning("Select customer", "Select a customer before issuing a voucher.")
            return
        customer = customers_module.get_customer(self.conn, customer_id)
        dialog = ctk.CTkToplevel(self)
        dialog.title("Issue Voucher")
        fit_dialog(dialog, 400, 300)
        dialog.grab_set()
        body = ctk.CTkFrame(dialog, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=20, pady=16)
        ctk.CTkLabel(body, text=f"Customer: {customer['name']}" if customer else "Customer").pack(anchor="w")

        amount_var = tk.StringVar()
        reason_var = tk.StringVar(value="Owner-approved voucher")
        expiry_var = tk.StringVar()
        ctk.CTkLabel(body, text="Amount (LKR):").pack(anchor="w", pady=(12, 2))
        ctk.CTkEntry(body, textvariable=amount_var).pack(fill="x")
        ctk.CTkLabel(body, text="Reason:").pack(anchor="w", pady=(8, 2))
        ctk.CTkEntry(body, textvariable=reason_var).pack(fill="x")
        ctk.CTkLabel(body, text="Expiry date (YYYY-MM-DD, optional):").pack(anchor="w", pady=(8, 2))
        ctk.CTkEntry(body, textvariable=expiry_var).pack(fill="x")

        def issue():
            try:
                expires_at = expiry_var.get().strip() or None
                voucher = loyalty_module.issue_voucher(
                    self.conn,
                    customer_id=customer_id,
                    amount=float(amount_var.get()),
                    reason=reason_var.get().strip(),
                    expires_at=(expires_at + "T23:59:59" if expires_at else None),
                )
            except (ValueError, TypeError) as e:
                messagebox.showerror("Cannot issue voucher", str(e), parent=dialog)
                return
            dialog.destroy()
            messagebox.showinfo("Voucher issued", f"Code: {voucher['code']}\nBalance: LKR {voucher['balance']:,.2f}")

        styled_button(body, "Issue", issue, kind="primary").pack(pady=(16, 0))

    def open_void_voucher_dialog(self):
        if not self._is_admin():
            messagebox.showwarning("Permission required", "Voucher actions require Admin or Owner access.")
            return
        dialog = ctk.CTkToplevel(self)
        dialog.title("Void Voucher")
        fit_dialog(dialog, 400, 220)
        dialog.grab_set()
        body = ctk.CTkFrame(dialog, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=20, pady=16)
        code_var = tk.StringVar()
        reason_var = tk.StringVar()
        ctk.CTkLabel(body, text="Voucher code:").pack(anchor="w")
        ctk.CTkEntry(body, textvariable=code_var).pack(fill="x")
        ctk.CTkLabel(body, text="Void reason:").pack(anchor="w", pady=(8, 2))
        ctk.CTkEntry(body, textvariable=reason_var).pack(fill="x")

        def void_now():
            try:
                voucher = self.conn.execute("SELECT id FROM vouchers WHERE code=?", (code_var.get().strip().upper(),)).fetchone()
                if voucher is None:
                    raise ValueError("Voucher not found.")
                loyalty_module.void_voucher(self.conn, voucher["id"], reason_var.get())
            except (ValueError, sqlite3.Error) as e:
                messagebox.showerror("Cannot void voucher", str(e), parent=dialog)
                return
            dialog.destroy()
            messagebox.showinfo("Voucher voided", "The voucher is now inactive.")

        styled_button(body, "Void", void_now, kind="danger").pack(pady=(16, 0))

    def open_add_dialog(self):
        # A Cashier gets the shop's default credit limit with no way to
        # change it (allow_credit_limit=False shows it as a read-only
        # line instead of an entry) - only Admin/Owner can pick a
        # different one for a new customer here. See
        # open_customer_registration_dialog's own docstring.
        open_customer_registration_dialog(self, self.conn, allow_credit_limit=self._is_admin())
        self.refresh()

    def open_edit_credit_limit_dialog(self):
        if not self._is_admin():
            messagebox.showwarning(
                "Admin required", "Log in as Admin or Owner (sidebar) to change a customer's credit limit.")
            return
        customer_id = self._selected_customer_id()
        if customer_id is None:
            messagebox.showwarning("Select a customer", "Select a customer in the list first.")
            return
        c = customers_module.get_customer(self.conn, customer_id)
        if c is None:
            return
        if c["name"] == "Walk-in":
            messagebox.showinfo(
                "Not applicable",
                "\"Walk-in\" is the anonymous cash-sale customer, not a real registered one - it "
                "never has a credit limit of its own.",
            )
            return

        dialog = ctk.CTkToplevel(self)
        dialog.title(f"Edit Credit Limit — {c['name']}")
        fit_dialog(dialog, 360, 300)
        dialog.configure(fg_color=theme.BG_LIGHT)
        dialog.grab_set()

        body = ctk.CTkScrollableFrame(dialog, fg_color="transparent")
        body.pack(fill="both", expand=True)

        ctk.CTkLabel(body, text=f"{c['name']} ({c['phone'] or 'no phone on file'})",
                     font=ctk.CTkFont(size=14, weight="bold"), text_color=theme.NAVY_DARK).pack(pady=(16, 2))
        ctk.CTkLabel(body, text=f"Currently owes LKR {c['credit_balance']:,.2f} of a "
                                 f"LKR {c['credit_limit']:,.2f} limit.",
                     text_color=theme.TEXT_MUTED, font=ctk.CTkFont(size=11)).pack(pady=(0, 10))

        ctk.CTkLabel(body, text="New credit limit:").pack(anchor="w", padx=20)
        limit_var = tk.StringVar(value=f"{c['credit_limit']:g}")
        ctk.CTkEntry(body, textvariable=limit_var, width=300).pack(padx=20)

        def save():
            try:
                new_limit = float(limit_var.get())
            except ValueError:
                messagebox.showerror("Invalid credit limit", "Enter a number.")
                return
            if new_limit < 0:
                messagebox.showerror("Invalid credit limit", "Credit limit can't be negative.")
                return
            if new_limit < c["credit_balance"] and not messagebox.askyesno(
                "Below current balance",
                f"{c['name']} already owes LKR {c['credit_balance']:,.2f} - more than this new "
                f"limit of LKR {new_limit:,.2f}. They won't be able to buy on credit again until "
                "they pay some of it down. Save anyway?",
            ):
                return
            customers_module.update_customer(
                self.conn, customer_id, c["name"], c["phone"] or "", c["address"] or "", new_limit)
            dialog.destroy()
            self.refresh()

        dialog.bind("<Return>", lambda e: save())
        styled_button(dialog, "Save", save, kind="primary", width=140).pack(pady=18)

    def open_default_credit_limit_dialog(self):
        if not self._is_admin():
            messagebox.showwarning(
                "Admin required", "Log in as Admin or Owner (sidebar) to change the default credit limit.")
            return
        current = customers_module.get_default_credit_limit(self.conn)

        dialog = ctk.CTkToplevel(self)
        dialog.title("Default Credit Limit")
        fit_dialog(dialog, 380, 300)
        dialog.configure(fg_color=theme.BG_LIGHT)
        dialog.grab_set()

        body = ctk.CTkScrollableFrame(dialog, fg_color="transparent")
        body.pack(fill="both", expand=True)

        ctk.CTkLabel(
            body,
            text="This is the credit limit a brand-new customer starts with when a Cashier "
                 "registers them - at the till or from \"Add Customer\" here. Cashiers can't "
                 "choose a different one themselves; Admin/Owner still can, either for one "
                 "customer while registering them, or afterwards with \"Edit Credit Limit\".",
            text_color=theme.TEXT_MUTED, font=ctk.CTkFont(size=11), wraplength=320, justify="left",
        ).pack(padx=16, pady=(16, 10))

        ctk.CTkLabel(body, text="Default credit limit for new customers:").pack(anchor="w", padx=20)
        limit_var = tk.StringVar(value=f"{current:g}")
        ctk.CTkEntry(body, textvariable=limit_var, width=300).pack(padx=20)

        def save():
            try:
                new_default = float(limit_var.get())
            except ValueError:
                messagebox.showerror("Invalid credit limit", "Enter a number.")
                return
            try:
                customers_module.set_default_credit_limit(self.conn, new_default)
            except ValueError as e:
                messagebox.showerror("Invalid credit limit", str(e))
                return
            dialog.destroy()

        dialog.bind("<Return>", lambda e: save())
        styled_button(dialog, "Save", save, kind="primary", width=140).pack(pady=18)

    def open_settle_dialog(self):
        customer_id = self._selected_customer_id()
        if customer_id is None:
            messagebox.showwarning("Select a customer", "Select a customer in the list first.")
            return
        c = customers_module.get_customer(self.conn, customer_id)
        if c is None or c["credit_balance"] <= 0:
            messagebox.showinfo("Nothing owed", f"{c['name'] if c else 'This customer'} has no outstanding balance.")
            return

        dialog = ctk.CTkToplevel(self)
        dialog.title("Settle Credit")
        # Was 260 - technically never NEEDED maximizing (fit_dialog's own
        # docstring explains why: the Save-equivalent button already lives
        # outside the scrollable body, so it's always visible) but still
        # felt visibly cramped for what's on it (an amount, a method
        # dropdown, the button) - reported directly. Taller now so it
        # reads as a normal-sized dialog at a glance, not a fix for
        # anything actually broken.
        fit_dialog(dialog, 360, 340)
        dialog.configure(fg_color=theme.BG_LIGHT)
        dialog.grab_set()

        # See open_add_dialog above (Add Customer) for why fields live in a
        # scrollable body while the button stays directly on `dialog`.
        body = ctk.CTkScrollableFrame(dialog, fg_color="transparent")
        body.pack(fill="both", expand=True)

        ctk.CTkLabel(body, text=f"{c['name']} owes LKR {c['credit_balance']:,.2f}",
                     font=ctk.CTkFont(size=14, weight="bold"), text_color=theme.NAVY_DARK).pack(pady=(16, 10))

        ctk.CTkLabel(body, text="Amount received:").pack(anchor="w", padx=20)
        amount_var = tk.StringVar(value=f"{c['credit_balance']:.2f}")
        ctk.CTkEntry(body, textvariable=amount_var, width=300).pack(padx=20)

        ctk.CTkLabel(body, text="Method:").pack(anchor="w", padx=20, pady=(10, 0))
        method_var = tk.StringVar(value="cash")
        ctk.CTkOptionMenu(body, values=["cash", "card", "cheque"], variable=method_var, width=300).pack(padx=20)

        def save():
            try:
                amount = float(amount_var.get())
            except ValueError:
                messagebox.showerror("Invalid amount", "Enter a number.")
                return
            if amount <= 0 or amount > c["credit_balance"] + 0.01:
                messagebox.showerror("Invalid amount", f"Enter an amount up to LKR {c['credit_balance']:,.2f}.")
                return
            customers_module.settle_credit(self.conn, customer_id, amount, method_var.get())
            dialog.destroy()
            self.refresh()

        dialog.bind("<Return>", lambda e: save())
        styled_button(dialog, "Record Payment", save, kind="success", width=160).pack(pady=18)

    def open_statement_dialog(self):
        customer_id = self._selected_customer_id()
        if customer_id is None:
            messagebox.showwarning("Select a customer", "Select a customer in the list first.")
            return
        c = customers_module.get_customer(self.conn, customer_id)
        rows = customers_module.credit_statement(self.conn, customer_id)

        dialog = ctk.CTkToplevel(self)
        dialog.title(f"Credit Statement — {c['name'] if c else ''}")
        fit_dialog(dialog, 560, 420)
        dialog.configure(fg_color=theme.BG_LIGHT)
        dialog.grab_set()

        stmt_tree = make_treeview(dialog, ["Date", "Description", "Charge", "Payment", "Balance"],
                                   {"Date": 130, "Description": 160, "Charge": 80, "Payment": 80, "Balance": 90})
        stmt_tree.master_frame.pack(fill="both", expand=True, padx=16, pady=16)
        for r in rows:
            tree_insert(stmt_tree, (r["ts"], r["description"], f"{r['charge']:.2f}" if r["charge"] else "",
                                     f"{r['payment']:.2f}" if r["payment"] else "", f"{r['balance']:.2f}"))
        if not rows:
            ctk.CTkLabel(dialog, text="No credit activity yet.", text_color=theme.TEXT_MUTED).pack(pady=10)


# --------------------------------------------------------------------------- #
# Offers (manual, staff-created discounts - see offers.py)
# --------------------------------------------------------------------------- #

class OffersScreen(BaseScreen):
    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.header("🎁 Promotional Offers & Discounts", subtitle="Configure percentage or fixed-amount discounts across products or categories")
        ctk.CTkLabel(
            self, text="Discounts staff set up on purpose - a product or a whole category, for "
                        "everyone or for loyalty members only. Applied automatically at checkout.\n"
                        "(For automatic near-expiry clearance discounts instead, see Promotions & Expiry.)",
            text_color=theme.TEXT_MUTED, font=ctk.CTkFont(size=11), justify="left",
        ).pack(anchor="w", padx=12, pady=(0, 8))

        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x", padx=12)
        styled_button(top, "Refresh", self.refresh, kind="secondary").pack(side="left")
        styled_button(top, "New Offer", self.open_add_dialog, kind="primary").pack(side="left", padx=8)
        styled_button(top, "Turn Off Selected", self.deactivate_selected, kind="danger").pack(side="left", padx=8)

        tree_frame = ctk.CTkFrame(self, fg_color="transparent")
        tree_frame.pack(fill="both", expand=True, padx=12, pady=10)
        self.tree = make_treeview(
            tree_frame, ["Name", "Applies To", "Discount", "For", "Starts", "Ends", "Active"],
            {"Name": 150, "Applies To": 170, "Discount": 80, "For": 90, "Starts": 90, "Ends": 90, "Active": 60},
        )
        self.tree.master_frame.pack(fill="both", expand=True)

    def on_show(self):
        self.refresh()

    def refresh(self):
        tree_clear(self.tree)
        for o in offers_module.list_offers(self.conn):
            applies_to = o["product_name"] if o["product_id"] else f"Category: {o['category']}"
            for_ = "Loyalty only" if o["scope"] == offers_module.SCOPE_LOYALTY else "Everyone"
            tree_insert(
                self.tree,
                (o["name"], applies_to, f"{o['discount_pct']:g}%", for_,
                 o["start_date"] or "-", o["end_date"] or "-", "Yes" if o["active"] else "No"),
                iid=str(o["id"]),
            )

    def _selected_offer_id(self):
        sel = self.tree.selection()
        return int(sel[0]) if sel else None

    def deactivate_selected(self):
        offer_id = self._selected_offer_id()
        if offer_id is None:
            messagebox.showwarning("Select an offer", "Select an offer in the list first.")
            return
        if not messagebox.askyesno(
            "Turn off offer",
            "Turn this offer off? It stops applying at checkout immediately - the offer itself "
            "stays on record (not deleted), so it can be reviewed or turned back on later.",
        ):
            return
        offers_module.set_active(self.conn, offer_id, False)
        self.refresh()

    def open_add_dialog(self):
        dialog = ctk.CTkToplevel(self)
        dialog.title("New Offer")
        fit_dialog(dialog, 420, 620)
        dialog.configure(fg_color=theme.BG_LIGHT)
        dialog.grab_set()

        body = ctk.CTkScrollableFrame(dialog, fg_color="transparent")
        body.pack(fill="both", expand=True)

        ctk.CTkLabel(body, text="Offer name:").pack(anchor="w", padx=16, pady=(14, 0))
        name_var = tk.StringVar()
        ctk.CTkEntry(body, textvariable=name_var, width=340).pack(padx=16)

        ctk.CTkLabel(body, text="Applies to:").pack(anchor="w", padx=16, pady=(12, 0))
        target_kind_var = tk.StringVar(value="One product")
        ctk.CTkOptionMenu(body, values=["One product", "Whole category"], variable=target_kind_var,
                           width=340).pack(padx=16)

        products = self.conn.execute("SELECT id, name_en FROM products WHERE active=1 ORDER BY name_en").fetchall()
        product_names = [p["name_en"] for p in products]
        product_var = tk.StringVar(value=product_names[0] if product_names else "")
        product_menu = SearchableDropdown(body, values=product_names or ["(no products)"],
                                           variable=product_var, width=340, label="Product")
        product_menu.pack(padx=16, pady=(6, 0))

        categories = pos.list_categories(self.conn)
        category_var = tk.StringVar(value=categories[0] if categories else "")
        category_menu = SearchableDropdown(body, values=categories or ["(no categories)"],
                                            variable=category_var, width=340, label="Category")

        def on_target_kind_change(*_a):
            if target_kind_var.get() == "One product":
                category_menu.pack_forget()
                product_menu.pack(padx=16, pady=(6, 0))
            else:
                product_menu.pack_forget()
                category_menu.pack(padx=16, pady=(6, 0))

        target_kind_var.trace_add("write", on_target_kind_change)

        ctk.CTkLabel(body, text="Discount %:").pack(anchor="w", padx=16, pady=(12, 0))
        pct_var = tk.StringVar(value="10")
        ctk.CTkEntry(body, textvariable=pct_var, width=340).pack(padx=16)

        ctk.CTkLabel(body, text="For:").pack(anchor="w", padx=16, pady=(12, 0))
        scope_var = tk.StringVar(value="Everyone")
        ctk.CTkOptionMenu(body, values=["Everyone", "Loyalty members only"], variable=scope_var,
                           width=340).pack(padx=16)

        ctk.CTkLabel(body, text="Starts (YYYY-MM-DD, optional):").pack(anchor="w", padx=16, pady=(12, 0))
        start_var = tk.StringVar()
        ctk.CTkEntry(body, textvariable=start_var, width=340).pack(padx=16)

        ctk.CTkLabel(body, text="Ends (YYYY-MM-DD, optional):").pack(anchor="w", padx=16, pady=(12, 0))
        end_var = tk.StringVar()
        ctk.CTkEntry(body, textvariable=end_var, width=340).pack(padx=16)

        def save():
            name = name_var.get().strip()
            if not name:
                messagebox.showerror("Missing name", "Give this offer a short name.")
                return
            try:
                pct = float(pct_var.get())
            except ValueError:
                messagebox.showerror("Invalid discount", "Discount % must be a number.")
                return

            product_id = None
            category = None
            if target_kind_var.get() == "One product":
                if not products:
                    messagebox.showerror("No products", "There are no active products to pick from.")
                    return
                match = next((p for p in products if p["name_en"] == product_var.get()), None)
                if match is None:
                    messagebox.showerror("Pick a product", "Select a product from the list.")
                    return
                product_id = match["id"]
            else:
                if not categories:
                    messagebox.showerror("No categories", "There are no categories to pick from.")
                    return
                category = category_var.get()

            for label, value in (("Start date", start_var.get()), ("End date", end_var.get())):
                if value.strip():
                    try:
                        date.fromisoformat(value.strip())
                    except ValueError:
                        messagebox.showerror("Invalid date", f"{label} must be in YYYY-MM-DD form.")
                        return

            try:
                offers_module.add_offer(
                    self.conn, name, pct, product_id=product_id, category=category,
                    scope=offers_module.SCOPE_LOYALTY if scope_var.get() == "Loyalty members only"
                    else offers_module.SCOPE_ALL,
                    start_date=start_var.get().strip() or None, end_date=end_var.get().strip() or None,
                )
            except ValueError as e:
                messagebox.showerror("Can't save offer", str(e))
                return
            dialog.destroy()
            self.refresh()

        dialog.bind("<Return>", lambda e: save())
        styled_button(dialog, "Save Offer", save, kind="primary", width=160).pack(pady=18)


# --------------------------------------------------------------------------- #
# Suppliers
# --------------------------------------------------------------------------- #

class SuppliersScreen(BaseScreen):
    """Supplier master records plus the shop's accounts-payable side - not
    every delivery is paid cash on the spot, so this screen also covers:
    paying down what's owed a supplier, a reminder list of cheques given
    to suppliers that haven't cleared yet (so the bank account has the
    funds ready), a running statement per supplier, and sending stock back
    to one. See suppliers.py's module docstring for the full design - it
    deliberately mirrors CustomersScreen's credit-account handling.

    Paying a supplier or returning stock to one is Admin/Owner-only, same
    as receiving stock is in Inventory's "Add / Scan Item" (these are all
    purchasing-side actions, not day-to-day sales-floor ones) - Cheques
    Due and View Statement are just read-only information, so anyone can
    check them."""

    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.header("🚚 Supplier Management", subtitle="Track supplier accounts, outstanding purchase balances, and post-dated cheques")

        self.hint = ctk.CTkLabel(
            self, text="", text_color=theme.TEXT_MUTED, font=ctk.CTkFont(size=11),
            wraplength=760, justify="left",
        )
        self.hint.pack(anchor="w", padx=12, pady=(0, 6))

        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x", padx=12)
        styled_button(top, "Refresh", self.refresh, kind="secondary").pack(side="left")
        styled_button(top, "Add Supplier", self.open_add_dialog, kind="primary").pack(side="left", padx=8)
        styled_button(top, "View Statement", self.open_statement_dialog, kind="secondary").pack(side="left", padx=8)
        styled_button(top, "Cheques Due", self.open_cheques_due_dialog, kind="secondary").pack(side="left", padx=8)
        # Both Admin/Owner-only - see refresh() below, which disables these
        # for a Cashier rather than hiding them, same as everywhere else in
        # this app that gates a button this way.
        self.pay_btn = styled_button(top, "Pay Supplier", self.open_pay_dialog, kind="success")
        self.pay_btn.pack(side="left", padx=8)
        self.return_btn = styled_button(top, "Return to Supplier", self.open_return_dialog, kind="danger")
        self.return_btn.pack(side="left", padx=8)

        tree_frame = ctk.CTkFrame(self, fg_color="transparent")
        tree_frame.pack(fill="both", expand=True, padx=12, pady=10)
        self.tree = make_treeview(
            tree_frame, ["Name", "Phone", "Address", "Payable Balance"],
            {"Name": 200, "Phone": 130, "Address": 240, "Payable Balance": 120},
        )
        self.tree.master_frame.pack(fill="both", expand=True)

    def on_show(self):
        self.refresh()

    def _current_role(self) -> str | None:
        if not self.app.logged_in:
            return None
        row = self.conn.execute(
            "SELECT role FROM staff WHERE id=?", (self.app.current_staff_id,)
        ).fetchone()
        return row["role"] if row else None

    def _is_admin(self) -> bool:
        """True when the logged-in person may use this screen's manager buttons
        (SCREEN_PRIVILEGE["suppliers"] in permissions.py - the Owner can change who has it)."""
        return self.app.logged_in and permissions_module.can(
            self.conn, self.app.current_staff_id, permissions_module.SCREEN_PRIVILEGE["suppliers"])

    def refresh(self):
        is_admin = self._is_admin()
        self.hint.configure(
            text="Anyone can register a new supplier, view a statement, or check cheques due. "
                 "Paying a supplier down or returning stock to one is Admin/Owner-only - log in "
                 "from the sidebar first."
            if not is_admin else
            "As Admin/Owner, you can also record a payment against a supplier's balance or send "
            "stock back to one."
        )
        self.pay_btn.configure(state="normal" if is_admin else "disabled")
        self.return_btn.configure(state="normal" if is_admin else "disabled")
        tree_clear(self.tree)
        for s in suppliers_module.list_suppliers(self.conn):
            tree_insert(
                self.tree,
                (s["name"], s["phone"] or "", s["address"] or "", f"{s['payable_balance']:,.2f}"),
                iid=str(s["id"]),
            )

    def _selected_supplier_id(self):
        sel = self.tree.selection()
        return int(sel[0]) if sel else None

    def open_add_dialog(self):
        dialog = ctk.CTkToplevel(self)
        dialog.title("Add Supplier")
        fit_dialog(dialog, 380, 280)
        dialog.configure(fg_color=theme.BG_LIGHT)
        dialog.grab_set()

        # Fields go in a scrollable body, packed BEFORE the Save button -
        # guarantees the button its own space regardless of Windows display
        # scaling; see open_login_dialog in app.py for the full reasoning.
        body = ctk.CTkScrollableFrame(dialog, fg_color="transparent")
        body.pack(fill="both", expand=True)

        fields = {}
        for label, key in [("Name:", "name"), ("Phone:", "phone"), ("Address:", "address")]:
            ctk.CTkLabel(body, text=label).pack(anchor="w", padx=16, pady=(12, 0))
            v = tk.StringVar(value="")
            ctk.CTkEntry(body, textvariable=v, width=320).pack(padx=16)
            fields[key] = v

        def save():
            name = fields["name"].get().strip()
            if not name:
                messagebox.showerror("Missing name", "Supplier name is required.")
                return
            suppliers_module.add_supplier(self.conn, name, fields["phone"].get(), fields["address"].get())
            dialog.destroy()
            self.refresh()

        dialog.bind("<Return>", lambda e: save())
        styled_button(dialog, "Save", save, kind="primary", width=140).pack(pady=18)

    def open_pay_dialog(self):
        if not self._is_admin():
            messagebox.showwarning("Admin required", "Log in as Admin or Owner (sidebar) to pay a supplier.")
            return
        supplier_id = self._selected_supplier_id()
        if supplier_id is None:
            messagebox.showwarning("Select a supplier", "Select a supplier in the list first.")
            return
        s = suppliers_module.get_supplier(self.conn, supplier_id)
        if s is None or s["payable_balance"] <= 0:
            messagebox.showinfo("Nothing owed", f"{s['name'] if s else 'This supplier'} has no outstanding balance.")
            return

        dialog = ctk.CTkToplevel(self)
        dialog.title("Pay Supplier")
        fit_dialog(dialog, 360, 340)
        dialog.configure(fg_color=theme.BG_LIGHT)
        dialog.grab_set()

        body = ctk.CTkScrollableFrame(dialog, fg_color="transparent")
        body.pack(fill="both", expand=True)

        ctk.CTkLabel(body, text=f"You owe {s['name']} LKR {s['payable_balance']:,.2f}",
                     font=ctk.CTkFont(size=14, weight="bold"), text_color=theme.NAVY_DARK).pack(pady=(16, 10))

        ctk.CTkLabel(body, text="Amount paying:").pack(anchor="w", padx=20)
        amount_var = tk.StringVar(value=f"{s['payable_balance']:.2f}")
        ctk.CTkEntry(body, textvariable=amount_var, width=300).pack(padx=20)

        ctk.CTkLabel(body, text="Method:").pack(anchor="w", padx=20, pady=(10, 0))
        method_var = tk.StringVar(value="cash")
        ctk.CTkOptionMenu(body, values=["cash", "cheque", "bank_transfer"], variable=method_var, width=300).pack(padx=20)

        def save():
            try:
                amount = float(amount_var.get())
            except ValueError:
                messagebox.showerror("Invalid amount", "Enter a number.")
                return
            if amount <= 0 or amount > s["payable_balance"] + 0.01:
                messagebox.showerror("Invalid amount", f"Enter an amount up to LKR {s['payable_balance']:,.2f}.")
                return
            suppliers_module.pay_supplier(self.conn, supplier_id, amount, method_var.get())
            dialog.destroy()
            self.refresh()

        dialog.bind("<Return>", lambda e: save())
        styled_button(dialog, "Record Payment", save, kind="success", width=160).pack(pady=18)

    def open_statement_dialog(self):
        supplier_id = self._selected_supplier_id()
        if supplier_id is None:
            messagebox.showwarning("Select a supplier", "Select a supplier in the list first.")
            return
        s = suppliers_module.get_supplier(self.conn, supplier_id)
        rows = suppliers_module.supplier_statement(self.conn, supplier_id)

        dialog = ctk.CTkToplevel(self)
        dialog.title(f"Supplier Statement — {s['name'] if s else ''}")
        fit_dialog(dialog, 560, 420)
        dialog.configure(fg_color=theme.BG_LIGHT)
        dialog.grab_set()

        stmt_tree = make_treeview(dialog, ["Date", "Description", "Charge", "Payment", "Balance"],
                                   {"Date": 130, "Description": 200, "Charge": 80, "Payment": 80, "Balance": 90})
        stmt_tree.master_frame.pack(fill="both", expand=True, padx=16, pady=16)
        for r in rows:
            tree_insert(stmt_tree, (r["ts"], r["description"], f"{r['charge']:.2f}" if r["charge"] else "",
                                     f"{r['payment']:.2f}" if r["payment"] else "", f"{r['balance']:.2f}"))
        if not rows:
            ctk.CTkLabel(dialog, text="No purchase/payment activity yet.", text_color=theme.TEXT_MUTED).pack(pady=10)

    def open_cheques_due_dialog(self):
        rows = suppliers_module.list_pending_cheques(self.conn)

        dialog = ctk.CTkToplevel(self)
        dialog.title("Cheques Due")
        fit_dialog(dialog, 560, 420)
        dialog.configure(fg_color=theme.BG_LIGHT)
        dialog.grab_set()

        ctk.CTkLabel(
            dialog, text="Cheques given to suppliers that haven't been marked cleared yet - make "
                         "sure the amount is in the bank account by the date shown.",
            text_color=theme.TEXT_MUTED, font=ctk.CTkFont(size=11), wraplength=520, justify="left",
        ).pack(anchor="w", padx=16, pady=(16, 8))

        chq_tree = make_treeview(
            dialog, ["Supplier", "Cheque No.", "Due Date", "Amount"],
            {"Supplier": 180, "Cheque No.": 120, "Due Date": 110, "Amount": 100},
        )
        chq_tree.master_frame.pack(fill="both", expand=True, padx=16, pady=(0, 8))
        for r in rows:
            tree_insert(
                chq_tree,
                (r["supplier_name"], r["cheque_number"] or "-", r["cheque_date"] or "-", f"{r['amount']:,.2f}"),
                iid=str(r["id"]),
            )
        if not rows:
            ctk.CTkLabel(dialog, text="No cheques pending - nothing to remind you about.",
                         text_color=theme.TEXT_MUTED).pack(pady=10)
            return

        def mark_cleared():
            sel = chq_tree.selection()
            if not sel:
                messagebox.showwarning("Select a cheque", "Select a cheque in the list first.")
                return
            suppliers_module.mark_cheque_cleared(self.conn, int(sel[0]))
            dialog.destroy()
            self.open_cheques_due_dialog()

        styled_button(dialog, "Mark Selected as Cleared", mark_cleared, kind="secondary").pack(pady=(0, 16))

    def open_return_dialog(self):
        if not self._is_admin():
            messagebox.showwarning("Admin required", "Log in as Admin or Owner (sidebar) to return stock.")
            return
        supplier_id = self._selected_supplier_id()
        if supplier_id is None:
            messagebox.showwarning("Select a supplier", "Select a supplier in the list first.")
            return
        s = suppliers_module.get_supplier(self.conn, supplier_id)
        batches = self.conn.execute(
            """SELECT b.id, b.batch_no, b.qty_remaining, b.cost_price, p.name_en
               FROM stock_batches b JOIN products p ON p.id = b.product_id
               WHERE b.supplier_id=? AND b.qty_remaining > 0 ORDER BY b.received_date DESC""",
            (supplier_id,),
        ).fetchall()
        if not batches:
            messagebox.showinfo(
                "Nothing to return",
                f"No stock still on hand from {s['name'] if s else 'this supplier'} to send back.")
            return
        labels = [f"{b['batch_no']} - {b['name_en']} ({b['qty_remaining']:g} left)" for b in batches]

        dialog = ctk.CTkToplevel(self)
        dialog.title(f"Return to Supplier — {s['name'] if s else ''}")
        fit_dialog(dialog, 420, 420)
        dialog.configure(fg_color=theme.BG_LIGHT)
        dialog.grab_set()

        body = ctk.CTkScrollableFrame(dialog, fg_color="transparent")
        body.pack(fill="both", expand=True)

        ctk.CTkLabel(body, text="Batch:").pack(anchor="w", padx=16, pady=(16, 0))
        batch_var = tk.StringVar(value=labels[0])
        SearchableDropdown(body, values=labels, variable=batch_var, width=360, label="Batch").pack(padx=16)

        ctk.CTkLabel(body, text="Quantity returning:").pack(anchor="w", padx=16, pady=(12, 0))
        qty_var = tk.StringVar(value="1")
        ctk.CTkEntry(body, textvariable=qty_var, width=360).pack(padx=16)

        ctk.CTkLabel(body, text="Credit amount (blank = qty × cost price):").pack(anchor="w", padx=16, pady=(12, 0))
        credit_var = tk.StringVar()
        ctk.CTkEntry(body, textvariable=credit_var, width=360).pack(padx=16)

        ctk.CTkLabel(body, text="Reason:").pack(anchor="w", padx=16, pady=(12, 0))
        reason_var = tk.StringVar()
        ctk.CTkEntry(body, textvariable=reason_var, width=360).pack(padx=16)

        def save():
            try:
                idx = labels.index(batch_var.get())
                batch = batches[idx]
                qty = float(qty_var.get())
                credit_amount = float(credit_var.get()) if credit_var.get().strip() else None
                suppliers_module.return_to_supplier(
                    self.conn, batch["id"], qty, credit_amount=credit_amount, reason=reason_var.get().strip())
                dialog.destroy()
                self.refresh()
            except ValueError as e:
                messagebox.showerror("Invalid input", str(e))

        dialog.bind("<Return>", lambda e: save())
        styled_button(dialog, "Confirm Return", save, kind="danger", width=160).pack(pady=18)


# --------------------------------------------------------------------------- #
# Staff / cashiers
# --------------------------------------------------------------------------- #

class StaffScreen(BaseScreen):
    """Add cashiers/admins and set them up, without needing a developer to
    reach into the database by hand every time someone new joins the till.
    Everyone can see the list, since a cashier glancing at who's on shift is
    harmless. Adding staff or editing someone's saved contact info needs
    Admin or Owner. Activating/deactivating someone (this app's version of
    "removing" a staff member - see staff.py's docstring for why it's
    deactivate-not-delete) is Owner-only, same as removing an item in
    Inventory - a bigger call than Admin's day-to-day account upkeep.

    Nobody manages anyone else's PIN here anymore - not even the Owner.
    Every account only ever changes its OWN PIN, either directly ("Change
    My PIN" in the sidebar) or via a random one emailed/texted to itself if
    forgotten ("Forgot PIN?" on the Login screen) - see staff.py's module
    docstring for why a "reset someone else's PIN" feature was removed
    (an Admin/Owner being able to silently hand themselves access to any
    account was exactly the kind of thing worth not having at all). What
    THIS screen's "Edit Contact Info" is for: making sure someone actually
    HAS an email/phone on file, so Forgot PIN has somewhere to send their
    reset to if they ever need it.

    There is exactly one Owner account, always - db.py seeds it
    automatically, staff.add_staff refuses to create a second one, and
    staff.set_active refuses to deactivate it, so it can never be created,
    duplicated, or removed from here.

    Every sensitive change made here (adding staff, editing contact info,
    activating/deactivating) is written to the Activity Log (audit.py) with
    who did it, and a best-effort notification (notifications.py) is sent
    to the Owner so nothing has to be discovered after the fact."""

    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.header("👤 Staff & Access Control", subtitle="Manage cashier accounts, role permissions, and access PIN credentials")

        self.hint = ctk.CTkLabel(
            self, text="", font=ctk.CTkFont(size=12), text_color=theme.TEXT_MUTED, wraplength=700,
        )
        self.hint.pack(anchor="w", padx=12, pady=(0, 8))

        # grid, not pack/side="left" - four buttons shrink to fit a narrower
        # window or a scaled-up-DPI screen instead of the last one or two
        # running off the edge.
        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x", padx=12)
        for col in range(4):
            top.grid_columnconfigure(col, weight=1, uniform="staff_top")
        styled_button(top, "Refresh", self.refresh, kind="secondary").grid(
            row=0, column=0, sticky="ew", padx=(0, 4))
        self.add_btn = styled_button(top, "Add Staff", self.open_add_dialog, kind="primary")
        self.add_btn.grid(row=0, column=1, sticky="ew", padx=4)
        self.contact_btn = styled_button(top, "Edit Contact Info", self.open_edit_contact_dialog, kind="secondary")
        self.contact_btn.grid(row=0, column=2, sticky="ew", padx=4)
        self.toggle_btn = styled_button(top, "Activate / Deactivate", self.toggle_active, kind="danger")
        self.toggle_btn.grid(row=0, column=3, sticky="ew", padx=(4, 0))
        self.perm_btn = styled_button(top, "Role Permissions", lambda: open_role_permissions_dialog(self),
                                      kind="secondary")
        self.perm_btn.grid(row=0, column=4, sticky="ew", padx=(8, 0))

        tree_frame = ctk.CTkFrame(self, fg_color="transparent")
        tree_frame.pack(fill="both", expand=True, padx=12, pady=10)
        self.tree = make_treeview(
            tree_frame, ["Name", "Role", "Status"], {"Name": 220, "Role": 120, "Status": 120},
        )
        self.tree.master_frame.pack(fill="both", expand=True)

    def on_show(self):
        self.refresh()

    def _current_role(self) -> str | None:
        if not self.app.logged_in:
            return None
        row = self.conn.execute(
            "SELECT role FROM staff WHERE id=?", (self.app.current_staff_id,)
        ).fetchone()
        return row["role"] if row else None

    def _is_admin(self) -> bool:
        """True for anyone holding "staff.manage" (Admin and Owner by default)."""
        return self.app.logged_in and permissions_module.can(
            self.conn, self.app.current_staff_id, permissions_module.SCREEN_PRIVILEGE["staff"])

    def _is_owner(self) -> bool:
        """Removing (deactivating) a staff member is Owner-only, same as
        removing an item in Inventory - Admin can add staff and fix their
        contact info, but taking someone off the roster is a bigger call
        reserved for the Owner."""
        return self._current_role() == "owner"

    def _actor_label(self) -> str:
        row = self.conn.execute(
            "SELECT name, role FROM staff WHERE id=?", (self.app.current_staff_id,)
        ).fetchone()
        if not row:
            return "Someone"
        return f"{row['role'].capitalize()} {row['name']}"

    def refresh(self):
        is_admin = self._is_admin()
        is_owner = self._is_owner()
        self.hint.configure(
            text="Logged in as " + ("Owner" if is_owner else "Admin")
            + (" - you can add staff, edit contact info, or activate/deactivate someone below."
               if is_owner else
               " - you can add staff or edit contact info. Only the Owner can activate/deactivate a staff member.")
            if is_admin else
            "Only Admin/Owner can add staff or edit contact info, and only the Owner can "
            "activate/deactivate someone - log in from the sidebar first. Anyone can view this list."
        )
        for btn in (self.add_btn, self.contact_btn):
            btn.configure(state="normal" if is_admin else "disabled")
        self.toggle_btn.configure(state="normal" if is_owner else "disabled")
        tree_clear(self.tree)
        for s in staff_module.list_staff(self.conn):
            tree_insert(
                self.tree,
                (s["name"], s["role"].capitalize(), "Active" if s["active"] else "Inactive"),
                iid=str(s["id"]),
            )

    def _require_admin(self) -> bool:
        if self._is_admin():
            return True
        messagebox.showwarning("Admin required", "Log in as Admin or Owner (sidebar) to manage staff.")
        return False

    def open_add_dialog(self):
        if not self._require_admin():
            return
        # "owner" is never offered here - there is exactly one Owner
        # account for the whole shop, seeded automatically (db.py), and
        # staff.add_staff refuses to create a second one even if this
        # dropdown were somehow bypassed.
        dialog = ctk.CTkToplevel(self)
        dialog.title("Add Staff")
        fit_dialog(dialog, 360, 460)
        dialog.configure(fg_color=theme.BG_LIGHT)
        dialog.grab_set()

        # Fields go in a scrollable body, packed BEFORE the Save button -
        # guarantees the button its own space regardless of Windows display
        # scaling; see open_login_dialog in app.py for the full reasoning.
        body = ctk.CTkScrollableFrame(dialog, fg_color="transparent")
        body.pack(fill="both", expand=True)

        ctk.CTkLabel(body, text="Name:").pack(anchor="w", padx=16, pady=(16, 0))
        name_var = tk.StringVar()
        ctk.CTkEntry(body, textvariable=name_var, width=300).pack(padx=16)

        ctk.CTkLabel(body, text="Role:").pack(anchor="w", padx=16, pady=(12, 0))
        role_var = tk.StringVar(value="cashier")
        ctk.CTkOptionMenu(body, values=["cashier", "supervisor", "stock_manager", "accountant", "manager", "admin"],
                          variable=role_var, width=300).pack(padx=16)

        ctk.CTkLabel(body, text="PIN (numbers, used to log in at the till):").pack(
            anchor="w", padx=16, pady=(12, 0))
        pin_var = tk.StringVar()
        ctk.CTkEntry(body, textvariable=pin_var, width=300).pack(padx=16)

        ctk.CTkLabel(body, text="Email (optional - needed for them to use \"Forgot PIN?\" later):").pack(
            anchor="w", padx=16, pady=(12, 0))
        email_var = tk.StringVar()
        ctk.CTkEntry(body, textvariable=email_var, width=300).pack(padx=16)

        ctk.CTkLabel(body, text="Phone (optional - for SMS/WhatsApp, needs Twilio set up):").pack(
            anchor="w", padx=16, pady=(12, 0))
        phone_var = tk.StringVar()
        ctk.CTkEntry(body, textvariable=phone_var, width=300).pack(padx=16)

        def save():
            role = role_var.get()
            pin_saved = pin_var.get().strip()
            try:
                new_id = staff_module.add_staff(
                    self.conn, name_var.get(), role, pin_saved,
                    email=email_var.get(), phone=phone_var.get(),
                )
            except ValueError as e:
                messagebox.showerror("Cannot add staff", str(e))
                return
            name_saved = name_var.get().strip()
            audit.record(
                self.conn, actor_staff_id=self.app.current_staff_id, action="staff.add",
                target_staff_id=new_id, details=f"role={role}",
            )
            notifications.send(
                "SmartGrocer: staff added",
                f"{self._actor_label()} added a new {role} account: {name_saved}.",
            )
            target_email = email_var.get().strip() or None
            target_phone = phone_var.get().strip() or None
            if target_email or target_phone:
                notifications.send(
                    "SmartGrocer: welcome",
                    f"You've been added to SmartGrocer as {role} by {self._actor_label()}. "
                    f"Your login PIN is: {pin_saved}\n\n"
                    "You can change this PIN yourself any time from the sidebar's \"Change My PIN\".",
                    to_email=target_email, to_phone=target_phone,
                )
            dialog.destroy()
            self.refresh()

        dialog.bind("<Return>", lambda e: save())
        styled_button(dialog, "Save", save, kind="primary", width=140).pack(pady=20)

    def open_edit_contact_dialog(self):
        """Lets an Admin/Owner add or correct the email/phone saved for
        someone else - never their PIN. The main reason to use this: a
        cashier who was added without an email/phone has no way to use
        "Forgot PIN?" if they're ever locked out - this gives them one for
        next time. It does not change anyone's PIN by itself."""
        if not self._require_admin():
            return
        sel = self.tree.selection()
        if not sel:
            messagebox.showwarning("No staff selected", "Select a staff member first.")
            return
        staff_id = int(sel[0])
        row = self.conn.execute("SELECT * FROM staff WHERE id=?", (staff_id,)).fetchone()
        if row is None:
            return

        dialog = ctk.CTkToplevel(self)
        dialog.title(f"Edit Contact Info - {row['name']}")
        fit_dialog(dialog, 360, 320)
        dialog.configure(fg_color=theme.BG_LIGHT)
        dialog.grab_set()

        # Fields go in a scrollable body, packed BEFORE the Save button -
        # guarantees the button its own space regardless of Windows display
        # scaling; see open_login_dialog in app.py for the full reasoning.
        body = ctk.CTkScrollableFrame(dialog, fg_color="transparent")
        body.pack(fill="both", expand=True)

        ctk.CTkLabel(body, text="Email:").pack(anchor="w", padx=16, pady=(16, 0))
        email_var = tk.StringVar(value=row["email"] or "")
        ctk.CTkEntry(body, textvariable=email_var, width=300).pack(padx=16)

        ctk.CTkLabel(body, text="Phone:").pack(anchor="w", padx=16, pady=(12, 0))
        phone_var = tk.StringVar(value=row["phone"] or "")
        ctk.CTkEntry(body, textvariable=phone_var, width=300).pack(padx=16)

        ctk.CTkLabel(
            body, text="This doesn't change their PIN - only they can do that, themselves, from "
                        "\"Change My PIN\" or \"Forgot PIN?\".",
            font=ctk.CTkFont(size=10), text_color=theme.TEXT_MUTED, wraplength=320, justify="left",
        ).pack(anchor="w", padx=16, pady=(12, 0))

        def save():
            new_email = email_var.get().strip() or None
            new_phone = phone_var.get().strip() or None
            try:
                staff_module.update_contact(self.conn, staff_id, email_var.get(), phone_var.get())
            except ValueError as e:
                messagebox.showerror("Cannot save", str(e))
                return
            audit.record(
                self.conn, actor_staff_id=self.app.current_staff_id, action="staff.edit_contact",
                target_staff_id=staff_id,
            )
            notifications.send(
                "SmartGrocer: contact info edited",
                f"{self._actor_label()} edited the saved contact info for {row['name']}.",
            )
            # Confirm it TO that person too, at whichever address/number is
            # now on file - so a change they didn't make or expect (not
            # just a PIN change) still reaches them directly, not only the
            # Owner's "who did what" copy above.
            if new_email or new_phone:
                notifications.send(
                    "SmartGrocer: your contact info was updated",
                    f"Your saved email/phone for SmartGrocer was updated by {self._actor_label()}.\n\n"
                    "If you didn't expect this, contact the shop owner.",
                    to_email=new_email, to_phone=new_phone,
                )
            dialog.destroy()
            self.refresh()

        dialog.bind("<Return>", lambda e: save())
        styled_button(dialog, "Save", save, kind="primary", width=140).pack(pady=18)

    def toggle_active(self):
        if not self._is_owner():
            messagebox.showwarning(
                "Owner required", "Only the Owner can activate or deactivate a staff member."
            )
            return
        sel = self.tree.selection()
        if not sel:
            messagebox.showwarning("No staff selected", "Select a staff member first.")
            return
        staff_id = int(sel[0])
        row = self.conn.execute("SELECT * FROM staff WHERE id=?", (staff_id,)).fetchone()
        if row is None:
            return
        if row["active"] and staff_id == self.app.current_staff_id:
            messagebox.showerror("Cannot deactivate", "You cannot deactivate the account you're currently logged in as.")
            return
        new_active = not row["active"]
        try:
            staff_module.set_active(self.conn, staff_id, new_active)
        except ValueError as e:
            # e.g. "The Owner account cannot be deactivated" - there is
            # exactly one Owner, always, and this is enforced in staff.py
            # itself (not just by disabling a button), so this is the real
            # backstop, not just UI dressing.
            messagebox.showerror("Cannot deactivate", str(e))
            return
        audit.record(
            self.conn, actor_staff_id=self.app.current_staff_id,
            action="staff.activate" if new_active else "staff.deactivate",
            target_staff_id=staff_id,
        )
        verb = "activated" if new_active else "deactivated"
        # Owner's copy: who did it, to whom. The affected person's own copy
        # (only if they have contact info on file): what changed to THEIR
        # account - matching how every other account-affecting action here
        # (add, contact edit) also messages the individual, not just the
        # Owner.
        notifications.send(f"SmartGrocer: staff {verb}", f"{self._actor_label()} {verb} {row['name']}.")
        target_email = row["email"] or None
        target_phone = row["phone"] or None
        if target_email or target_phone:
            notifications.send(
                f"SmartGrocer: your account was {verb}",
                f"Your SmartGrocer account was {verb} by {self._actor_label()}.\n\n"
                "If you didn't expect this, contact the shop owner.",
                to_email=target_email, to_phone=target_phone,
            )
        self.refresh()


# --------------------------------------------------------------------------- #
# Multi-till networking
# --------------------------------------------------------------------------- #

class NetworkScreen(BaseScreen):
    """Connect more than one till to the same live data, wired or
    wireless - one PC (the "Main Till") keeps the real database and shares
    it over the shop's network; any other PC ("Cashier Till") connects to
    it here instead of keeping its own separate copy. See netserver.py /
    netclient.py for how the connection itself works; this screen is just
    the on/off switch and pairing UI for it, in the same spirit as the
    Phone Scanner dialog on the POS screen."""

    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.header("🌐 Network & Multi-Till Sync", subtitle="Connect and synchronize multiple cash registers over local network")  # stays fixed at the top, outside the scrollable area below

        # Everything below goes in a scrollable frame, not straight into
        # `self` - this screen has no treeview or other expanding widget to
        # absorb extra space, so on a smaller screen or with Windows display
        # scaling above 100% its content could overflow with no way at all
        # to reach the rest (see DashboardScreen/POSScreen for the fuller
        # explanation of this same fix).
        body = ctk.CTkScrollableFrame(self, fg_color="transparent")
        body.pack(fill="both", expand=True)

        self.hint = ctk.CTkLabel(
            body, text="Connect more than one till to the same stock and sales data - wired Ethernet "
                       "or Wi-Fi both work, this only cares that the tills are on the same network.",
            font=ctk.CTkFont(size=12), text_color=theme.TEXT_MUTED, wraplength=760, justify="left",
        )
        self.hint.pack(anchor="w", padx=12, pady=(0, 10))

        self.status_card = ctk.CTkFrame(body, fg_color=theme.CARD_BG_ALT, corner_radius=10)
        self.status_card.pack(fill="x", padx=12, pady=(0, 14))
        self.status_label = ctk.CTkLabel(
            self.status_card, text="", font=ctk.CTkFont(size=14, weight="bold"),
            text_color=theme.NAVY_DARK, justify="left", wraplength=700,
        )
        self.status_label.pack(anchor="w", padx=16, pady=(14, 4))
        self.status_detail = ctk.CTkLabel(
            self.status_card, text="", font=ctk.CTkFont(size=12), text_color=theme.TEXT_MUTED,
            justify="left", wraplength=700,
        )
        self.status_detail.pack(anchor="w", padx=16, pady=(0, 14))

        btn_row = ctk.CTkFrame(body, fg_color="transparent")
        btn_row.pack(fill="x", padx=12)
        self.share_btn = styled_button(btn_row, "Share This Till's Data", self.start_sharing, kind="primary")
        self.share_btn.pack(side="left")
        self.stop_share_btn = styled_button(btn_row, "Stop Sharing", self.stop_sharing, kind="danger")
        self.stop_share_btn.pack(side="left", padx=8)
        self.connect_btn = styled_button(btn_row, "Connect to Another Till", self.open_connect_dialog,
                                          kind="secondary")
        self.connect_btn.pack(side="left", padx=8)
        self.sync_now_btn = styled_button(btn_row, "Sync Now", self.sync_now, kind="primary")
        self.sync_now_btn.pack(side="left", padx=8)
        self.disconnect_btn = styled_button(btn_row, "Disconnect (Use This PC's Own Data)",
                                             self.disconnect, kind="danger")
        self.disconnect_btn.pack(side="left", padx=8)
        styled_button(btn_row, "Receipt Printer", lambda: open_printer_settings_dialog(self),
                      kind="secondary").pack(side="left", padx=8)
        styled_button(btn_row, "Owner Dashboard", self.open_owner_dashboard,
                      kind="primary").pack(side="left", padx=8)

        setup_row = ctk.CTkFrame(body, fg_color="transparent")
        setup_row.pack(fill="x", padx=12, pady=(10, 0))
        ctk.CTkLabel(setup_row, text="Shop setup:", text_color=theme.TEXT_MUTED).pack(side="left", padx=(0, 6))
        for label, cmd in (("Shop Details", lambda: open_setup_wizard(self, first_run=False)),
                           ("Customer Display", lambda: open_customer_display(self)),
                           ("Scale Labels", lambda: open_scale_settings(self)),
                           ("Backup Copy Folder", lambda: open_backup_copy_settings(self)),
                           ("Check for Updates", lambda: open_update_check(self))):
            styled_button(setup_row, label, cmd, kind="secondary").pack(side="left", padx=4)
        # 3.2: research tools
        research_row = ctk.CTkFrame(body, fg_color="transparent")
        research_row.pack(fill="x", padx=12, pady=(8, 0))
        ctk.CTkLabel(research_row, text="Research:", text_color=theme.TEXT_MUTED).pack(side="left", padx=(0, 6))
        for label, cmd in (("Offline Field Test Report", lambda: open_field_test_report(self)),
                           ("Research Export (anonymised)", lambda: open_research_export(self)),
                           ("Forecast: out-of-stock days", lambda: open_forecast_masking_setting(self))):
            styled_button(research_row, label, cmd, kind="secondary").pack(side="left", padx=4)
        from . import screens_ext   # 3.4
        styled_button(research_row, "Background Jobs & Backup Check", lambda: screens_ext.open_jobs_dialog(self),
                      kind="secondary").pack(side="left", padx=4)

        warning_card = ctk.CTkFrame(body, fg_color=theme.CARD_BG_ALT, corner_radius=8)
        warning_card.pack(fill="x", padx=12, pady=(16, 0))
        ctk.CTkLabel(
            warning_card,
            text="One till has to be the \"Main Till\" - the one whose database is the real one - and "
                 "every other till connects to it as a \"Cashier Till\". Pick whichever PC is least "
                 "likely to be turned off during the day. The first time another till connects, its "
                 "browser/app will show a one-time \"connection not private\" warning, same as the "
                 "phone-scanner feature - that's expected for a private shop network, not a problem.",
            text_color=theme.TEXT_DARK, font=ctk.CTkFont(size=11), wraplength=740, justify="left",
        ).pack(padx=14, pady=12)

    def on_show(self):
        self.refresh()

    def refresh(self):
        is_client = self.app.is_client_till()
        server = self.app.net_server

        if is_client:
            host = self.app.till_config.get("server_host")
            port = self.app.till_config.get("server_port")
            reachable = self.app.conn.ping() if hasattr(self.app.conn, "ping") else False
            is_offline_conn = isinstance(self.app.conn, offline_sync.OfflineConnection)
            pending = self.app.conn.pending_count if is_offline_conn else 0
            self.status_label.configure(
                text=f"Cashier Till - connected to {host}:{port}" if reachable else
                     f"Cashier Till - OFFLINE ({host}:{port} unreachable right now)"
            )
            if reachable:
                self.status_detail.configure(
                    text="This till is using the Main Till's shared data. Disconnect to go back to a "
                         "database that only this PC uses."
                )
            elif is_offline_conn:
                self.status_detail.configure(
                    text=(f"Working offline - {pending} sale(s) queued and will sync automatically "
                          f"once the Main Till is reachable again (checked every 20s), or press \"Sync Now\". "
                          "Selling keeps working from this till's own copy of the shop's data; other changes "
                          "(customers, stock, held carts, settings) wait until the till is back online."
                          if pending else
                          "Working offline - nothing queued yet. Sales made now will sync automatically "
                          "once the Main Till is reachable again, or press \"Sync Now\". Other changes "
                          "(customers, stock, held carts, settings) wait until the till is back online.")
                )
            else:
                self.status_detail.configure(
                    text="Can't reach the Main Till right now - check it's turned on and both PCs are on the "
                         "same network."
                )
        elif server is not None and server.running:
            self.status_label.configure(text="Main Till - sharing this PC's data")
            self.status_detail.configure(
                text=f"Address: {server.url}    Pairing code: {server.pairing_code}\n"
                     f"Connected cashier tills right now: {server.connected_till_count}\n"
                     "On each other till, open the Network screen -> \"Connect to Another Till\" and "
                     "enter this PC's address and pairing code."
            )
        else:
            self.status_label.configure(text="Standalone - this till's data isn't shared")
            self.status_detail.configure(
                text="This is the normal single-till setup: everything stays on this PC. Use "
                     "\"Share This Till's Data\" to let other cashier tills connect to it, or "
                     "\"Connect to Another Till\" if this PC should use another till's data instead."
            )

        self.share_btn.configure(state="disabled" if (is_client or (server and server.running)) else "normal")
        self.stop_share_btn.configure(state="normal" if (server and server.running) else "disabled")
        self.connect_btn.configure(state="disabled" if (is_client or (server and server.running)) else "normal")
        self.disconnect_btn.configure(state="normal" if is_client else "disabled")
        self.sync_now_btn.configure(
            state="normal" if (is_client and isinstance(self.app.conn, offline_sync.OfflineConnection)
                                and not self.app.conn.is_online) else "disabled"
        )

    def start_sharing(self):
        try:
            self.app.start_sharing()
        except OSError as e:
            messagebox.showerror("Could not start sharing", str(e))
            return
        self.refresh()
        messagebox.showinfo(
            "Now sharing",
            f"This till is now the Main Till.\n\nAddress: {self.app.net_server.url}\n"
            f"Pairing code: {self.app.net_server.pairing_code}\n\n"
            "Enter these on each other till's Network screen (\"Connect to Another Till\").",
        )

    def stop_sharing(self):
        if self.app.net_server and self.app.net_server.connected_till_count > 0:
            if not messagebox.askyesno(
                "Cashier tills are connected",
                f"{self.app.net_server.connected_till_count} other till(s) are currently using this "
                "PC's data. Stopping sharing will disconnect them immediately - they won't be able to "
                "ring up sales until reconnected. Stop sharing anyway?",
            ):
                return
        self.app.stop_sharing()
        self.refresh()

    def open_connect_dialog(self):
        dialog = ctk.CTkToplevel(self)
        dialog.title("Connect to Another Till")
        fit_dialog(dialog, 380, 340)
        dialog.configure(fg_color=theme.BG_LIGHT)
        dialog.grab_set()

        # Fields go in a scrollable body, packed BEFORE the Connect button -
        # guarantees the button its own space regardless of Windows display
        # scaling; see open_login_dialog in app.py for the full reasoning.
        body = ctk.CTkScrollableFrame(dialog, fg_color="transparent")
        body.pack(fill="both", expand=True)

        ctk.CTkLabel(
            body, text="Enter the address and pairing code shown on the Main Till's Network screen:",
            wraplength=340, justify="left",
        ).pack(anchor="w", padx=16, pady=(16, 10))

        ctk.CTkLabel(body, text="Main Till address (e.g. 192.168.1.5):").pack(anchor="w", padx=16)
        host_var = tk.StringVar()
        ctk.CTkEntry(body, textvariable=host_var).pack(fill="x", padx=16)

        ctk.CTkLabel(body, text="Port (leave as shown on the Main Till):").pack(anchor="w", padx=16, pady=(10, 0))
        port_var = tk.StringVar(value=str(netserver.DEFAULT_PORT))
        ctk.CTkEntry(body, textvariable=port_var).pack(fill="x", padx=16)

        ctk.CTkLabel(body, text="Pairing code:").pack(anchor="w", padx=16, pady=(10, 0))
        code_var = tk.StringVar()
        ctk.CTkEntry(body, textvariable=code_var).pack(fill="x", padx=16)

        def connect():
            host = host_var.get().strip()
            if not host:
                messagebox.showerror("Invalid input", "Enter the Main Till's address.")
                return
            try:
                port = int(port_var.get().strip())
            except ValueError:
                messagebox.showerror("Invalid input", "Port must be a number.")
                return
            try:
                self.app.connect_to_till(host, port, code_var.get().strip())
            except netclient.RemoteError as e:
                messagebox.showerror("Could not connect", str(e))
                return
            dialog.destroy()
            self.refresh()
            messagebox.showinfo("Connected", "This till is now using the Main Till's shared data.")

        dialog.bind("<Return>", lambda e: connect())
        styled_button(dialog, "Connect", connect, kind="primary", width=140).pack(pady=18)

    def open_owner_dashboard(self):
        """Start the owner dashboard and show the address to open on a phone/laptop on the shop Wi-Fi."""
        try:
            url = self.app.start_dashboard()
        except ImportError:
            messagebox.showerror(
                "Dashboard not installed",
                "The dashboard needs three more packages. On this PC run:\n\n"
                "    venv\\Scripts\\pip install -r requirements.txt\n\nthen restart SmartGrocer.")
            return
        except (ValueError, OSError) as e:
            messagebox.showerror("Can't start the dashboard", str(e))
            return
        messagebox.showinfo(
            "Owner Dashboard",
            f"Open this address on a phone or laptop connected to the shop Wi-Fi:\n\n{url}\n\n"
            "Log in with an Owner or Admin PIN. The first time, the browser warns the connection is "
            "\"not private\" (the certificate is made by this PC, not bought) - choose Advanced, then Continue.")

    def sync_now(self):
        conn = self.app.conn
        if not isinstance(conn, offline_sync.OfflineConnection):
            return
        self.sync_now_btn.configure(state="disabled")

        def work():
            return conn.try_reconnect()

        def done(outcome):
            if outcome["still_offline"]:
                messagebox.showwarning(
                    "Still can't reach the Main Till",
                    "No luck this time" + (f" - {outcome['failed']} transaction(s) remain queued."
                                            if outcome["failed"] else ".") + " Will keep retrying automatically.",
                )
            else:
                messagebox.showinfo(
                    "Synced",
                    f"Reconnected - {outcome['synced']} queued sale(s) synced to the Main Till."
                    if outcome["synced"] else "Reconnected to the Main Till.",
                )
            if outcome.get("review"):
                _show_sync_review(self, conn)
            self.refresh()

        run_in_background(self, work, done, lambda e: (self.sync_now_btn.configure(state="normal"), self.refresh()))

    def disconnect(self):
        if not messagebox.askyesno(
            "Disconnect this till?",
            "This till will go back to using a database that only this PC can see, starting empty "
            "unless it had one before. Any sales made while connected (including anything still queued "
            "offline and not yet synced) stay on the Main Till/this till's own offline queue - they "
            "won't be copied here. Continue?",
        ):
            return
        self.app.disconnect_from_till()
        self.refresh()


# --------------------------------------------------------------------------- #
# Activity log (Owner only)
# --------------------------------------------------------------------------- #

class ActivityLogScreen(BaseScreen):
    """View of every sensitive staff/account action ever taken - who added a
    cashier, who reset whose PIN, who deactivated whom or edited/removed an
    item, and when. This is the "who did that" answer without having to ask
    around - open to Admin as well as Owner, since an Admin managing staff
    day to day benefits from being able to check the same history. Deciding
    who gets NOTIFIED about these actions (the Notification Settings dialog,
    with the SMTP/Twilio credentials in it) stays Owner-only, though - that's
    a higher-trust configuration action than just reading the log."""

    COLUMNS = ["When", "Who", "Role", "Action", "Target", "Details"]
    ACTION_LABELS = {
        "staff.add": "Added staff",
        "staff.pin_reset": "Reset PIN",  # historical - this action is no longer generated (see staff.py)
        "staff.pin_self_change": "Changed own PIN",
        "staff.pin_forgot_reset": "Reset PIN (forgot)",
        "staff.edit_contact": "Edited contact info",
        "staff.activate": "Activated staff",
        "staff.deactivate": "Deactivated staff",
        "product.edit": "Edited item",
        "product.deactivate": "Removed item",
        "product.reactivate": "Restored item",
    }

    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.header("📋 Security & Audit Trail", subtitle="Inspect system events, staff authorizations, PIN updates, and item alterations")

        self.hint = ctk.CTkLabel(
            self, text="", font=ctk.CTkFont(size=12), text_color=theme.TEXT_MUTED, wraplength=760, justify="left",
        )
        self.hint.pack(anchor="w", padx=12, pady=(0, 8))

        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x", padx=12)
        self.refresh_btn = styled_button(top, "Refresh", self.refresh, kind="secondary")
        self.refresh_btn.pack(side="left")
        self.notify_btn = styled_button(top, "Notification Settings", self.open_notification_settings, kind="secondary")
        self.notify_btn.pack(side="left", padx=8)

        tree_frame = ctk.CTkFrame(self, fg_color="transparent")
        tree_frame.pack(fill="both", expand=True, padx=12, pady=10)
        self.tree = make_treeview(
            tree_frame, self.COLUMNS,
            {"When": 140, "Who": 140, "Role": 80, "Action": 150, "Target": 140, "Details": 160},
        )
        self.tree.master_frame.pack(fill="both", expand=True)

    def on_show(self):
        self.refresh()

    def _current_role(self) -> str | None:
        if not self.app.logged_in:
            return None
        row = self.conn.execute(
            "SELECT role FROM staff WHERE id=?", (self.app.current_staff_id,)
        ).fetchone()
        return row["role"] if row else None

    def _is_owner(self) -> bool:
        return self._current_role() == "owner"

    def _can_view(self) -> bool:
        return self.app.logged_in and permissions_module.can(
            self.conn, self.app.current_staff_id, permissions_module.SCREEN_PRIVILEGE["audit"])

    def refresh(self):
        can_view = self._can_view()
        is_owner = self._is_owner()
        self.hint.configure(
            text="Every add/deactivate/PIN-reset staff action and item edit/removal, newest first."
            if can_view else
            "Only Admin/Owner can view the Activity Log - log in from the sidebar first."
        )
        self.refresh_btn.configure(state="normal" if can_view else "disabled")
        self.notify_btn.configure(state="normal" if is_owner else "disabled")
        tree_clear(self.tree)
        if not can_view:
            return
        for row in audit.list_log(self.conn):
            tree_insert(
                self.tree,
                (
                    row["at"],
                    row["actor_name"],
                    row["actor_role"].capitalize(),
                    self.ACTION_LABELS.get(row["action"], row["action"]),
                    row["target_name"] or "",
                    row["details"] or "",
                ),
                iid=str(row["id"]),
            )

    def open_notification_settings(self):
        if not self._is_owner():
            messagebox.showwarning("Owner required", "Log in as Owner (sidebar) to change notification settings.")
            return

        config = notifications.load()

        dialog = ctk.CTkToplevel(self)
        dialog.title("Notification Settings")
        fit_dialog(dialog, 460, 620)
        dialog.configure(fg_color=theme.BG_LIGHT)
        dialog.grab_set()

        scroll = ctk.CTkScrollableFrame(dialog, fg_color="transparent")
        scroll.pack(fill="both", expand=True, padx=4, pady=4)

        def section(text):
            ctk.CTkLabel(
                scroll, text=text, font=ctk.CTkFont(size=13, weight="bold"), text_color=theme.NAVY_DARK,
            ).pack(anchor="w", padx=12, pady=(14, 2))

        def field(label, key, show=None):
            ctk.CTkLabel(scroll, text=label, font=ctk.CTkFont(size=11)).pack(anchor="w", padx=12, pady=(6, 0))
            var = tk.StringVar(value=str(config.get(key, "") or ""))
            ctk.CTkEntry(scroll, textvariable=var, width=400, show=show).pack(padx=12)
            return var

        ctk.CTkLabel(
            scroll,
            text="When an Admin or Owner adds staff, resets a PIN, or activates/deactivates someone, "
                 "send a notification here. Email works right away with a Gmail app password. SMS/"
                 "WhatsApp need a paid Twilio account - leave those blank to skip them.",
            font=ctk.CTkFont(size=11), text_color=theme.TEXT_MUTED, wraplength=400, justify="left",
        ).pack(anchor="w", padx=12, pady=(10, 0))

        section("Email")
        email_enabled_var = tk.BooleanVar(value=bool(config.get("email_enabled")))
        ctk.CTkCheckBox(scroll, text="Enable email notifications", variable=email_enabled_var).pack(
            anchor="w", padx=12, pady=(4, 0))
        smtp_host_var = field("SMTP host (usually smtp.gmail.com):", "smtp_host")
        smtp_port_var = field("SMTP port (usually 587):", "smtp_port")
        smtp_user_var = field("Sending Gmail address:", "smtp_user")
        smtp_pass_var = field("Gmail app password:", "smtp_app_password", show="*")
        owner_email_var = field("Owner's email (receives notifications):", "owner_email")

        section("SMS / WhatsApp (Twilio - optional, paid)")
        sid_var = field("Twilio Account SID:", "twilio_account_sid")
        token_var = field("Twilio Auth Token:", "twilio_auth_token", show="*")
        from_sms_var = field("Twilio SMS number (e.g. +14155551234):", "twilio_from_sms")
        from_wa_var = field("Twilio WhatsApp sender (e.g. whatsapp:+14155238886):", "twilio_from_whatsapp")
        owner_phone_var = field("Owner's phone (receives SMS/WhatsApp, e.g. +94771234567):", "owner_phone")

        # On `dialog`, not `scroll` - same as btn_row below - so both the
        # buttons and the result text are always visible without having to
        # scroll all the way down through this (fairly long) settings form.
        status_label = ctk.CTkLabel(
            dialog, text="", font=ctk.CTkFont(size=11), text_color=theme.TEXT_MUTED,
            wraplength=400, justify="left",
        )
        status_label.pack(anchor="w", padx=12, pady=(6, 0))

        def collect() -> dict:
            return {
                "email_enabled": bool(email_enabled_var.get()),
                "smtp_host": smtp_host_var.get().strip(),
                "smtp_port": int(smtp_port_var.get().strip() or 587) if smtp_port_var.get().strip().isdigit() else 587,
                "smtp_user": smtp_user_var.get().strip(),
                "smtp_app_password": smtp_pass_var.get(),
                "owner_email": owner_email_var.get().strip(),
                "twilio_account_sid": sid_var.get().strip(),
                "twilio_auth_token": token_var.get().strip(),
                "twilio_from_sms": from_sms_var.get().strip(),
                "twilio_from_whatsapp": from_wa_var.get().strip(),
                "owner_phone": owner_phone_var.get().strip(),
            }

        def save():
            notifications.save(collect())
            status_label.configure(text="Saved.", text_color=theme.TEXT_MUTED)

        def send_test():
            notifications.save(collect())
            sent, errors = notifications.send(
                "SmartGrocer: test notification", "This is a test notification from SmartGrocer.", debug=True,
            )
            if sent and not errors:
                status_label.configure(text=f"Saved and sent via: {', '.join(sent)}", text_color=theme.TEXT_MUTED)
            elif sent:
                status_label.configure(
                    text=f"Saved. Sent via: {', '.join(sent)}. Also failed: "
                         + "; ".join(f"{ch} - {why}" for ch, why in errors),
                    text_color=theme.TEXT_MUTED,
                )
            else:
                # Real reasons, not a bare "didn't work" - e.g. Gmail
                # rejecting the app password, so it's fixable without
                # guessing. Every other place in the app that sends a
                # notification deliberately hides this detail (a
                # notification failing must never block the action that
                # triggered it) - here, on this settings screen, showing it
                # is the whole point.
                reason = "; ".join(f"{ch}: {why}" for ch, why in errors) if errors else \
                    "Nothing is filled in above yet."
                status_label.configure(text=f"Saved, but nothing sent - {reason}", text_color=theme.TEXT_MUTED)

        btn_row = ctk.CTkFrame(dialog, fg_color="transparent")
        btn_row.pack(fill="x", padx=12, pady=(4, 12))
        styled_button(btn_row, "Save", save, kind="primary").pack(side="left")
        styled_button(btn_row, "Save & Send Test", send_test, kind="secondary").pack(side="left", padx=8)


def _show_sync_review(parent, conn) -> None:
    """Tell the cashier/owner about offline sales the Main Till could not
    accept automatically (e.g. a product deleted while this till was
    offline), so nobody assumes they synced. Details stay in the outbox;
    nothing is lost."""
    entries = [e for e in conn.sync_log(limit=200) if e["status"] == "review"]
    if not entries:
        return
    lines = [
        f"- {e['local_invoice_no'] or 'entry ' + str(e['id'])} ({e['queued_at']}): {e['last_error']}"
        for e in entries[:10]
    ]
    more = f"\n...and {len(entries) - 10} more." if len(entries) > 10 else ""
    messagebox.showwarning(
        "Some offline sales need checking",
        f"{len(entries)} offline sale(s) could not be added to the Main Till automatically. "
        "They are kept safely on this till. Check them with the Owner:\n\n" + "\n".join(lines) + more,
        parent=parent,
    )


# =========================================================================== #
# Phase 8 (Dec 2026): manager approval, expenses, stock corrections,
# extra barcodes, multi-item deliveries, receipt printer.
# The business rules live in permissions.py, expenses.py, inventory.py,
# purchases.py and printing.py - these are only the windows around them.
# =========================================================================== #

from .. import expenses as expenses_module  # noqa: E402
from .. import inventory as inventory_module  # noqa: E402
from .. import permissions as permissions_module  # noqa: E402
from .. import printing as printing_module  # noqa: E402
from .. import purchases as purchases_module  # noqa: E402


def ask_manager_approval(parent, conn, permission: str, *, for_staff_id, details: str = "",
                         owner_only: bool = False) -> bool:
    """Modal 'Manager approval' box: an Admin (or the Owner, if owner_only)
    picks their name and types their PIN. Returns True if approved. The
    approval is written to the Activity Log by permissions.approve."""
    managers = [m for m in permissions_module.managers(conn, permission)
                if (not owner_only or m["role"] == "owner") and m["id"] != for_staff_id]
    if not managers:
        messagebox.showerror("No manager account", "Nobody else on the staff list is allowed to approve this.")
        return False
    dialog = ctk.CTkToplevel(parent)
    dialog.title("Manager approval")
    fit_dialog(dialog, 360, 260)
    dialog.configure(fg_color=theme.BG_LIGHT)
    dialog.grab_set()
    who = "the Owner" if owner_only else "an Admin or the Owner"
    ctk.CTkLabel(dialog, text=f"This needs approval from {who}.", text_color=theme.TEXT_DARK,
                 font=ctk.CTkFont(size=13, weight="bold")).pack(anchor="w", padx=16, pady=(16, 6))
    names = [f"{m['name']} ({m['role']})" for m in managers]
    who_var = tk.StringVar(value=names[0])
    ctk.CTkOptionMenu(dialog, values=names, variable=who_var, width=300).pack(padx=16)
    ctk.CTkLabel(dialog, text="Their PIN:", text_color=theme.TEXT_DARK).pack(anchor="w", padx=16, pady=(10, 0))
    pin_var = tk.StringVar()
    pin_entry = ctk.CTkEntry(dialog, textvariable=pin_var, width=300, show="●")
    pin_entry.pack(padx=16)
    pin_entry.focus_set()
    result = {"ok": False}

    def submit():
        manager = managers[names.index(who_var.get())]
        minutes = staff_module.lockout_minutes_left(conn, manager["id"])
        if minutes:
            messagebox.showerror("Account Locked", f"{manager['name']}'s account is locked for {minutes} more minute(s).",
                                 parent=dialog)
            return
        if permissions_module.approve(conn, manager_id=manager["id"], pin=pin_var.get().strip(),
                                      permission=permission, for_staff_id=for_staff_id, details=details):
            result["ok"] = True
            dialog.destroy()
        else:
            messagebox.showerror("Not approved", "Wrong PIN, or that person can't approve this.", parent=dialog)
            pin_var.set("")

    dialog.bind("<Return>", lambda e: submit())
    styled_button(dialog, "Approve", submit, kind="primary").pack(pady=14)
    dialog.wait_window()
    return result["ok"]


def print_receipt_for(parent, conn, invoice_id: int, *, duplicate: bool = False) -> None:
    """Print on the thermal printer if one is set up; otherwise open the text
    receipt for printing (the old behaviour). Never raises."""
    try:
        if printing_module.is_configured():
            printing_module.print_invoice(conn, invoice_id, duplicate=duplicate)
            return
        path = receipts_module.save_receipt(conn, invoice_id)
        if duplicate:
            path.write_text(receipts_module.build_receipt_text(conn, invoice_id, duplicate=True), encoding="utf-8")
        receipts_module.open_for_printing(path)
    except Exception as e:  # printer off, out of paper, not set up...
        messagebox.showwarning("Receipt not printed",
                               f"The sale is saved, but the receipt didn't print: {e}\n\n"
                               "Check the printer, then use Reprint.", parent=parent)


def open_printer_settings_dialog(parent) -> None:
    config = printing_module.load_config()
    dialog = ctk.CTkToplevel(parent)
    dialog.title("Receipt Printer")
    fit_dialog(dialog, 420, 520)
    dialog.configure(fg_color=theme.BG_LIGHT)
    dialog.grab_set()
    body = ctk.CTkScrollableFrame(dialog, fg_color="transparent")
    body.pack(fill="both", expand=True)
    modes = {"No thermal printer (open receipt to print)": "none", "Printer installed in Windows": "windows",
             "Network / Wi-Fi printer (IP address)": "network"}
    mode_label = next((k for k, v in modes.items() if v == config["mode"]), list(modes)[0])
    ctk.CTkLabel(body, text="How is the receipt printer connected?").pack(anchor="w", padx=16, pady=(14, 0))
    mode_var = tk.StringVar(value=mode_label)
    ctk.CTkOptionMenu(body, values=list(modes), variable=mode_var, width=360).pack(padx=16)
    ctk.CTkLabel(body, text="Windows printer name (exactly as in Settings > Printers):").pack(anchor="w", padx=16, pady=(12, 0))
    name_var = tk.StringVar(value=config["printer_name"])
    ctk.CTkEntry(body, textvariable=name_var, width=360).pack(padx=16)
    ctk.CTkLabel(body, text="Network printer IP address (port 9100):").pack(anchor="w", padx=16, pady=(12, 0))
    host_var = tk.StringVar(value=config["host"])
    ctk.CTkEntry(body, textvariable=host_var, width=360).pack(padx=16)
    drawer_var = tk.BooleanVar(value=bool(config["open_drawer_on_cash"]))
    ctk.CTkCheckBox(body, text="Open the cash drawer after a cash sale", variable=drawer_var).pack(anchor="w", padx=16, pady=14)

    def current() -> dict:
        return {"mode": modes[mode_var.get()], "printer_name": name_var.get().strip(),
                "host": host_var.get().strip(), "open_drawer_on_cash": drawer_var.get()}

    def save():
        try:
            printing_module.save_config(current())
        except ValueError as e:
            messagebox.showerror("Check the settings", str(e), parent=dialog)
            return
        messagebox.showinfo("Saved", "Printer settings saved for this till.", parent=dialog)
        dialog.destroy()

    def test():
        cfg = {**printing_module.load_config(), **current()}
        try:
            printing_module.send(printing_module.receipt_bytes(
                "SmartGrocer\nPrinter test\n" + "-" * 32 + "\nIf you can read this, printing works.", open_drawer=False), cfg)
        except Exception as e:
            messagebox.showerror("Test failed", str(e), parent=dialog)
            return
        messagebox.showinfo("Sent", "A test page was sent to the printer.", parent=dialog)

    row = ctk.CTkFrame(dialog, fg_color="transparent")
    row.pack(pady=12)
    styled_button(row, "Print Test Page", test, kind="secondary").pack(side="left", padx=6)
    styled_button(row, "Save", save, kind="primary").pack(side="left", padx=6)


def open_write_off_dialog(screen, product_id: int) -> None:
    """Write off (expired/damaged/...) or correct the stock of one product."""
    conn = screen.conn
    product = conn.execute("SELECT * FROM products WHERE id=?", (product_id,)).fetchone()
    if product is None:
        return
    dialog = ctk.CTkToplevel(screen)
    dialog.title(f"Write Off / Correct Stock - {product['name_en']}")
    fit_dialog(dialog, 440, 470)
    dialog.configure(fg_color=theme.BG_LIGHT)
    dialog.grab_set()
    on_hand = pos.get_stock_on_hand(conn, product_id)
    ctk.CTkLabel(dialog, text=f"{product['name_en']}  -  on hand now: {on_hand:g} {product['unit']}",
                 text_color=theme.TEXT_DARK, font=ctk.CTkFont(size=13, weight="bold")).pack(anchor="w", padx=16, pady=(16, 8))
    kinds = ["Write off (loss)", "Correct count: ADD stock", "Correct count: REMOVE stock"]
    kind_var = tk.StringVar(value=kinds[0])
    ctk.CTkOptionMenu(dialog, values=kinds, variable=kind_var, width=380).pack(padx=16)
    ctk.CTkLabel(dialog, text="Quantity:").pack(anchor="w", padx=16, pady=(12, 0))
    qty_var = tk.StringVar()
    ctk.CTkEntry(dialog, textvariable=qty_var, width=380).pack(padx=16)
    ctk.CTkLabel(dialog, text="Write-off reason:").pack(anchor="w", padx=16, pady=(12, 0))
    reason_var = tk.StringVar(value="expired")
    ctk.CTkOptionMenu(dialog, values=list(inventory_module.WRITE_OFF_REASONS), variable=reason_var,
                      width=380).pack(padx=16)
    ctk.CTkLabel(dialog, text="Note (required for a correction):").pack(anchor="w", padx=16, pady=(12, 0))
    note_var = tk.StringVar()
    ctk.CTkEntry(dialog, textvariable=note_var, width=380).pack(padx=16)

    def save():
        staff_id = screen.app.current_staff_id
        permission = "stock.write_off" if kind_var.get() == kinds[0] else "stock.adjust"
        if not permissions_module.can(conn, staff_id, permission):
            if permission not in permissions_module.APPROVABLE or not ask_manager_approval(
                    dialog, conn, permission, for_staff_id=staff_id, details=product["name_en"]):
                messagebox.showwarning("Not allowed", "This needs an Admin or the Owner.", parent=dialog)
                return
        try:
            qty = float(qty_var.get())
            if kind_var.get() == kinds[0]:
                lost = inventory_module.write_off(conn, product_id, qty, reason_var.get(), note=note_var.get(),
                                                  staff_id=staff_id)
                msg = f"Written off {qty:g}. Value lost at cost: LKR {lost:,.2f}"
            else:
                change = qty if kind_var.get() == kinds[1] else -qty
                try:  # 3.0: corrections worth more than the shop's limit wait for approval
                    catalog_ext.request_adjustment(conn, product_id, change, reason=note_var.get(), staff_id=staff_id)
                    msg = f"Stock corrected by {change:+g}."
                except catalog_ext.AdjustmentPending as pending:
                    msg = str(pending)
        except ValueError as e:
            messagebox.showerror("Can't save", str(e), parent=dialog)
            return
        messagebox.showinfo("Saved", msg, parent=dialog)
        dialog.destroy()
        screen.refresh()

    styled_button(dialog, "Save", save, kind="danger").pack(pady=16)


def open_barcodes_dialog(screen, product_id: int) -> None:
    conn = screen.conn
    product = conn.execute("SELECT * FROM products WHERE id=?", (product_id,)).fetchone()
    if product is None:
        return
    dialog = ctk.CTkToplevel(screen)
    dialog.title(f"Barcodes - {product['name_en']}")
    fit_dialog(dialog, 420, 420)
    dialog.configure(fg_color=theme.BG_LIGHT)
    dialog.grab_set()
    ctk.CTkLabel(dialog, text=f"Main code: {product['code']}", text_color=theme.TEXT_DARK).pack(anchor="w", padx=16, pady=(16, 4))
    ctk.CTkLabel(dialog, text="Extra barcodes (scan any of them at checkout):",
                 text_color=theme.TEXT_MUTED).pack(anchor="w", padx=16)
    tree = make_treeview(dialog, ["Barcode"], {"Barcode": 340}, rows=8)
    tree.master_frame.pack(fill="both", expand=True, padx=16, pady=8)

    def refresh():
        tree_clear(tree)
        for b in pos.list_barcodes(conn, product_id):
            tree_insert(tree, (b,), iid=b)

    entry_var = tk.StringVar()
    row = ctk.CTkFrame(dialog, fg_color="transparent")
    row.pack(fill="x", padx=16, pady=(0, 12))
    entry = ctk.CTkEntry(row, textvariable=entry_var, width=200, placeholder_text="Scan or type barcode")
    entry.pack(side="left")
    entry.focus_set()

    def add():
        try:
            pos.add_barcode(conn, product_id, entry_var.get())
        except ValueError as e:
            messagebox.showerror("Can't add", str(e), parent=dialog)
            return
        entry_var.set("")
        refresh()

    def remove():
        sel = tree.selection()
        if sel:
            pos.remove_barcode(conn, sel[0])
            refresh()

    entry.bind("<Return>", lambda e: add())
    styled_button(row, "Add", add, kind="primary").pack(side="left", padx=6)
    styled_button(row, "Remove Selected", remove, kind="danger").pack(side="left")
    refresh()


def open_field_test_report(screen) -> None:
    """3.2 (Objective 6b): measurements for the offline field test - see
    docs/FIELD_TEST_PROTOCOL.md for how to run the test at the shop."""
    from .. import field_test, offline_sync
    mirror = offline_sync.mirror_db_path(screen.app.db_path)
    if not mirror.exists():
        picked = filedialog.askopenfilename(parent=screen, title="Choose the Cashier Till's offline_mirror.db",
                                            filetypes=[("SQLite database", "*.db"), ("All files", "*.*")])
        if not picked:
            return
        mirror = Path(picked)
    start = simpledialog.askstring("Field test", "Test start date (YYYY-MM-DD, blank = everything):", parent=screen)
    if start is None:
        return
    try:
        rep = field_test.report(mirror, screen.conn, start=start.strip() or None)
    except (OSError, ValueError, sqlite3.Error) as e:
        messagebox.showerror("Field test", str(e), parent=screen)
        return
    text = field_test.as_text(rep)
    show_text_report(screen, "Offline field test", text)
    path = filedialog.asksaveasfilename(parent=screen, title="Save the field test result (optional)",
                                        defaultextension=".json", initialfile=f"field_test_{date.today()}.json",
                                        filetypes=[("JSON", "*.json")])
    if path:
        import json
        with open(path, "w", encoding="utf-8") as f:
            json.dump(rep, f, indent=2, default=str)


def open_research_export(screen) -> None:
    from .. import research_export
    if not permissions_module.can(screen.conn, screen.app.current_staff_id, "customer.erase"):
        messagebox.showwarning("Owner required", "Only the Owner can make a research export.", parent=screen)
        return
    if not isinstance(screen.conn, sqlite3.Connection):
        messagebox.showwarning("Main Till only", "Make the research export on the Main Till.", parent=screen)
        return
    folder = filedialog.askdirectory(parent=screen, title="Folder for the research export (not inside OneDrive)")
    if not folder:
        return

    def done(path):
        messagebox.showinfo("Research export", f"Saved in:\n{path}\n\nNames, phone numbers and other personal "
                            "details were removed. Read README.txt there for what each file holds.", parent=screen)
    run_in_background(screen, lambda: research_export.export(screen.conn, folder), done,
                      lambda e: messagebox.showerror("Research export", str(e), parent=screen))


def open_forecast_masking_setting(screen) -> None:
    from ..intelligence import availability
    on = availability.mask_enabled(screen.conn)
    if messagebox.askyesno("Forecasts and out-of-stock days", (
            "Days when an item was out of stock show zero sales, but people still wanted it. If those days are "
            "used as they are, forecasts order too little.\n\nWhen this is ON, the reorder list replaces "
            "out-of-stock days with the item's usual sales before forecasting. (The thesis results were made "
            f"with it OFF.)\n\nNow: {'ON' if on else 'OFF'}.\n\nTurn it ON?"), parent=screen):
        settings_store.set(screen.conn, "forecast_mask_unavailable", "1")
    else:
        settings_store.set(screen.conn, "forecast_mask_unavailable", "0")


def open_shelf_check_dialog(screen) -> None:
    """3.3: products whose shelf may not match the records - customers took
    newer packs from the back, or old and new printed prices are mixed.
    Staff look at the shelf, then count by date / price or confirm it matches."""
    conn = screen.conn
    dialog = ctk.CTkToplevel(screen)
    dialog.title("Shelf Check")
    fit_dialog(dialog, 860, 560)
    dialog.configure(fg_color=theme.BG_LIGHT)
    dialog.grab_set()
    ctk.CTkLabel(dialog, wraplength=820, justify="left", text=(
        "Customers often take packs from the back of the shelf, so older packs can stay behind while the records "
        "say they were sold. Check these items: bring older packs to the front, keep packs with different printed "
        "prices apart, then 'Count by date / price' (or 'Shelf matches' if all is right). Items flagged 'Till' "
        "had a pack sold that the records didn't expect.")).pack(anchor="w", padx=16, pady=(12, 4))
    tree = make_treeview(dialog, ["Item", "Code", "In stock", "Oldest expiry", "Why"],
                         {"Item": 200, "Code": 110, "In stock": 70, "Oldest expiry": 100, "Why": 330}, rows=12)
    tree.master_frame.pack(fill="both", expand=True, padx=16, pady=6)

    def load():
        tree_clear(tree)
        for it in shelf_module.check_list(conn):
            tag = "overdue" if "till" in it["reasons"] else ("critical_3day" if "rotation" in it["reasons"] else None)
            tree_insert(tree, (it["name"], it["code"], f"{it['qty']:g}", it["oldest_expiry"] or "-", it["why"]),
                        tag=tag, iid=str(it["product_id"]))

    def selected():
        sel = tree.selection()
        if not sel:
            messagebox.showinfo("Select", "Select an item first.", parent=dialog)
            return None
        return int(sel[0])

    def count():
        pid = selected()
        if pid is not None:
            open_shelf_count_dialog(screen, pid, on_done=load, parent=dialog)

    def matches():
        pid = selected()
        if pid is not None:
            shelf_module.dismiss(conn, pid, staff_id=screen.app.current_staff_id)
            load()

    row = ctk.CTkFrame(dialog, fg_color="transparent")
    row.pack(pady=10)
    styled_button(row, "Count by date / price", count, kind="primary").pack(side="left", padx=6)
    styled_button(row, "Shelf matches", matches, kind="secondary").pack(side="left", padx=6)
    styled_button(row, "Close", dialog.destroy, kind="secondary").pack(side="left", padx=6)
    load()


def open_shelf_count_dialog(screen, product_id: int, on_done=None, parent=None) -> None:
    """Count packs on the shelf for each expiry date / printed price; the
    system moves quantities between batches to match (shelf.recount)."""
    conn = screen.conn
    if not permissions_module.can(conn, screen.app.current_staff_id, "stock.adjust"):
        messagebox.showwarning("Not allowed", "Ask a manager or the Owner to save shelf counts.", parent=parent)
        return
    p = conn.execute("SELECT name_en, cash_price FROM products WHERE id=?", (product_id,)).fetchone()
    cands = shelf_module.recount_candidates(conn, product_id)
    if not cands:
        messagebox.showinfo("Shelf count", "No recent batches to count for this item.", parent=parent)
        return
    win = ctk.CTkToplevel(parent or screen)
    win.title(f"Count on the shelf - {p['name_en']}")
    fit_dialog(win, 640, 520)
    win.configure(fg_color=theme.BG_LIGHT)
    win.grab_set()
    ctk.CTkLabel(win, wraplength=600, justify="left", text=(
        "Count the packs on the shelf (and in the store room) for each expiry date / printed price. Leave a box as it "
        "is if you didn't check that batch. Packs you can't match to any line: add them to the closest date.")
                 ).pack(anchor="w", padx=16, pady=(12, 6))
    body = ctk.CTkScrollableFrame(win, fg_color="transparent")
    body.pack(fill="both", expand=True, padx=16)
    entries = {}
    for c in cands:
        r = ctk.CTkFrame(body, fg_color="transparent")
        r.pack(fill="x", pady=3)
        price = c["marked_price"] if c["marked_price"] is not None else p["cash_price"]
        src = expiry_module.SOURCE_LABELS.get(c["expiry_source"], c["expiry_source"])
        ctk.CTkLabel(r, width=430, anchor="w", text=(
            f"Expiry {c['expiry_date'] or 'none'} ({src}) - LKR {price:,.2f}"
            f"{' printed' if c['marked_price'] is not None else ''} - received {c['received_date']} - "
            f"records: {c['qty_remaining']:g}")).pack(side="left")
        v = tk.StringVar(value=f"{c['qty_remaining']:g}")
        ctk.CTkEntry(r, textvariable=v, width=80).pack(side="left", padx=8)
        entries[c["id"]] = (v, c["qty_remaining"])

    def save():
        counts = {}
        try:
            for bid, (v, old) in entries.items():
                txt = v.get().strip()
                if txt == "":
                    continue
                q = float(txt)
                if abs(q - float(old)) > 1e-9:
                    counts[bid] = q
        except ValueError:
            messagebox.showerror("Count", "Counts must be numbers.", parent=win)
            return
        if not counts:
            shelf_module.dismiss(conn, product_id, staff_id=screen.app.current_staff_id)
            win.destroy()
            if on_done:
                on_done()
            return
        try:
            res = shelf_module.recount(conn, product_id, counts, staff_id=screen.app.current_staff_id)
        except ValueError as e:
            messagebox.showerror("Count", str(e), parent=win)
            return
        msg = f"Saved. {res['moved']:g} unit(s) moved between dates/prices."
        if abs(res["difference"]) > 1e-9:
            msg += f"\nTotal stock changed by {res['difference']:+g} (recorded as a stock count)."
        messagebox.showinfo("Shelf count", msg, parent=win)
        win.destroy()
        screen.refresh()
        if on_done:
            on_done()

    styled_button(win, "Save count", save, kind="success").pack(pady=12)


def open_expired_stock_dialog(screen) -> None:
    """3.2: batches past their expiry that still have stock. Staff take them
    off the shelf and confirm (written off as 'expired', found by the expiry
    check), or correct the date if the pack shows a later one."""
    conn = screen.conn
    dialog = ctk.CTkToplevel(screen)
    dialog.title("Expired Stock - remove from shelf")
    fit_dialog(dialog, 860, 560)
    dialog.configure(fg_color=theme.BG_LIGHT)
    dialog.grab_set()
    info = ctk.CTkLabel(dialog, text="", wraplength=820, justify="left")
    info.pack(anchor="w", padx=16, pady=(12, 4))
    tree = make_treeview(dialog, ["Item", "Batch", "Expiry", "Days over", "Qty", "Value", "Date from", "What to do"],
                         {"Item": 190, "Batch": 90, "Expiry": 85, "Days over": 70, "Qty": 55, "Value": 80,
                          "Date from": 130, "What to do": 200}, rows=12)
    tree.configure(selectmode="extended")
    tree.master_frame.pack(fill="both", expand=True, padx=16, pady=6)

    def load():
        tree_clear(tree)
        items = waste_module.expired_stock(conn)
        for it in items:
            tree_insert(tree, (it["name_en"], it["batch_no"] or "", it["expiry_date"], it["days_over"],
                               f"{it['qty_remaining']:g}", f"{it['value']:,.2f}",
                               expiry_module.SOURCE_LABELS.get(it["expiry_source"], it["expiry_source"]),
                               it["action"]), tag="overdue" if it["exact"] else "critical_3day", iid=str(it["batch_id"]))
        total = sum(i["value"] for i in items)
        info.configure(text=(f"{len(items)} expired batch(es) still in stock, LKR {total:,.2f} at cost. "
                             "Take them off the shelf, select them and press 'Removed - write off'. "
                             "If the pack shows a later date (common when the date was only estimated), "
                             "use 'Correct date'.") if items else "No expired stock. Well done.")

    def remove():
        sel = [int(i) for i in tree.selection()]
        if not sel:
            messagebox.showinfo("Select", "Select the batches you have taken off the shelf.", parent=dialog)
            return
        if not permissions_module.can(conn, screen.app.current_staff_id, "stock.write_off"):
            messagebox.showwarning("Not allowed", "Ask a manager or the Owner to confirm write-offs.", parent=dialog)
            return
        if not messagebox.askyesno("Write off", f"Write off {len(sel)} batch(es) as expired?", parent=dialog):
            return
        lost = waste_module.remove_expired(conn, sel, staff_id=screen.app.current_staff_id)
        messagebox.showinfo("Done", f"Written off: LKR {lost:,.2f} at cost.", parent=dialog)
        load()
        screen.refresh()

    def correct():
        sel = tree.selection()
        if len(sel) != 1:
            messagebox.showinfo("Select", "Select one batch.", parent=dialog)
            return
        new = simpledialog.askstring("Correct expiry", "Expiry date printed on the pack (YYYY-MM-DD):", parent=dialog)
        if not new:
            return
        try:
            waste_module.correct_expiry(conn, int(sel[0]), new, staff_id=screen.app.current_staff_id)
        except ValueError as e:
            messagebox.showerror("Check the date", str(e), parent=dialog)
            return
        load()

    row = ctk.CTkFrame(dialog, fg_color="transparent")
    row.pack(pady=10)
    styled_button(row, "Removed - write off", remove, kind="danger").pack(side="left", padx=6)
    styled_button(row, "Correct date", correct, kind="secondary").pack(side="left", padx=6)
    styled_button(row, "Close", dialog.destroy, kind="secondary").pack(side="left", padx=6)
    load()


def open_shelf_life_defaults_dialog(screen) -> None:
    """3.2: the starting guesses used when a delivery has no expiry date and
    the product has no shelf life of its own. One 'word = days' per line."""
    conn = screen.conn
    if not permissions_module.can(conn, screen.app.current_staff_id, "product.edit"):
        messagebox.showwarning("Not allowed", "Ask a manager or the Owner to change these.")
        return
    dialog = ctk.CTkToplevel(screen)
    dialog.title("Shelf-life Defaults")
    fit_dialog(dialog, 520, 600)
    dialog.configure(fg_color=theme.BG_LIGHT)
    dialog.grab_set()
    ctk.CTkLabel(dialog, wraplength=480, justify="left", text=(
        "Used only when a delivery is entered with no expiry date, no manufacture date, no period, and the "
        "product has no shelf life of its own. The first word found in the item's category or name decides. "
        f"Anything else: {expiry_module.GLOBAL_DEFAULT_DAYS} days. These dates are marked 'Default guess' - "
        "they never trigger discounts, and research can leave them out. Perishable items always need a real "
        "date or period.\nOne per line:  word = days")).pack(anchor="w", padx=16, pady=(12, 6))
    box = ctk.CTkTextbox(dialog, height=380)
    box.pack(fill="both", expand=True, padx=16)
    rows = expiry_module._defaults(conn)
    box.insert("1.0", "\n".join(f"{w} = {d}" for w, d in rows))

    def save():
        pairs = []
        for line in box.get("1.0", "end").splitlines():
            if "=" in line:
                w, _, d = line.partition("=")
                try:
                    pairs.append((w.strip(), int(d.strip())))
                except ValueError:
                    messagebox.showerror("Check", f"Not a number of days: {line}", parent=dialog)
                    return
        expiry_module.save_defaults(conn, pairs)
        dialog.destroy()

    styled_button(dialog, "Save", save, kind="primary").pack(pady=12)


def open_delivery_dialog(screen) -> None:
    """Receive a whole supplier delivery (several items, one supplier
    invoice) as one GRN document - purchases.receive_purchase."""
    conn = screen.conn
    suppliers_rows = suppliers_module.list_suppliers(conn)
    if not suppliers_rows:
        messagebox.showwarning("No suppliers", "Add the supplier first (Suppliers screen).")
        return
    dialog = ctk.CTkToplevel(screen)
    dialog.title("Receive Delivery (GRN)")
    fit_dialog(dialog, 760, 600)
    dialog.configure(fg_color=theme.BG_LIGHT)
    dialog.grab_set()
    top = ctk.CTkFrame(dialog, fg_color="transparent")
    top.pack(fill="x", padx=16, pady=(14, 4))
    sup_names = [s["name"] for s in suppliers_rows]
    sup_var = tk.StringVar(value=sup_names[0])
    ctk.CTkLabel(top, text="Supplier:").grid(row=0, column=0, sticky="w")
    ctk.CTkOptionMenu(top, values=sup_names, variable=sup_var, width=200).grid(row=0, column=1, padx=6)
    ctk.CTkLabel(top, text="Their invoice no:").grid(row=0, column=2, sticky="w")
    inv_var = tk.StringVar()
    ctk.CTkEntry(top, textvariable=inv_var, width=140).grid(row=0, column=3, padx=6)
    ctk.CTkLabel(top, text="Payment:").grid(row=1, column=0, sticky="w", pady=6)
    pay_var = tk.StringVar(value="cash")
    ctk.CTkOptionMenu(top, values=["cash", "credit", "cheque", "consignment"], variable=pay_var,
                      width=200).grid(row=1, column=1, padx=6)
    ctk.CTkLabel(top, text="Cheque no / date:").grid(row=1, column=2, sticky="w")
    cheque_row = ctk.CTkFrame(top, fg_color="transparent")
    cheque_row.grid(row=1, column=3, padx=6)
    cheque_no_var, cheque_date_var = tk.StringVar(), tk.StringVar()
    ctk.CTkEntry(cheque_row, textvariable=cheque_no_var, width=80).pack(side="left")
    ctk.CTkEntry(cheque_row, textvariable=cheque_date_var, width=95, placeholder_text="YYYY-MM-DD").pack(side="left", padx=4)
    # 3.4: the total on the supplier's invoice, checked against what is received (finance.supplier_invoice_check)
    ctk.CTkLabel(top, text="Their invoice total:").grid(row=2, column=0, sticky="w")
    inv_total_var = tk.StringVar()
    ctk.CTkEntry(top, textvariable=inv_total_var, width=200, placeholder_text="optional").grid(row=2, column=1, padx=6)

    add_row = ctk.CTkFrame(dialog, fg_color="transparent")
    add_row.pack(fill="x", padx=16, pady=(8, 0))
    code_var, qty_var, cost_var, exp_var = tk.StringVar(), tk.StringVar(), tk.StringVar(), tk.StringVar()
    mrp_var = tk.StringVar()   # 3.3: price printed on the packs
    for label, var, width in (("Barcode", code_var, 130), ("Qty", qty_var, 55), ("Cost each", cost_var, 75),
                              ("Expiry YYYY-MM-DD", exp_var, 115), ("Pack price (MRP)", mrp_var, 110)):
        ctk.CTkEntry(add_row, textvariable=var, width=width, placeholder_text=label).pack(side="left", padx=(0, 6))
    # 3.2: no date on the pack -> pick how long it keeps; QR codes fill the date
    period_var = tk.StringVar(value="(no period)")
    ctk.CTkOptionMenu(add_row, values=["(no period)", *expiry_module.PERIODS], variable=period_var,
                      width=110).pack(side="left", padx=(0, 6))
    lines: list[dict] = []
    tree = make_treeview(dialog, ["Item", "Qty", "Cost", "Line Total", "Expiry"],
                         {"Item": 260, "Qty": 70, "Cost": 90, "Line Total": 100, "Expiry": 100}, rows=10)
    tree.master_frame.pack(fill="both", expand=True, padx=16, pady=8)
    total_label = ctk.CTkLabel(dialog, text="Total: LKR 0.00", font=ctk.CTkFont(size=14, weight="bold"))
    total_label.pack(anchor="e", padx=16)

    def redraw():
        tree_clear(tree)
        for i, ln in enumerate(lines):
            tree_insert(tree, (ln["name"], f"{ln['qty']:g}", f"{ln['cost_price']:,.2f}",
                               f"{ln['qty'] * ln['cost_price']:,.2f}",
                               ln["expiry_date"] or ln.get("period_label") or "default"), iid=str(i))
        total_label.configure(text=f"Total: LKR {sum(l['qty'] * l['cost_price'] for l in lines):,.2f}")

    def add_line():
        product, gs1 = pos.scan_code(conn, code_var.get().strip())
        if product is None:
            messagebox.showerror("Not found", "No active product with that barcode.", parent=dialog)
            return
        if gs1 and gs1.get("expiry") and not exp_var.get().strip():
            exp_var.set(gs1["expiry"])
        period = expiry_module.PERIODS.get(period_var.get())
        try:   # check now (e.g. a perishable with no date) rather than when saving the whole delivery
            expiry_module.resolve(conn, product, expiry_date=exp_var.get().strip() or None,
                                  mfg_date=(gs1 or {}).get("production"), period_days=period)
        except ValueError as e:
            messagebox.showerror("Expiry needed", str(e), parent=dialog)
            return
        try:
            qty = float(qty_var.get())
            cost = float(cost_var.get() or product["cost_price"])
        except ValueError:
            messagebox.showerror("Check the numbers", "Quantity and cost must be numbers.", parent=dialog)
            return
        exp = exp_var.get().strip() or None
        try:
            mrp = float(mrp_var.get()) if mrp_var.get().strip() else None
        except ValueError:
            messagebox.showerror("Pack price", "The printed price must be a number.", parent=dialog)
            return
        lines.append({"product_id": product["id"], "name": product["name_en"], "qty": qty, "cost_price": cost,
                      "marked_price": mrp,
                      "expiry_date": exp, "mfg_date": (gs1 or {}).get("production"),
                      "lot_no": (gs1 or {}).get("lot"), "expiry_period_days": period,
                      "period_label": period_var.get() if period else None,
                      "expiry_source": "qr" if gs1 and gs1.get("expiry") and gs1["expiry"] == exp else None})
        for v in (code_var, qty_var, cost_var, exp_var, mrp_var):
            v.set("")
        period_var.set("(no period)")
        redraw()

    def remove_line():
        sel = tree.selection()
        if sel:
            lines.pop(int(sel[0]))
            redraw()

    styled_button(add_row, "Add Line", add_line, kind="primary").pack(side="left")
    styled_button(add_row, "Remove", remove_line, kind="danger").pack(side="left", padx=6)

    def save():
        staff_id = screen.app.current_staff_id
        if not permissions_module.can(conn, staff_id, "stock.receive"):
            messagebox.showwarning("Admin required", "Log in as Admin or Owner to receive deliveries.", parent=dialog)
            return
        supplier = suppliers_rows[sup_names.index(sup_var.get())]
        try:
            purchase_id = purchases_module.receive_purchase(
                conn, supplier_id=supplier["id"], lines=lines, payment_method=pay_var.get(),
                supplier_invoice_no=inv_var.get(), staff_id=staff_id,
                cheque_number=cheque_no_var.get(), cheque_date=cheque_date_var.get().strip() or None,
                supplier_invoice_amount=float(inv_total_var.get()) if inv_total_var.get().strip() else None,
            )
        except ValueError as e:
            messagebox.showerror("Can't save delivery", str(e), parent=dialog)
            return
        grn = conn.execute("SELECT grn_no, total FROM purchases WHERE id=?", (purchase_id,)).fetchone()
        # 3.3: older stock to bring to the front, and higher printed prices
        notes, raises = [], []
        for r in conn.execute("SELECT pi.product_id, pi.batch_id, b.marked_price, p.cash_price, p.name_en "
                              "FROM purchase_items pi JOIN stock_batches b ON b.id=pi.batch_id "
                              "JOIN products p ON p.id=pi.product_id WHERE pi.purchase_id=?", (purchase_id,)).fetchall():
            n = shelf_module.rotation_note(conn, r["product_id"], r["batch_id"])
            if n:
                notes.append(n)
            if r["marked_price"] is not None and r["marked_price"] > r["cash_price"] + 0.005:
                raises.append(r)
        for r in raises:
            if messagebox.askyesno("New printed price", (
                    f"{r['name_en']}: the new packs show LKR {r['marked_price']:,.2f}, the shelf price is "
                    f"LKR {r['cash_price']:,.2f}.\n\nMake LKR {r['marked_price']:,.2f} the shelf price? Packs "
                    "already in the shop keep selling at their old price."), parent=dialog):
                pos.raise_price_with_new_stock(conn, r["product_id"], r["marked_price"], r["batch_id"])
        inv_note = ""
        if inv_total_var.get().strip():
            diff = float(inv_total_var.get()) - float(grn["total"])
            if abs(diff) > 1:
                inv_note = (f"\n\nThe supplier's invoice is LKR {diff:+,.2f} "
                            f"{'MORE' if diff > 0 else 'LESS'} than the goods received - check before paying.")
        messagebox.showinfo("Delivery saved", f"{grn['grn_no']} saved - LKR {grn['total']:,.2f}." + inv_note
                            + ("\n\nPut older stock in front:\n- " + "\n- ".join(notes) if notes else ""),
                            parent=dialog)
        dialog.destroy()
        screen.refresh()

    styled_button(dialog, "Save Delivery", save, kind="success").pack(pady=12)


class ExpensesScreen(BaseScreen):
    """Shop expenses: rent, bills, wages, transport... Entered here, they
    lower the day's expected drawer cash (if paid from the drawer) and feed
    the profit-and-loss figures on the owner dashboard."""

    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.header("💸 Expenses", subtitle="Money the shop pays out that isn't stock - needed for the true profit")
        form = ctk.CTkFrame(self, fg_color="transparent")
        form.pack(fill="x", padx=12, pady=(0, 6))
        self.cat_var = tk.StringVar()
        self.amount_var = tk.StringVar()
        self.desc_var = tk.StringVar()
        self.paid_var = tk.StringVar(value="Paid from till drawer")
        self.date_var = tk.StringVar(value=date.today().isoformat())
        self.cat_menu = ctk.CTkOptionMenu(form, values=["(loading)"], variable=self.cat_var, width=170)
        self.cat_menu.pack(side="left")
        ctk.CTkEntry(form, textvariable=self.amount_var, width=100, placeholder_text="Amount LKR").pack(side="left", padx=6)
        ctk.CTkEntry(form, textvariable=self.desc_var, width=200, placeholder_text="What for?").pack(side="left")
        ctk.CTkOptionMenu(form, values=list(self._PAID), variable=self.paid_var, width=170).pack(side="left", padx=6)
        ctk.CTkEntry(form, textvariable=self.date_var, width=100).pack(side="left")
        styled_button(form, "Add Expense", self.add, kind="primary").pack(side="left", padx=6)
        styled_button(form, "Cancel Selected", self.void_selected, kind="danger").pack(side="left")
        from . import screens_ext   # 3.4: settlements, closing periods, cash alerts, SSCL
        styled_button(form, "Money Checks", lambda: screens_ext.open_money_checks(self),
                      kind="secondary").pack(side="left", padx=6)
        self.summary = ctk.CTkLabel(self, text="", text_color=theme.TEXT_DARK, font=ctk.CTkFont(size=12, weight="bold"))
        self.summary.pack(anchor="w", padx=12)
        tree_frame = ctk.CTkFrame(self, fg_color="transparent")
        tree_frame.pack(fill="both", expand=True, padx=12, pady=8)
        self.tree = make_treeview(tree_frame, ["Date", "Category", "Amount", "Paid From", "Description", "By"],
                                  {"Date": 90, "Category": 150, "Amount": 100, "Paid From": 110,
                                   "Description": 240, "By": 100})
        self.tree.master_frame.pack(fill="both", expand=True)

    _PAID = {"Paid from till drawer": "cash_drawer", "Paid from bank": "bank", "Paid by owner": "owner"}

    def on_show(self):
        cats = [c["name"] for c in expenses_module.list_categories(self.conn)] or ["Other"]
        self.cat_menu.configure(values=cats)
        if self.cat_var.get() not in cats:
            self.cat_var.set(cats[0])
        self.refresh()

    def refresh(self):
        tree_clear(self.tree)
        start = date.today().replace(day=1).isoformat()
        from datetime import timedelta
        end = (date.today().replace(day=28) + timedelta(days=10)).replace(day=1).isoformat()
        rows = expenses_module.list_expenses(self.conn, start, end)
        labels = {v: k.replace("Paid ", "").capitalize() for k, v in self._PAID.items()}
        for r in rows:
            tree_insert(self.tree, (r["expense_date"], r["category"], f"{r['amount']:,.2f}",
                                    labels.get(r["paid_from"], r["paid_from"]), r["description"] or "",
                                    r["staff_name"] or ""), iid=str(r["id"]))
        self.summary.configure(text=f"This month: LKR {expenses_module.total(self.conn, start, end):,.2f}")

    def add(self):
        staff_id = self.app.current_staff_id
        if not self.app.logged_in:
            messagebox.showwarning("Not logged in", "Log in first.")
            return
        if not permissions_module.can(self.conn, staff_id, "expense.add") and not ask_manager_approval(
                self, self.conn, "expense.add", for_staff_id=staff_id, details=self.desc_var.get()):
            return
        try:
            expenses_module.add_expense(self.conn, category=self.cat_var.get(), amount=float(self.amount_var.get()),
                                        description=self.desc_var.get(), paid_from=self._PAID[self.paid_var.get()],
                                        staff_id=staff_id, expense_date=self.date_var.get().strip())
        except ValueError as e:
            messagebox.showerror("Can't save expense", str(e))
            return
        self.amount_var.set("")
        self.desc_var.set("")
        self.refresh()

    def void_selected(self):
        sel = self.tree.selection()
        if not sel:
            messagebox.showwarning("Select an expense", "Select an expense in the list first.")
            return
        if not permissions_module.can(self.conn, self.app.current_staff_id, "expense.void"):
            messagebox.showwarning("Admin required", "Only an Admin or the Owner can cancel an expense.")
            return
        reason = ctk.CTkInputDialog(text="Why is this expense being cancelled?", title="Cancel expense").get_input()
        if not reason:
            return
        try:
            expenses_module.void_expense(self.conn, int(sel[0]), staff_id=self.app.current_staff_id, reason=reason)
        except ValueError as e:
            messagebox.showerror("Can't cancel", str(e))
            return
        self.refresh()


# --------------------------------------------------------------------------- #
# Phase 9 (Dec 2026): VAT settings (Owner only). VAT is off by default.
# --------------------------------------------------------------------------- #

from .. import tax as tax_module  # noqa: E402


def open_tax_settings_dialog(screen) -> None:
    conn = screen.conn
    if not permissions_module.can(conn, screen.app.current_staff_id, "settings.tax"):
        messagebox.showwarning("Owner required", "Only the Owner can change VAT settings.")
        return
    st = tax_module.settings(conn)
    dialog = ctk.CTkToplevel(screen)
    dialog.title("Tax / VAT Settings")
    fit_dialog(dialog, 480, 640)
    dialog.configure(fg_color=theme.BG_LIGHT)
    dialog.grab_set()
    body = ctk.CTkScrollableFrame(dialog, fg_color="transparent")
    body.pack(fill="both", expand=True)
    ctk.CTkLabel(body, text=("Only switch VAT on if the business is VAT-registered with the IRD "
                             "(required above LKR 60 million of taxable sales a year). Check the IRD's current "
                             "rates and exempt items first."),
                 wraplength=420, justify="left", text_color=theme.TEXT_MUTED).pack(anchor="w", padx=16, pady=(14, 6))
    fields = {}
    for key, label in (("business_name", "Business name"), ("business_address", "Business address"),
                       ("business_tin", "Business TIN"), ("vat_reg_no", "VAT registration number")):
        ctk.CTkLabel(body, text=label + ":").pack(anchor="w", padx=16, pady=(8, 0))
        var = tk.StringVar(value=st.get(key) or "")
        ctk.CTkEntry(body, textvariable=var, width=420).pack(padx=16)
        fields[key] = var
    vat_var = tk.BooleanVar(value=bool(st.get("vat_registered")))
    incl_var = tk.BooleanVar(value=bool(st.get("prices_include_vat", 1)))
    ctk.CTkCheckBox(body, text="This business is VAT-registered (show and record VAT)", variable=vat_var).pack(anchor="w", padx=16, pady=(14, 4))
    ctk.CTkCheckBox(body, text="Shelf prices already include VAT (normal for a shop)", variable=incl_var).pack(anchor="w", padx=16, pady=4)
    ctk.CTkLabel(body, text="Tax category for items not set individually:").pack(anchor="w", padx=16, pady=(10, 0))
    default_var = tk.StringVar(value=st.get("default_tax_category") or "STANDARD")
    ctk.CTkOptionMenu(body, values=list(tax_module.CATEGORIES), variable=default_var, width=420).pack(padx=16)

    ctk.CTkLabel(body, text="Set a whole product category at once:", font=ctk.CTkFont(weight="bold")).pack(anchor="w", padx=16, pady=(16, 2))
    row = ctk.CTkFrame(body, fg_color="transparent")
    row.pack(fill="x", padx=16)
    cats = pos.list_categories(conn) or ["(none)"]
    pcat_var, tcat_var = tk.StringVar(value=cats[0]), tk.StringVar(value="EXEMPT")
    ctk.CTkOptionMenu(row, values=cats, variable=pcat_var, width=200).pack(side="left")
    ctk.CTkOptionMenu(row, values=list(tax_module.CATEGORIES), variable=tcat_var, width=120).pack(side="left", padx=6)

    def apply_category():
        n = tax_module.set_category_for_product_category(conn, pcat_var.get(), tcat_var.get())
        messagebox.showinfo("Updated", f"{n} product(s) in {pcat_var.get()} set to {tcat_var.get()}.", parent=dialog)

    styled_button(row, "Apply", apply_category, kind="secondary").pack(side="left")
    rates = ", ".join(f"{r['category']} {r['rate_pct']:g}% from {r['valid_from']}" for r in tax_module.rate_history(conn)
                      if r["valid_to"] is None)
    ctk.CTkLabel(body, text=f"Rates in force: {rates}", wraplength=420, justify="left",
                 text_color=theme.TEXT_MUTED).pack(anchor="w", padx=16, pady=(12, 0))
    ctk.CTkLabel(body, text=("RAMIS e-invoicing: not connected. The IRD has not yet published the integration "
                             "specification for shops; SmartGrocer keeps a submission queue ready for it."),
                 wraplength=420, justify="left", text_color=theme.TEXT_MUTED).pack(anchor="w", padx=16, pady=(8, 0))

    def save():
        values = {k: v.get().strip() or None for k, v in fields.items()}
        values.update(prices_include_vat=1 if incl_var.get() else 0, default_tax_category=default_var.get())
        try:
            tax_module.update_settings(conn, **values)
            tax_module.update_settings(conn, vat_registered=1 if vat_var.get() else 0)
        except ValueError as e:
            messagebox.showerror("Check the settings", str(e), parent=dialog)
            return
        audit.record(conn, actor_staff_id=screen.app.current_staff_id, action="settings.tax",
                     details=f"VAT {'on' if vat_var.get() else 'off'}, prices {'incl.' if incl_var.get() else 'excl.'} VAT")
        messagebox.showinfo("Saved", "Tax settings saved.", parent=dialog)
        dialog.destroy()

    styled_button(dialog, "Save", save, kind="primary").pack(pady=12)


# --------------------------------------------------------------------------- #
# Phase 10 (Dec 2026): encrypted backup for copies that leave the shop.
# --------------------------------------------------------------------------- #

def open_encrypted_backup_dialog(screen) -> None:
    if not permissions_module.can(screen.conn, screen.app.current_staff_id, "backup.make"):
        messagebox.showwarning("Admin required", "Log in as Admin or Owner to make backups.")
        return
    dialog = ctk.CTkToplevel(screen)
    dialog.title("Encrypted Backup (USB / cloud)")
    fit_dialog(dialog, 420, 330)
    dialog.configure(fg_color=theme.BG_LIGHT)
    dialog.grab_set()
    ctk.CTkLabel(dialog, text=("For a copy you take out of the shop. Without the passphrase nobody can open it - "
                               "including you, so write it down and keep it safe."),
                 wraplength=380, justify="left", text_color=theme.TEXT_MUTED).pack(anchor="w", padx=16, pady=(16, 8))
    pw1, pw2 = tk.StringVar(), tk.StringVar()
    for label, var in (("Passphrase (8+ characters):", pw1), ("Repeat passphrase:", pw2)):
        ctk.CTkLabel(dialog, text=label).pack(anchor="w", padx=16, pady=(6, 0))
        ctk.CTkEntry(dialog, textvariable=var, width=380, show="●").pack(padx=16)

    def save():
        if pw1.get() != pw2.get():
            messagebox.showerror("Passphrases differ", "The two passphrases don't match.", parent=dialog)
            return
        folder = filedialog.askdirectory(parent=dialog, title="Where to save the encrypted backup (e.g. a USB drive)")
        if not folder:
            return
        try:
            path = reports.encrypted_backup(screen.app.db_path, folder, pw1.get())
        except (ValueError, OSError, sqlite3.Error) as e:
            messagebox.showerror("Backup failed", str(e), parent=dialog)
            return
        messagebox.showinfo("Saved", f"Encrypted backup saved:\n{path}", parent=dialog)
        dialog.destroy()

    styled_button(dialog, "Choose Folder and Save", save, kind="primary").pack(pady=16)



# ---------------------------------------------------------------------------
# 3.0 cash drawer dialogs: cash in/out, shift hand-over, X and Z reports
# ---------------------------------------------------------------------------

def show_text_report(parent, title: str, text: str) -> None:
    """A read-only text window with Print (thermal printer if set up,
    otherwise a text file opened for printing)."""
    dialog = ctk.CTkToplevel(parent)
    dialog.title(title)
    fit_dialog(dialog, 460, 620)
    dialog.configure(fg_color=theme.BG_LIGHT)
    box = ctk.CTkTextbox(dialog, font=ctk.CTkFont(family="Consolas", size=12))
    box.pack(fill="both", expand=True, padx=12, pady=(12, 6))
    box.insert("1.0", text)
    box.configure(state="disabled")

    def do_print():
        try:
            if printing_module.is_configured():
                printing_module.print_text(text)
            else:
                import tempfile
                path = Path(tempfile.gettempdir()) / (title.replace(" ", "_") + ".txt")
                path.write_text(text, encoding="utf-8")
                receipts_module.open_for_printing(path)
        except Exception as e:
            messagebox.showwarning("Not printed", str(e), parent=dialog)

    row = ctk.CTkFrame(dialog, fg_color="transparent")
    row.pack(pady=10)
    styled_button(row, "Print", do_print, kind="primary").pack(side="left", padx=6)
    styled_button(row, "Close", dialog.destroy, kind="secondary").pack(side="left", padx=6)


def _logged_in_staff(parent):
    app = getattr(parent, "app", None)
    if app is None or not app.logged_in:
        messagebox.showwarning("Not logged in", "Log in first.", parent=parent)
        return None
    return app.current_staff_id


def open_cash_movement_dialog(parent) -> None:
    staff_id = _logged_in_staff(parent)
    if staff_id is None:
        return
    conn = parent.conn
    if cash_drawer_module.get_open_session(conn) is None:
        messagebox.showwarning("Day not open", "Open the day (cash drawer) first.", parent=parent)
        return
    dialog = ctk.CTkToplevel(parent)
    dialog.title("Cash In / Out")
    fit_dialog(dialog, 380, 330)
    dialog.configure(fg_color=theme.BG_LIGHT)
    dialog.grab_set()
    kind_var = tk.StringVar(value="out")
    ctk.CTkSegmentedButton(dialog, values=["in", "out"], variable=kind_var).pack(pady=(16, 8))
    ctk.CTkLabel(dialog, text="Amount (LKR)", text_color=theme.TEXT_DARK).pack()
    amount_var = tk.StringVar()
    ctk.CTkEntry(dialog, textvariable=amount_var, width=260).pack(pady=(2, 8))
    ctk.CTkLabel(dialog, text="Reason", text_color=theme.TEXT_DARK).pack()
    reason_var = tk.StringVar()
    ctk.CTkEntry(dialog, textvariable=reason_var, width=260,
                 placeholder_text="float top-up / bank deposit / bought milk").pack(pady=(2, 8))

    def submit():
        try:
            amount = float(amount_var.get())
        except ValueError:
            messagebox.showerror("Invalid amount", "Enter a number.", parent=dialog)
            return
        approved_by = None
        if not permissions_module.can(conn, staff_id, "drawer.cash_move"):
            if not ask_manager_approval(dialog, conn, "drawer.cash_move", for_staff_id=staff_id,
                                        details=f"cash {kind_var.get()} LKR {amount:,.2f}"):
                return
            approved_by = -1  # approved by PIN; the approval itself is in the activity log
        try:
            try:
                cash_drawer_module.add_cash_movement(conn, kind=kind_var.get(), amount=amount,
                                                     reason=reason_var.get(), staff_id=staff_id,
                                                     approved_by=None if approved_by == -1 else approved_by)
            except cash_drawer_module.ApprovalNeeded as e:
                if approved_by is None and not ask_manager_approval(
                        dialog, conn, "drawer.cash_move", for_staff_id=staff_id, details=str(e)):
                    return
                cash_drawer_module.add_cash_movement(conn, kind=kind_var.get(), amount=amount,
                                                     reason=reason_var.get(), staff_id=staff_id,
                                                     approved_by=staff_id)
        except ValueError as e:
            messagebox.showerror("Not saved", str(e), parent=dialog)
            return
        if kind_var.get() == "out" and printing_module.is_configured():
            try:
                printing_module.open_drawer()
            except Exception:
                pass
        messagebox.showinfo("Saved", f"Cash {kind_var.get()} of LKR {amount:,.2f} recorded.", parent=dialog)
        dialog.destroy()

    styled_button(dialog, "Save", submit, kind="success").pack(pady=10)


def open_shift_handover_dialog(parent) -> None:
    staff_id = _logged_in_staff(parent)
    if staff_id is None:
        return
    conn = parent.conn
    session = cash_drawer_module.get_open_session(conn)
    if session is None:
        messagebox.showwarning("Day not open", "Open the day (cash drawer) first.", parent=parent)
        return
    shift = cash_drawer_module.current_shift(conn, session["id"])
    if shift is None:
        if messagebox.askyesno("Start shift", "No shift is running. Start your shift now?", parent=parent):
            cash_drawer_module.start_shift(conn, staff_id)
        return
    staff_rows = conn.execute("SELECT id, name FROM staff WHERE active=1 ORDER BY name").fetchall()
    names = ["(nobody - drawer stays with day)"] + [r["name"] for r in staff_rows]
    dialog = ctk.CTkToplevel(parent)
    dialog.title("Hand Over Shift")
    fit_dialog(dialog, 400, 340)
    dialog.configure(fg_color=theme.BG_LIGHT)
    dialog.grab_set()
    ctk.CTkLabel(dialog, text=f"Shift of {shift['staff_name']} since {shift['started_at'][11:16]}",
                 text_color=theme.TEXT_DARK, font=ctk.CTkFont(size=13, weight="bold")).pack(pady=(16, 8))
    ctk.CTkLabel(dialog, text="Cash counted in the drawer now (LKR)", text_color=theme.TEXT_DARK).pack()
    counted_var = tk.StringVar()
    ctk.CTkEntry(dialog, textvariable=counted_var, width=260).pack(pady=(2, 8))
    ctk.CTkLabel(dialog, text="Next cashier", text_color=theme.TEXT_DARK).pack()
    next_var = tk.StringVar(value=names[0])
    ctk.CTkOptionMenu(dialog, values=names, variable=next_var, width=260).pack(pady=(2, 8))

    def submit():
        try:
            counted = float(counted_var.get())
        except ValueError:
            messagebox.showerror("Invalid amount", "Enter a number.", parent=dialog)
            return
        nxt = next((r["id"] for r in staff_rows if r["name"] == next_var.get()), None)
        res = cash_drawer_module.hand_over(conn, counted_cash=counted, next_staff_id=nxt)
        msg = (f"Expected: LKR {res['expected_cash']:,.2f}\nCounted:  LKR {res['counted_cash']:,.2f}\n"
               f"Over/short: LKR {res['variance']:,.2f}")
        (messagebox.showwarning if abs(res["variance"]) > 0.01 else messagebox.showinfo)(
            "Shift handed over", msg, parent=dialog)
        dialog.destroy()

    styled_button(dialog, "Hand Over", submit, kind="success").pack(pady=10)


def open_x_report(parent) -> None:
    staff_id = _logged_in_staff(parent)
    if staff_id is None:
        return
    if not permissions_module.can(parent.conn, staff_id, "reports.x"):
        messagebox.showwarning("Not allowed", "Your role can't print X reports.", parent=parent)
        return
    try:
        rep = cash_drawer_module.session_report(parent.conn)
    except ValueError as e:
        messagebox.showwarning("No open day", str(e), parent=parent)
        return
    show_text_report(parent, "X Report", cash_drawer_module.report_text(rep))


def open_z_report_picker(parent) -> None:
    rows = [r for r in cash_drawer_module.session_history(parent.conn, 60) if r["closed_at"]]
    if not rows:
        messagebox.showinfo("No closed days", "No day has been closed yet.", parent=parent)
        return
    labels = [f"{r['closed_at'][:16]}  (#{r['id']})" for r in rows]
    dialog = ctk.CTkToplevel(parent)
    dialog.title("Z Reports")
    fit_dialog(dialog, 360, 200)
    dialog.configure(fg_color=theme.BG_LIGHT)
    var = tk.StringVar(value=labels[0])
    ctk.CTkOptionMenu(dialog, values=labels, variable=var, width=300).pack(pady=20)

    def show():
        sid = rows[labels.index(var.get())]["id"]
        dialog.destroy()
        show_text_report(parent, "Z Report", cash_drawer_module.report_text(
            cash_drawer_module.session_report(parent.conn, sid)))

    styled_button(dialog, "Show", show, kind="primary").pack()



def open_role_permissions_dialog(parent) -> None:
    """Owner-only: switch permissions on or off per role. Changes apply at
    once on every till and are written to the activity log."""
    staff_id = _logged_in_staff(parent)
    if staff_id is None:
        return
    conn = parent.conn
    if permissions_module.role_of(conn, staff_id) != "owner":
        messagebox.showwarning("Owner only", "Only the Owner can change role permissions.", parent=parent)
        return
    roles = [r for r in permissions_module.ROLES if r != "owner"]
    labels = [permissions_module.ROLE_LABELS[r] for r in roles]
    dialog = ctk.CTkToplevel(parent)
    dialog.title("Role Permissions")
    fit_dialog(dialog, 560, 680)
    dialog.configure(fg_color=theme.BG_LIGHT)
    dialog.grab_set()
    role_var = tk.StringVar(value=labels[-1])
    ctk.CTkOptionMenu(dialog, values=labels, variable=role_var, width=260,
                      command=lambda *_: load()).pack(pady=(14, 6))
    ctk.CTkLabel(dialog, text="Ticked = allowed. The Owner always has everything.",
                 text_color=theme.TEXT_MUTED).pack()
    body = ctk.CTkScrollableFrame(dialog, fg_color="transparent")
    body.pack(fill="both", expand=True, padx=12, pady=8)
    boxes: dict[str, tk.IntVar] = {}
    for perm, desc in permissions_module.PERMISSIONS.items():
        v = tk.IntVar(value=0)
        ctk.CTkCheckBox(body, text=f"{desc}   ({perm})", variable=v).pack(anchor="w", pady=2)
        boxes[perm] = v

    def current_role():
        return roles[labels.index(role_var.get())]

    def load():
        allowed = permissions_module.matrix(conn)[current_role()]
        for perm, v in boxes.items():
            v.set(1 if allowed[perm] else 0)

    def save():
        role = current_role()
        allowed = permissions_module.matrix(conn)[role]
        changed = 0
        for perm, v in boxes.items():
            if bool(v.get()) != allowed[perm]:
                permissions_module.set_permission(conn, role=role, permission=perm, allowed=bool(v.get()),
                                                  changed_by=staff_id)
                changed += 1
        messagebox.showinfo("Saved", f"{changed} change(s) saved for {role_var.get()}.", parent=dialog)

    def reset():
        if messagebox.askyesno("Reset", f"Put {role_var.get()} back to the standard permissions?", parent=dialog):
            permissions_module.reset_role(conn, current_role(), staff_id)
            load()

    row = ctk.CTkFrame(dialog, fg_color="transparent")
    row.pack(pady=10)
    styled_button(row, "Save", save, kind="success").pack(side="left", padx=6)
    styled_button(row, "Reset to standard", reset, kind="secondary").pack(side="left", padx=6)
    styled_button(row, "Close", dialog.destroy, kind="secondary").pack(side="left", padx=6)
    load()


# ---------------------------------------------------------------------------
# 3.0 Promotion Rules screen (promotions_engine.py) and Loyalty screen
# ---------------------------------------------------------------------------

def _product_ids_from_codes(conn, text: str) -> list[int]:
    """'R001, S12' -> product ids; unknown codes raise with the code named."""
    ids = []
    for code in [c.strip() for c in (text or "").replace(";", ",").split(",") if c.strip()]:
        row = conn.execute("SELECT id FROM products WHERE code=? OR id IN (SELECT product_id FROM product_barcodes "
                           "WHERE barcode=?)", (code, code)).fetchone()
        if row is None:
            raise ValueError(f"No product with code or barcode '{code}'.")
        ids.append(row[0])
    return ids


def _codes_for_ids(conn, ids) -> str:
    if not ids:
        return ""
    marks = ",".join("?" * len(ids))
    return ", ".join(r[0] for r in conn.execute(f"SELECT code FROM products WHERE id IN ({marks})", list(ids)))


class PromoRulesScreen(BaseScreen):
    """Rule-based promotions: buy-one-get-one, buy X get Y, bundle prices,
    happy hours, % or LKR off - with dates, limits and stacking."""

    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.header("🎯 Promotion Rules",
                    subtitle="BOGO, buy X get Y, bundles, happy hours - applied automatically at checkout")
        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x", padx=12)
        styled_button(top, "New Promotion", lambda: self.open_editor(None), kind="primary").pack(side="left")
        styled_button(top, "Edit Selected", self.edit_selected, kind="secondary").pack(side="left", padx=6)
        styled_button(top, "Switch On / Off", self.toggle_selected, kind="secondary").pack(side="left")
        styled_button(top, "Results (30 days)", self.show_results, kind="secondary").pack(side="left", padx=6)
        tree_frame = ctk.CTkFrame(self, fg_color="transparent")
        tree_frame.pack(fill="both", expand=True, padx=12, pady=10)
        self.tree = make_treeview(
            tree_frame, ["Name", "Type", "When", "Stacks", "Who", "Uses", "Status"],
            {"Name": 200, "Type": 130, "When": 220, "Stacks": 60, "Who": 110, "Uses": 70, "Status": 80})
        self.tree.master_frame.pack(fill="both", expand=True)

    def _allowed(self) -> bool:
        return self.app.logged_in and permissions_module.can(self.conn, self.app.current_staff_id, "promotion.manage")

    def on_show(self):
        self.refresh()

    def refresh(self):
        tree_clear(self.tree)
        from .. import promotions_engine as pe
        for r in pe.list_rules(self.conn):
            when = " ".join(x for x in [
                f"{(r['starts_at'] or '')[:10]}→{(r['ends_at'] or '')[:10]}" if (r["starts_at"] or r["ends_at"]) else "",
                f"{r['time_from']}-{r['time_to']}" if r["time_from"] else "",
                f"days {r['days_of_week']}" if r["days_of_week"] else ""] if x) or "always"
            who = (r["min_tier"] or "").capitalize() or ("customers" if r["customer_only"] else "everyone")
            uses = pe._uses(self.conn, r["id"])
            limit = f"/{r['max_uses_total']}" if r["max_uses_total"] else ""
            self.tree.insert("", "end", iid=str(r["id"]), values=(
                r["name"], pe.KIND_LABELS.get(r["kind"], r["kind"]), when, "yes" if r["stackable"] else "no",
                who, f"{uses}{limit}", "ON" if r["active"] else "off"))

    def _selected(self):
        sel = self.tree.selection()
        if not sel:
            messagebox.showwarning("Nothing selected", "Select a promotion first.", parent=self)
            return None
        return int(sel[0])

    def toggle_selected(self):
        rid = self._selected()
        if rid is None or not self._check():
            return
        from .. import promotions_engine as pe
        row = self.conn.execute("SELECT active FROM promotion_rules WHERE id=?", (rid,)).fetchone()
        pe.set_active(self.conn, rid, not row["active"])
        self.refresh()

    def _check(self) -> bool:
        if not self._allowed():
            messagebox.showwarning("Not allowed", "Your role can't change promotions.", parent=self)
            return False
        return True

    def edit_selected(self):
        rid = self._selected()
        if rid is not None:
            self.open_editor(rid)

    def show_results(self):
        from .. import promotions_engine as pe
        from datetime import timedelta
        start = (date.today() - timedelta(days=30)).isoformat()
        end = (date.today() + timedelta(days=1)).isoformat()
        rows = pe.performance(self.conn, start, end)
        lines = [f"{'Promotion':<24}{'Sales':>6}{'Discount':>12}{'Revenue':>12}", "-" * 54]
        lines += [f"{r['name'][:23]:<24}{r['sales']:>6}{r['discount']:>12,.2f}{r['revenue']:>12,.2f}" for r in rows]
        show_text_report(self, "Promotion results - last 30 days", "\n".join(lines))

    def open_editor(self, rule_id):
        if not self._check():
            return
        import json
        from .. import promotions_engine as pe
        r = self.conn.execute("SELECT * FROM promotion_rules WHERE id=?", (rule_id,)).fetchone() if rule_id else None
        cfg = json.loads(r["config_json"]) if r else {}
        dialog = ctk.CTkToplevel(self)
        dialog.title("Promotion")
        fit_dialog(dialog, 520, 720)
        dialog.configure(fg_color=theme.BG_LIGHT)
        dialog.grab_set()
        body = ctk.CTkScrollableFrame(dialog, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=10, pady=6)
        kinds = list(pe.KIND_LABELS.values())
        fields: dict[str, tk.StringVar] = {}

        def field(label, key, value="", hint=""):
            ctk.CTkLabel(body, text=label, text_color=theme.TEXT_DARK, anchor="w").pack(fill="x", pady=(6, 0))
            v = tk.StringVar(value="" if value is None else str(value))
            ctk.CTkEntry(body, textvariable=v, placeholder_text=hint).pack(fill="x")
            fields[key] = v

        field("Name", "name", r["name"] if r else "")
        ctk.CTkLabel(body, text="Type", text_color=theme.TEXT_DARK, anchor="w").pack(fill="x", pady=(6, 0))
        kind_var = tk.StringVar(value=pe.KIND_LABELS[r["kind"]] if r else kinds[0])
        ctk.CTkOptionMenu(body, values=kinds, variable=kind_var).pack(fill="x")
        field("Products (codes, comma separated)", "products", _codes_for_ids(self.conn, cfg.get("products")),
              "e.g. R001, S12")
        field("Categories (comma separated)", "categories", ", ".join(cfg.get("categories") or []))
        field("Percent off (for % / happy hour)", "percent", cfg.get("percent", ""))
        field("LKR off each (for LKR off)", "amount_each", cfg.get("amount_each", ""))
        field("Buy qty / Get qty (for Buy X get Y)", "buyget",
              f"{cfg.get('buy_qty', '')}/{cfg.get('get_qty', '')}" if cfg.get("buy_qty") else "", "2/1")
        field("'Get' products (codes; blank = same products)", "get_products",
              _codes_for_ids(self.conn, cfg.get("get_products")))
        field("'Get' discount % (100 = free)", "get_percent", cfg.get("get_percent", 100))
        field("Bundle items (code x qty, comma separated)", "bundle",
              ", ".join(f"{_codes_for_ids(self.conn, [i['product']])} x {i.get('qty', 1)}" for i in cfg.get("items", [])),
              "R001 x 1, T01 x 2")
        field("Bundle price (LKR)", "price", cfg.get("price", ""))
        field("Starts (YYYY-MM-DD, blank = now)", "starts_at", (r["starts_at"] or "")[:10] if r else "")
        field("Ends (YYYY-MM-DD, blank = no end)", "ends_at", (r["ends_at"] or "")[:10] if r else "")
        field("Days (0=Mon ... 6=Sun, e.g. 5,6; blank = every day)", "days", r["days_of_week"] if r else "")
        field("From time (HH:MM)", "time_from", r["time_from"] if r else "")
        field("To time (HH:MM)", "time_to", r["time_to"] if r else "")
        field("Priority (lower runs first)", "priority", r["priority"] if r else 100)
        field("Max uses in total (blank = no limit)", "max_total", r["max_uses_total"] if r else "")
        field("Max uses per customer (blank = no limit)", "max_customer", r["max_uses_per_customer"] if r else "")
        ctk.CTkLabel(body, text="Minimum loyalty tier", text_color=theme.TEXT_DARK, anchor="w").pack(fill="x", pady=(6, 0))
        tier_var = tk.StringVar(value=(r["min_tier"] or "none") if r else "none")
        ctk.CTkOptionMenu(body, values=["none", "silver", "gold", "platinum"], variable=tier_var).pack(fill="x")
        stack_var = tk.IntVar(value=r["stackable"] if r else 0)
        cust_var = tk.IntVar(value=r["customer_only"] if r else 0)
        active_var = tk.IntVar(value=r["active"] if r else 1)
        ctk.CTkCheckBox(body, text="Can stack on top of other discounts", variable=stack_var).pack(anchor="w", pady=4)
        ctk.CTkCheckBox(body, text="Named customers only", variable=cust_var).pack(anchor="w", pady=4)
        ctk.CTkCheckBox(body, text="Switched on", variable=active_var).pack(anchor="w", pady=4)

        def num(key, cast=float):
            raw = fields[key].get().strip()
            return cast(raw) if raw else None

        def save():
            try:
                kind = next(k for k, lab in pe.KIND_LABELS.items() if lab == kind_var.get())
                config = {"products": _product_ids_from_codes(self.conn, fields["products"].get()),
                          "categories": [c.strip() for c in fields["categories"].get().split(",") if c.strip()]}
                if kind in ("percent", "happy_hour"):
                    config["percent"] = num("percent")
                elif kind == "fixed_off":
                    config["amount_each"] = num("amount_each")
                elif kind == "buy_x_get_y":
                    b, _, g = fields["buyget"].get().partition("/")
                    config.update(buy_qty=int(b), get_qty=int(g), get_percent=num("get_percent") or 100,
                                  get_products=_product_ids_from_codes(self.conn, fields["get_products"].get()))
                elif kind == "bundle_price":
                    items = []
                    for part in [x for x in fields["bundle"].get().split(",") if x.strip()]:
                        code, _, q = part.partition("x")
                        items.append({"product": _product_ids_from_codes(self.conn, code)[0],
                                      "qty": int(q.strip() or 1)})
                    config = {"items": items, "price": num("price")}
                pe.save_rule(
                    self.conn, rule_id=rule_id, name=fields["name"].get(), kind=kind, config=config,
                    starts_at=fields["starts_at"].get().strip() or None, ends_at=fields["ends_at"].get().strip() or None,
                    days_of_week=fields["days"].get().strip() or None,
                    time_from=fields["time_from"].get().strip() or None, time_to=fields["time_to"].get().strip() or None,
                    priority=num("priority", int) or 100, stackable=bool(stack_var.get()),
                    customer_only=bool(cust_var.get()),
                    min_tier=None if tier_var.get() == "none" else tier_var.get(),
                    max_uses_total=num("max_total", int), max_uses_per_customer=num("max_customer", int),
                    active=bool(active_var.get()), created_by=self.app.current_staff_id)
            except (ValueError, TypeError) as e:
                messagebox.showerror("Can't save", str(e) or "Check the numbers.", parent=dialog)
                return
            dialog.destroy()
            self.refresh()

        styled_button(dialog, "Save Promotion", save, kind="success").pack(pady=10)


class LoyaltyScreen(BaseScreen):
    """Points, tiers, birthdays and vouchers in one place."""

    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.header("⭐ Loyalty & Vouchers", subtitle="Points, Silver/Gold/Platinum tiers, birthday rewards, vouchers")
        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x", padx=12)
        styled_button(top, "Tier Settings", self.edit_tiers, kind="secondary").pack(side="left")
        styled_button(top, "Recalculate Tiers", self.recalc, kind="secondary").pack(side="left", padx=6)
        styled_button(top, "Customer Points History", self.history, kind="secondary").pack(side="left")
        styled_button(top, "Points → Voucher", self.points_to_voucher, kind="secondary").pack(side="left", padx=6)
        styled_button(top, "Voucher → Points", self.voucher_to_points, kind="secondary").pack(side="left")
        styled_button(top, "Print Selected Voucher", self.print_voucher, kind="secondary").pack(side="left", padx=6)
        row2 = ctk.CTkFrame(self, fg_color="transparent")
        row2.pack(fill="x", padx=12, pady=(6, 0))
        styled_button(row2, "Customer Segments", self.show_segments, kind="secondary").pack(side="left")
        styled_button(row2, "Personal Offers", self.personal_offers, kind="primary").pack(side="left", padx=6)
        styled_button(row2, "Offer Test (control group)", self.offer_test, kind="secondary").pack(side="left")
        styled_button(row2, "Offer Test Results", self.offer_test_results, kind="secondary").pack(side="left", padx=6)
        from . import screens_ext   # 3.4
        styled_button(row2, "Voucher Tools", lambda: screens_ext.open_voucher_tools(self),
                      kind="secondary").pack(side="left")
        self.summary = ctk.CTkLabel(self, text="", text_color=theme.TEXT_DARK, font=ctk.CTkFont(size=12, weight="bold"))
        self.summary.pack(anchor="w", padx=12, pady=(8, 0))
        tree_frame = ctk.CTkFrame(self, fg_color="transparent")
        tree_frame.pack(fill="both", expand=True, padx=12, pady=8)
        self.tree = make_treeview(tree_frame, ["Code", "Customer", "Original", "Balance", "Expires", "Status"],
                                  {"Code": 170, "Customer": 180, "Original": 90, "Balance": 90, "Expires": 100,
                                   "Status": 90})
        self.tree.master_frame.pack(fill="both", expand=True)

    def _allowed(self) -> bool:
        ok = self.app.logged_in and permissions_module.can(self.conn, self.app.current_staff_id, "customer.loyalty")
        if not ok:
            messagebox.showwarning("Not allowed", "Your role can't change loyalty settings.", parent=self)
        return ok

    def on_show(self):
        self.refresh()

    def refresh(self):
        tree_clear(self.tree)
        cfg = loyalty_module.settings(self.conn)
        counts = {t["name"]: 0 for t in loyalty_module.tiers(self.conn)}
        for row in self.conn.execute("SELECT tier, COUNT(*) n FROM customers WHERE tier IS NOT NULL GROUP BY tier"):
            counts[row["tier"]] = row["n"]
        self.summary.configure(text=(
            f"Loyalty is {'ON' if cfg['loyalty_enabled'] else 'OFF (Customers → Loyalty Settings)'}   ·   "
            + "   ".join(f"{k.capitalize()}: {v}" for k, v in counts.items())
            + f"   ·   Voucher money still owed: LKR {loyalty_module.voucher_liability(self.conn):,.2f}"))
        for v in loyalty_module.list_vouchers(self.conn):
            status = "cancelled" if v["voided_at"] else ("used up" if not v["active"] else "live")
            self.tree.insert("", "end", iid=str(v["id"]), values=(
                v["code"], v["customer_name"] or "-", f"{v['original_amount']:,.2f}", f"{v['balance']:,.2f}",
                (v["expires_at"] or "")[:10], status))

    def _customer(self):
        phone = simpledialog.askstring("Customer", "Customer phone number:", parent=self)
        if not phone:
            return None
        row = self.conn.execute("SELECT * FROM customers WHERE phone=?", (phone.strip(),)).fetchone()
        if row is None:
            messagebox.showwarning("Not found", "No customer with that phone number.", parent=self)
        return row

    def edit_tiers(self):
        if not self._allowed():
            return
        for t in loyalty_module.tiers(self.conn):
            raw = simpledialog.askstring(
                f"{t['name'].capitalize()} tier",
                "12-month spend (LKR), points multiplier, birthday points - comma separated:",
                initialvalue=f"{t['min_spend_12m']:.0f}, {t['points_multiplier']:g}, {t['birthday_points']}",
                parent=self)
            if raw is None:
                return
            try:
                spend, mult, bday = [x.strip() for x in raw.split(",")]
                loyalty_module.save_tier(self.conn, t["name"], min_spend_12m=float(spend),
                                         points_multiplier=float(mult), birthday_points=int(bday))
            except ValueError as e:
                messagebox.showerror("Not saved", str(e) or "Enter three numbers.", parent=self)
                return
        self.recalc()

    def recalc(self):
        changed = loyalty_module.refresh_tiers(self.conn)
        messagebox.showinfo("Tiers", f"{len(changed)} customer(s) changed tier.", parent=self)
        self.refresh()

    def history(self):
        c = self._customer()
        if c is None:
            return
        lines = [f"{c['name']}  ·  tier: {(c['tier'] or '-').capitalize()}  ·  balance: "
                 f"{loyalty_module.balance(self.conn, c['id']):,} points", "-" * 60]
        for h in loyalty_module.history(self.conn, c["id"]):
            lines.append(f"{h['created_at'][:16]}  {h['entry_type']:<8}{h['points']:>8,}  "
                         f"{(h['invoice_no'] or '')}  {h['reason'] or ''}")
        show_text_report(self, "Points history", "\n".join(lines))

    def points_to_voucher(self):
        if not self._allowed():
            return
        c = self._customer()
        if c is None:
            return
        pts = simpledialog.askinteger("Points", f"How many points? (has {loyalty_module.balance(self.conn, c['id']):,})",
                                      parent=self, minvalue=1)
        if not pts:
            return
        try:
            v = loyalty_module.points_to_voucher(self.conn, c["id"], pts)
        except ValueError as e:
            messagebox.showerror("Not done", str(e), parent=self)
            return
        messagebox.showinfo("Voucher", f"Voucher {v['code']} for LKR {v['original_amount']:,.2f}", parent=self)
        self.refresh()

    def voucher_to_points(self):
        if not self._allowed():
            return
        code = simpledialog.askstring("Voucher", "Voucher code:", parent=self)
        c = self._customer() if code else None
        if c is None:
            return
        try:
            pts = loyalty_module.voucher_to_points(self.conn, code, c["id"])
        except ValueError as e:
            messagebox.showerror("Not done", str(e), parent=self)
            return
        messagebox.showinfo("Points", f"{pts:,} points added to {c['name']}.", parent=self)
        self.refresh()

    def show_segments(self):
        from ..intelligence import segments as seg
        summary = seg.segment_summary(self.conn)
        lines = [f"{'Segment':<14}{'Customers':>10}{'Spend 12m':>14}   What to do", "-" * 72]
        lines += [f"{r['segment']:<14}{r['customers']:>10}{r['spend_12m']:>14,.0f}   {r['help']}" for r in summary]
        lines += ["", "AT RISK - win them back:"]
        lines += [f"  {r['name'][:24]:<26}{r['phone'] or '':<14}{r['why']}"
                  for r in seg.segment_customers(self.conn) if r["segment"] == "At risk"][:30]
        show_text_report(self, "Customer segments", "\n".join(lines))

    def personal_offers(self):
        if not self._allowed():
            return
        from ..intelligence import personal_offers as po
        props = po.propose(self.conn)
        auto = settings_store.get(self.conn, "personal_offers_auto", "0") == "1"
        live = len(po.live_offers(self.conn))
        if not props:
            msg = f"No new offers to make right now ({live} still live)."
        else:
            msg = "\n".join(f"{p['customer'][:20]} ({p['segment']}): {p['percent']}% off {p['product'][:22]} - {p['reason']}"
                            for p in props[:15]) + (f"\n... and {len(props) - 15} more" if len(props) > 15 else "")
        msg += (f"\n\nAutomatic weekly offers are {'ON' if auto else 'OFF'}. {live} offer(s) live now.")
        if props and messagebox.askyesno("Personal offers",
                                         msg + f"\n\nCreate these {len(props)} offers now (valid {po.DAYS_VALID} days, "
                                         "one use each)?", parent=self):
            n = po.create_offers(self.conn, props, created_by=self.app.current_staff_id)
            messagebox.showinfo("Personal offers", f"{n} offer(s) created. The till applies them when the customer "
                                "is chosen, and their receipt reminds them.", parent=self)
        elif not props:
            messagebox.showinfo("Personal offers", msg, parent=self)
        if messagebox.askyesno("Automatic offers", f"Make offers automatically once a week?\n(now: {'ON' if auto else 'OFF'})",
                               parent=self):
            settings_store.set(self.conn, "personal_offers_auto", "1")
        else:
            settings_store.set(self.conn, "personal_offers_auto", "0")

    def offer_test(self):
        """3.2: personal offers with a fair comparison - half the eligible
        customers (chosen at random within each segment) get the offer, the
        other half don't; both are recorded."""
        if not self._allowed():
            return
        from ..intelligence import experiments
        share = simpledialog.askinteger("Offer test", "What % of eligible customers should be the CONTROL group "
                                        "(no offer)? 50 is best for a fair test.", initialvalue=50, minvalue=10,
                                        maxvalue=90, parent=self)
        if share is None:
            return
        days = simpledialog.askinteger("Offer test", "How many days should the test run?", initialvalue=14,
                                       minvalue=3, maxvalue=60, parent=self)
        if days is None:
            return
        name = simpledialog.askstring("Offer test", "Name for this test:", initialvalue=f"Offer test {date.today()}",
                                      parent=self) or ""
        try:
            res = experiments.create(self.conn, name, control_share=share / 100, days=days,
                                     created_by=self.app.current_staff_id)
        except ValueError as e:
            messagebox.showerror("Offer test", str(e), parent=self)
            return
        messagebox.showinfo("Offer test started", (
            f"{res['offer']} customer(s) got an offer, {res['control']} are the control group (no offer).\n"
            f"Random seed {res['seed']} saved. Results: 'Offer Test Results' after {days} days."
            + (f"\n\n{res['warning']}" if res["warning"] else "")), parent=self)

    def offer_test_results(self):
        from ..intelligence import experiments
        exps = experiments.list_experiments(self.conn)
        if not exps:
            messagebox.showinfo("Offer tests", "No offer tests yet.", parent=self)
            return
        lines = []
        for e in exps[:10]:
            a = experiments.analyse(self.conn, e["id"], permutations=2000)
            u, sp = a["metrics"]["units"], a["metrics"]["spend"]
            verdict = ("likely a real effect" if u["p_value"] < 0.05 else "could be chance - need more customers")
            lines.append(
                f"{e['name']}  ({e['starts_at']} to {e['ends_at']}{'' if a['finished'] else ', still running'})\n"
                f"  Offer group {u['offer_n']}: {u['offer_mean']:g} units each, LKR {sp['offer_mean']:,.0f}\n"
                f"  Control {u['control_n']}: {u['control_mean']:g} units each, LKR {sp['control_mean']:,.0f}\n"
                f"  Extra per customer: {u['uplift_per_customer']:+g} units (p = {u['p_value']}) - {verdict}\n"
                f"  Offers used: {a['offers_used']}\n")
        show_text_report(self, "Offer test results", "\n".join(lines))

    def print_voucher(self):
        sel = self.tree.selection()
        if not sel:
            messagebox.showwarning("Nothing selected", "Select a voucher first.", parent=self)
            return
        v = self.conn.execute("SELECT * FROM vouchers WHERE id=?", (int(sel[0]),)).fetchone()
        from .. import vouchers_print
        if printing_module.is_configured():
            try:
                vouchers_print.print_voucher(v, settings_store.get(self.conn, "shop_name"))
                return
            except Exception as e:
                messagebox.showwarning("Not printed", str(e), parent=self)
        show_text_report(self, "Voucher", vouchers_print.voucher_text(v, settings_store.get(self.conn, "shop_name")))



# ---------------------------------------------------------------------------
# 3.0 inventory dialogs
# ---------------------------------------------------------------------------

def open_bulk_price_dialog(screen) -> None:
    staff_id = _logged_in_staff(screen)
    if staff_id is None:
        return
    conn = screen.conn
    if not permissions_module.can(conn, staff_id, "product.edit"):
        messagebox.showwarning("Not allowed", "Your role can't change prices.", parent=screen)
        return
    cats = sorted(catalog_ext.category_tree(conn))
    dialog = ctk.CTkToplevel(screen)
    dialog.title("Bulk Price Update")
    fit_dialog(dialog, 560, 640)
    dialog.configure(fg_color=theme.BG_LIGHT)
    dialog.grab_set()
    form = ctk.CTkFrame(dialog, fg_color="transparent")
    form.pack(fill="x", padx=12, pady=10)
    cat_var = tk.StringVar(value=cats[0] if cats else "")
    field_var = tk.StringVar(value="cash_price")
    mode_var = tk.StringVar(value="percent")
    value_var, round_var, reason_var = tk.StringVar(value="5"), tk.StringVar(value="0"), tk.StringVar()
    ctk.CTkOptionMenu(form, values=cats or ["-"], variable=cat_var, width=180).grid(row=0, column=0, padx=4, pady=4)
    ctk.CTkOptionMenu(form, values=list(catalog_ext.PRICE_FIELDS), variable=field_var, width=150).grid(row=0, column=1)
    ctk.CTkOptionMenu(form, values=["percent", "amount", "set"], variable=mode_var, width=110).grid(row=0, column=2, padx=4)
    ctk.CTkEntry(form, textvariable=value_var, width=80, placeholder_text="value").grid(row=1, column=0, sticky="w", padx=4)
    ctk.CTkEntry(form, textvariable=round_var, width=120, placeholder_text="round to (e.g. 5)").grid(row=1, column=1)
    ctk.CTkEntry(form, textvariable=reason_var, width=200, placeholder_text="reason").grid(row=1, column=2, padx=4)
    tree = make_treeview(dialog, ["Code", "Item", "Now", "New"], {"Code": 90, "Item": 220, "Now": 80, "New": 80}, rows=14)
    tree.master_frame.pack(fill="both", expand=True, padx=12)
    state = {"plan": []}

    def preview():
        try:
            state["plan"] = catalog_ext.bulk_price_plan(conn, field=field_var.get(), mode=mode_var.get(),
                                                        value=float(value_var.get()), category=cat_var.get(),
                                                        round_to=float(round_var.get() or 0))
        except ValueError as e:
            messagebox.showerror("Check", str(e), parent=dialog)
            return
        tree_clear(tree)
        for p in state["plan"]:
            tree.insert("", "end", values=(p["code"], p["name"], f"{p['old']:,.2f}", f"{p['new']:,.2f}"))

    def apply():
        if not state["plan"]:
            messagebox.showwarning("Preview first", "Press Preview to see the changes first.", parent=dialog)
            return
        if not messagebox.askyesno("Apply", f"Change {len(state['plan'])} prices?", parent=dialog):
            return
        try:
            n = catalog_ext.apply_bulk_price(conn, state["plan"], field=field_var.get(), reason=reason_var.get(),
                                             staff_id=staff_id)
        except ValueError as e:
            messagebox.showerror("Not saved", str(e), parent=dialog)
            return
        messagebox.showinfo("Done", f"{n} prices changed.", parent=dialog)
        dialog.destroy()
        screen.refresh()

    row = ctk.CTkFrame(dialog, fg_color="transparent")
    row.pack(pady=10)
    styled_button(row, "Preview", preview, kind="secondary").pack(side="left", padx=6)
    styled_button(row, "Apply", apply, kind="success").pack(side="left", padx=6)


def open_import_dialog(screen) -> None:
    staff_id = _logged_in_staff(screen)
    if staff_id is None:
        return
    conn = screen.conn
    if not permissions_module.can(conn, staff_id, "product.edit"):
        messagebox.showwarning("Not allowed", "Your role can't import products.", parent=screen)
        return
    path = filedialog.askopenfilename(parent=screen, title="Product list",
                                      filetypes=[("Excel or CSV", "*.xlsx *.csv"), ("All files", "*.*")])
    if not path:
        return
    try:
        rows = catalog_ext.read_product_sheet(path)
        res = catalog_ext.import_products(conn, rows, dry_run=True)
    except Exception as e:
        messagebox.showerror("Can't read the file", str(e), parent=screen)
        return
    msg = f"New items: {res['add']}\nItems to update: {res['update']}\nProblems: {len(res['errors'])}"
    if res["errors"]:
        show_text_report(screen, "Import problems", "\n".join(res["errors"]))
        messagebox.showwarning("Fix the file first", msg + "\n\nNothing was imported.", parent=screen)
        return
    if messagebox.askyesno("Import", msg + "\n\nImport now?", parent=screen):
        catalog_ext.import_products(conn, rows, dry_run=False)
        messagebox.showinfo("Imported", "Done. New items start with zero stock - receive a delivery to add stock.",
                            parent=screen)
        screen.refresh()


def open_adjustment_requests(screen) -> None:
    staff_id = _logged_in_staff(screen)
    if staff_id is None:
        return
    conn = screen.conn
    rows = catalog_ext.pending_adjustments(conn)
    if not rows:
        messagebox.showinfo("Nothing waiting", "No stock adjustments are waiting for approval.", parent=screen)
        return
    for r in rows:
        ans = messagebox.askyesnocancel(
            "Approve adjustment?",
            f"{r['name_en']}: {r['qty_change']:+g}  (LKR {r['value']:,.2f})\nReason: {r['reason']}\n"
            f"Asked by {r['requested_by_name']} at {r['requested_at'][:16]}\n\nYes = approve, No = reject",
            parent=screen)
        if ans is None:
            break
        try:
            catalog_ext.decide_adjustment(conn, r["id"], approve=ans, staff_id=staff_id)
        except ValueError as e:
            messagebox.showerror("Not done", str(e), parent=screen)
            break
    screen.refresh()


def open_turnover_report(screen) -> None:
    turn = catalog_ext.inventory_turnover(screen.conn, 90)
    age = catalog_ext.stock_ageing(screen.conn)
    lines = ["STOCK AGEING (value at cost)"] + [f"  {k:<10} days  LKR {v:>12,.2f}" for k, v in age.items() if k != "rows"]
    lines += ["", "TURNOVER - last 90 days (slowest first)", f"{'Item':<28}{'Stock':>8}{'Sold':>8}{'Turns':>7}{'Days':>7}"]
    for r in sorted(turn, key=lambda x: (x["turns"] or 0))[:60]:
        lines.append(f"{r['name'][:27]:<28}{r['stock']:>8g}{r['sold']:>8g}{(r['turns'] or 0):>7.1f}"
                     f"{(r['days_cover'] or 0):>7.0f}")
    show_text_report(screen, "Turnover & ageing", "\n".join(lines))


class PurchaseOrdersScreen(BaseScreen):
    """Order from suppliers, approve, and receive in one or more deliveries."""

    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.header("🧾 Purchase Orders", subtitle="Order → approve → receive (in parts if needed) → stock and payables update")
        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x", padx=12)
        for label, cmd, kind in (("New from Reorder List", self.new_from_reorder, "primary"),
                                 ("New Order", self.new_manual, "secondary"),
                                 ("Approve", self.approve, "secondary"),
                                 ("Receive Delivery", self.receive, "success"),
                                 ("Print / View", self.view, "secondary"),
                                 ("Supplier Prices", self.supplier_prices, "secondary"),
                                 ("Cancel Order", self.cancel, "danger")):
            styled_button(top, label, cmd, kind=kind).pack(side="left", padx=(0, 6))
        tree_frame = ctk.CTkFrame(self, fg_color="transparent")
        tree_frame.pack(fill="both", expand=True, padx=12, pady=10)
        self.tree = make_treeview(tree_frame, ["PO No", "Supplier", "Date", "Total", "Status"],
                                  {"PO No": 110, "Supplier": 220, "Date": 110, "Total": 110, "Status": 100})
        self.tree.master_frame.pack(fill="both", expand=True)

    def on_show(self):
        self.refresh()

    def refresh(self):
        tree_clear(self.tree)
        for po in purchase_orders.list_pos(self.conn):
            self.tree.insert("", "end", iid=str(po["id"]), values=(
                po["po_no"], po["supplier_name"], po["created_at"][:10], f"{po['total']:,.2f}", po["status"]))

    def _staff(self):
        return _logged_in_staff(self)

    def _selected(self):
        sel = self.tree.selection()
        if not sel:
            messagebox.showwarning("Nothing selected", "Select an order first.", parent=self)
            return None
        return int(sel[0])

    def _pick_supplier(self):
        rows = self.conn.execute("SELECT id, name FROM suppliers ORDER BY name").fetchall()
        if not rows:
            messagebox.showwarning("No suppliers", "Add a supplier on the Suppliers screen first.", parent=self)
            return None
        name = simpledialog.askstring("Supplier", "Supplier name (as on the Suppliers screen):\n"
                                      + ", ".join(r["name"] for r in rows[:15]), parent=self)
        match = next((r["id"] for r in rows if name and r["name"].lower() == name.strip().lower()), None)
        if name and match is None:
            messagebox.showwarning("Not found", "No supplier with that name.", parent=self)
        return match

    def _run(self, fn):
        try:
            fn()
        except ValueError as e:
            messagebox.showerror("Not done", str(e), parent=self)
        self.refresh()

    def new_from_reorder(self):
        staff_id = self._staff()
        sup = self._pick_supplier() if staff_id else None
        if sup:
            self._run(lambda: purchase_orders.po_from_suggestions(self.conn, sup, staff_id))

    def new_manual(self):
        staff_id = self._staff()
        sup = self._pick_supplier() if staff_id else None
        if not sup:
            return
        raw = simpledialog.askstring("Items", "Items as: code x qty x cost, separated by ';'\n"
                                     "e.g. R001 x 20 x 210; T01 x 10 x 380", parent=self)
        if not raw:
            return

        def make():
            items = []
            for part in [x for x in raw.split(";") if x.strip()]:
                code, qty, cost = [x.strip() for x in part.split("x")]
                p = pos.get_product_by_code(self.conn, code)
                if p is None:
                    raise ValueError(f"No product with code {code}.")
                items.append({"product_id": p["id"], "qty": float(qty), "unit_cost": float(cost)})
            purchase_orders.create_po(self.conn, supplier_id=sup, items=items, created_by=staff_id)
        self._run(make)

    def approve(self):
        staff_id, po = self._staff(), self._selected()
        if staff_id and po:
            self._run(lambda: purchase_orders.approve_po(self.conn, po, staff_id))

    def cancel(self):
        staff_id, po = self._staff(), self._selected()
        if staff_id and po:
            reason = simpledialog.askstring("Cancel", "Reason:", parent=self) or ""
            self._run(lambda: purchase_orders.cancel_po(self.conn, po, staff_id, reason))

    def view(self):
        po = self._selected()
        if po:
            show_text_report(self, "Purchase order", purchase_orders.po_text(self.conn, po))

    def supplier_prices(self):
        from ..intelligence import supplier_prices as sp
        save = sp.savings_opportunities(self.conn)
        lines = ["CHEAPER ELSEWHERE (last bought from a dearer supplier)", "-" * 70]
        lines += [f"{r['name'][:24]:<26}{r['bought_from'][:14]:<16}{r['paid']:>9,.2f} -> {r['cheapest'][:14]:<15}"
                  f"{r['cheapest_cost']:>9,.2f}" for r in save] or ["  Nothing - you buy from the cheapest supplier."]
        lines += ["", "ALL PRICES (last 12 months)", "-" * 70]
        lines += [f"{r['name_en'][:24]:<26}{r['supplier'][:16]:<18}{r['last_cost']:>9,.2f}  {r['cheapest'] and 'cheapest' or '+' + str(r['above_cheapest_pct']) + '%'}"
                  for r in sp.comparison(self.conn)]
        show_text_report(self, "Supplier price comparison", "\n".join(lines))

    def receive(self):
        staff_id, po = self._staff(), self._selected()
        if not (staff_id and po):
            return
        items = [i for i in purchase_orders.po_items(self.conn, po) if i["outstanding"] > 0]
        if not items:
            messagebox.showinfo("Nothing outstanding", "Everything on this order has arrived.", parent=self)
            return
        inv = simpledialog.askstring("Supplier invoice", "Supplier invoice number (blank if none):", parent=self)
        if inv is None:
            return
        lines = []
        for it in items:
            raw = simpledialog.askstring(
                "Received", f"{it['name_en']}: still to come {it['outstanding']:g}.\n"
                "Quantity that arrived, then expiry (YYYY-MM-DD) or how long it keeps\n"
                "e.g. '12, 2027-03-01' or '12, 6 months' (periods: " + ", ".join(expiry_module.PERIODS) + "):",
                initialvalue=f"{it['outstanding']:g}", parent=self)
            if raw is None:
                return
            qty, _, exp = raw.partition(",")
            if qty.strip() and float(qty) > 0:
                exp = exp.strip()
                period = {k.lower(): v for k, v in expiry_module.PERIODS.items()}.get(exp.lower())
                lines.append({"product_id": it["product_id"], "qty": float(qty),
                              "expiry_date": None if period else (exp or None), "expiry_period_days": period})
        pay = "credit" if messagebox.askyesno("Payment", "Not paid yet (on credit)?\nNo = paid in cash now", parent=self) else "cash"
        self._run(lambda: purchase_orders.receive_against_po(self.conn, po, lines, staff_id=staff_id,
                                                             payment_method=pay, supplier_invoice_no=inv))



def open_export_dialog(parent) -> None:
    """Any report from report_catalog, for any dates, as Excel, PDF or CSV."""
    staff_id = _logged_in_staff(parent)
    if staff_id is None:
        return
    from .. import exports, report_catalog
    conn = parent.conn
    items = [(k, label) for k, (label, _fn, perm) in report_catalog.CATALOG.items()
             if permissions_module.can(conn, staff_id, perm)]
    if not items or not permissions_module.can(conn, staff_id, "reports.export"):
        messagebox.showwarning("Not allowed", "Your role can't export reports.", parent=parent)
        return
    dialog = ctk.CTkToplevel(parent)
    dialog.title("Export a report")
    fit_dialog(dialog, 400, 360)
    dialog.configure(fg_color=theme.BG_LIGHT)
    dialog.grab_set()
    labels = [lab for _, lab in items]
    rep_var = tk.StringVar(value=labels[0])
    ctk.CTkOptionMenu(dialog, values=labels, variable=rep_var, width=300).pack(pady=(16, 8))
    start_default, end_default = report_catalog.default_range(30)
    from datetime import date as _date, timedelta as _td
    start_var = tk.StringVar(value=start_default)
    end_var = tk.StringVar(value=(_date.fromisoformat(end_default) - _td(days=1)).isoformat())
    for text, var in (("From (YYYY-MM-DD)", start_var), ("To (YYYY-MM-DD)", end_var)):
        ctk.CTkLabel(dialog, text=text, text_color=theme.TEXT_DARK).pack()
        ctk.CTkEntry(dialog, textvariable=var, width=200).pack(pady=(0, 6))
    fmt_var = tk.StringVar(value="xlsx")
    ctk.CTkSegmentedButton(dialog, values=["xlsx", "pdf", "csv"], variable=fmt_var).pack(pady=8)

    def go():
        key = items[labels.index(rep_var.get())][0]
        try:
            start = _date.fromisoformat(start_var.get().strip()).isoformat()
            end_incl = _date.fromisoformat(end_var.get().strip())
        except ValueError:
            messagebox.showerror("Dates", "Use YYYY-MM-DD.", parent=dialog)
            return
        end = (end_incl + _td(days=1)).isoformat()
        fmt = fmt_var.get()
        path = filedialog.asksaveasfilename(parent=dialog, defaultextension=f".{fmt}",
                                            initialfile=f"{key}_{start}_{end_incl.isoformat()}.{fmt}",
                                            filetypes=[(fmt.upper(), f"*.{fmt}")])
        if not path:
            return
        try:
            rep = report_catalog.run(conn, key, start, end)
            data, _media = exports.export(rep, fmt, period=f"{start} to {end_incl.isoformat()}",
                                          shop_name=settings_store.get(conn, "shop_name"))
            Path(path).write_bytes(data)
        except Exception as e:
            messagebox.showerror("Not exported", str(e), parent=dialog)
            return
        messagebox.showinfo("Saved", f"Saved {Path(path).name} ({len(rep[2])} rows).", parent=dialog)
        dialog.destroy()

    styled_button(dialog, "Export", go, kind="success").pack(pady=10)



# ---------------------------------------------------------------------------
# 3.0 setup: first-run wizard, customer display, scale labels, backup copy,
# update check, label printing
# ---------------------------------------------------------------------------

def open_setup_wizard(parent, first_run: bool = False) -> None:
    """Shop name/address/phone and receipt footer; on first run also the
    Owner's own PIN (replacing the default) and loyalty on/off."""
    conn = parent.conn
    if not first_run:
        staff_id = _logged_in_staff(parent)
        if staff_id is None:
            return
        if permissions_module.role_of(conn, staff_id) not in ("owner", "admin"):
            messagebox.showwarning("Not allowed", "Only the Owner or an Admin can change shop details.", parent=parent)
            return
    shop = settings_store.shop(conn)
    dialog = ctk.CTkToplevel(parent)
    dialog.title("Welcome to SmartGrocer - shop setup" if first_run else "Shop details")
    fit_dialog(dialog, 460, 640 if first_run else 480)
    dialog.configure(fg_color=theme.BG_LIGHT)
    dialog.grab_set()
    body = ctk.CTkScrollableFrame(dialog, fg_color="transparent")
    body.pack(fill="both", expand=True, padx=12, pady=8)
    if first_run:
        ctk.CTkLabel(body, text="Let's set up your shop. You can change all of this later\n"
                     "(Network → Shop Details).", text_color=theme.TEXT_DARK, justify="left").pack(anchor="w", pady=6)
    vars_ = {}
    for key, label in (("shop_name", "Shop name (top of every receipt)"), ("shop_tagline", "Second line"),
                       ("shop_address", "Address"), ("shop_phone", "Phone"), ("receipt_footer", "Receipt footer")):
        ctk.CTkLabel(body, text=label, text_color=theme.TEXT_DARK, anchor="w").pack(fill="x", pady=(6, 0))
        v = tk.StringVar(value=shop[key])
        ctk.CTkEntry(body, textvariable=v).pack(fill="x")
        vars_[key] = v
    pin_var, pin2_var, loyalty_var = tk.StringVar(), tk.StringVar(), tk.IntVar(value=0)
    if first_run:
        ctk.CTkLabel(body, text="New Owner PIN (replaces the default 1234)", text_color=theme.TEXT_DARK,
                     anchor="w").pack(fill="x", pady=(10, 0))
        ctk.CTkEntry(body, textvariable=pin_var, show="•").pack(fill="x")
        ctk.CTkLabel(body, text="Type it again", text_color=theme.TEXT_DARK, anchor="w").pack(fill="x", pady=(6, 0))
        ctk.CTkEntry(body, textvariable=pin2_var, show="•").pack(fill="x")
        ctk.CTkCheckBox(body, text="Use loyalty points (1 point per Rs. 100; 100 points = Rs. 50)",
                        variable=loyalty_var).pack(anchor="w", pady=10)

    def save():
        try:
            if first_run:
                if pin_var.get() != pin2_var.get():
                    raise ValueError("The two PINs are different.")
                settings_store.complete_setup(
                    conn, shop_name=vars_["shop_name"].get(), tagline=vars_["shop_tagline"].get(),
                    address=vars_["shop_address"].get(), phone=vars_["shop_phone"].get(),
                    footer=vars_["receipt_footer"].get(), owner_pin=pin_var.get() or None,
                    loyalty_on=bool(loyalty_var.get()))
            else:
                if not vars_["shop_name"].get().strip():
                    raise ValueError("Enter the shop's name.")
                settings_store.set_many(conn, {k: v.get().strip() for k, v in vars_.items()})
        except ValueError as e:
            messagebox.showerror("Not saved", str(e), parent=dialog)
            return
        dialog.destroy()

    def later():
        settings_store.set(conn, "setup_done", "1")
        dialog.destroy()

    row = ctk.CTkFrame(dialog, fg_color="transparent")
    row.pack(pady=10)
    styled_button(row, "Save", save, kind="success").pack(side="left", padx=6)
    if first_run:
        styled_button(row, "Skip for now", later, kind="secondary").pack(side="left", padx=6)


def open_customer_display(parent) -> None:
    app = parent.app
    if getattr(app, "customer_display", None) is not None:
        try:
            app.customer_display.lift()
            return
        except Exception:
            app.customer_display = None
    from .customer_display import CustomerDisplay
    app.customer_display = CustomerDisplay(app, settings_store.get(parent.conn, "shop_name"))
    app.customer_display.protocol("WM_DELETE_WINDOW", lambda: (app.customer_display.destroy(),
                                                              setattr(app, "customer_display", None)))
    messagebox.showinfo("Customer display", "Drag the window onto the customer's screen and press F11 for "
                        "full screen.", parent=parent)


def open_scale_settings(parent) -> None:
    conn = parent.conn
    cfg = catalog_ext.scale_settings(conn)
    raw = simpledialog.askstring(
        "Scale labels",
        "Labels from a weighing scale start with 2 (EAN-13).\n"
        "Enter: on/off, weight/price, digits in the item code\n"
        "(the usual setting is: on, weight, 5 - item code 5 digits, then the weight in grams)",
        initialvalue=f"{'on' if cfg['scale_enabled'] == '1' else 'off'}, {cfg['scale_mode']}, {cfg['scale_code_digits']}",
        parent=parent)
    if not raw:
        return
    try:
        on, mode, digits = [x.strip().lower() for x in raw.split(",")]
        if on not in ("on", "off") or mode not in ("weight", "price") or not (4 <= int(digits) <= 6):
            raise ValueError
    except ValueError:
        messagebox.showerror("Not saved", "Use: on, weight, 5", parent=parent)
        return
    settings_store.set_many(conn, {"scale_enabled": "1" if on == "on" else "0", "scale_mode": mode,
                                   "scale_code_digits": digits})


def open_backup_copy_settings(parent) -> None:
    conn = parent.conn
    folder = filedialog.askdirectory(parent=parent, title="Folder for a copy of each daily backup (USB or cloud folder)")
    if not folder:
        if messagebox.askyesno("Backup copy", "Stop copying backups to another folder?", parent=parent):
            settings_store.set(conn, "backup_copy_dir", "")
        return
    settings_store.set(conn, "backup_copy_dir", folder)
    messagebox.showinfo("Backup copy", f"Each daily backup will also be copied to:\n{folder}\n\n"
                        "Only the finished backup file is copied - the shop's live data stays on this PC.",
                        parent=parent)


def open_update_check(parent) -> None:
    from .. import updates
    conn = parent.conn
    url = settings_store.get(conn, "update_url")
    if not url:
        url = simpledialog.askstring("Updates", "Address of the update file (leave blank to install updates by hand):",
                                     parent=parent) or ""
        if not url:
            return
        settings_store.set(conn, "update_url", url.strip())

    def work():
        return updates.check(url)

    def done(res):
        if res["newer"]:
            messagebox.showinfo("Update available", f"Version {res['latest']} is available (you have {res['current']}).\n"
                                f"{res['link']}\n\nMake a backup, then run the installer when the shop is quiet.",
                                parent=parent)
        else:
            messagebox.showinfo("Up to date", f"You have the latest version ({res['current']}).", parent=parent)

    run_in_background(parent, work, done, lambda e: messagebox.showwarning("Update check", str(e), parent=parent))


def open_labels_dialog(screen) -> None:
    from .. import labels
    conn = screen.conn
    sel = [int(i) for i in screen.tree.selection()]
    choice = simpledialog.askstring(
        "Print labels", "Which items?\n  s = the items selected in the list\n  r = items whose price changed "
        "in the last 7 days\nThen copies and layout, e.g. 's, 1, a4_24'\nLayouts: " + ", ".join(labels.LAYOUTS),
        initialvalue="s, 1, a4_24", parent=screen)
    if not choice:
        return
    try:
        which, copies, layout = [x.strip() for x in choice.split(",")]
        ids = sel if which == "s" else labels.recently_repriced(conn)
        if not ids:
            raise ValueError("No items to print - select some in the list first.")
        pdf = labels.make_labels_pdf(labels.items_for_products(conn, ids, int(copies)), layout=layout)
    except ValueError as e:
        messagebox.showerror("Labels", str(e) or "Use: s, 1, a4_24", parent=screen)
        return
    path = filedialog.asksaveasfilename(parent=screen, defaultextension=".pdf", initialfile="labels.pdf",
                                        filetypes=[("PDF", "*.pdf")])
    if path:
        Path(path).write_bytes(pdf)
        receipts_module.open_for_printing(Path(path))
