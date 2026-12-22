"""Inspect one owned pair of native flow-variable dialogs without editing."""

from collections.abc import Callable
from dataclasses import dataclass
from time import monotonic
from typing import Any

from .. import deadlines
from .. import debugging as api
from ..designer import WORKSPACE as LABEL
from ..designer import Control as C
from .panels import dispatch, require, wait
from .uia import POPUP_CLASS, child_windows
from .workspace import Workspace

Invoke = Callable[[], object]


class Pending(Exception):
    """The operation cannot confirm restoration of the original window."""


@dataclass
class Viewer:
    """Track only windows opened during this request on the worker thread."""

    ui: Workspace
    node: Any
    job: api.Inspection
    document: Callable[[], Any]
    confirm: Callable[[Any], None]
    check: Callable[[], None]
    deadline: float
    paused: bool = False

    def _budget(self) -> None:
        self.check()
        require(monotonic() < self.deadline and not deadlines.expired())

    def _windows(self) -> dict[int, Any]:
        ui = self.ui
        owned: set[int] = set()

        def collect(hwnd: int, _: object) -> bool:
            if (
                ui.gui.IsWindowVisible(hwnd)
                and ui.gui.GetWindow(hwnd, ui.window.con.GW_OWNER) == ui.hwnd
            ):
                owned.add(hwnd)

            return True

        children = child_windows(ui.uia, ui.lib, self.document())
        ui.gui.EnumWindows(collect, None)
        windows = {w.CurrentNativeWindowHandle: w for w in children}
        require(owned == windows.keys() and len(children) == len(owned))
        require(all(w.CurrentProcessId == ui.pid for w in children))

        # Account for every native owner before excluding a passive hover tip.
        return {
            handle: child
            for handle, child in windows.items()
            if not ui.window.passive_tooltip(ui.uia, ui.lib, child, ui.pid)
        }

    def _stack(self, *dialogs: Any) -> None:
        ui = self.ui
        windows = self._windows()
        front = dialogs[-1].CurrentNativeWindowHandle if dialogs else ui.hwnd
        require(len(windows) == len(dialogs))
        require(ui.gui.GetForegroundWindow() == front and ui.gui.IsWindowEnabled(front))
        require(bool(ui.gui.IsWindowEnabled(ui.hwnd)) == (not dialogs))

        for dialog in dialogs:
            handle = dialog.CurrentNativeWindowHandle
            require(
                ui.uia.CompareElements(dialog, windows[handle])
                and dialog.CurrentAutomationId == C.DIALOG_WINDOW
                and ui._pattern(dialog, "Window").CurrentIsModal
                and bool(ui.gui.IsWindowEnabled(handle)) == (front == handle)
            )

    def _action(self, parent: Any, control: C) -> Callable[[], Invoke]:
        """Pin the command in its owner and renew Invoke at the dispatch boundary."""
        ui = self.ui
        button = ui.one(control, parent)

        def resolve() -> Invoke:
            method: Invoke = ui._pattern(button, "Invoke").Invoke
            require(callable(method))
            require(ui.uia.CompareElements(button, ui.one(control, parent)))
            require(
                button.CurrentProcessId == ui.pid
                and button.CurrentAutomationId == control
                and button.CurrentIsEnabled
                and not button.CurrentIsOffscreen
            )

            return method

        resolve()

        return resolve

    def _opened(self, *parents: Any) -> Any:
        ui = self.ui
        previous = parents[-1].CurrentNativeWindowHandle if parents else ui.hwnd
        wait(
            lambda: (
                ui.gui.GetForegroundWindow() != previous and not ui.gui.IsWindowEnabled(previous)
            )
        )
        dialog = ui.uia.ElementFromHandle(ui.gui.GetForegroundWindow())
        self._stack(*parents, dialog)

        return dialog

    def _editor(self, editor: Any) -> None:
        ui = self.ui
        field = ui.one(C.VARIABLE_NAME, editor)
        require(not field.CurrentIsPassword and not field.CurrentIsOffscreen)
        require(ui._pattern(field, "Value").CurrentValue == self.job.variable.name)

    def _title(self, viewer: Any) -> list[Any]:
        headers = self.ui.find(viewer, "ClassName", "TextBlock", direct=True)
        name = self.job.variable.name
        require(all(not h.CurrentIsPassword for h in headers))
        require(sum(h.CurrentHelpText == name and h.CurrentName == name for h in headers) == 1)

        return headers

    def _authorize(self, editor: Any, toggle: Any, *viewer: Any) -> None:
        ui = self.ui
        self._budget()
        self.confirm(self.document())
        self._stack(editor, *viewer)
        self._editor(editor)

        if viewer:
            self._title(viewer[0])

        require(
            ui.uia.CompareElements(toggle, ui.one(C.VARIABLE_SENSITIVITY, editor))
            and not toggle.CurrentIsOffscreen
            and ui._pattern(toggle, "Toggle").CurrentToggleState == ui.lib.ToggleState_Off
        )
        self._budget()

    def _close(self, resolve: Callable[[], Invoke], *dialogs: Any) -> None:
        ui = self.ui
        dialog = dialogs[-1]
        handle = dialog.CurrentNativeWindowHandle
        self._editor(dialogs[0])

        if len(dialogs) == 2:
            self._title(dialog)

        self._stack(*dialogs)
        action = resolve()
        require(ui.gui.GetForegroundWindow() == handle)
        dispatch(action)
        wait(lambda: not ui.gui.IsWindow(handle))
        wait(
            lambda: (
                ui.gui.GetForegroundWindow()
                == (dialogs[0].CurrentNativeWindowHandle if len(dialogs) == 2 else ui.hwnd)
            )
        )
        self._stack(*dialogs[:-1])

    def read(self, access: Callable[[], Any]) -> api.Content:
        """Dispatch each transition once and verify cleanup even after cancellation."""
        ui = self.ui
        menu = self._action(self.node, C.VARIABLE_MORE_ACTIONS_CONTEXT_MENU_BUTTON)
        self.confirm(self.document())
        access()
        self._stack()
        open_menu = menu()
        require(ui.gui.GetForegroundWindow() == ui.hwnd)
        self._budget()
        restored = False

        try:
            dispatch(open_menu)
            wait(lambda: ui.by_id(C.VARIABLE_EDIT, self.document()))
            (popup,) = self._windows().values()
            require(popup.CurrentClassName == POPUP_CLASS)
            edit = self._action(popup, C.VARIABLE_EDIT)
            self.confirm(self.document())
            (current,) = self._windows().values()
            require(
                ui.uia.CompareElements(popup, current) and current.CurrentClassName == POPUP_CLASS
            )
            open_editor = edit()
            require(ui.gui.GetForegroundWindow() == ui.hwnd)
            self._budget()
            dispatch(open_editor)
            editor = self._opened()
            self._editor(editor)
            cancel = self._action(editor, C.VARIABLE_CANCEL)

            try:
                view = self._action(editor, C.VARIABLE_VIEW)
                toggle = ui.one(C.VARIABLE_SENSITIVITY, editor)
                self._authorize(editor, toggle)
                self._stack(editor)
                open_viewer = view()
                require(ui.gui.GetForegroundWindow() == editor.CurrentNativeWindowHandle)
                self._budget()
                dispatch(open_viewer)
                viewer = self._opened(editor)
                self._title(viewer)
                close = self._action(viewer, C.VIEWER_CLOSE)

                try:
                    content = self._content(editor, viewer, toggle)

                finally:
                    self._close(close, editor, viewer)

                # Cancel can erase evidence of a sensitivity change in the editor.
                self._authorize(editor, toggle)

                return content

            finally:
                self._close(cancel, editor)
                restored = True

        except Exception as error:
            if not restored:
                raise Pending from error

            raise

    def _content(self, editor: Any, viewer: Any, toggle: Any) -> api.Content:
        ui = self.ui
        keys = (
            C.VIEWER_TEXT,
            C.VIEWER_BOOLEAN,
            C.VIEWER_NUMBER,
            C.VIEWER_DATE,
            C.VIEWER_LIST,
            C.NUMERIC_INPUT,
        )
        ((key, owner),) = [(k, f) for k in keys for f in ui.by_id(k, viewer)]

        if key == C.NUMERIC_INPUT:
            require(self.paused and owner.CurrentClassName == "NumericUpDown")
            field = ui.one(C.NUMERIC_TEXT, owner)

        else:
            field = owner

        def guard() -> None:
            self._authorize(editor, toggle, viewer)
            require(ui.uia.CompareElements(owner, ui.one(key, viewer)))

            if key == C.NUMERIC_INPUT:
                require(ui.uia.CompareElements(field, ui.one(C.NUMERIC_TEXT, owner)))

            if key in (C.VIEWER_LIST, C.VIEWER_TEXT):
                label = LABEL["viewer_text" if key == C.VIEWER_TEXT else "viewer_list_text"]
                require(any(h.CurrentHelpText == label for h in self._title(viewer)))

            require(not field.CurrentIsOffscreen and not field.CurrentIsPassword)

        if key == C.VIEWER_LIST:
            return self._page(field, guard, editor, viewer, toggle)

        require(self.job.offset is None and self.job.limit is None and self.job.path is None)
        require(field.CurrentClassName == "TextBox")
        value = ui._pattern(field, "Value")
        editable = self.paused and key in (C.NUMERIC_INPUT, C.VIEWER_TEXT, C.VIEWER_DATE)

        def readable() -> None:
            guard()
            require(bool(value.CurrentIsReadOnly) != editable)
            require(not field.CurrentIsPassword)

        readable()
        # Allow two UTF-16 units per code point plus a sentinel beyond the limit.
        document = ui._pattern(field, "Text").DocumentRange
        require(not field.CurrentIsPassword)
        text = document.GetText(2 * api.MAX_TEXT + 1)
        require(0 < len(text) <= api.MAX_TEXT)

        readable()
        require(value.CurrentValue == text)
        readable()

        if key == C.VIEWER_TEXT:
            return api.TextValue(type="text", value=text, complete=True)

        if key == C.VIEWER_BOOLEAN:
            flags = {LABEL["viewer_true"]: True, LABEL["viewer_false"]: False}

            return api.BooleanValue(type="boolean", value=flags[text], complete=True)

        if key == C.VIEWER_DATE:
            return api.DisplayValue(type="datetime", value=text, complete=False)

        require(key in (C.NUMERIC_INPUT, C.VIEWER_NUMBER))

        return api.DisplayValue(type="number", value=text, complete=False)

    def _sensitivity(self, editor: Any, toggle: Any) -> Callable[[], Any]:
        """Resolve the pinned editor control again for each cell, never its prior state."""
        ui = self.ui
        parent_of = ui.uia.RawViewWalker.GetParentElement
        parent = parent_of(toggle)

        direct = parent.CurrentClassName == "ScrollViewer"

        if direct:
            require(parent.CurrentProcessId == ui.pid)

        def resolve() -> Any:
            if direct:
                require(ui.uia.CompareElements(parent_of(parent), editor))
                (current,) = ui.find(
                    parent, "AutomationId", C.VARIABLE_SENSITIVITY.value, direct=True
                )

            else:
                current = ui.one(C.VARIABLE_SENSITIVITY, editor)

            require(ui.uia.CompareElements(current, toggle))

            return current

        return resolve

    def _page(
        self, field: Any, guard: Callable[[], None], editor: Any, viewer: Any, pinned: Any
    ) -> api.ListPage:
        guard()
        ui = self.ui
        resolve = self._sensitivity(editor, pinned)
        grid = ui._pattern(field, "Grid")
        total = grid.CurrentRowCount
        start = self.job.start
        require(grid.CurrentColumnCount == 2 and start <= total)
        require(not self.job.path or start < total)

        def validate(cell: Any, index: int, value: Any, toggle: Any) -> None:
            position = ui._pattern(cell, "GridItem")
            require(
                ui.gui.GetForegroundWindow() == viewer.CurrentNativeWindowHandle
                and not toggle.CurrentIsOffscreen
                and ui._pattern(toggle, "Toggle").CurrentToggleState == ui.lib.ToggleState_Off
            )

            require(
                grid.CurrentRowCount == total
                and grid.CurrentColumnCount == 2
                and cell.CurrentProcessId == ui.pid
                and cell.CurrentClassName == "DataGridCell"
                and cell.CurrentControlType == ui.lib.UIA_CustomControlTypeId
                and not ui._pattern(cell, "VirtualizedItem")
                and position.CurrentRow == index
                and position.CurrentColumn == 1
                and ui.uia.CompareElements(position.CurrentContainingGrid, field)
                and value.CurrentIsReadOnly
                and not cell.CurrentIsPassword
            )

        def sample() -> list[str]:
            items = []

            for index in range(start, min(total, start + self.job.count)):
                self._budget()
                cell = grid.GetItem(index, 1)
                value = ui._pattern(cell, "Value")
                toggle = resolve()
                validate(cell, index, value, toggle)
                item = value.CurrentValue
                validate(cell, index, value, toggle)

                # WPF may recycle cells between requests. Pin only this individual read.
                require(ui.uia.CompareElements(cell, grid.GetItem(index, 1)))
                validate(cell, index, value, toggle)
                self._budget()
                require(len(item) <= api.MAX_PREVIEW)
                items.append(item)

            guard()
            require(grid.CurrentRowCount == total and grid.CurrentColumnCount == 2)

            return items

        items = sample()
        require(items == sample())

        return api.ListPage(type="list", total=total, items=items, offset=start, complete=False)
