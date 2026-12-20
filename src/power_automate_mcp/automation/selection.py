"""Verify logical margins, owned navigation dialogs and exact canvas selections."""

from collections.abc import Callable
from contextlib import suppress
from hashlib import sha256
from importlib import import_module
from time import sleep
from typing import Any, Final

from ..designer import WORKSPACE as LABEL
from ..designer import CanvasControl
from ..designer import Control as C
from ..explore import Expand, Result, Select
from .canvas import delimit
from .panels import Panels, Refused, dispatch, require, wait
from .reading import Row
from .uia import elements

_INPUT_SETTLE_S: Final = 0.04
_MESSAGE_TIMEOUT_MS: Final = 400


def exact(actual: list[int], expected: list[int]) -> None:
    """Check membership independently of selection order."""
    require(
        sorted(actual) == sorted(expected) and len(set(actual)) == len(actual),
        "SELECTION_UNCONFIRMED",
    )


class Selection(Panels):
    """Prepare selection only after establishing the requested tab and boundaries."""

    def total(self) -> int:
        """Read the logical count independently of the projected row collection."""
        from .windows import _status_counts

        bar = self.one(C.STATUS_BAR, self.front())
        labels = [
            x.CurrentName or ""
            for x in elements(bar, self.lib.TreeScope_Descendants, self.uia.CreateTrueCondition())
        ]
        _, count, _ = _status_counts(labels)

        if count is None:
            raise Refused("COUNT_UNKNOWN")

        return count

    def _owned(self, title: str = "goto") -> Any:
        handle = self.gui.GetForegroundWindow()

        if handle == self.hwnd:
            return None

        require(self.gui.GetWindow(handle, self.window.con.GW_OWNER) == self.hwnd, "FOCUS_CHANGED")
        dialog = self.uia.ElementFromHandle(handle)
        require(
            dialog.CurrentProcessId == self.pid
            and dialog.CurrentAutomationId == C.DIALOG_WINDOW
            and dialog.CurrentName == LABEL[title],
            "UNEXPECTED_DIALOG",
        )

        return dialog

    def _dialog_button(self, handle: int, key: str) -> Any:
        dialog = self._owned()
        require(dialog and dialog.CurrentNativeWindowHandle == handle)
        buttons = [x for x in self.by_id(C.BUTTON, dialog) if x.CurrentName == LABEL[key]]
        require(len(buttons) == 1 and buttons[0].CurrentIsEnabled, "POSITION_UNAVAILABLE")

        return self._pattern(buttons[0], "Invoke").Invoke

    def goto(self, n: int) -> Result:
        """Use Go to line only in the active tab and verify the resulting selected row."""
        require(n <= self.total(), "POSITION_UNAVAILABLE")
        self._locate()
        try:
            node = self.node(n)

        except Refused as problem:
            if str(problem) != "POSITION_UNAVAILABLE":
                raise

            self._go_to_line(n)

        else:
            self.front()
            self._selected()
            dispatch(self._pattern(node, "SelectionItem").Select)

        self.front()
        self._locate()
        selected = self.selected()
        exact(selected, [n])
        node = self.node(n)

        return Result(
            status="located",
            subflow=self.name,
            position=n,
            selected=selected,
            focused=bool(node.CurrentHasKeyboardFocus),
        )

    def _go_to_line(self, n: int) -> None:
        item = self.menu(LABEL["edit"], LABEL["goto"])
        invoke = self._pattern(item, "Invoke").Invoke
        self._selected()
        self.front()
        dispatch(invoke)
        dialog = wait(self._owned)
        handle = dialog.CurrentNativeWindowHandle

        try:
            edit = self.one(C.VALUE_TEXT, dialog)
            value = self._pattern(edit, "Value")
            dispatch(lambda: value.SetValue(str(n)))
            edit = self.one(C.VALUE_TEXT, self._owned())
            require(self._pattern(edit, "Value").CurrentValue == str(n))
            confirm = self._dialog_button(handle, "ok")
            self._selected()
            dispatch(confirm)
            wait(
                lambda: (
                    self.gui.GetForegroundWindow() == self.hwnd
                    and not self.gui.IsWindowVisible(handle)
                )
            )

        finally:
            if self.gui.IsWindowVisible(handle):
                with suppress(Exception):
                    self._dialog_button(handle, "cancel")()

    def nodes(self) -> list[Any]:
        """Read fresh direct list items from the active canvas."""
        return self.find(
            self.canvas, "ControlType", self.lib.UIA_ListItemControlTypeId, direct=True
        )

    def node(self, n: int) -> Any:
        """Resolve a visible logical margin without interpreting action titles."""
        matches = []

        for x in self.nodes():
            fields, _ = self._parts(x)
            margin = fields.get(CanvasControl.MARGIN)

            if margin and margin.CurrentName == str(n) and not x.CurrentIsOffscreen:
                matches.append(x)

        require(len(matches) == 1, "POSITION_UNAVAILABLE")

        return matches[0]

    def _reveal(self, n: int) -> Any:
        frame = self.observe()

        if n not in frame.rows or not frame.rows[n].visible:
            self.goto(n)

        return self.node(n)

    def expand(self, r: Expand) -> Result:
        """Operate on the structural toggle even without a block counter."""

        def state() -> tuple[bool, Any]:
            self.front()
            self._locate()
            node = self.node(r.position)
            fields, _ = self._parts(node)
            button = fields.get(CanvasControl.TOGGLE)
            require(
                button
                and button.CurrentProcessId == self.pid
                and button.CurrentIsEnabled
                and not button.CurrentIsOffscreen,
                "NOT_EXPANDABLE",
            )
            toggle = self._pattern(button, "Toggle")
            value = toggle.CurrentToggleState
            require(value in (self.lib.ToggleState_Off, self.lib.ToggleState_On))

            return value == self.lib.ToggleState_On, toggle

        self._reveal(r.position)
        before, toggle = state()

        if before != r.expanded:
            dispatch(toggle.Toggle)
            wait(lambda: state()[0] == r.expanded, "EXPANSION_UNCONFIRMED")

        return Result(
            status="confirmed",
            subflow=self.name,
            position=r.position,
            previous=before,
            expanded=r.expanded,
            changed=before != r.expanded,
        )

    def selected_nodes(self) -> list[Any]:
        """Read the actual selection from the list provider."""
        self._selected()
        current = self._pattern(self.canvas, "Selection").GetCurrentSelection()

        return [current.GetElement(i) for i in range(current.Length)]

    def selected(self) -> list[int]:
        """Verify each selected margin, refusing incomplete virtualization evidence."""
        snapshot = self.selected_nodes()
        ids = {tuple(x.GetRuntimeId()) for x in snapshot}
        require(len(ids) == len(snapshot))
        rows: dict[int, Row] = {}
        ordinals: list[int] = []
        uncertain = set()

        for item in snapshot:
            virtual = self._pattern(item, "VirtualizedItem")

            if virtual:
                self.front()
                self._selected()
                dispatch(virtual.Realize)

                def materialized(node: Any = item) -> bool:
                    return not self._pattern(node, "VirtualizedItem")

                wait(materialized, "SELECTION_UNCONFIRMED")

            row = self._row(item)
            require(
                row and row.ordinal and self._pattern(item, "SelectionItem").CurrentIsSelected,
                "SELECTION_UNCONFIRMED",
            )
            assert row and row.ordinal
            n = row.action.position
            require(n not in rows)
            rows[n] = row
            ordinals.append(row.ordinal)

            if not row.action.block:
                toggle = self._parts(item)[0].get(CanvasControl.TOGGLE)

                if toggle and (not row.visible or not toggle.CurrentIsOffscreen):
                    uncertain.add(n)

        require(ids == {tuple(x.GetRuntimeId()) for x in self.selected_nodes()})
        self.selection_rows = delimit(rows)
        self.uncertain_blocks = uncertain
        self.ordinals = ordinals

        return sorted(rows)

    def fingerprint(self) -> str:
        """Keep process-local evidence of the tab and selected occurrences private."""
        ids = [tuple(x.GetRuntimeId()) for x in self.selected_nodes()]
        structure = [
            (n, row.action.name, row.ordinal) for n, row in sorted(self.selection_rows.items())
        ]

        return sha256(repr((self.key, sorted(ids), structure)).encode()).hexdigest()

    def _focus_selection(self) -> Any:
        self.front()
        self._selected()
        focus = self.uia.GetFocusedElement()
        require(
            any(self.uia.CompareElements(focus, x) for x in self.selected_nodes()), "FOCUS_CHANGED"
        )

        return focus

    def modified(self, modifier: int, action: Callable[[], None]) -> None:
        """Refuse held keys and release only a modifier acquired here."""
        api = import_module("win32api")
        con = self.window.con
        self._focus_selection()
        keys = (con.VK_SHIFT, con.VK_CONTROL, con.VK_MENU, con.VK_LWIN, con.VK_RWIN)
        require(not any(api.GetAsyncKeyState(k) < 0 for k in keys), "INPUT_BUSY")

        try:
            api.keybd_event(modifier, 0, 0, 0)
            sleep(_INPUT_SETTLE_S)
            require(self.gui.GetForegroundWindow() == self.hwnd, "FOCUS_CHANGED")
            action()

        finally:
            api.keybd_event(modifier, 0, con.KEYEVENTF_KEYUP, 0)

    def _materialize(self, n: int, ordinal: int) -> None:
        frame = self.observe()

        if n in frame.rows and frame.rows[n].visible:
            return

        provider = self._pattern(self.canvas, "ItemContainer")
        require(provider, "POSITION_UNAVAILABLE")
        item = None

        for _ in range(ordinal):
            item = provider.FindItemByProperty(item, 0, self.variant())
            require(item, "POSITION_UNAVAILABLE")

        self._focus_selection()
        virtual = self._pattern(item, "VirtualizedItem")

        if virtual:
            dispatch(virtual.Realize)

        else:
            dispatch(self._pattern(item, "ScrollItem").ScrollIntoView)

        self._locate()
        require(self.uia.CompareElements(item, self.node(n)), "POSITION_UNAVAILABLE")

    def _additional(self, n: int) -> None:
        node = self.node(n)
        fields, _ = self._parts(node)
        title = fields.get(CanvasControl.TITLE) or fields.get(CanvasControl.FRIENDLY)
        if title and not title.CurrentIsOffscreen:
            rect = title.CurrentBoundingRectangle

        else:
            rect = node.CurrentBoundingRectangle
        canvas = self.canvas.CurrentBoundingRectangle
        top = max(rect.top, canvas.top)
        bottom = min(rect.bottom, canvas.bottom)
        require(top < bottom, "POSITION_UNAVAILABLE")
        point = ((rect.left + rect.right) // 2, (top + bottom) // 2)
        require(self.gui.WindowFromPoint(point) == self.hwnd)
        hit = self.uia.ElementFromPoint(self.lib.tagPOINT(*point))

        while hit and not self.uia.CompareElements(hit, node):
            require(
                hit.CurrentProcessId == self.pid
                and hit.CurrentControlType
                in (self.lib.UIA_TextControlTypeId, self.lib.UIA_PaneControlTypeId),
                "UNSAFE_POINT",
            )
            hit = self.uia.RawViewWalker.GetParentElement(hit)

        require(hit, "UNSAFE_POINT")
        x, y = self.gui.ScreenToClient(self.hwnd, point)
        api = import_module("win32api")
        con = self.window.con
        require(0 <= x <= 32767 and 0 <= y <= 32767)
        location = api.MAKELONG(x, y)

        require(tuple(self.node(n).GetRuntimeId()) == tuple(node.GetRuntimeId()))

        def click() -> None:
            require(
                self.gui.WindowFromPoint(point) == self.hwnd
                and self.gui.ScreenToClient(self.hwnd, point) == (x, y)
            )

            for msg, flags in ((con.WM_LBUTTONDOWN, con.MK_LBUTTON), (con.WM_LBUTTONUP, 0)):
                self.gui.SendMessageTimeout(
                    self.hwnd,
                    msg,
                    flags | con.MK_CONTROL,
                    location,
                    con.SMTO_ABORTIFHUNG,
                    _MESSAGE_TIMEOUT_MS,
                )

        self.modified(con.VK_CONTROL, click)

    def _anchor(self, n: int) -> None:
        node = self._reveal(n)
        self.front()
        self._selected()
        dispatch(self._pattern(node, "SelectionItem").Select)
        exact(self.selected(), [n])

        if not node.CurrentHasKeyboardFocus:
            node.SetFocus()

        self._focus_selection()

    def _plan(self, wanted: list[int], r: Select, recursive: bool) -> list[int]:
        if len(wanted) == 1:
            return wanted

        self._reveal(wanted[-1])
        frame = self.observe()

        if frame.size == self.total():
            self.hints = {n: n for n in wanted}
            return wanted

        self.hints = {}
        projected = []
        hidden_until = 0

        for n in wanted:
            if n < hidden_until:
                continue

            if n not in frame.rows or not frame.rows[n].visible:
                self._reveal(n)
                frame = self.observe()

            row = frame.rows[n]
            block = row.action.block

            if block and block.expanded is False and n < wanted[-1] and r.mode == "range":
                if recursive and block.end_position and block.end_position <= wanted[-1]:
                    hidden_until = block.end_position

                else:
                    self.expand(
                        Expand(
                            session_id=r.session_id, subflow=r.subflow, position=n, expanded=True
                        )
                    )
                    frame = self.observe()

            require(row.ordinal, "POSITION_UNAVAILABLE")
            self.hints[n] = row.ordinal or 0
            projected.append(n)

        return projected

    def choose(self, r: Select, *, recursive: bool = False) -> list[int]:
        """Verify exact membership after each independently dispatched selection."""
        self._locate()
        con = self.window.con
        total = self.total()

        if r.mode == "clear":
            for node in self.selected_nodes():
                self.front()
                self._selected()
                dispatch(self._pattern(node, "SelectionItem").RemoveFromSelection)

            exact(self.selected(), [])
            return []

        if r.mode == "all":
            require(total > 0, "EMPTY_SUBFLOW")
            self._anchor(1)
            dispatch(lambda: self.modified(con.VK_CONTROL, lambda: self.key_message(ord("A"))))
            return self.all_positions(total)

        if r.start and r.end:
            require(r.end <= total, "POSITION_UNAVAILABLE")
            wanted = list(range(r.start, r.end + 1))

        else:
            wanted = sorted(r.positions or [r.position or 0])
            require(wanted[-1] <= total, "POSITION_UNAVAILABLE")

        wanted = self._plan(wanted, r, recursive)
        self._anchor(wanted[0])

        for i, n in enumerate(wanted[1:], 1):
            if r.mode == "range":
                self.modified(con.VK_SHIFT, lambda: self.key_message(con.VK_DOWN))

            else:
                self._materialize(n, self.hints[n])
                self._additional(n)

            if r.mode == "positions":
                exact(self.selected(), wanted[: i + 1])

        exact(self.selected(), wanted)

        return wanted

    def all_positions(self, total: int) -> list[int]:
        """Prove projected selection and account for recursive collapsed blocks."""
        positions = self.selected()
        frame = self.observe()
        require(
            frame.size == len(positions)
            and positions
            and positions[0] == 1
            and positions[-1] == total,
            "SELECTION_UNCONFIRMED",
        )
        exact(self.ordinals, list(range(1, len(positions) + 1)))
        verify_recursive(positions, self.selection_rows)

        return positions


def verify_recursive(positions: list[int], rows: dict[int, Row], *, sparse: bool = False) -> None:
    """Permit internal gaps only for whole, independently delimited collapsed blocks."""
    for i, n in enumerate(positions):
        row = rows.get(n)
        require(row, "SELECTION_UNCONFIRMED")
        assert row
        block = row.action.block
        following = positions[i + 1] if i + 1 < len(positions) else None

        if block and block.expanded is not True:
            require(
                block.expanded is False
                and block.end_position is not None
                and following == block.end_position,
                "RECURSIVE_COPY_UNCONFIRMED",
            )

        elif following is not None and not sparse:
            require(following == n + 1, "SELECTION_UNCONFIRMED")
