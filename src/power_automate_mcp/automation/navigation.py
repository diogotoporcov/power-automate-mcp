"""Operate only on the verified Designer tab strip and its subflow popup."""

from collections.abc import Callable
from importlib import import_module
from time import monotonic, sleep
from typing import Any, Final

from ..designer import SUBFLOW_COUNT, SubflowControl
from ..subflows import Dropdown, Entry, Observation, Outcome, Tab, UnsafeView, navigate, reconcile
from .uia import NO_SCROLL_PERCENT, POPUP_CLASS, UiaError, child_windows, elements

_POPUP_TIMEOUT_S: Final = 0.7
_POPUP_POLL_INTERVAL_S: Final = 0.04
_MAX_SCROLL_PAGES: Final = 32
_MESSAGE_TIMEOUT_MS: Final = 200
_MAX_CLIENT_COORDINATE: Final = 32767  # Mouse messages encode signed 16-bit coordinates.


def _one(uia: Any, lib: Any, parent: Any, key: SubflowControl) -> Any:
    nodes = elements(
        parent,
        lib.TreeScope_Descendants,
        uia.CreatePropertyCondition(lib.UIA_AutomationIdPropertyId, key.value),
    )

    return nodes[0] if len(nodes) == 1 else None


def _pattern(node: Any, pattern_id: int, interface: Any) -> Any:
    try:
        unknown = node.GetCurrentPattern(pattern_id)

    except Exception as error:
        # Older providers can return UIA_E_NOTSUPPORTED instead of a null pointer.
        if getattr(error, "hresult", None) == UiaError.NOT_SUPPORTED:
            return None

        raise

    return unknown.QueryInterface(interface) if unknown else None


def tabs(uia: Any, lib: Any, root: Any) -> tuple[Any, list[Any], list[Tab]]:
    """Read selection separately from display names. Keep punctuation and whitespace."""
    strip = _one(uia, lib, root, SubflowControl.TAB_CONTROL)

    if not strip:
        return None, [], []

    nodes = elements(
        strip,
        lib.TreeScope_Children,
        uia.CreatePropertyCondition(lib.UIA_ControlTypePropertyId, lib.UIA_TabItemControlTypeId),
    )
    records = []

    for node in nodes:
        value = node.GetCurrentPropertyValue(lib.UIA_SelectionItemIsSelectedPropertyId)
        records.append(
            Tab(display=node.CurrentName or "", selected=value if type(value) is bool else None)
        )

    return strip, nodes, records


class NativeSurface:
    """Reacquire controls after each transition. Never use global mouse or keyboard input."""

    def __init__(
        self, uia: Any, library: Any, root: Callable[[], Any], hwnd: int, pid: int
    ) -> None:
        """Use the owning worker's COM interfaces and a live window identity guard."""
        self.uia = uia
        self.lib = library
        self.root = root
        self.hwnd = hwnd
        self.pid = pid
        self.gui = import_module("win32gui")
        self.con = import_module("win32con")
        self.expected_focus = self.gui.GetForegroundWindow()
        self.opened = False
        self.popup_id: list[int] | None = None
        self.preexisting = False
        self.toggle_attempted = False
        self.collapse_attempted = False
        self.open_failed = False

    def _popup(self) -> Any:
        root = self.root()
        windows = child_windows(self.uia, self.lib, root)
        popups = [w for w in windows if w.CurrentClassName == POPUP_CLASS]

        if not popups:
            return None

        if len(popups) > 1:
            raise UnsafeView("DESIGNER_BLOCKED")

        popup = popups[0]
        box = _one(self.uia, self.lib, popup, SubflowControl.LIST_VIEW)
        opening = self.opened and self.popup_id is None

        if not box:
            if opening:
                return None

            raise UnsafeView("DESIGNER_BLOCKED")

        if self.popup_id is not None and list(box.GetRuntimeId()) != self.popup_id:
            raise UnsafeView("VIEW_CHANGED")

        # Expand can bring the Designer forward. Accept that transition only when
        # our own list first materializes in a popup owned by the verified window.
        if (
            opening
            and self.expected_focus != self.hwnd
            and self.gui.GetForegroundWindow() == self.hwnd
        ):
            handle = popup.CurrentNativeWindowHandle

            if (
                not handle
                or popup.CurrentProcessId != self.pid
                or box.CurrentProcessId != self.pid
                or self.gui.GetWindow(handle, self.con.GW_OWNER) != self.hwnd
            ):
                raise UnsafeView("FOCUS_REQUIRED")

            self.expected_focus = self.hwnd

        return box

    def _guard(self, node: Any) -> None:
        self.root()

        if self.gui.GetForegroundWindow() != self.expected_focus:
            raise UnsafeView("FOCUS_REQUIRED")

        if not node or node.CurrentProcessId != self.pid or not node.CurrentIsEnabled:
            raise UnsafeView("CONTROL_UNAVAILABLE")

    def _toggle(self, expand: bool) -> None:
        button = _one(self.uia, self.lib, self.root(), SubflowControl.DROPDOWN_BUTTON)
        self._guard(button)

        if bool(self._popup()) == expand:
            raise UnsafeView("VIEW_CHANGED")

        pattern = _pattern(
            button,
            self.lib.UIA_ExpandCollapsePatternId,
            self.lib.IUIAutomationExpandCollapsePattern,
        )

        if pattern:
            if expand:
                pattern.Expand()

            else:
                pattern.Collapse()

            return

        toggle = _pattern(button, self.lib.UIA_TogglePatternId, self.lib.IUIAutomationTogglePattern)

        if toggle:
            expected = self.lib.ToggleState_Off if expand else self.lib.ToggleState_On

            if toggle.CurrentToggleState != expected:
                raise UnsafeView("VIEW_CHANGED")

            toggle.Toggle()

            return

        invoke = _pattern(button, self.lib.UIA_InvokePatternId, self.lib.IUIAutomationInvokePattern)

        if invoke:
            invoke.Invoke()

        else:
            self._click(button, button, 1)

    def _wait_popup(self, visible: bool) -> Any:
        deadline = monotonic() + _POPUP_TIMEOUT_S

        while True:
            popup = self._popup()

            if bool(popup) == visible or monotonic() >= deadline:
                return popup

            sleep(_POPUP_POLL_INTERVAL_S)

    def _rows(self, box: Any) -> list[tuple[Entry, Any]]:
        rows = []

        for item in elements(
            box,
            self.lib.TreeScope_Children,
            self.uia.CreatePropertyCondition(
                self.lib.UIA_ControlTypePropertyId, self.lib.UIA_ListItemControlTypeId
            ),
        ):
            text = _one(self.uia, self.lib, item, SubflowControl.NAME_TEXT)

            if text and text.CurrentName:
                rows.append(
                    (
                        Entry(name=text.CurrentName, display=item.CurrentName or text.CurrentName),
                        item,
                    )
                )

        return rows

    def _inventory(
        self, box: Any, count: int | None, find: str | None = None
    ) -> list[tuple[Entry, Any]]:
        rows = self._rows(box)

        if self.preexisting or count is None or len(rows) >= count:
            return rows

        scroll = _pattern(box, self.lib.UIA_ScrollPatternId, self.lib.IUIAutomationScrollPattern)

        if not scroll or not scroll.CurrentVerticallyScrollable:
            return rows

        # Only merge overlapping pages with a unique boundary. Never fill a gap by guessing.
        self._guard(box)
        scroll.SetScrollPercent(NO_SCROLL_PERCENT, 0.0)
        collected: list[tuple[Entry, Any]] = []
        previous = -1.0

        for _ in range(_MAX_SCROLL_PAGES):
            box = self._popup()

            if not box:
                raise UnsafeView("VIEW_CHANGED")

            scroll = _pattern(
                box, self.lib.UIA_ScrollPatternId, self.lib.IUIAutomationScrollPattern
            )
            page = self._rows(box)

            if not scroll or not page:
                break

            position = scroll.CurrentVerticalScrollPercent

            if find and any(item.name == find for item, _ in page):
                return page

            if not collected:
                if position != 0:
                    break

                collected = page

            else:
                overlaps = [
                    n
                    for n in range(1, min(len(page), len(collected)) + 1)
                    if [x for x, _ in collected[-n:]] == [x for x, _ in page[:n]]
                ]

                if len(overlaps) != 1:
                    break

                collected.extend(page[overlaps[0] :])

            if len(collected) >= count or position >= 100 or position <= previous:
                break

            previous = position
            self._guard(box)
            scroll.Scroll(self.lib.ScrollAmount_NoAmount, self.lib.ScrollAmount_SmallIncrement)

        return [] if find else collected

    def _snapshot(self, entries: list[Entry] | None, count: int | None) -> Observation:
        """Use None for an unavailable collection and an empty list for zero observed rows."""
        strip, nodes, records = tabs(self.uia, self.lib, self.root())
        complete = bool(strip)

        for node in nodes:
            size = node.GetCurrentPropertyValue(self.lib.UIA_SizeOfSetPropertyId)

            if (isinstance(size, int) and size > len(nodes)) or node.GetCurrentPropertyValue(
                self.lib.UIA_IsVirtualizedItemPatternAvailablePropertyId
            ) is True:
                complete = False

        selected = None

        if strip:
            selection = _pattern(
                strip, self.lib.UIA_SelectionPatternId, self.lib.IUIAutomationSelectionPattern
            )

            if selection:
                array = selection.GetCurrentSelection()

                if array:
                    selected = [array.GetElement(i).CurrentName for i in range(array.Length)]

        return Observation(
            entries=entries if entries is not None else [],
            expected_count=count,
            inventory_read_failed=entries is None,
            tabs=records,
            tabs_complete=complete,
            selection=selected,
        )

    def run(self, name: str | None) -> Outcome:
        """Avoid expansion for an already selected, undecorated exact tab."""
        if name and "," not in name:
            passive = reconcile(self._snapshot([], None), inventory_requested=False)

            if passive.current == name and not passive.diagnostics:
                return Outcome(
                    status="already_selected", view=passive, previous=name, changed=False
                )

        return navigate(self, name)

    def observe(self) -> Observation:
        """Try an existing popup first and check the independent total before claiming coverage."""
        button = _one(self.uia, self.lib, self.root(), SubflowControl.DROPDOWN_BUTTON)
        match = SUBFLOW_COUNT.fullmatch(button.CurrentName or "") if button else None
        count = int(match[1]) if match else None
        box = self._popup()

        if not self.toggle_attempted:
            self.preexisting = bool(box)
            self.toggle_attempted = True

            if not box:
                passive = _one(self.uia, self.lib, self.root(), SubflowControl.LIST_VIEW)

                if passive:
                    entries = [item for item, _ in self._rows(passive)]

                    if count == len(entries):
                        self.toggle_attempted = False

                        return self._snapshot(entries, count)

            if not box and button:
                try:
                    self._toggle(True)

                except UnsafeView as error:
                    if error.reason not in {"CONTROL_UNAVAILABLE", "FOCUS_REQUIRED"}:
                        raise

                    self.open_failed = True

                    return self._snapshot(None, count)

                self.opened = True
                box = self._wait_popup(True)

        if self.open_failed or not box:
            return self._snapshot(None, count)

        if self.popup_id is None:
            self.popup_id = list(box.GetRuntimeId())

        entries = [item for item, _ in self._inventory(box, count)]

        return self._snapshot(entries, count)

    def _click(self, item: Any, text: Any, count: int) -> None:
        # Selecting a dropdown row alone does not open a tab. Route both clicks directly
        # to the verified popup window so focus loss cannot redirect physical input.
        self._guard(text)

        if text.CurrentIsOffscreen or item.CurrentIsOffscreen:
            raise UnsafeView("CONTROL_UNAVAILABLE")

        rect = text.CurrentBoundingRectangle

        if rect.left >= rect.right or rect.top >= rect.bottom:
            raise UnsafeView("CONTROL_UNAVAILABLE")

        point = ((rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2)
        handle = self.gui.WindowFromPoint(point)
        proc = import_module("win32process")
        api = import_module("win32api")

        expected = text.CurrentName

        for _ in range(count):
            hit = self.uia.ElementFromPoint(self.lib.tagPOINT(*point))
            self._guard(item)

            if (
                self.gui.GetForegroundWindow() != self.hwnd
                or not handle
                or self.gui.WindowFromPoint(point) != handle
                or proc.GetWindowThreadProcessId(handle)[1] != self.pid
                or self.gui.GetAncestor(handle, self.con.GA_ROOTOWNER) != self.hwnd
                or not self.gui.IsWindowEnabled(handle)
                or not self.gui.IsWindowVisible(handle)
                or text.CurrentName != expected
                or not self.uia.CompareElements(hit, text)
            ):
                raise UnsafeView("FOCUS_REQUIRED")

            x, y = self.gui.ScreenToClient(handle, point)

            if not (0 <= x <= _MAX_CLIENT_COORDINATE and 0 <= y <= _MAX_CLIENT_COORDINATE):
                raise UnsafeView("CONTROL_UNAVAILABLE")

            location = api.MAKELONG(x, y)
            self.gui.SendMessageTimeout(
                handle,
                self.con.WM_LBUTTONDOWN,
                self.con.MK_LBUTTON,
                location,
                self.con.SMTO_ABORTIFHUNG,
                _MESSAGE_TIMEOUT_MS,
            )
            self.gui.SendMessageTimeout(
                handle,
                self.con.WM_LBUTTONUP,
                0,
                location,
                self.con.SMTO_ABORTIFHUNG,
                _MESSAGE_TIMEOUT_MS,
            )

    def activate(self, name: str, before: Observation) -> None:
        """Select a verified tab or open a uniquely matched dropdown row."""
        if self.preexisting:
            raise UnsafeView("DROPDOWN_ALREADY_OPEN")

        if self.observe() != before:
            raise UnsafeView("VIEW_CHANGED")

        target = next(item for item in reconcile(before).items if item.name == name)

        if target.tab_index is not None:
            if self.restore() not in {"unchanged", "restored"}:
                raise UnsafeView("CONTROL_UNAVAILABLE")

            _, nodes, observed = tabs(self.uia, self.lib, self.root())

            if observed != before.tabs:
                raise UnsafeView("VIEW_CHANGED")

            tab = nodes[target.tab_index]
            self._guard(tab)
            selection = _pattern(
                tab, self.lib.UIA_SelectionItemPatternId, self.lib.IUIAutomationSelectionItemPattern
            )

            if not selection:
                raise UnsafeView("CONTROL_UNAVAILABLE")

            self._guard(tab)
            selection.Select()

            return

        box = self._popup()

        if not box and not self.opened:
            self._toggle(True)
            self.opened = True
            box = self._wait_popup(True)

            if box:
                self.popup_id = list(box.GetRuntimeId())

        if not box:
            raise UnsafeView("VIEW_CHANGED")

        rows = self._inventory(box, before.expected_count, name)
        matches = [node for item, node in rows if item.name == name]

        if len(matches) != 1:
            raise UnsafeView("CONTROL_UNAVAILABLE")

        item = matches[0]

        if item.CurrentIsOffscreen:
            scroll_item = _pattern(
                item, self.lib.UIA_ScrollItemPatternId, self.lib.IUIAutomationScrollItemPattern
            )

            if scroll_item:
                self._guard(item)
                scroll_item.ScrollIntoView()
                box = self._popup()

                if not box:
                    raise UnsafeView("VIEW_CHANGED")

                visible = [node for entry, node in self._rows(box) if entry.name == name]

                if len(visible) != 1:
                    raise UnsafeView("CONTROL_UNAVAILABLE")

                item = visible[0]

        label = _one(self.uia, self.lib, item, SubflowControl.NAME_TEXT)

        if not label or label.CurrentName != name:
            raise UnsafeView("VIEW_CHANGED")

        if self.readback(before) != before:
            raise UnsafeView("VIEW_CHANGED")

        self._guard(item)
        invoke = _pattern(item, self.lib.UIA_InvokePatternId, self.lib.IUIAutomationInvokePattern)

        if invoke:
            self._guard(item)
            invoke.Invoke()

        else:
            self._click(item, label, 2)

    def readback(self, before: Observation) -> Observation:
        """Reacquire selection without reopening a popup dismissed by activation."""
        return self._snapshot(before.entries, before.expected_count)

    def restore(self) -> Dropdown:
        """Leave an operator-owned popup untouched and verify our own collapse."""
        if not self.opened:
            return "unchanged"

        if self.popup_id is None:
            return "unknown"

        try:
            if self._popup():
                if self.collapse_attempted:
                    return "unknown"

                self.collapse_attempted = True
                self._toggle(False)

                if self._wait_popup(False):
                    return "open"

            return "restored"

        except Exception:
            return "unknown"
