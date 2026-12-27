"""Apply one verified Console command and reconcile its effect without replay."""

from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from time import monotonic, sleep
from typing import Any, Final

from .. import deadlines
from ..console import Blocked, Job, Operation, Row
from ..designer import Control as DesignerControl
from ..sessions import Identity, Scan, Window
from ..subflows import UnsafeView
from . import robot
from .console import Desktop, LibraryControl, Shell, command_labels, key_messages
from .interaction import WindowInteraction
from .library import Library, View, resolve, visible
from .uia import POPUP_CLASS, UiaError, child_windows, elements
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
    INLINE = "editableTextBox"
    RENAME_NAME = "RenameFlowNameTextBox"
    TEMPLATE_NAME = "NewTemplateNameTextBox"
    PROPERTIES = "PropertiesFlowButton"
    DETAILS = "ProcessDetailsPanelTabControl"
    FLOW_ID = "FlowIdTextBlock"
    RUN_URL = "RunURLText"
    INPUTS = "InputsList"
    INPUT_LABEL = "InputLabelName"
    INPUT_VALUE = "VariableDefaultValueTextBox"
    OK = "OKNewFlowButton"
    SEQUENCE = "DesignerModeFlowDesignerCard"
    FLOWCHART = "DesignerModeFlowchartDesignerCard"
    FX = "PowerFxEnabledToggleButton"
    DRAFT = DesignerControl.DRAFT.value
    DRAFT_ACTION = "Button"
    SAVED = DesignerControl.SAVED.value
    SAVE_PROGRESS = "SaveProgressText"
    CLOSE_SAVE_AS = "CancelSaveFlowAsButton"
    FLOW_NAME = "NewFlowNameTextBoxBox"
    SAVE_AS = "OKSaveFlowAsButton"
    TEMPLATE_TYPE = "SaveAsTypeComboBox"
    PICKER = "TemplatePickerDropDown"
    MINE = "TemplatePickerMyTemplatesTab"
    MINE_LIST = "TemplatePickerMyTemplatesListBox"
    SHARED = "TemplatePickerSharedTemplatesTab"
    SHARED_LIST = "TemplatePickerSharedTemplatesListBox"
    SEARCH = "TemplatePickerSearchTextBox"
    CHOOSE = "TemplatePickerSelectButton"
    CANCEL_NEW = "CancelNewFlowButton"
    CANCEL_PICKER = "TemplatePickerCancelButton"
    CONTENT = "TemplatePickerContentText"


_DIRECT: Final[dict[Operation, tuple[Control, Control]]] = {
    Operation.EDIT: (Control.EDIT, Control.EDIT_BAR),
    Operation.RUN: (Control.RUN, Control.RUN_BAR),
    Operation.STOP: (Control.STOP, Control.STOP_BAR),
}
_MENU: Final[dict[Operation, tuple[Control, str]]] = {
    Operation.RENAME: (Control.RENAME, "rename"),
    Operation.COPY: (Control.COPY, "copy"),
    Operation.TEMPLATE: (Control.TEMPLATE, "template_from_flow"),
}
_DIALOG_S: Final[float] = 2.5
_SELECTION_S: Final[float] = 1.0
_EXECUTION_OBSERVATION_S: Final[float] = 8.5
_POLL_S: Final[float] = 0.1


@dataclass
class FlowSave:
    """Keep pre-submit window identities and the first verified receipt for one copy."""

    before: list[Identity] = field(default_factory=list)
    saved: bool = False

    def observe(self, windows: list[Window], source: Identity, name: str) -> None:
        """Refuse an existing destination even when absent from My flows."""
        for window in windows:
            identity = window.identity

            if identity.flow.casefold() == name.casefold() and identity.compatible(
                source.environment_name
            ):
                raise Blocked("NAME_CONFLICT")

            if identity not in self.before:
                self.before.append(identity)


def _designer_scan(d: Desktop, *, all_environments: bool = False) -> list[Window]:
    scan = _inspect(d.uia, d.lib, metadata=False)

    if scan.failure:
        raise Blocked("BIND_FAILED")

    if all_environments:
        return scan.windows

    environment = d.context.environment if d.context else None
    return [w for w in scan.windows if w.identity.compatible(environment)]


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
        if n.CurrentName in command_labels(d, key) and not n.CurrentIsOffscreen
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


def _command(library: Library, row: Row, op: Operation, *, selected: Any = None) -> Any:
    d = library.desk
    node = selected if selected is not None else _select(library, row)
    assert d.context

    if op in _DIRECT:
        aid, toolbar = _DIRECT[op]
        button = d.find(node, aid)

        if op == Operation.RUN and any(
            d.find(node, key) for key in (LibraryControl.PAUSE, LibraryControl.RESUME)
        ):
            raise Blocked("COMMAND_DISABLED")

        if not button or not button.CurrentIsEnabled:
            alternate = d.find(d.root(), toolbar)

            if not alternate and not button:
                raise Blocked("NOT_MATERIALIZED")

            button = alternate or button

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

    if not d.selected(node) or item.CurrentName not in command_labels(d, key):
        raise Blocked("BLOCKED")

    d.root(popup=True)

    if not item.CurrentIsEnabled:
        _dismiss_disabled_menu(d, menu)
        raise Blocked("COMMAND_DISABLED")

    return item


def _dismiss_disabled_menu(d: Desktop, menu: Any) -> None:
    """Dismiss only our verified menu so it cannot block the next request."""
    assert d.context
    hwnd, pid = d.context.hwnd, d.context.pid
    current = _owned(d, hwnd, pid, True)

    if (
        not current
        or not d.uia.CompareElements(current, menu)
        or d.gui.GetForegroundWindow() not in (hwnd, menu.CurrentNativeWindowHandle)
        or monotonic() >= d.deadline
    ):
        return

    send, down, up = key_messages(d, d.con.VK_ESCAPE)

    try:
        send(*down)

        if d.gui.IsWindow(hwnd) and d.proc.GetWindowThreadProcessId(hwnd)[1] == pid:
            send(*up)

    except Exception:
        # An accepted Escape is never replayed. The command remains disabled.
        return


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

        d.dispatch(_command(library, row, Operation.EDIT), effect=True)
        d.designer_starting()

    def ready() -> Window | None:
        try:
            window = designer(before, _designer_scan(d), row.name, reuse)

            if not window:
                return None

            if (
                not reuse
                and d.context
                and window.identity.environment_name != d.context.environment
            ):
                return None

            # Recheck the Console lifetime and group before accepting the Designer.
            current = library.current(row)

        except Exception as error:
            if not reuse and getattr(error, "hresult", None) == UiaError.ELEMENT_NOT_AVAILABLE:
                return None

            raise

        if current.state != "editing":
            return None

        return window

    return d.wait(ready, "BIND_FAILED"), not reuse


def _new(d: Desktop, command: Control) -> None:
    assert d.context
    button = d.required(d.root(), Shell.NEW)
    expand = d.pattern(button, "ExpandCollapse")

    if not expand or expand.CurrentExpandCollapseState != d.lib.ExpandCollapseState_Collapsed:
        raise Blocked("BLOCKED")

    expand.Expand()

    def entry() -> Any:
        root = d.root(popup=True)
        menu = _owned(d, d.context.hwnd, d.context.pid, True) if d.context else None

        return d.find(menu or root, command)

    item = d.wait(entry, "UNAVAILABLE", _DIALOG_S)
    d.dispatch(item)


def _set_mode(d: Desktop, dialog: Any, job: Job) -> None:
    if job.mode is not None:
        desired = Control.SEQUENCE if job.mode == "sequence" else Control.FLOWCHART
        other = Control.FLOWCHART if job.mode == "sequence" else Control.SEQUENCE
        card = d.find(dialog, desired)
        alternate = d.find(dialog, other)
        toggle = d.pattern(card, "Toggle") if card else None

        if not toggle or not alternate:
            raise Blocked("MODE_UNAVAILABLE")

        if toggle.CurrentToggleState == d.lib.ToggleState_Off:
            d.dispatch(card, "Toggle")

    if job.power_fx is not None:
        fx = d.find(dialog, Control.FX)
        switch = d.pattern(fx, "Toggle") if fx else None
        required = d.lib.ToggleState_On if job.power_fx else d.lib.ToggleState_Off

        if not switch or switch.CurrentToggleState == d.lib.ToggleState_Indeterminate:
            raise Blocked("MODE_UNAVAILABLE")

        if switch.CurrentToggleState != required:
            d.dispatch(fx, "Toggle")

    # One setting can change the available choices for the other.
    if job.mode is not None:
        selected = d.pattern(d.required(dialog, desired), "Toggle")
        unselected = d.pattern(d.required(dialog, other), "Toggle")

        if (
            not selected
            or not unselected
            or selected.CurrentToggleState != d.lib.ToggleState_On
            or unselected.CurrentToggleState != d.lib.ToggleState_Off
        ):
            raise Blocked("MODE_UNAVAILABLE")

    if job.power_fx is not None:
        actual = d.pattern(d.required(dialog, Control.FX), "Toggle")

        if not actual or actual.CurrentToggleState != required:
            raise Blocked("MODE_UNAVAILABLE")


def _submit(
    d: Desktop,
    dialog: Any,
    name: str,
    op: Operation,
    *,
    save_as: Window | None = None,
    verify_template: Callable[[Any], None] | None = None,
    verify_flow: Callable[[Any], None] | None = None,
    evidence: FlowSave | None = None,
) -> bool | None:
    keys = {
        Operation.CREATE: Control.NAME,
        Operation.RENAME: Control.RENAME_NAME,
        Operation.COPY: Control.FLOW_NAME,
        Operation.TEMPLATE: Control.TEMPLATE_NAME,
    }
    if save_as and bool(verify_flow) != (evidence is not None):
        raise Blocked("CONTEXT_CHANGED")

    if verify_flow:
        if not save_as or op != Operation.COPY:
            raise Blocked("CONTEXT_CHANGED")

        verify_flow(dialog)
        field = d.required(dialog, Control.FLOW_NAME)

    else:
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

        if title not in command_labels(d, titles[op]):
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
        if deadlines.expired():
            raise Blocked("LOADING")

        value.SetValue(name)

    if op == Operation.CREATE:
        _set_mode(d, dialog, d.job)

    button = d.find(dialog, Control.OK) if op == Operation.CREATE else None
    if verify_flow or op == Operation.COPY:
        button = d.required(dialog, Control.SAVE_AS)

    else:
        button = button or _label(d, dialog, "Button", "save" if save_as else "confirm")

    handle = dialog.CurrentNativeWindowHandle
    owner = d.gui.GetWindow(handle, d.con.GW_OWNER)
    fresh = _owned(d, owner, dialog.CurrentProcessId, False)

    if not fresh or not d.uia.CompareElements(fresh, dialog) or value.CurrentValue != name:
        raise Blocked("CONTEXT_CHANGED")

    d.check(d.context.hwnd, form=None if save_as else dialog)

    if not save_as and (owner != d.context.hwnd or dialog.CurrentProcessId != d.context.pid):
        raise Blocked("CONTEXT_CHANGED")

    if save_as:
        if verify_flow:
            if not button.CurrentIsEnabled:
                d.wait(
                    lambda: True if button.CurrentIsEnabled else None, "COMMAND_DISABLED", _DIALOG_S
                )

            verify_flow(fresh)

        elif not _template_selected(d, dialog):
            raise Blocked("TEMPLATE_UNAVAILABLE")

        # The owned modal blocks the Designer, but its identity is still readable.
        target = save_as.identity
        windows = _designer_scan(d, all_environments=evidence is not None)

        if evidence:
            evidence.observe(windows, target, name)

        sources = [
            w.identity
            for w in windows
            if w.identity.flow == target.flow and w.identity.compatible(target.environment_name)
        ]

        if (
            owner != target.hwnd
            or dialog.CurrentProcessId != target.pid
            or sources != [target]
            or value.CurrentValue != name
        ):
            raise Blocked("CONTEXT_CHANGED")

        d.check(d.context.hwnd)

    if verify_template:
        verify_template(fresh)
        d.check(d.context.hwnd, form=fresh)

        if value.CurrentValue != name:
            raise Blocked("CONTEXT_CHANGED")

    if verify_flow:
        verify_flow(fresh)
        d.check(d.context.hwnd)

        if (
            value.CurrentValue != name
            or not visible(button)
            or button.CurrentControlType != d.lib.UIA_ButtonControlTypeId
            or not d.uia.CompareElements(_owned(d, owner, dialog.CurrentProcessId, False), dialog)
        ):
            raise Blocked("CONTEXT_CHANGED")

    pid = dialog.CurrentProcessId
    d.dispatch(button, effect=True)

    saved = (
        _acknowledge_save(d, dialog, owner, pid, handle, evidence)
        if save_as or op == Operation.COPY
        else None
    )
    d.wait(lambda: True if not d.gui.IsWindowVisible(handle) else None, "EFFECT_UNKNOWN")

    return saved


def _acknowledge_save(
    d: Desktop, dialog: Any, owner: int, pid: int, handle: int, evidence: FlowSave | None = None
) -> bool:
    """Dismiss only the completed Save as receipt, never a pending Cancel or overwrite."""

    def completed() -> Any:
        if not d.gui.IsWindowVisible(handle):
            raise Blocked("EFFECT_UNKNOWN")

        current = _owned(d, owner, pid, False)

        if (
            not current
            or current.CurrentNativeWindowHandle != handle
            or not d.uia.CompareElements(current, dialog)
        ):
            raise Blocked("EFFECT_UNKNOWN")

        progress = d.find(current, Control.SAVE_PROGRESS)
        close = d.find(current, Control.CLOSE_SAVE_AS)

        if (
            visible(progress)
            and progress.CurrentControlType == d.lib.UIA_TextControlTypeId
            and progress.CurrentProcessId == pid
            and progress.CurrentName in command_labels(d, "saved")
            and visible(close)
            and close.CurrentControlType == d.lib.UIA_ButtonControlTypeId
            and close.CurrentProcessId == pid
            and close.CurrentName in command_labels(d, "close")
            and close.CurrentIsEnabled
        ):
            return close

        return None

    receipt = d.wait(completed, "EFFECT_UNKNOWN")

    if evidence:
        evidence.saved = True

    assert d.context

    if owner == d.context.hwnd:
        d.check(owner, form=dialog)

    else:
        d.root()

    fresh = completed()

    if not fresh or not d.uia.CompareElements(receipt, fresh):
        raise Blocked("EFFECT_UNKNOWN")

    d.dispatch(fresh)

    return True


def _cancel_unavailable(d: Desktop, form: Any, popup: Any, initial: str) -> None:
    """Cancel only the untouched creation form and its own empty-search popup."""
    assert d.context
    hwnd, pid = form.CurrentNativeWindowHandle, form.CurrentProcessId
    current = _owned(d, hwnd, pid, True)

    if not current or not d.uia.CompareElements(current, popup):
        return

    search = d.pattern(d.required(popup, Control.SEARCH), "Value")
    field = d.pattern(d.required(form, Control.NAME), "Value")

    if search.CurrentValue or field.CurrentValue != initial:
        return

    d.check(d.context.hwnd, form=form)
    d.dispatch(d.required(popup, Control.CANCEL_PICKER))
    d.wait(lambda: True if not _owned(d, hwnd, pid, True) else None, "BLOCKED", _DIALOG_S)
    current = _owned(d, d.context.hwnd, d.context.pid, False)

    if current and d.uia.CompareElements(current, form) and field.CurrentValue == initial:
        d.check(d.context.hwnd, form=form)
        d.dispatch(d.required(form, Control.CANCEL_NEW))


def _dropdown_template(d: Desktop, form: Any, template: Row) -> Callable[[Any], None]:
    """Reopen the owned picker to prove group and selection after Select."""
    hwnd, pid = form.CurrentNativeWindowHandle, form.CurrentProcessId

    if template.group == "mine":
        group, collection = Control.MINE, Control.MINE_LIST

    else:
        group, collection = Control.SHARED, Control.SHARED_LIST

    def expand() -> Any:
        control = d.required(form, Control.PICKER)
        pattern = d.pattern(control, "ExpandCollapse")

        if not pattern or pattern.CurrentExpandCollapseState != d.lib.ExpandCollapseState_Collapsed:
            raise Blocked("BLOCKED")

        pattern.Expand()
        return d.wait(lambda: _owned(d, hwnd, pid, True), "TEMPLATE_UNAVAILABLE", _DIALOG_S)

    def match(popup: Any) -> Any:
        tab = d.find(popup, group)
        listing = d.find(tab, collection) if tab and d.selected(tab) else None
        search = d.find(popup, Control.SEARCH)

        query = d.pattern(search, "Value") if search else None

        if not listing or not query or query.CurrentValue:
            return None

        items = d.nodes(listing, "ListItem")
        found = [item for item in items if item.CurrentName == template.name]

        if len(found) > 1:
            raise Blocked("TEMPLATE_UNAVAILABLE")

        if not found or not found[0].CurrentIsEnabled:
            return None

        size = found[0].GetCurrentPropertyValue(d.lib.UIA_SizeOfSetPropertyId)

        if size != len(items) or any(not item.CurrentName for item in items):
            return None

        return found[0]

    def finish(popup: Any, command: Control) -> None:
        current = match(popup)

        if not current or not d.selected(current):
            raise Blocked("TEMPLATE_UNAVAILABLE")

        d.dispatch(d.required(popup, command))
        d.wait(lambda: True if not _owned(d, hwnd, pid, True) else None, "BLOCKED", _DIALOG_S)

        if d.required(form, Control.CONTENT).CurrentName != template.name:
            raise Blocked("TEMPLATE_UNAVAILABLE")

    popup = expand()
    tab = d.required(popup, group)

    if not d.selected(tab):
        d.dispatch(tab, "SelectionItem")

    field = d.pattern(d.required(form, Control.NAME), "Value")
    initial = field.CurrentValue

    try:
        chosen = d.wait(lambda: match(popup), "TEMPLATE_UNAVAILABLE", _DIALOG_S)

    except Blocked as issue:
        if issue.status == "TEMPLATE_UNAVAILABLE" and monotonic() < d.deadline:
            _cancel_unavailable(d, form, popup, initial)

        raise

    d.dispatch(chosen, "SelectionItem")
    finish(popup, Control.CHOOSE)

    def verify(dialog: Any) -> None:
        if (
            not d.uia.CompareElements(form, dialog)
            or d.required(form, Control.CONTENT).CurrentName != template.name
        ):
            raise Blocked("TEMPLATE_UNAVAILABLE")

        finish(expand(), Control.CANCEL_PICKER)

    return verify


def _pick(d: Desktop, picker: Any, template: Row) -> Callable[[Any], None]:
    if template.selectable is False:
        raise Blocked("TEMPLATE_UNAVAILABLE")

    if d.find(picker, Control.PICKER):
        return _dropdown_template(d, picker, template)

    if template.group == "mine":
        group, collection = LibraryControl.TEMPLATES, LibraryControl.CARDS

    else:
        group, collection = LibraryControl.SHARED_TEMPLATES, LibraryControl.SHARED_CARDS

    tab = d.find(picker, group)

    if tab and not d.selected(tab):
        d.dispatch(tab, "SelectionItem")
        d.wait(lambda: True if d.selected(tab) else None, "TEMPLATE_UNAVAILABLE", _DIALOG_S)

    def scope(dialog: Any) -> Any:
        current = d.find(dialog, group)

        if current:
            if not d.selected(current):
                raise Blocked("TEMPLATE_UNAVAILABLE")

            return current

        # A tabless picker must expose the specific ownership collection.
        other = (
            LibraryControl.SHARED_TEMPLATES
            if template.group == "mine"
            else LibraryControl.TEMPLATES
        )

        if d.find(dialog, other):
            raise Blocked("TEMPLATE_UNAVAILABLE")

        cards = d.find(dialog, collection)

        if not cards or cards.CurrentIsOffscreen or not cards.CurrentIsEnabled:
            raise Blocked("TEMPLATE_UNAVAILABLE")

        return cards

    scope(picker)
    search = d.find(picker, LibraryControl.TEMPLATE_SEARCH)

    if search:
        change = d.pattern(search, "Value").SetValue

        if deadlines.expired():
            raise Blocked("LOADING")

        change(template.name)

    def match(dialog: Any) -> Any:
        parent = scope(dialog)
        field = d.find(dialog, LibraryControl.TEMPLATE_SEARCH)

        if field and d.pattern(field, "Value").CurrentValue != template.name:
            return None

        cards = d.nodes(parent, "ListItem")
        found = []

        for card in cards:
            text = d.find(card, LibraryControl.NAME)

            if not text or not text.CurrentName:
                return None

            if text.CurrentName == template.name:
                found.append(card)

        if len(found) > 1:
            raise Blocked("TEMPLATE_UNAVAILABLE")

        if found and found[0].CurrentIsEnabled:
            size = found[0].GetCurrentPropertyValue(d.lib.UIA_SizeOfSetPropertyId)

            if size == len(cards):
                return found[0]

        return None

    chosen = d.wait(lambda: match(picker), "TEMPLATE_UNAVAILABLE", _DIALOG_S)

    def verify(dialog: Any) -> None:
        current = match(dialog)

        if not current or not d.selected(current) or not d.uia.CompareElements(current, chosen):
            raise Blocked("TEMPLATE_UNAVAILABLE")

    d.dispatch(chosen, "SelectionItem")
    verify(picker)

    if not d.find(picker, Control.NAME):
        d.dispatch(_label(d, picker, "Button", "choose"))

    return verify


def _creation_dialog(d: Desktop, hwnd: int, pid: int) -> Any:
    dialog = _owned(d, hwnd, pid, False)

    return dialog if dialog and d.find(dialog, Control.NAME) else None


def _create(library: Library, job: Job) -> Scan:
    d = library.desk
    assert job.destination and d.context
    before = _designer_scan(d)

    if any(w.identity.flow == job.destination for w in before):
        raise Blocked("NAME_CONFLICT")

    if job.template:
        if job.template.selectable is False:
            raise Blocked("TEMPLATE_UNAVAILABLE")

        resolve(
            library.read(True, job.template.group, job.template.name),
            job.template.name,
            job.template,
        )

    _new(d, Control.FROM_TEMPLATE if job.template else Control.BLANK)
    hwnd, pid = d.context.hwnd, d.context.pid
    dialog = _dialog(d, hwnd, pid)

    if job.template:
        verify = _pick(d, dialog, job.template)
        dialog = d.wait(lambda: _creation_dialog(d, hwnd, pid), "NOT_MATERIALIZED", _DIALOG_S)

        verify(dialog)
        _submit(d, dialog, job.destination, Operation.CREATE, verify_template=verify)

    else:
        _submit(d, dialog, job.destination, Operation.CREATE)

    d.designer_starting()
    name = job.destination
    window = d.wait(lambda: designer(before, _designer_scan(d), name, False), "BIND_FAILED")
    d.root()

    return d.result("created", windows=[window], changed=True)


_SAVE_AS_OPTION: Final[str] = "Microsoft.Flow.RPA.Desktop.Common.UI.ViewModel.SaveAsTypeOption"


def _is_template(d: Desktop, option: Any) -> bool:
    if option.CurrentName != _SAVE_AS_OPTION:
        return option.CurrentName in command_labels(d, "template")

    texts = d.nodes(option, "Text")
    return len(texts) == 1 and texts[0].CurrentName in command_labels(d, "template")


def _template_selected(d: Desktop, dialog: Any) -> bool:
    return _type_selected(d, dialog, lambda option: _is_template(d, option))


def _type_selected(d: Desktop, dialog: Any, matches: Callable[[Any], bool]) -> bool:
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

    if selected.Length != 1:
        return False

    option = selected.GetElement(0)

    if option.CurrentName != _SAVE_AS_OPTION:
        return matches(option)

    # WPF removes the option labels from the UIA tree when collapsed.
    expand = d.pattern(combo, "ExpandCollapse")

    if not expand or expand.CurrentExpandCollapseState != d.lib.ExpandCollapseState_Collapsed:
        return False

    expand.Expand()

    try:
        current = pattern.GetCurrentSelection()
        return bool(current.Length == 1 and matches(current.GetElement(0)))

    finally:
        expand.Collapse()


def _save_as_dialog(d: Desktop, window: Window) -> Any:
    target = window.identity

    # The source was resolved in this Console library. A title alone cannot link it.
    if (
        not d.context
        or not target.environment_name
        or target.environment_name != d.context.environment
    ):
        raise Blocked("BIND_FAILED")

    verified = designer([window], _designer_scan(d), target.flow, True)

    if not verified:
        raise Blocked("BIND_FAILED")

    root = d.uia.ElementFromHandle(target.hwnd)
    file = _label(d, root, "MenuItem", "file")
    d.pattern(file, "ExpandCollapse").Expand()
    save = _label(d, file, "MenuItem", "save_as")
    d.dispatch(save)
    return _dialog(d, target.hwnd, target.pid)


def _save_template(d: Desktop, window: Window, name: str) -> bool | None:
    dialog = _save_as_dialog(d, window)
    combos = d.nodes(dialog, "ComboBox")
    combo = d.find(dialog, Control.TEMPLATE_TYPE) or (combos[0] if len(combos) == 1 else None)

    if not combo:
        raise Blocked("TEMPLATE_UNAVAILABLE")

    if not _template_selected(d, dialog):
        d.pattern(combo, "ExpandCollapse").Expand()
        options = [n for n in d.nodes(combo, "ListItem") if _is_template(d, n)]

        if len(options) != 1:
            raise Blocked("TEMPLATE_UNAVAILABLE")

        d.dispatch(options[0], "SelectionItem")
        d.pattern(combo, "ExpandCollapse").Collapse()

    if not _template_selected(d, dialog):
        raise Blocked("TEMPLATE_UNAVAILABLE")

    return _submit(d, dialog, name, Operation.TEMPLATE, save_as=window)


def _available(view: View, name: str) -> None:
    if any(r.name.casefold() == name.casefold() for r in view.rows):
        raise Blocked("NAME_CONFLICT")

    if not view.complete:
        raise Blocked("INCOMPLETE_VIEW")


def _blank_template(d: Desktop, name: str) -> None:
    """Save only the draft of the new template opened by this request."""
    assert d.context
    before = _designer_scan(d)

    if any(w.identity.flow == name for w in before):
        raise Blocked("NAME_CONFLICT")

    _new(d, Control.NEW_TEMPLATE)
    dialog = _dialog(d, d.context.hwnd, d.context.pid)

    if d.required(dialog, Control.HEADING).CurrentName not in command_labels(d, "new_template"):
        raise Blocked("TEMPLATE_UNAVAILABLE")

    _submit(d, dialog, name, Operation.TEMPLATE)
    window = d.wait(lambda: designer(before, _designer_scan(d), name, False), "BIND_FAILED")
    target = window.identity

    if target.environment_name != d.context.environment:
        raise Blocked("BIND_FAILED")

    root = d.uia.ElementFromHandle(target.hwnd)
    toolbar = d.required(root, Control.DRAFT)
    button = d.required(toolbar, Control.DRAFT_ACTION)

    if button.CurrentName not in command_labels(d, "save_draft"):
        raise Blocked("EFFECT_UNKNOWN")

    d.root()

    if not designer([window], _designer_scan(d), name, True):
        raise Blocked("BIND_FAILED")

    def saved() -> bool | None:
        return True if visible(d.find(root, Control.SAVED)) else None

    if saved():
        raise Blocked("EFFECT_UNKNOWN")

    d.dispatch(button, effect=True)
    d.wait(saved, "EFFECT_UNKNOWN")


def _template(library: Library, job: Job) -> Scan:
    d = library.desk
    assert job.destination and d.context
    name = job.destination
    _available(library.read(True, "mine", name), name)

    if job.name:
        source = resolve(library.read(False, job.group, job.name), job.name, job.expected)

        command = None

        if source.state != "editing" and d.find(d.root(), Control.MENU):
            command = _command(library, source, Operation.TEMPLATE)

        if command:
            d.dispatch(command)
            dialog = _dialog(d, d.context.hwnd, d.context.pid)
            saved = _submit(d, dialog, name, Operation.TEMPLATE)

        else:
            window, _ = _edit(library, source)
            saved = _save_template(d, window, name)

    else:
        _blank_template(d, name)
        saved = True

    def confirmed() -> Row | None:
        rows = library.read(True, "mine", name)

        if not rows.complete or not any(r.name == name for r in rows.rows):
            return None

        return resolve(rows, name)

    created = d.wait(confirmed, "EFFECT_UNKNOWN")

    if saved is not True:
        return d.result("EFFECT_UNKNOWN", rows=[created], listed=True)

    return d.result("template_created", rows=[created], changed=True, listed=True, saved=saved)


def _rename(library: Library, row: Row, name: str) -> None:
    """Handle either a modal Rename form or the selected grid row's inline editor."""
    d = library.desk
    assert d.context
    hwnd, pid = d.context.hwnd, d.context.pid

    try:
        WindowInteraction(d.gui, d.con, hwnd, d.root).acquire()

    except UnsafeView:
        raise Blocked("FOCUS_REQUIRED") from None

    original = _select(library, row)
    position = original.GetCurrentPropertyValue(d.lib.UIA_PositionInSetPropertyId)
    d.dispatch(_command(library, row, Operation.RENAME, selected=original))

    def form() -> tuple[Any, bool] | None:
        dialog = _owned(d, hwnd, pid, False)

        if dialog:
            return dialog, False

        editor = d.find(library.grid(), Control.INLINE)
        return (editor, True) if editor else None

    field, inline = d.wait(form, "NOT_MATERIALIZED", _DIALOG_S)

    if not inline:
        _submit(d, field, name, Operation.RENAME)
        return

    value = d.pattern(field, "Value")

    if not value or value.CurrentIsReadOnly:
        raise Blocked("COMMAND_DISABLED")

    def guard(expected: str) -> None:
        grid = library.grid()
        selection = d.pattern(grid, "Selection").GetCurrentSelection()

        if selection.Length != 1 or not isinstance(position, int) or position <= 0:
            raise Blocked("STALE_REFERENCE")

        # PAD replaces the DataGridRow when entering edit mode.
        selected = selection.GetElement(0)
        current = d.find(selected, Control.INLINE)

        if (
            not current
            or not d.uia.CompareElements(current, field)
            or selected.GetCurrentPropertyValue(d.lib.UIA_PositionInSetPropertyId) != position
            or not d.selected(selected)
            or value.CurrentValue != expected
        ):
            raise Blocked("STALE_REFERENCE")

        if (
            field.CurrentProcessId != pid
            or not visible(field)
            or not field.CurrentIsEnabled
            or d.gui.GetForegroundWindow() != hwnd
            or not d.uia.CompareElements(field, d.uia.GetFocusedElement())
        ):
            raise Blocked("FOCUS_REQUIRED")

        if monotonic() >= d.deadline or deadlines.expired():
            raise Blocked("LOADING")

    set_name = value.SetValue
    send, down, up = key_messages(d, d.con.VK_RETURN)

    if not callable(send) or not callable(set_name):
        raise Blocked("UNAVAILABLE")

    guard(row.name)

    # Focus loss may commit an inline value, even without Enter.
    d.sent = True
    set_name(name)
    guard(name)

    try:
        send(*down)

    except Exception:
        pass

    if d.gui.IsWindow(hwnd) and d.proc.GetWindowThreadProcessId(hwnd)[1] == pid:
        try:
            send(*up)

        except Exception:
            pass

    def outcome() -> Any:
        modal = _owned(d, hwnd, pid, False)

        if modal:
            return modal

        return True if not d.find(d.root(), Control.INLINE) else None

    result = d.wait(outcome, "EFFECT_UNKNOWN")

    if result is not True:
        _confirm_rename(d, result, row.name)


def _confirm_rename(d: Desktop, dialog: Any, name: str) -> None:
    """Accept only the exact draft update prompt for the selected source."""
    assert d.context
    root = d.check(d.context.hwnd, form=dialog)
    heading = d.required(dialog, Control.HEADING)
    messages = d.nodes(dialog, "Edit")
    selected = [n for n in d.nodes(root, "DataItem") if d.selected(n)]

    if (
        heading.CurrentName not in command_labels(d, "update_title")
        or len(messages) != 1
        or messages[0].CurrentName not in command_labels(d, "draft_update")
        or len(selected) != 1
        or selected[0].CurrentName != name
    ):
        raise Blocked("EFFECT_UNKNOWN")

    update = _label(d, dialog, "Button", "update_button")
    handle = dialog.CurrentNativeWindowHandle
    d.check(d.context.hwnd, form=dialog)
    d.dispatch(update, effect=True)
    d.wait(lambda: True if not d.gui.IsWindowVisible(handle) else None, "EFFECT_UNKNOWN")


def _change(library: Library, job: Job, row: Row, before: View) -> Scan:
    d = library.desk
    assert d.context
    rename = job.operation == Operation.RENAME
    name = job.destination

    if rename and name == row.name:
        return d.result("unchanged", rows=[row], changed=False)

    if name:
        _available(before, name)

    if rename:
        assert name
        _rename(library, row, name)
        dialog = None

    else:
        button = _command(library, row, job.operation)
        d.dispatch(button, effect=True)
        dialog = _copy_dialog(d)

    evidence = FlowSave()

    if dialog:
        heading = d.required(dialog, Control.HEADING)

        if heading.CurrentName not in command_labels(d, "copy"):
            raise Blocked("BLOCKED")

        d.sent = False
        field = d.required(dialog, Control.FLOW_NAME)

        if not name:
            name = d.pattern(field, "Value").CurrentValue

            if not name:
                raise Blocked("NOT_MATERIALIZED")

            _available(before, name)

        try:
            _submit(d, dialog, name, job.operation, evidence=evidence)

        except Exception:
            if evidence.saved:
                return d.result("SAVED_UNLISTED", saved=True)

            raise

    if not name:
        # Without a destination, even a single new row may belong to another user.
        return d.result("EFFECT_UNKNOWN")

    def confirmed() -> Row | None:
        view = library.read(False, row.group)

        candidate = change_evidence(before, view, row, rename, name)

        # Without a form the requested name was never passed to PAD. Require
        # the selection to have moved from the verified source to this exact row.
        if candidate and not rename and not dialog and not d.selected(library.locate(candidate)):
            return None

        return candidate

    try:
        actual = d.wait(confirmed, "EFFECT_UNKNOWN")

    except Exception:
        if evidence.saved:
            return d.result("SAVED_UNLISTED", saved=True)

        raise

    return d.result(
        "renamed" if rename else "copied",
        rows=[actual],
        changed=True,
        listed=True,
        requested_name_matched=actual.name == job.destination if job.destination else None,
    )


def _copy_dialog(d: Desktop) -> Any:
    assert d.context
    limit = min(d.deadline, monotonic() + _DIALOG_S)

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


def _flow_key(library: Library, row: Row) -> str | None:
    """Capture identity only for a stopped personal flow whose Properties we can open."""
    d = library.desk

    if row.group != "mine" or row.state != "stopped" or not command_labels(d, "details_tab"):
        return None

    node = _select(library, row)
    button = d.find(node, Control.PROPERTIES)

    if not button or not button.CurrentIsEnabled or d.find(d.root(), Shell.CLOSE_PANEL):
        return None

    d.dispatch(button)
    panel = d.wait(lambda: d.find(d.root(), Control.DETAILS) or None, "UNAVAILABLE", _DIALOG_S)

    def select(key: str) -> None:
        tab = _label(d, panel, "TabItem", key)

        if not d.selected(tab):
            d.dispatch(tab, "SelectionItem")

        d.wait(lambda: True if d.selected(tab) else None, "UNAVAILABLE", _DIALOG_S)

    try:
        select("general_tab")
        field = d.required(panel, LibraryControl.NAME)

        if d.pattern(field, "Value").CurrentValue != row.name:
            raise Blocked("STALE_REFERENCE")

        select("details_tab")
        identity = d.required(panel, Control.FLOW_ID)
        url = d.required(panel, Control.RUN_URL)

        if not d.selected(library.locate(row)):
            raise Blocked("STALE_REFERENCE")

        return robot.flow_key(identity.CurrentName, url.CurrentName)

    finally:
        root = d.root()

        if d.uia.CompareElements(panel, d.required(root, Control.DETAILS)):
            d.dispatch(d.required(root, Shell.CLOSE_PANEL))
            d.wait(lambda: True if not d.find(d.root(), Control.DETAILS) else None)


def _inputs(d: Desktop, dialog: Any, name: str) -> bool:
    """Match the owned form and the exact requested name, including punctuation."""
    heading = d.find(dialog, Control.HEADING)
    inputs = d.find(dialog, Control.INPUTS)

    if not heading or not inputs or not visible(heading) or not visible(inputs):
        return False

    titles = [label.format(flow=name) for label in command_labels(d, "inputs")]

    if heading.CurrentName not in titles:
        return False

    return any(
        d.find(item, Control.INPUT_LABEL) and d.find(item, Control.INPUT_VALUE)
        for item in elements(inputs, d.lib.TreeScope_Children, d.uia.CreateTrueCondition())
    )


def _check_run(d: Desktop, expected: Row | None) -> None:
    """Fail closed unless this connection witnessed the same Console execution."""
    identity = expected.execution_identity if expected else None

    if not identity:
        raise Blocked("UNKNOWN_STATE")

    flow, run = identity
    current = robot.current(d, flow)

    if not current:
        raise Blocked("UNKNOWN_STATE")

    if current != run:
        raise Blocked("RUN_CHANGED")


def _execution(library: Library, job: Job, row: Row) -> Scan:
    d = library.desk
    assert d.context
    stop = job.operation == Operation.STOP

    if stop and row.state == "stopped":
        return d.result(
            "ended"
            if job.expected and job.expected.state in ("running", "paused")
            else "already_stopped",
            rows=[row],
            changed=False,
        )

    if stop and row.state == "editing":
        button = _command(library, row, job.operation)
        raise Blocked("UNKNOWN_STATE" if button.CurrentIsEnabled else "COMMAND_DISABLED")

    if stop and row.state not in ("running", "paused"):
        raise Blocked("UNKNOWN_STATE")

    if stop:
        _check_run(d, job.expected)

    flow = None if stop else _flow_key(library, row)
    button = _command(library, row, job.operation)

    if not button.CurrentIsEnabled:
        raise Blocked("COMMAND_DISABLED")

    # A running, paused or stopping row cannot establish a new start.
    if not stop and row.state not in ("stopped", "editing"):
        raise Blocked("UNKNOWN_STATE" if row.state == "unknown" else "BLOCKED")

    if stop:
        # Never send a global toolbar action after a potentially slow process lookup.
        node = library.locate(row)

        if not d.selected(node) or not d.uia.CompareElements(
            button, d.required(node, Control.STOP)
        ):
            raise Blocked("STALE_REFERENCE")

        _check_run(d, job.expected)

        if not d.selected(node):
            raise Blocked("STALE_REFERENCE")

    d.dispatch(button, effect=True)
    pending = False
    until = min(d.deadline, monotonic() + _EXECUTION_OBSERVATION_S)

    while monotonic() < until:
        dialog = _owned(d, d.context.hwnd, d.context.pid, False)

        if dialog:
            if not stop and _inputs(d, dialog, row.name):
                return d.result("input_required")

            raise Blocked("BLOCKED")

        try:
            started_row = None if stop else library.started(row)
            current = started_row or library.current(row)

        except Blocked as issue:
            if issue.status not in ("LOADING", "INCOMPLETE_VIEW", "NOT_FOUND"):
                raise

            sleep(_POLL_S)
            continue

        if not stop and current.state == "running":
            run = robot.current(d, flow) if flow else None
            started = current.model_copy(update={"flow_key": flow, "run": run})
            return d.result("started", rows=[started], changed=True)

        if stop:
            if current.state in ("running", "paused") and job.expected and job.expected.flow_key:
                observed = robot.current(d, job.expected.flow_key)

                if observed and observed != job.expected.run:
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
        if job.operation == Operation.TEMPLATE:
            return _template(library, job)

        if job.operation == Operation.CREATE:
            assert job.destination
            _available(library.read(False, "mine", job.destination), job.destination)
            return _create(library, job)

        assert job.name

        if job.operation in (Operation.RENAME, Operation.COPY):
            before = library.read(False, job.group)
            target = resolve(before, job.name, job.expected)
            return _change(library, job, target, before)

        # PAD recreates the item on pause, resume and termination. Stop binds to the
        # execution instead of authorizing a replacement by its row coordinates.
        expected = (
            None
            if job.operation == Operation.STOP and job.expected and job.expected.execution_identity
            else job.expected
        )
        target = resolve(library.read(False, job.group, job.name), job.name, expected)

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
