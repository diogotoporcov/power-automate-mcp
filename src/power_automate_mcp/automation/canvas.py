"""Inspect scoped WPF templates without reading summaries, comments or parameters."""

from collections.abc import Callable
from dataclasses import replace
from functools import partial
from importlib import import_module
from time import monotonic
from typing import Any, Final

from ..canvas import Action, Block, CanvasOutcome, CanvasRequest
from ..designer import ACTION_LABELS, BLOCKS, CanvasControl, action_count
from .interaction import WindowInteraction
from .navigation import _pattern, tab_name, tabs
from .reading import Changed, Frame, Inactive, Row, read
from .uia import NO_SCROLL_PERCENT, UiaError, child_windows, elements

_MAX_ROWS: Final[int] = 256
_MAX_CHILDREN: Final[int] = 80
_MAX_LOOKUP: Final[int] = 512
_LOOKUP_S: Final[float] = 0.5
_BOTTOM_PERCENT: Final[float] = 100.0


def _require(condition: object) -> None:
    if not condition:
        raise Changed


def _positive(value: object) -> int | None:
    return value if type(value) is int and value > 0 else None


def matches_margin(row: Row, position: int, size: int) -> bool:
    """An ordinal alone cannot prove the logical margin of a projected action."""
    return (
        type(position) is int
        and type(size) is int
        and 1 <= position <= size
        and row.action.position == position
        and row.ordinal == position
    )


def delimit(rows: dict[int, Row]) -> dict[int, Row]:
    """Only publish an endpoint when the expected delimiter is independently numbered."""
    result = rows.copy()

    for n, row in rows.items():
        action = row.action
        block = action.block

        if not block or block.action_count is None:
            continue

        end = n + block.action_count + 1
        close = rows.get(end)
        conflict = close is not None and close.action.name != BLOCKS.get(action.name or "")

        if block.expanded is False:
            conflict |= any(n < i < end for i in rows)
            conflict |= bool(
                close and row.ordinal and close.ordinal and close.ordinal != row.ordinal + 1
            )

        if conflict:
            evidence = Block(expanded=None, action_count=None, end_position=None)

        elif close and block.expanded is False and row.ordinal and close.ordinal == row.ordinal + 1:
            evidence = Block(expanded=False, action_count=block.action_count, end_position=end)

        else:
            continue

        result[n] = replace(row, action=Action(position=n, name=action.name, block=evidence))

    return result


class Canvas:
    """Own controls only until the next state transition in a single MTA worker."""

    flat_only: bool = False

    def __init__(
        self, uia: Any, lib: Any, root: Callable[[], Any], hwnd: int, pid: int, name: str
    ) -> None:
        """Start without trusting any controls from the binding scan."""
        self.uia = uia
        self.lib = lib
        self.root = root
        self.hwnd = hwnd
        self.pid = pid
        self.name = name
        self.gui = import_module("win32gui")
        self.window = WindowInteraction(self.gui, import_module("win32con"), hwnd, root)
        self.variant = import_module("comtypes.automation").VARIANT
        self.key: tuple[tuple[int, ...], tuple[int, ...]] | None = None
        self.buttons: dict[int, Any] = {}
        self.openers: dict[int, Any] = {}
        self.cache = uia.CreateCacheRequest()
        self.cache.TreeScope = lib.TreeScope_Element | lib.TreeScope_Children
        self.cache.TreeFilter = uia.RawViewCondition

        for key in ("AutomationId", "ControlType", "ClassName"):
            self.cache.AddProperty(getattr(lib, f"UIA_{key}PropertyId"))

    def _pattern(self, node: Any, key: str) -> Any:
        return _pattern(
            node,
            getattr(self.lib, f"UIA_{key}PatternId"),
            getattr(self.lib, f"IUIAutomation{key}Pattern"),
        )

    def _property(self, node: Any, key: str) -> Any:
        value = node.GetCurrentPropertyValueEx(getattr(self.lib, f"UIA_{key}PropertyId"), True)

        return value if type(value) in (int, bool) else None

    def _root(self) -> Any:
        root = self.root()
        _require(not child_windows(self.uia, self.lib, root))

        return root

    def _exact_tab_name(self, tab: Any) -> bool:
        return tab_name(self.uia, self.lib, tab, self.pid) == self.name

    def _locate(self) -> None:
        strip, nodes, states = tabs(self.uia, self.lib, self._root())
        labels = [s.display for s in states]
        active = [n for n, s in zip(nodes, states, strict=True) if s.selected]
        names = [tab_name(self.uia, self.lib, node, self.pid) for node in nodes]

        if (
            not strip
            or len(active) != 1
            or any(s.selected is None for s in states)
            or len(set(labels)) != len(labels)
            or any(name is None for name in names)
            or not self._exact_tab_name(active[0])
            or names.count(self.name) != 1
        ):
            if self.key:
                raise Changed

            raise Inactive

        tab = active[0]
        selected = self._pattern(strip, "Selection").GetCurrentSelection()
        _require(selected.Length == 1 and self.uia.CompareElements(selected.GetElement(0), tab))
        _require(tab.CurrentProcessId == self.pid and strip.CurrentProcessId == self.pid)
        self._bind_canvas(strip, tab)

    def verify_canvas(self) -> None:
        """Revalidate the bound tab and list within an uninterrupted workspace job."""
        self._root()
        self._selected()
        _require(self.tab.CurrentProcessId == self.pid and self.strip.CurrentProcessId == self.pid)
        self._bind_canvas(self.strip, self.tab)

    def _bind_canvas(self, strip: Any, tab: Any) -> None:
        condition = self.uia.CreatePropertyCondition(
            self.lib.UIA_AutomationIdPropertyId, CanvasControl.LIST.value
        )
        (canvas,) = elements(tab, self.lib.TreeScope_Descendants, condition)
        _require(
            canvas.CurrentProcessId == self.pid
            and canvas.CurrentControlType == self.lib.UIA_ListControlTypeId
        )
        key = tuple(tab.GetRuntimeId()), tuple(canvas.GetRuntimeId())
        _require(self.key is None or self.key == key)
        self.key = key
        self.tab = tab
        self.strip = strip
        self.canvas = canvas
        self.buttons.clear()
        self.openers.clear()

    def _parts(self, row: Any) -> tuple[dict[str, Any], Any]:
        children = row.BuildUpdatedCache(self.cache).GetCachedChildren()

        if not children or children.Length > _MAX_CHILDREN:
            return {}, None

        nodes = [children.GetElement(i) for i in range(children.Length)]
        fields: dict[str, Any] = {}
        counter = None

        for i, node in enumerate(nodes):
            key = node.CachedAutomationId

            if key in CanvasControl:
                _require(key not in fields)
                fields[key] = node

            elif (
                not key
                and node.CachedControlType == self.lib.UIA_TextControlTypeId
                and node.CachedClassName == "TextBlock"
                and 0 < i < len(nodes) - 1
                and nodes[i - 1].CachedAutomationId == CanvasControl.MARGIN
                and nodes[i + 1].CachedAutomationId == CanvasControl.MENU
            ):
                counter = node

        return fields, counter

    def _row(self, node: Any, parts: tuple[dict[str, Any], Any] | None = None) -> Row | None:
        _require(node.CurrentProcessId == self.pid)
        fields, counter = parts if parts is not None else self._parts(node)
        margin = fields.get(CanvasControl.MARGIN)
        text = margin.CurrentName if margin else None

        if (
            not text
            or not text.isascii()
            or not text.isdecimal()
            or len(text) > 10
            or int(text) < 1
        ):
            return None

        n = int(text)
        visible = self._property(node, "IsOffscreen") is False
        ordinal = _positive(self._property(node, "PositionInSet"))
        title = fields.get(CanvasControl.TITLE)
        friendly = fields.get(CanvasControl.FRIENDLY)
        label = title.CurrentName if title else None
        name = (
            label if label in ACTION_LABELS and friendly and friendly.CurrentName == label else None
        )
        button = fields.get(CanvasControl.TOGGLE)

        # An unrecognized title alone cannot distinguish a leaf from a block.
        # Only a visible row with its expansion toggle hidden proves a flat template.
        if self.flat_only and visible:
            _require(
                button and name not in BLOCKS and self._property(button, "IsOffscreen") is True
            )

        block = None

        if name in BLOCKS and button and visible and self._property(button, "IsOffscreen") is False:
            state = self._property(button, "ToggleToggleState")
            expanded = None

            if type(state) is int and state in (self.lib.ToggleState_On, self.lib.ToggleState_Off):
                expanded = state == self.lib.ToggleState_On

            count = action_count(counter.CurrentName or "") if counter else None
            block = Block(expanded=expanded, action_count=count, end_position=None)
            self.buttons[n] = button
            self.openers[n] = node

        return Row(Action(position=n, name=name, block=block), ordinal, visible)

    def _focus(self) -> int | None:
        if self._property(self.canvas, "HasKeyboardFocus") is True:
            return 0

        for n, button in self.buttons.items():
            if self._property(button, "HasKeyboardFocus") is True:
                return n

        return None

    def _unselected(self) -> bool:
        selection = self._pattern(self.canvas, "Selection")

        return bool(selection and selection.GetCurrentSelection().Length == 0)

    def _terminal(self, items: list[Any], rows: dict[int, Row], size: int | None) -> int | None:
        provider = self._pattern(self.canvas, "ItemContainer")

        if not provider:
            return None

        if not items:
            if (
                self.scroll
                and not self.scroll.CurrentVerticallyScrollable
                and not (provider.FindItemByProperty(None, 0, self.variant()))
            ):
                return 0

        elif (
            self.scroll
            and len(rows) == len(items)
            and size
            and rows[max(rows)].ordinal == size
            and any(row.visible for row in rows.values())
            and not provider.FindItemByProperty(items[-1], 0, self.variant())
        ):
            return max(rows)

        return None

    def _index(self, items: list[Any]) -> tuple[dict[int, Row], int | None]:
        if len(items) > _MAX_ROWS:
            raise ValueError("Materialized row limit exceeded")

        rows: dict[int, Row] = {}
        sizes = set()

        for item in items:
            try:
                sizes.add(_positive(self._property(item, "SizeOfSet")))

                row = self._row(item)

            except Exception as error:
                # Virtualization can invalidate a child while its window remains valid.
                if getattr(error, "hresult", None) != UiaError.ELEMENT_NOT_AVAILABLE:
                    raise

                continue

            if row is not None:
                _require(row.action.position not in rows)
                rows[row.action.position] = row

        # A partial margin map is still useful even when projection is unproven.
        size = sizes.pop() if len(sizes) == 1 else None

        if size and any(
            row.ordinal is None or not 1 <= row.ordinal <= size for row in rows.values()
        ):
            size = None

        return rows, size

    def observe(self) -> Frame:
        """Rebuild the margin index and confirm the scoped strip selection."""
        self._locate()
        return self.bound_frame()

    def bound_frame(self) -> Frame:
        """Reindex an already bound canvas, including under its verified action menu."""
        assert self.key is not None
        self.scroll = self._pattern(self.canvas, "Scroll")
        self.percent = (
            self.scroll.CurrentVerticalScrollPercent if self.scroll else NO_SCROLL_PERCENT
        )
        condition = self.uia.CreatePropertyCondition(
            self.lib.UIA_ControlTypePropertyId, self.lib.UIA_ListItemControlTypeId
        )
        items = elements(self.canvas, self.lib.TreeScope_Children, condition)

        rows, size = self._index(items)
        total = self._terminal(items, rows, size)

        if not rows and total is None:
            raise ValueError("No confirmed margin")

        self._selected()
        _require(not self.scroll or self.percent == self.scroll.CurrentVerticalScrollPercent)
        self.frame = Frame(
            delimit(rows),
            size,
            total,
            self.percent,
            self.gui.GetForegroundWindow() == self.hwnd,
            self._focus(),
            self._unselected(),
            *self.key,
            indexed=len(rows) == len(items),
        )

        return self.frame

    def _selected(self) -> None:
        current = self._pattern(self.strip, "Selection").GetCurrentSelection()
        _require(
            current.Length == 1
            and self.uia.CompareElements(current.GetElement(0), self.tab)
            and self._exact_tab_name(self.tab)
        )

    def activate(self) -> None:
        """Never force foreground after Windows refusal."""
        self.window.acquire()

    def _guard(self) -> None:
        self._root()
        self._selected()
        _require(self.gui.GetForegroundWindow() == self.hwnd and not self.window.minimized())
        _require(
            self.scroll
            and self.scroll.CurrentVerticalScrollPercent == self.percent
            and self.scroll.CurrentHorizontalScrollPercent == NO_SCROLL_PERCENT
        )
        _require(self._unselected() and self._focus() == self.frame.focus)
        _require(self.canvas.CurrentProcessId == self.pid and self.canvas.CurrentIsEnabled)

    def prepare_toggle(self, position: int) -> Callable[[], None]:
        """Prepare a toggle only for the expected visible button with unchanged toggle evidence."""
        button = self.buttons[position]
        block = self.frame.rows[position].action.block
        _require(block and block.expanded is not None)
        assert block
        expected = self.lib.ToggleState_On if block.expanded else self.lib.ToggleState_Off
        toggle = self._pattern(button, "Toggle")
        self._guard()
        _require(
            toggle and button.CurrentProcessId == self.pid and self.frame.focus in (0, position)
        )
        _require(
            self._property(button, "IsEnabled") is True
            and self._property(button, "IsOffscreen") is False
            and self._property(button, "ToggleToggleState") == expected
        )
        fresh = self._row(self.openers[position])
        _require(
            fresh
            and fresh.ordinal == self.frame.rows[position].ordinal
            and fresh.action.position == position
            and fresh.action.block
            and fresh.action.name == self.frame.rows[position].action.name
            and fresh.action.block.action_count == block.action_count
            and fresh.action.block.expanded == block.expanded
            and self.uia.CompareElements(button, self.buttons[position])
        )
        return partial(toggle.Toggle)

    def prepare_travel(self, ordinal: int | None) -> Callable[[], None]:
        """Use the projected ordinal only as a hint. Read the actual margin afterward."""
        if ordinal is None:
            self._guard()
            return partial(self.scroll.SetScrollPercent, NO_SCROLL_PERCENT, _BOTTOM_PERCENT)

        provider = self._pattern(self.canvas, "ItemContainer")
        current = None
        seen = set()
        until = monotonic() + _LOOKUP_S
        _require(provider and 1 <= ordinal <= _MAX_LOOKUP)

        for _ in range(ordinal):
            _require(monotonic() < until)
            current = provider.FindItemByProperty(current, 0, self.variant())
            _require(current)
            rid = tuple(current.GetRuntimeId())
            _require(rid not in seen)
            seen.add(rid)

        virtual = self._pattern(current, "VirtualizedItem")
        self._guard()
        _require(virtual and self.frame.focus == 0)
        return partial(virtual.Realize)

    def prepare_top(self) -> Callable[[], None]:
        """Seek the start of the verified canvas for earlier rows."""
        self._guard()
        return partial(self.scroll.SetScrollPercent, NO_SCROLL_PERCENT, 0.0)

    def prepare_focus_canvas(self) -> Callable[[], None]:
        """Restore canvas focus from a verified toggle."""
        self._guard()
        _require(self._property(self.canvas, "IsKeyboardFocusable") is True)
        return partial(self.canvas.SetFocus)

    def run(self, request: CanvasRequest) -> CanvasOutcome:
        """Keep local row failures distinct from a changed window identity."""
        return read(self, request)
