"""Manage one verified Designer variable through its native panel and editor."""

import json
from dataclasses import dataclass
from typing import Any, Final

from .. import management as m
from ..debugging import Configuration
from ..designer import Control as C
from ..explore import MERGE_HINT, Managed, MergeWarning, Variable, VariableEditResult, Variables
from .functions import Functions
from .panels import _GROUPS, Refused, dispatch, require, wait
from .windows import _environment_name, _tab


def _toggle(ui: Functions, parent: Any, key: C) -> bool:
    state = ui._pattern(ui.one(key, parent), "Toggle").CurrentToggleState
    require(state in (ui.lib.ToggleState_Off, ui.lib.ToggleState_On))

    return bool(state == ui.lib.ToggleState_On)


def _text(ui: Functions, form: Any, key: C) -> str:
    field = ui.one(key, form)
    require(not field.CurrentIsPassword)
    value = ui._pattern(field, "Value").CurrentValue
    require(isinstance(value, str))

    return str(value)


def configuration(ui: Functions, form: Any, row: Any) -> Configuration:
    """Keep preview and default contents outside the properties projection."""
    sensitive = _toggle(ui, form, C.VARIABLE_SENSITIVITY)
    kind = None

    if ui.by_id(C.VARIABLE_TYPE, form):
        (label,) = ui.find(ui.one(C.VARIABLE_TYPE, form), "ClassName", "TextBlock")
        kind = label.CurrentName.lower().replace(" ", "_")

        if kind in ("instance", "session"):
            (subtype,) = ui.find(ui.one(C.VARIABLE_SUBTYPE, form), "ClassName", "TextBlock")
            kind = subtype.CurrentName.lower()

    external = description = None
    if not sensitive and ui.by_id(C.VARIABLE_EXTERNAL, form):
        external = _text(ui, form, C.VARIABLE_EXTERNAL)
        description = _text(ui, form, C.VARIABLE_DESCRIPTION)

    available = None

    if row and not sensitive:
        if ui.by_id(C.VARIABLE_BOOLEAN, form):
            combo = ui.one(C.VARIABLE_BOOLEAN, form)
            available = ui._pattern(combo, "Selection").GetCurrentSelection().Length == 1

        elif ui.by_id(C.VARIABLE_DEFAULT, form) and kind in ("number", "text"):
            key = C.VARIABLE_NUMBER if kind == "number" else C.VARIABLE_DEFAULT
            populated = bool(_text(ui, form, key))
            if populated or kind == "number":
                available = populated

    return Configuration(
        has_default=available,
        data_type=kind,
        external_name=external,
        description=description,
        optional=_toggle(ui, form, C.VARIABLE_OPTIONAL)
        if ui.by_id(C.VARIABLE_OPTIONAL, form)
        else None,
        sensitive=sensitive,
        pinned=_toggle(ui, row, C.PIN_CHECK_BOX)
        if row and ui.by_id(C.PIN_CHECK_BOX, row)
        else None,
        default_field=bool(
            ui.by_id(C.VARIABLE_DEFAULT, form) or ui.by_id(C.VARIABLE_BOOLEAN, form)
        ),
    )


def same_text(left: str, right: str) -> bool:
    """Only Windows line endings can differ from the requested text."""
    return left.replace("\r\n", "\n") == right.replace("\r\n", "\n")


def _set_text(ui: Functions, form: Any, key: C, value: str) -> None:
    field = ui.one(key, form)
    pattern = ui._pattern(field, "Value")
    require(field.CurrentIsEnabled and not pattern.CurrentIsReadOnly, "INCOMPATIBLE_PROPERTY")
    dispatch(lambda: pattern.SetValue(value))
    wait(lambda: same_text(_text(ui, form, key), value))


def same_json(left: object, right: object) -> bool:
    """Allow PAD's numeric normalization while retaining JSON boolean identity."""
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(
            same_json(a, b) for a, b in zip(left, right, strict=True)
        )

    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(same_json(v, right[k]) for k, v in left.items())

    return isinstance(left, bool) == isinstance(right, bool) and left == right


def same_default(kind: str, left: object, right: object) -> bool:
    """Compare table columns in first appearance order across the rows."""
    if not same_json(left, right):
        return False

    if kind != "datatable":
        return True

    def columns(rows: list[Any]) -> list[str]:
        return list(dict.fromkeys(key for row in rows for key in row))

    return (
        isinstance(left, list)
        and isinstance(right, list)
        and all(isinstance(row, dict) for row in left)
        and columns(left) == columns(right)
    )


def _structured(ui: Functions, form: Any, kind: str, value: m.DefaultValue, write: bool) -> bool:
    expected = json.dumps(value, allow_nan=False)
    parent = form.CurrentNativeWindowHandle
    dispatch(ui.invoke(ui.one(C.VIEWER_MORE, form)))
    handle = wait(
        lambda: ui.gui.GetForegroundWindow() if ui.gui.GetForegroundWindow() != parent else None
    )
    viewer = ui.uia.ElementFromHandle(handle)

    def owned() -> None:
        require(
            ui.gui.GetForegroundWindow() == handle
            and ui.gui.GetWindow(handle, ui.window.con.GW_OWNER) == parent
        )
        require(
            viewer.CurrentProcessId == ui.pid
            and viewer.CurrentAutomationId == C.DIALOG_WINDOW
            and viewer.CurrentName == "Edit " + kind.replace("_", " "),
            "UNEXPECTED_DIALOG",
        )

    owned()
    buttons = {i.CurrentName: i for i in ui.by_id(C.BUTTON, viewer)}
    require(set(buttons) == {"Save", "Cancel"})
    saving = False

    try:
        if not _toggle(ui, viewer, C.VARIABLE_JSON):
            dispatch(ui._pattern(ui.one(C.VARIABLE_JSON, viewer), "Toggle").Toggle)
            wait(lambda: ui.by_id(C.VIEWER_TEXT, viewer))

        owned()

        if write:
            _set_text(ui, viewer, C.VIEWER_TEXT, expected)

        actual = json.loads(_text(ui, viewer, C.VIEWER_TEXT))

        if not same_default(kind, actual, value):
            return False

        if write:
            owned()
            command = ui.invoke(buttons["Save"])
            saving = True
            dispatch(command)
            wait(lambda: ui.gui.GetForegroundWindow() == parent)

        return True

    finally:
        if not saving:
            owned()
            dispatch(ui.invoke(buttons["Cancel"]))
            wait(lambda: ui.gui.GetForegroundWindow() == parent)


def _default(ui: Functions, form: Any, value: m.DefaultValue, write: bool) -> bool:
    kind = configuration(ui, form, None).data_type
    require(m.accepts(kind or "", value), "INCOMPATIBLE_PROPERTY")

    if isinstance(value, list | dict):
        return _structured(ui, form, kind or "", value, write)

    if kind == "boolean":
        combo = ui.one(C.VARIABLE_BOOLEAN, form)
        selection = ui._pattern(combo, "Selection")

        def matches() -> bool:
            items = selection.GetCurrentSelection()
            return bool(
                items.Length == 1 and items.GetElement(0).CurrentName == f"[{int(value)}, {value}]"
            )

        if write and not matches():
            dispatch(ui._pattern(combo, "ExpandCollapse").Expand)
            (item,) = [
                x
                for x in ui.find(combo, "ClassName", "ListBoxItem")
                if x.CurrentName == f"[{int(value)}, {value}]"
            ]
            dispatch(ui._pattern(item, "SelectionItem").Select)
            dispatch(ui._pattern(combo, "ExpandCollapse").Collapse)

        return matches()

    key = C.VARIABLE_NUMBER if kind == "number" else C.VARIABLE_DEFAULT
    if write:
        _set_text(ui, form, key, str(value))

    return same_text(_text(ui, form, key), str(value))


def _settings(ui: Functions, form: Any, r: m.Settings, write: bool) -> bool:
    if r.data_type and configuration(ui, form, None).data_type != r.data_type:
        if not write:
            return False

        label = r.data_type.replace("_", " ").capitalize()

        if r.data_type in m.INSTANCES:
            label = "Session" if r.data_type == "terminal" else "Instance"
        dispatch(ui.invoke(ui.one(C.VARIABLE_TYPE, form)))
        (item,) = wait(
            lambda: [x for x in ui.find(form, "ClassName", "MenuItem") if x.CurrentName == label]
        )
        dispatch(ui.invoke(item))

        if r.data_type in m.INSTANCES:
            subtype = m.INSTANCES[r.data_type]
            dispatch(ui.invoke(ui.one(C.VARIABLE_SUBTYPE, form)))
            (choice,) = wait(
                lambda: [
                    x for x in ui.find(form, "ClassName", "MenuItem") if x.CurrentName == subtype
                ]
            )
            dispatch(ui.invoke(choice))

        wait(lambda: configuration(ui, form, None).data_type == r.data_type)

    for key, value in (
        (C.VARIABLE_EXTERNAL, r.external_name),
        (C.VARIABLE_DESCRIPTION, r.description),
    ):
        if value is not None and not same_text(_text(ui, form, key), value):
            if not write:
                return False

            _set_text(ui, form, key, value)

    if isinstance(r, m.EditVariable) and r.clear_default:
        kind = configuration(ui, form, None).data_type
        require(
            kind in ("text", "number") and ui.by_id(C.VARIABLE_DEFAULT, form),
            "INCOMPATIBLE_PROPERTY",
        )
        if kind == "number":
            # A blank global input is silently saved as zero.
            require(ui.by_id(C.VARIABLE_SAVE, form), "INCOMPATIBLE_PROPERTY")

        key = C.VARIABLE_NUMBER if kind == "number" else C.VARIABLE_DEFAULT

        if _text(ui, form, key):
            if not write:
                return False

            _set_text(ui, form, key, "")

    elif r.default_value is not None and not _default(ui, form, r.default_value, write):
        return False

    for key, flag in ((C.VARIABLE_OPTIONAL, r.optional), (C.VARIABLE_SENSITIVITY, r.sensitive)):
        if flag is not None and _toggle(ui, form, key) != flag:
            if not write:
                return False

            node = ui.one(key, form)
            require(node.CurrentIsEnabled, "COMMAND_DISABLED")
            dispatch(ui._pattern(node, "Toggle").Toggle)

            def applied(control: C = key, expected: bool = flag) -> bool:
                return _toggle(ui, form, control) == expected

            wait(applied)

    return True


_MERGE_TITLE: Final[str] = "Variable name is already in use."
_MERGE_MESSAGE: Final[str] = (
    "Another variable with the same name already exists. Continuing will merge the two variables."
)


@dataclass(frozen=True)
class Merge:
    """Bind one native confirmation to two observed rows in the same scope."""

    source: Variable
    target: Variable
    source_id: tuple[int, ...]
    target_id: tuple[int, ...]

    def verify(self, panel: "Panel") -> None:
        """Recheck name, category, owner and runtime identity behind either modal."""
        panel.check(modal=True)
        ui = panel.ui
        require(
            self.source_id and self.target_id and self.source_id != self.target_id,
            "STALE_REFERENCE",
        )

        for item, peer in ((self.source, self.source_id), (self.target, self.target_id)):
            require(
                item.scope == panel.query.scope and item.subflow == panel.query.subflow,
                "STALE_REFERENCE",
            )
            key = _GROUPS[item.group][int(bool(item.subflow))]
            container = ui.one(key, panel.tab)
            (listing,) = ui.find(container, "ClassName", "ListBox")
            provider = ui._pattern(listing, "ItemContainer")
            prop = ui.lib.UIA_NamePropertyId
            name = ui.variant(item.name)
            node = provider.FindItemByProperty(None, prop, name)
            require(
                node
                and not provider.FindItemByProperty(node, prop, name)
                and tuple(node.GetRuntimeId()) == peer
                and node.CurrentAutomationId == C.VARIABLES_LIST_ITEM
                and node.CurrentProcessId == ui.pid
                and node.CurrentName == item.name
                and ui.one(C.VARIABLE_TEXT_BLOCK, node).CurrentName == item.name,
                "STALE_REFERENCE",
            )

    def confirm(self, panel: "Panel", editor_handle: int) -> None:
        """Accept only the specific nested decision for the dispatched rename."""
        ui = panel.ui
        form = wait(
            lambda: (
                panel.dialog(_MERGE_TITLE)
                if ui.gui.GetForegroundWindow() != editor_handle
                else None
            )
        )
        command = _merge_button(ui, form)
        self.verify(panel)
        require(ui.uia.CompareElements(form, panel.dialog(_MERGE_TITLE)))
        require(ui.uia.CompareElements(command, _merge_button(ui, form)))
        ui.send(ui.invoke(command))

    def resulting_group(self, rows: list[Variable], final: str) -> m.Group:
        """Require disappearance of the source and one surviving destination."""
        expected = self.target.group if self.source.group == "flow" else self.source.group
        matches = [
            row
            for row in rows
            if row.name.casefold() in (self.source.name.casefold(), final.casefold())
        ]
        require(
            len(matches) == 1
            and matches[0].name == final
            and matches[0].group == expected
            and matches[0].scope == self.target.scope
            and matches[0].subflow == self.target.subflow
        )
        return expected


def _merge_button(ui: Functions, form: Any) -> Any:
    """Reject lookalike prompts, additional choices and disabled commands."""
    messages = ui.find(form, "ClassName", "TextBox")
    controls = ui.find(form, "ClassName", "Button")
    buttons = [item for item in controls if item.CurrentAutomationId == C.BUTTON]
    require(
        form.CurrentName == _MERGE_TITLE
        and form.CurrentAutomationId == C.DIALOG_WINDOW
        and form.CurrentProcessId == ui.pid
        and len(messages) == 1
        and messages[0].CurrentName == _MERGE_MESSAGE
        and len(controls) == 3
        and any(item.CurrentName == "Close window" for item in controls)
        and sorted(x.CurrentName for x in buttons) == ["Cancel", "Continue"]
        and all(x.CurrentIsEnabled and not x.CurrentIsOffscreen for x in buttons),
        "UNEXPECTED_DIALOG",
    )
    return next(x for x in buttons if x.CurrentName == "Continue")


class Panel:
    """Reacquire the scoped list and current row after native transitions."""

    def __init__(self, ui: Functions, query: Variables) -> None:
        """Select the requested owner and reject active native filters."""
        self.ui = ui
        self.query = query
        self.peer: list[int] | None = None
        self.expected_name: str | None = None
        self.tab_id = ui._variables_tab(query)
        self.tab = ui.one(self.tab_id)
        self.owner = _tab(ui.uia, ui.lib, ui.front())[0]
        require(
            self.owner and (not query.subflow or self.owner == query.subflow), "SCOPE_UNAVAILABLE"
        )
        require(ui._unfiltered(), "PANEL_UNAVAILABLE")

    def check(self, modal: bool = False) -> None:
        """Bind the current tab and document even while the editor owns focus."""
        ui = self.ui

        if modal:
            if not ui.modal_document:
                raise Refused("VIEW_CHANGED")

            root = ui.modal_document()

        else:
            root = ui.front()

        require(
            root.CurrentProcessId == ui.pid
            and ui.idle(root) in (C.FLOW_STATUS_READY, C.FLOW_STATUS_ERRORS),
            "NOT_READY",
        )
        require(
            _environment_name(ui.uia, ui.lib, root) == ui.environment
            and _tab(ui.uia, ui.lib, root)[0] == self.owner
        )
        require(
            ui.uia.CompareElements(self.tab, ui.one(self.tab_id, root))
            and ui._pattern(self.tab, "SelectionItem").CurrentIsSelected
        )

    def row(self, name: str, group: m.Group) -> Any:
        """Realize just the exact row through the scoped item provider."""
        ui = self.ui
        self.check()
        require(ui._unfiltered(), "PANEL_UNAVAILABLE")
        key = _GROUPS[group][int(bool(self.query.subflow))]
        container = ui.one(key, self.tab)
        exp = ui._pattern(container, "ExpandCollapse")

        if exp.CurrentExpandCollapseState == ui.lib.ExpandCollapseState_Collapsed:
            dispatch(exp.Expand)
            wait(lambda: exp.CurrentExpandCollapseState == ui.lib.ExpandCollapseState_Expanded)

        (listing,) = ui.find(container, "ClassName", "ListBox")
        provider = ui._pattern(listing, "ItemContainer")
        prop = ui.lib.UIA_NamePropertyId
        value = ui.variant(name)
        node = provider.FindItemByProperty(None, prop, value)
        require(node and not provider.FindItemByProperty(node, prop, value), "STALE_REFERENCE")
        require(ui._variable_name(node) == name, "STALE_REFERENCE")

        if self.peer is not None:
            require(list(node.GetRuntimeId()) == self.peer, "STALE_REFERENCE")

        if node.CurrentIsOffscreen:
            dispatch(ui._pattern(node, "ScrollItem").ScrollIntoView)
            wait(lambda: not node.CurrentIsOffscreen)

        self.expected_name = name
        node.SetFocus()
        wait(
            lambda: (
                node.CurrentHasKeyboardFocus
                and ui.by_id(C.VARIABLE_MORE_ACTIONS_CONTEXT_MENU_BUTTON, node)
            )
        )
        require(ui.uia.CompareElements(node, provider.FindItemByProperty(None, prop, value)))

        return node

    def menu(self, node: Any, key: C) -> Any:
        """Open a single menu from the focused variable."""
        ui = self.ui
        self.check()
        require(node.CurrentHasKeyboardFocus)
        dispatch(ui.invoke(ui.one(C.VARIABLE_MORE_ACTIONS_CONTEXT_MENU_BUTTON, node)))
        menu = ui.context_popup()
        self.check()
        require(ui.uia.CompareElements(menu, ui.current_menu()))
        require(
            node.CurrentProcessId == ui.pid and ui._variable_name(node) == self.expected_name,
            "STALE_REFERENCE",
        )

        return ui.one(key, menu)

    def dialog(self, title: str) -> Any:
        """Accept only the requested modal owned by this Designer."""
        ui = self.ui
        handle = ui.gui.GetForegroundWindow()

        if handle == ui.hwnd:
            return None

        require(ui.gui.GetWindow(handle, ui.window.con.GW_OWNER) == ui.hwnd, "FOCUS_CHANGED")
        form = ui.uia.ElementFromHandle(handle)
        require(
            form.CurrentProcessId == ui.pid
            and form.CurrentAutomationId == C.DIALOG_WINDOW
            and form.CurrentName == title,
            "UNEXPECTED_DIALOG",
        )

        return form

    def edit(self, node: Any, group: m.Group, name: str) -> Any:
        """Verify the original identity before touching any settings."""
        key = C.VARIABLE_EDIT if group == "flow" else C.ARGUMENT_EDIT
        dispatch(self.ui.invoke(self.menu(node, key)))
        form = wait(lambda: self.dialog(f"Edit {group} variable"))
        require(_text(self.ui, form, C.VARIABLE_NAME) == name, "STALE_REFERENCE")

        return form

    def inventory(self) -> list[Variable]:
        """Require complete coverage before collision and removal checks."""
        result = self.ui.variables(self.query)
        require(result.complete, "PANEL_UNAVAILABLE")

        return [item for item in result.items if isinstance(item, Variable)]

    def remove(self, node: Any, group: m.Group, name: str) -> None:
        """Confirm the exact argument prompt and verify absence."""
        ui = self.ui
        require(group != "flow", "INCOMPATIBLE_PROPERTY")
        dispatch(ui.invoke(self.menu(node, C.ARGUMENT_DELETE)))
        title = f"Delete {group} variable"
        form = wait(lambda: self.dialog(title))
        (message,) = ui.find(form, "ClassName", "TextBox")
        buttons = ui.by_id(C.BUTTON, form)
        require(sorted(x.CurrentName for x in buttons) == ["Cancel", "Delete"], "DECISION_REQUIRED")
        warning = "Any action using it will be marked as erroneous. " if group == "input" else ""
        self.check(modal=True)
        require(
            ui.uia.CompareElements(form, self.dialog(title))
            and message.CurrentName
            == f'{group.capitalize()} variable "{name}" will be deleted. {warning}'
            "This action can't be undone. Delete anyway?",
            "DECISION_REQUIRED",
        )
        ui.send(ui.invoke(next(x for x in buttons if x.CurrentName == "Delete")))
        wait(lambda: ui.gui.GetForegroundWindow() == ui.hwnd)
        require(not any(v.name == name and v.group == group for v in self.inventory()))

    def collision(
        self, r: m.CreateVariable | m.EditVariable, name: str, group: m.Group
    ) -> Merge | VariableEditResult | None:
        """Use one complete scoped inventory for the two original identities."""
        create = isinstance(r, m.CreateVariable)
        if not r.name or (not create and r.name == name):
            return None

        rows = self.inventory()
        matches = [
            item
            for item in rows
            if item.name.casefold() == r.name.casefold()
            and (create or item.group != group or item.name != name)
        ]

        if not matches:
            return None

        if not isinstance(r, m.EditVariable) or len(matches) != 1:
            raise Refused("NAME_CONFLICT")

        target = matches[0]
        require(group == "flow" or target.group == "flow", "NAME_CONFLICT")
        sources = [item for item in rows if item.name == name and item.group == group]
        require(len(sources) == 1, "STALE_REFERENCE")
        source = sources[0]
        peers = self.ui.variable_peers
        require(len(peers) == len(rows), "STALE_REFERENCE")
        origin = peers[rows.index(source)]
        require(self.peer is None or self.peer == origin, "STALE_REFERENCE")

        if not r.merge_if_exists:
            return VariableEditResult.model_validate(
                {"status": "NAME_CONFLICT", "changed": False, "message": MERGE_HINT}
            )

        self.peer = origin
        return Merge(source, target, tuple(origin), tuple(peers[rows.index(target)]))

    def configure(
        self, r: m.CreateVariable | m.EditVariable, name: str, group: m.Group
    ) -> VariableEditResult | None:
        """Read back changes through a fresh editor after saving."""
        ui = self.ui
        create = isinstance(r, m.CreateVariable)
        final = r.name or name
        require(r.compatible_fields(self.query.scope, group), "INCOMPATIBLE_PROPERTY")
        merge = self.collision(r, name, group)

        if isinstance(merge, VariableEditResult):
            return merge

        if create:
            self.check()
            dispatch(ui.invoke(ui.one(C.ADD_VARIABLE)))
            key = C.ADD_INPUT if group == "input" else C.ADD_OUTPUT
            (command,) = wait(lambda: ui.by_id(key))
            self.check()
            dispatch(ui.invoke(command))
            form = wait(lambda: self.dialog(f"New {group} variable"))

        else:
            form = self.edit(self.row(name, group), group, name)

        cancel = C.VARIABLE_CANCEL if group == "flow" else C.ARGUMENT_CANCEL
        save = C.VARIABLE_SAVE if group == "flow" else C.ARGUMENT_SAVE
        title = form.CurrentName

        try:
            if not create and final == name and _settings(ui, form, r, False):
                return None

            if create or final != name:
                _set_text(ui, form, C.VARIABLE_NAME, final)

            require(_settings(ui, form, r, True), "INCOMPATIBLE_PROPERTY")
            if merge:
                merge.verify(self)

            else:
                self.check(modal=True)

            require(
                ui.uia.CompareElements(form, self.dialog(title))
                and _text(ui, form, C.VARIABLE_NAME) == final
            )
            editor_handle = form.CurrentNativeWindowHandle
            ui.send(ui.invoke(ui.one(save, form)))

            if merge:
                merge.confirm(self, editor_handle)

        finally:
            if not ui.sent and ui.uia.CompareElements(form, self.dialog(title)):
                dispatch(ui.invoke(ui.one(cancel, form)))
                wait(lambda: ui.gui.GetForegroundWindow() == ui.hwnd)

        wait(lambda: ui.gui.GetForegroundWindow() == ui.hwnd)
        self.peer = None

        if merge:
            group = merge.resulting_group(self.inventory(), final)
            cancel = C.VARIABLE_CANCEL if group == "flow" else C.ARGUMENT_CANCEL

        node = self.row(final, group)
        observed = self.edit(node, group, final)

        try:
            require(_settings(ui, observed, r, False))

        finally:
            if ui.uia.CompareElements(observed, self.dialog(observed.CurrentName)):
                dispatch(ui.invoke(ui.one(cancel, observed)))
                wait(lambda: ui.gui.GetForegroundWindow() == ui.hwnd)

        if merge:
            return VariableEditResult(
                status="confirmed", changed=True, dispatched=True, warnings=[MergeWarning()]
            )

        return None


def _clear(panel: Panel) -> None:
    ui = panel.ui
    panel.check()
    dispatch(ui.invoke(ui.one(C.VARIABLES_MENU)))
    (item,) = wait(lambda: ui.by_id(C.CLEAR_VALUES))

    try:
        panel.check()
        require(ui.uia.CompareElements(item, ui.one(C.CLEAR_VALUES)))

        if not item.CurrentIsEnabled:
            return

        ui.send(ui.invoke(item))
        wait(lambda: not ui.by_id(C.CLEAR_VALUES))
        panel.check()
        dispatch(ui.invoke(ui.one(C.VARIABLES_MENU)))
        (current,) = wait(lambda: ui.by_id(C.CLEAR_VALUES))
        require(not current.CurrentIsEnabled)

    finally:
        if ui.gui.GetForegroundWindow() == ui.hwnd and ui.by_id(C.CLEAR_VALUES):
            ui.key_message(ui.window.con.VK_ESCAPE)
            wait(lambda: not ui.by_id(C.CLEAR_VALUES))


def change(
    ui: Functions, r: m.VariableCommand, ref: Variable | None, peer: list[int] | None
) -> Managed:
    """Dispatch once and return uncertainty if any postcondition fails."""
    try:
        if isinstance(r, m.ClearValues):
            _clear(Panel(ui, Variables(session_id=r.session_id)))

        else:
            scope = ref.scope if ref else r.scope
            group = ref.group if ref else r.group
            owner = ref.subflow if ref else r.subflow
            name = ref.name if ref else r.name if isinstance(r, m.CreateVariable) else r.target_name

            if not scope or not group or not name:
                raise Refused("STALE_REFERENCE")

            panel = Panel(ui, Variables(session_id=r.session_id, scope=scope, subflow=owner))

            if ref:
                require(peer, "STALE_REFERENCE")
                panel.peer = peer

            if isinstance(r, m.CreateVariable | m.EditVariable):
                outcome = panel.configure(r, name, group)
                if outcome is not None:
                    return outcome

            else:
                row = panel.row(name, group)

                if isinstance(r, m.DeleteVariable):
                    panel.remove(row, group, name)

                elif isinstance(r, m.PinVariable):
                    if _toggle(ui, row, C.PIN_CHECK_BOX) != r.pinned:
                        panel.check()
                        require(ui._variable_name(row) == name and row.CurrentHasKeyboardFocus)
                        box = ui.one(C.PIN_CHECK_BOX, row)
                        require(box.CurrentIsEnabled, "COMMAND_DISABLED")
                        ui.send(ui._pattern(box, "Toggle").Toggle)
                        wait(
                            lambda: _toggle(ui, panel.row(name, group), C.PIN_CHECK_BOX) == r.pinned
                        )

                else:
                    require(group == "flow", "INCOMPATIBLE_PROPERTY")
                    try:
                        item = panel.menu(row, C.VARIABLE_RESET)
                        require(item.CurrentIsEnabled, "COMMAND_DISABLED")
                        ui.send(ui.invoke(item))
                        wait(lambda: not ui.current_menu())
                        after = panel.menu(panel.row(name, group), C.VARIABLE_RESET)
                        require(not after.CurrentIsEnabled)

                    finally:
                        ui.dismiss()

        return Managed(status="confirmed", changed=ui.sent, dispatched=ui.sent)

    except Exception:
        if ui.sent:
            return Managed(status="EFFECT_UNKNOWN", dispatched=True)

        raise
