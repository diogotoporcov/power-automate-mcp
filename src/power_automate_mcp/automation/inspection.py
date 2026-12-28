"""Inspect one owned pair of native flow-variable dialogs without editing."""

import re
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from hashlib import sha256
from time import monotonic
from typing import Any, Final, Literal

from .. import deadlines
from .. import debugging as api
from ..designer import WORKSPACE as LABEL
from ..designer import Control as C
from .grids import Grid, Unavailable
from .panels import dispatch, require, wait
from .uia import POPUP_CLASS, child_windows
from .workspace import Workspace

Invoke = Callable[[], object]
_DIALOG_TIMEOUT_S: Final[float] = 8.0  # Editable table viewers can initialize after the panel wait.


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
    breadcrumb: str = ""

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
            ),
            timeout_s=_DIALOG_TIMEOUT_S,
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
        name = self.breadcrumb or self.job.variable.name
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

    def _menu_ready(self, edit_id: C) -> bool:
        windows = self._windows()

        if not windows:
            return False

        (popup,) = windows.values()
        require(popup.CurrentClassName == POPUP_CLASS)

        return bool(self.ui.by_id(edit_id, popup))

    def read(self, access: Callable[[], Any]) -> api.Content:
        """Dispatch each transition once and verify cleanup even after cancellation."""
        ui = self.ui
        argument = self.job.group != "flow"
        edit_id = C.ARGUMENT_EDIT if argument else C.VARIABLE_EDIT
        cancel_id = C.ARGUMENT_CANCEL if argument else C.VARIABLE_CANCEL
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
            wait(lambda: self._menu_ready(edit_id))
            (popup,) = self._windows().values()
            require(popup.CurrentClassName == POPUP_CLASS)
            edit = self._action(popup, edit_id)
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
            cancel = self._action(editor, cancel_id)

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
        kinds = {
            h.CurrentHelpText
            for h in self._title(viewer)
            if h.CurrentHelpText != self.job.variable.name
        }
        grid_types = {
            LABEL[k]
            for k in (
                "viewer_table",
                "viewer_row",
                "viewer_object",
                "viewer_file",
                "viewer_folder",
                "viewer_binary",
                "viewer_list_object",
                "viewer_list_matrix",
                "viewer_list_matrix_general",
                "viewer_list_matrix_number",
                "viewer_list_general",
                "viewer_list_number",
                "viewer_list_boolean",
            )
        }

        if (
            kinds & grid_types
            or LABEL["viewer_list_text"] in kinds
            and (
                self.job.operation == "info"
                or (self.paused and not ui.by_id(C.VIEWER_LIST, viewer))
            )
        ):
            return self._navigate(editor, viewer, toggle)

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

        require(self.job.metadata and not self.job.path)

        if self.job.operation == "info":
            guard()
            return api.Structure.model_validate(
                {
                    "type": {
                        C.VIEWER_TEXT: "text_info",
                        C.VIEWER_NUMBER: "number_info",
                        C.NUMERIC_INPUT: "number_info",
                        C.VIEWER_DATE: "datetime_info",
                        C.VIEWER_BOOLEAN: "boolean_info",
                    }[key]
                }
            )

        if key == C.VIEWER_BOOLEAN and field.CurrentClassName == "ComboBox":
            require(self.paused)
            return self._selected(field, guard)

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

    def _selected(self, field: Any, guard: Callable[[], None]) -> api.BooleanValue:
        """Observe the selected pair without expanding or changing the combo box."""
        ui = self.ui
        selection = ui._pattern(field, "Selection")

        def sample() -> tuple[Any, str]:
            guard()
            choices = selection.GetCurrentSelection()
            require(choices.Length == 1)
            item = choices.GetElement(0)
            state = ui._pattern(item, "SelectionItem")
            require(
                item.CurrentClassName == "ListBoxItem"
                and state.CurrentIsSelected
                and ui.uia.CompareElements(state.CurrentSelectionContainer, field)
            )

            return item, item.CurrentName

        item, text = sample()
        current, again = sample()
        require(ui.uia.CompareElements(item, current) and text == again)
        guard()
        flags = {
            f"[{label}, {label}]": value
            for label, value in ((LABEL["viewer_true"], True), (LABEL["viewer_false"], False))
        }

        return api.BooleanValue(type="boolean", value=flags[text], complete=True)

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

    def _grid(self, field: Any, editor: Any, viewer: Any, pinned: Any) -> Grid:
        ui = self.ui
        resolve = self._sensitivity(editor, pinned)
        provider = ui._pattern(field, "Grid")
        sensitivity = ui._pattern(pinned, "Toggle")

        def check() -> None:
            self._budget()
            toggle = resolve()
            require(
                ui.gui.GetForegroundWindow() == viewer.CurrentNativeWindowHandle
                and not toggle.CurrentIsOffscreen
                and sensitivity.CurrentToggleState == ui.lib.ToggleState_Off
            )

        return Grid(
            ui,
            field,
            provider,
            provider.CurrentRowCount,
            provider.CurrentColumnCount,
            check,
            self.paused and field.CurrentAutomationId == C.VIEWER_EDIT_GRID,
        )

    def _page(
        self, field: Any, guard: Callable[[], None], editor: Any, viewer: Any, pinned: Any
    ) -> api.ListPage:
        guard()
        grid = self._grid(field, editor, viewer, pinned)
        job = self.job
        require(
            grid.width == (1 if grid.editable else 2)
            and not job.columns
            and job.operation in (None, "page", "head", "tail")
        )
        start, stop = job.span(grid.height)

        if job.path and not self.breadcrumb:
            require(len(job.path) == 1 and isinstance(job.path[0], int) and job.metadata)
            start = int(job.path[0])
            stop = start + 1

        require(start <= stop <= grid.height)

        def sample() -> tuple[list[str], dict[int, bytes]]:
            items = []
            clipped = {}

            for index in range(start, stop):
                item = grid.read(index, grid.width - 1)
                if len(item) > api.MAX_PREVIEW:
                    # Compare omitted suffixes without retaining the entire long page.
                    clipped[index] = sha256(item.encode()).digest()

                items.append(item[: api.MAX_PREVIEW])

            guard()
            grid.stable()
            return items, clipped

        items, clipped = sample()
        require((items, clipped) == sample())

        return api.ListPage(
            type="list",
            total=grid.height,
            items=items,
            offset=start,
            complete=False,
            clipped=list(clipped),
            truncated=bool(clipped),
            has_more=stop < grid.height,
            next_offset=stop if stop < grid.height else None,
        )

    def _navigate(self, editor: Any, viewer: Any, toggle: Any) -> api.Content:
        """Follow only the selected More buttons inside the original modal."""
        ui = self.ui
        job = self.job
        path = job.path or []

        for depth in range(len(path) + 1):
            self._authorize(editor, toggle, viewer)
            title = self.breadcrumb or job.variable.name
            kinds = {h.CurrentHelpText for h in self._title(viewer) if h.CurrentHelpText != title}
            (field,) = ui.find(viewer, "ClassName", "DataGrid", direct=True)
            require(not field.CurrentIsPassword and not field.CurrentIsOffscreen)
            grid = self._grid(field, editor, viewer, toggle)
            segment = path[depth] if depth < len(path) else None

            if kinds & {LABEL["viewer_row"], LABEL["viewer_table"]}:
                record = LABEL["viewer_row"] in kinds
                require(
                    segment is None
                    and (
                        grid.editable
                        or field.CurrentAutomationId == (C.VIEWER_ROW if record else "")
                    )
                )
                result: api.Content = grid.table(job, record)

            elif LABEL["viewer_binary"] in kinds:
                require(job.metadata and segment is None and grid.height == 1 and grid.width == 2)
                require(grid.read(0, 0) == "." + title)
                size = re.fullmatch(r"Byte \[(\d{1,19})\]", grid.read(0, 1))
                result = api.Structure(type="binary", byte_count=int(size[1]) if size else None)

            elif field.CurrentAutomationId == C.VIEWER_LIST or (grid.editable and grid.width == 1):
                nested = bool(
                    kinds
                    & {
                        LABEL["viewer_list_object"],
                        LABEL["viewer_list_matrix"],
                        LABEL["viewer_list_matrix_general"],
                        LABEL["viewer_list_matrix_number"],
                    }
                )
                mixed = LABEL["viewer_list_general"] in kinds
                require(
                    grid.width == (1 if grid.editable else 2)
                    and (
                        nested
                        or mixed
                        or kinds
                        & {
                            LABEL["viewer_list_number"],
                            LABEL["viewer_list_text"],
                            LABEL["viewer_list_boolean"],
                        }
                    )
                )

                if segment is not None and (nested or mixed or self.breadcrumb):
                    if not isinstance(segment, int) or segment >= grid.height:
                        raise Unavailable("index")

                    if nested or (
                        mixed and ui.by_id(C.VIEWER_MORE, grid.cell(segment, grid.width - 1))
                    ):
                        self._more(grid, segment, editor, viewer, toggle, f"{title}[{segment}]")
                        continue

                    require(depth + 1 == len(path) and job.metadata and job.operation is None)
                    result = self._display(grid.read(segment, grid.width - 1))

                elif (
                    job.operation == "info"
                    or nested
                    or mixed
                    or (self.breadcrumb and job.metadata and isinstance(path[-1], int))
                ):
                    require(segment is None and job.metadata)
                    result = api.Structure(type="list_info", total=grid.height)

                else:
                    return self._page(
                        field,
                        partial(self._confirm_grid, editor, viewer, toggle, field),
                        editor,
                        viewer,
                        toggle,
                    )

            else:
                projection = self._properties(grid, kinds, segment, depth)

                if isinstance(projection, tuple):
                    index, suffix = projection
                    self._more(grid, index, editor, viewer, toggle, title + suffix)
                    continue

                result = projection

            grid.stable()
            self._confirm_grid(editor, viewer, toggle, field)
            return result

        raise Unavailable("unsupported")

    def _properties(
        self, grid: Grid, kinds: set[str], segment: api.Segment | None, depth: int
    ) -> api.Structure | api.Property | tuple[int, str]:
        """Resolve only property names until a terminal value or a More button is found."""
        job = self.job
        result: api.Structure | api.Property
        kind: Literal["file", "folder", "object"]

        if LABEL["viewer_file"] in kinds:
            kind = "file"

        elif LABEL["viewer_folder"] in kinds:
            kind = "folder"

        else:
            require(LABEL["viewer_object"] in kinds)
            kind = "object"

        header = LABEL["viewer_name" if kind == "object" else "viewer_property"]
        require(grid.width == 2 and grid.headers(0) == [header, LABEL["viewer_value"]])

        if segment is None:
            require(job.operation in (None, "info", "page", "head", "tail") and not job.columns)
            start, stop = job.key_span(grid.height)

            if start > stop:
                raise Unavailable("index")

            keys = [grid.read(i, 0, key=True) for i in range(start, stop)]
            result = api.Structure(
                type=kind,
                keys=keys,
                total=grid.height,
                offset=start,
                truncated=job.metadata and stop < grid.height,
                has_more=stop < grid.height,
                next_offset=stop if stop < grid.height else None,
            )

        else:
            require(isinstance(segment, str))
            index = self._key(grid, str(segment))
            cell = grid.cell(index, grid.width - 1)

            if self.ui.by_id(C.VIEWER_MORE, cell):
                suffix = f"['{segment}']" if kind == "object" else str(segment)
                return index, suffix

            require(depth + 1 == len(job.path or []) and job.metadata and job.operation is None)
            result = self._display(grid.read(index, 1))
            require(grid.read(index, 0, key=True) == segment)

        return result

    def _more(
        self, grid: Grid, index: int, editor: Any, viewer: Any, toggle: Any, target: str
    ) -> None:
        self._confirm_grid(editor, viewer, toggle, grid.field)
        cell = grid.cell(index, grid.width - 1)
        action = self._action(cell, C.VIEWER_MORE)()
        grid.validate(cell, index, grid.width - 1)
        grid.stable()
        dispatch(action)
        self.breadcrumb = target
        wait(
            lambda: any(
                h.CurrentHelpText == target
                for h in self.ui.find(viewer, "ClassName", "TextBlock", direct=True)
            )
        )

    @staticmethod
    def _display(text: str) -> api.Property:
        return api.Property(
            type="display", value=text[: api.MAX_PREVIEW], truncated=len(text) > api.MAX_PREVIEW
        )

    def _confirm_grid(self, editor: Any, viewer: Any, toggle: Any, field: Any) -> None:
        self._authorize(editor, toggle, viewer)
        (current,) = self.ui.find(viewer, "ClassName", "DataGrid", direct=True)
        require(self.ui.uia.CompareElements(field, current))

    @staticmethod
    def _key(grid: Grid, key: str) -> int:
        for index in range(min(grid.height, api.MAX_HEADERS)):
            if grid.read(index, 0, key=True) == key:
                return index

        raise Unavailable("property" if grid.height <= api.MAX_HEADERS else "budget")
