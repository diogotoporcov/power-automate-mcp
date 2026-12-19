"""Apply one verified Console command and reconcile its effect without replay."""

from collections.abc import Callable
from enum import StrEnum
from time import monotonic, sleep
from typing import Any, Final

from ..console import Blocked, Job, Operation, Row
from ..sessions import Scan, Window
from .console import Desktop, labels
from .library import Library, View, resolve
from .uia import POPUP_CLASS, child_windows
from .windows import _inspect


class Control(StrEnum):
    """Row, toolbar, menu and form identifiers, resolved within their owner."""

    EDIT = "EditFlowButton"
    RUN = "StartFlowButton"
    STOP = "StopFlowButton"
    EDIT_BAR = "EditFlowToolbarButton"
    RUN_BAR = "StartFlowToolbarSplitButton"
    STOP_BAR = "StopFlowToolbarButton"
    MENU = "OpenContextMenuToolbarButton"
    RENAME = "RenameFlowButtonContextMenu"
    COPY = "SaveAsFlowButtonContextMenu"
    TEMPLATE = "CreateTemplateFromFlowButtonContextMenu"
    BLANK = "CreateNewFlowDropDownButton"
    FROM_TEMPLATE = "CreateNewFlowFromTemplateDropDownButton"
    NEW_TEMPLATE = "CreateNewTemplateDropDownButton"
    HEADING = "DialogTitleHeading"
    NAME = "NewFlowNameTextBox"
    RENAME_NAME = "RenameFlowNameTextBox"
    TEMPLATE_NAME = "NewTemplateNameTextBox"
    COPY_NAME = "SaveAsFlowNameTextBox"
    OK = "OKNewFlowButton"
    SEQUENCE = "DesignerModeFlowDesignerCard"
    FLOWCHART = "DesignerModeFlowchartDesignerCard"
    FX = "PowerFxEnabledToggleButton"
    TEMPLATE_TYPE = "SaveAsTypeComboBox"


_DIRECT: Final = {
    Operation.EDIT: (Control.EDIT, Control.EDIT_BAR),
    Operation.RUN: (Control.RUN, Control.RUN_BAR),
    Operation.STOP: (Control.STOP, Control.STOP_BAR),
}
_MENU: Final = {
    Operation.RENAME: (Control.RENAME, "rename"),
    Operation.COPY: (Control.COPY, "copy"),
    Operation.TEMPLATE: (Control.TEMPLATE, "template_from_flow"),
}
_DIALOG_S: Final = 2.5
_SELECTION_S: Final = 1.0
_COPY_DIALOG_S: Final = 1.0
_POLL_S: Final = 0.1


def _designer_scan(d: Desktop) -> list[Window]:
    scan = _inspect(d.uia, d.lib)

    if scan.failure:
        raise Blocked("BIND_FAILED")

    return scan.windows


def designer(before: list[Window], after: list[Window], name: str, reuse: bool) -> Window | None:
    """Require a unique ready Designer and the intended lifetime transition."""
    candidates = [w for w in after if w.identity.flow == name]

    if len(candidates) > 1:
        raise Blocked("DESIGNER_AMBIGUOUS")

    if not candidates:
        return None

    window = candidates[0]
    existing = [w for w in before if w.identity.hwnd == window.identity.hwnd]

    if reuse:
        if len(existing) != 1 or existing[0].identity != window.identity:
            raise Blocked("BIND_FAILED")

    elif existing:
        raise Blocked("DESIGNER_AMBIGUOUS")

    if window.blocked or not (window.active_tab or window.no_selection):
        return None

    return window


def _owned(d: Desktop, hwnd: int, pid: int, popup: bool) -> Any:
    if not d.gui.IsWindow(hwnd) or d.proc.GetWindowThreadProcessId(hwnd)[1] != pid:
        raise Blocked("CONTEXT_CHANGED")

    root = d.uia.ElementFromHandle(hwnd)
    found = []

    for node in child_windows(d.uia, d.lib, root):
        handle = node.CurrentNativeWindowHandle

        if not handle or not d.gui.IsWindowVisible(handle):
            continue

        if node.CurrentProcessId != pid or d.gui.GetWindow(handle, d.con.GW_OWNER) != hwnd:
            raise Blocked("BLOCKED")

        if (node.CurrentClassName == POPUP_CLASS) == popup:
            found.append(node)

    if len(found) > 1:
        raise Blocked("BLOCKED")

    return found[0] if found else None


def _dialog(d: Desktop, hwnd: int, pid: int) -> Any:
    return d.wait(lambda: _owned(d, hwnd, pid, False), "NOT_MATERIALIZED", _DIALOG_S)


def _label(d: Desktop, parent: Any, kind: str, key: str) -> Any:
    nodes = [
        n
        for n in d.nodes(parent, kind)
        if n.CurrentName in labels(key) and not n.CurrentIsOffscreen
    ]

    if len(nodes) != 1:
        raise Blocked("NOT_MATERIALIZED")

    return nodes[0]


def _select(library: Library, row: Row) -> Any:
    d = library.desk
    node = library.locate(row)
    grid = library.grid()
    selection = d.pattern(grid, "Selection")

    if not selection:
        raise Blocked("UNAVAILABLE")

    members = selection.GetCurrentSelection()

    if members.Length > 1:
        raise Blocked("BLOCKED")

    if not d.selected(node):
        d.dispatch(node, "SelectionItem")

    def verified() -> Any:
        current = library.locate(row)
        selected = d.pattern(library.grid(), "Selection").GetCurrentSelection()

        if (
            selected.Length == 1
            and d.selected(current)
            and d.uia.CompareElements(current, selected.GetElement(0))
        ):
            return current

        return None

    return d.wait(verified, "STALE_REFERENCE", _SELECTION_S)


def _command(library: Library, row: Row, op: Operation) -> Any:
    d = library.desk
    node = _select(library, row)
    assert d.context

    if op in _DIRECT:
        aid, toolbar = _DIRECT[op]
        button = d.find(node, aid) or d.required(d.root(), toolbar)

        if not d.selected(node) or not d.uia.CompareElements(library.locate(row), node):
            raise Blocked("STALE_REFERENCE")

        return button

    aid, key = _MENU[op]
    button = d.required(d.root(), Control.MENU)

    if not d.selected(node):
        raise Blocked("STALE_REFERENCE")

    d.dispatch(button)
    context = d.context
    menu = d.wait(lambda: _owned(d, context.hwnd, context.pid, True), "NOT_MATERIALIZED", _DIALOG_S)
    item = d.find(menu, aid)

    if not item:
        if op != Operation.TEMPLATE:
            raise Blocked("NOT_MATERIALIZED")

        # Use the documented Designer route only after the owned menu closes.
        d.root(popup=True)
        collapse = d.pattern(button, "ExpandCollapse")

        if (
            not collapse
            or collapse.CurrentExpandCollapseState != d.lib.ExpandCollapseState_Expanded
        ):
            raise Blocked("UNAVAILABLE")

        collapse.Collapse()
        d.wait(
            lambda: True if not _owned(d, context.hwnd, context.pid, True) else None,
            "BLOCKED",
            _DIALOG_S,
        )
        return None

    if not d.selected(node) or item.CurrentName not in labels(key):
        raise Blocked("BLOCKED")

    d.root(popup=True)

    return item


def _edit(library: Library, row: Row) -> tuple[Window, bool]:
    d = library.desk
    before = _designer_scan(d)
    reuse = any(w.identity.flow == row.name for w in before)

    if reuse:
        if sum(w.identity.flow == row.name for w in before) > 1:
            raise Blocked("DESIGNER_AMBIGUOUS")

        if row.state != "editing":
            raise Blocked("DESIGNER_AMBIGUOUS")

        library.locate(row)

    else:
        if row.state == "editing":
            raise Blocked("BIND_FAILED")

        if row.state != "stopped":
            raise Blocked("UNKNOWN_STATE")

        d.dispatch(_command(library, row, Operation.EDIT), effect=True)

    def ready() -> Window | None:
        d.root()
        window = designer(before, _designer_scan(d), row.name, reuse)

        if not window:
            return None

        current = library.current(row)

        if current.state != "editing":
            return None

        return window

    return d.wait(ready, "BIND_FAILED"), not reuse


def _submit(
    d: Desktop,
    dialog: Any,
    name: str,
    op: Operation,
    *,
    save_as: bool = False,
    verify_template: Callable[[Any], None] | None = None,
) -> None:
    keys = {
        Operation.CREATE: Control.NAME,
        Operation.RENAME: Control.RENAME_NAME,
        Operation.COPY: Control.COPY_NAME,
        Operation.TEMPLATE: Control.TEMPLATE_NAME,
    }
    field = d.find(dialog, keys[op])

    if not field:
        heading = d.find(dialog, Control.HEADING)
        title = heading.CurrentName if heading else dialog.CurrentName
        titles = {
            Operation.CREATE: "new_flow",
            Operation.COPY: "copy",
            Operation.RENAME: "rename_dialog",
            Operation.TEMPLATE: "save_as" if save_as else "new_template",
        }

        if title not in labels(titles[op]):
            raise Blocked("NOT_MATERIALIZED")

        edits = [
            n for n in d.nodes(dialog, "Edit") if not n.CurrentIsOffscreen and n.CurrentIsEnabled
        ]

        if len(edits) != 1:
            raise Blocked("NOT_MATERIALIZED")

        field = edits[0]

    value = d.pattern(field, "Value")

    if not value:
        raise Blocked("COMMAND_DISABLED")

    assert d.context
    d.check(d.context.hwnd, form=None if save_as else dialog)

    if value.CurrentIsReadOnly:
        if op != Operation.COPY or value.CurrentValue != name:
            raise Blocked("COMMAND_DISABLED")

    else:
        value.SetValue(name)

    button = d.find(dialog, Control.OK) if op == Operation.CREATE else None
    button = button or _label(d, dialog, "Button", "save" if save_as else "confirm")
    handle = dialog.CurrentNativeWindowHandle
    owner = d.gui.GetWindow(handle, d.con.GW_OWNER)
    fresh = _owned(d, owner, dialog.CurrentProcessId, False)

    if not fresh or not d.uia.CompareElements(fresh, dialog) or value.CurrentValue != name:
        raise Blocked("CONTEXT_CHANGED")

    d.check(d.context.hwnd, form=None if save_as else dialog)

    if not save_as and (owner != d.context.hwnd or dialog.CurrentProcessId != d.context.pid):
        raise Blocked("CONTEXT_CHANGED")

    if save_as and not _template_selected(d, dialog):
        raise Blocked("TEMPLATE_UNAVAILABLE")

    if verify_template:
        verify_template(fresh)

    d.dispatch(button, effect=True)
    d.wait(lambda: True if not d.gui.IsWindowVisible(handle) else None, "EFFECT_UNKNOWN")


def _template_selected(d: Desktop, dialog: Any) -> bool:
    combo = d.find(dialog, Control.TEMPLATE_TYPE)

    if not combo:
        combos = d.nodes(dialog, "ComboBox")

        if len(combos) != 1:
            return False

        combo = combos[0]

    pattern = d.pattern(combo, "Selection")

    if not pattern:
        return False

    selected = pattern.GetCurrentSelection()

    return bool(selected.Length == 1 and selected.GetElement(0).CurrentName in labels("template"))


def _available(view: View, name: str) -> None:
    if any(r.name.casefold() == name.casefold() for r in view.rows):
        raise Blocked("NAME_CONFLICT")

    if not view.complete:
        raise Blocked("INCOMPLETE_VIEW")


def _change(library: Library, job: Job, row: Row, before: View) -> Scan:
    d = library.desk
    assert d.context
    rename = job.operation == Operation.RENAME
    name = job.destination

    if rename and name == row.name:
        return d.result("unchanged", rows=[row], changed=False)

    if name:
        _available(before, name)

    button = _command(library, row, job.operation)
    d.dispatch(button, effect=not rename)
    dialog = (
        d.wait(
            lambda: _owned(d, d.context.hwnd, d.context.pid, False) if d.context else None,
            "NOT_MATERIALIZED",
            _DIALOG_S,
        )
        if rename
        else _copy_dialog(d)
    )

    if dialog:
        if not name:
            field = d.find(dialog, Control.COPY_NAME)

            if not field:
                raise Blocked("NOT_MATERIALIZED")

            name = d.pattern(field, "Value").CurrentValue

            if not name:
                raise Blocked("NOT_MATERIALIZED")

            _available(before, name)

        _submit(d, dialog, name, job.operation)

    if not name:
        # Without a destination, even a single new row may belong to another user.
        return d.result("EFFECT_UNKNOWN")

    def confirmed() -> Row | None:
        view = library.read(False, row.group)

        candidate = change_evidence(before, view, row, rename, name)

        # Without a form the requested name was never passed to PAD. Require
        # the selection to have moved from the verified source to this exact row.
        if candidate and not dialog and not d.selected(library.locate(candidate)):
            return None

        return candidate

    actual = d.wait(confirmed, "EFFECT_UNKNOWN")

    return d.result(
        "renamed" if rename else "copied",
        rows=[actual],
        changed=True,
        listed=True,
        requested_name_matched=actual.name == job.destination if job.destination else None,
    )


def _copy_dialog(d: Desktop) -> Any:
    assert d.context
    limit = min(d.deadline, monotonic() + _COPY_DIALOG_S)

    while monotonic() < limit:
        found = _owned(d, d.context.hwnd, d.context.pid, False)

        if found:
            return found

        sleep(_POLL_S)

    return None


def change_evidence(
    before: View, after: View, row: Row, rename: bool, name: str | None
) -> Row | None:
    """Compute a structural delta. Attribution also requires an expected destination."""
    if not before.complete or not after.complete:
        return None

    old = [r.name for r in before.rows]
    added = [r for r in after.rows if r.name not in old]

    if len(added) != 1 or added[0].group != row.group or (name and added[0].name != name):
        return None

    if rename:
        old.remove(row.name)

    elif row not in after.rows:
        return None

    if sorted([*old, added[0].name]) != sorted(r.name for r in after.rows):
        return None

    return added[0]


def _execution(library: Library, job: Job, row: Row) -> Scan:
    d = library.desk
    assert d.context
    stop = job.operation == Operation.STOP

    if stop and row.state == "stopped":
        return d.result(
            "ended" if job.expected and job.expected.state == "running" else "already_stopped",
            rows=[row],
            changed=False,
        )

    if row.state != ("running" if stop else "stopped") or (stop and not row.run):
        raise Blocked("UNKNOWN_STATE")

    if stop and job.expected and (job.expected.state != "running" or job.expected.run != row.run):
        raise Blocked("RUN_CHANGED")

    button = _command(library, row, job.operation)
    d.dispatch(button, effect=True)
    pending = False

    while monotonic() < d.deadline:
        dialog = _owned(d, d.context.hwnd, d.context.pid, False)

        if dialog:
            heading = d.find(dialog, Control.HEADING)
            title = heading.CurrentName if heading else dialog.CurrentName

            if not stop and title in labels("inputs"):
                return d.result("input_required")

            raise Blocked("BLOCKED")

        current = library.current(row)

        if not stop and current.state == "running":
            return d.result("started", rows=[current], changed=True)

        if stop:
            if current.run and current.run != row.run:
                raise Blocked("RUN_CHANGED")

            pending |= current.state == "stopping"

            if current.state == "stopped":
                return d.result(
                    "stopped" if pending else "ended",
                    rows=[current],
                    changed=True if pending else None,
                )

        sleep(_POLL_S)

    return d.result("stop_requested" if pending else "EFFECT_UNKNOWN")


def execute(library: Library, job: Job) -> Scan:
    """Resolve the target once per decision and never automatically resubmit an effect."""
    d = library.desk

    try:
        assert job.name

        if job.operation in (Operation.RENAME, Operation.COPY):
            before = library.read(False, job.group)
            target = resolve(before, job.name, job.expected)
            return _change(library, job, target, before)

        target = resolve(library.read(False, job.group, job.name), job.name, job.expected)

        if job.operation == Operation.EDIT:
            window, changed = _edit(library, target)
            return d.result("editing", windows=[window], changed=changed)

        return _execution(library, job, target)

    except Blocked as reason:
        if d.sent and reason.status not in (
            "BIND_FAILED",
            "DESIGNER_AMBIGUOUS",
            "RUN_CHANGED",
            "CONTEXT_CHANGED",
        ):
            return d.result("EFFECT_UNKNOWN")

        raise
