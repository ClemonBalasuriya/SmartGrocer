"""Shared pieces of the till screens: imports, buttons, dialogs helpers,
searchable dropdowns and BaseScreen (split out of screens.py in 3.5)."""

from __future__ import annotations

from __future__ import annotations
import sqlite3
from pathlib import Path
import threading
import tkinter as tk
from datetime import date
from tkinter import filedialog, messagebox, simpledialog, ttk
import customtkinter as ctk
from ... import association, forecasting, loyalty as loyalty_module, offers as offers_module, pos, promotions, reports
from ... import cash_drawer as cash_drawer_module
from ... import catalog_ext, customers_ext, purchase_orders, settings_store
from ... import expiry as expiry_module
from ... import waste as waste_module
from ... import shelf as shelf_module
from ... import customers as customers_module
from ... import receipts as receipts_module
from ... import suppliers as suppliers_module
from ... import staff as staff_module
from ... import stock_take as stock_take_module
from ... import mobile_scan
from ... import netclient
from ... import netserver
from ... import offline_sync
from ... import rag_insights
from ... import audit
from ... import notifications
from ... import db as db_module
from ... import import_products
from .. import theme
from ..theme import tree_clear, tree_insert
from ... import expenses as expenses_module
from ... import inventory as inventory_module
from ... import permissions as permissions_module
from ... import printing as printing_module
from ... import purchases as purchases_module
from ... import tax as tax_module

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
        # tried and reverted (see docs/history/README_before_3.9.md), since reaching past Tk into the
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

