"""Exercise typed viewer consent, window ownership and the private response boundary."""

import asyncio
from collections.abc import Callable
from unittest.mock import AsyncMock, Mock, PropertyMock, patch

import pytest
from jsonschema import Draft202012Validator
from mcp import types
from pydantic import ValidationError
from test_execution import _TARGET, _WINDOW

from power_automate_mcp import debugging as api
from power_automate_mcp import server
from power_automate_mcp.automation import debugging as native
from power_automate_mcp.automation import inspection
from power_automate_mcp.automation.grids import Grid, Unavailable
from power_automate_mcp.automation.panels import Refused
from power_automate_mcp.automation.runtime import Runtime
from power_automate_mcp.automation.worker import Request, Response, frame
from power_automate_mcp.designer import WORKSPACE as LABEL
from power_automate_mcp.designer import Control as C
from power_automate_mcp.sessions import Navigation, Scan, Session, Sessions

_X = api.Selector(name="X", scope="global")
_JOB = api.Inspection(session_id="internal", variable=_X)


@pytest.mark.parametrize(
    "change",
    [
        {"name": None},
        {"scope": None},
        {"scope": "local"},
        {"subflow": "Main"},
        {"variable_ref": "v"},
        {"group": "other"},
        {"path": []},
        {"path": [True]},
        {"path": [-1]},
        {"path": [1] * 9},
        {"operation": "info", "row": 0},
        {"operation": "cell"},
        {"operation": "head", "offset": 0},
        {"offset": -1},
        {"limit": 26},
        {"limit": 0},
        {"limit": "1"},
    ],
)
def test_selectors(change: dict[str, object]) -> None:
    """Reject mixed, executable, inaccessible and out-of-range selectors."""
    with pytest.raises(ValidationError):
        api.Inspect.model_validate({"session_id": "s", "name": "X", "scope": "global", **change})


@pytest.mark.parametrize("size", [1, 10, 255, 256, 1024, 2047, 2048, 2049, 4096, 10000, 65536])
def test_frame(size: int) -> None:
    """Preserve control characters, escapes and supplementary text on the wire."""
    sample = " \t\r\n\n\r漢😀e\u0301%X%\\\"'{}<>\x01"
    text = (sample * (1 + size // len(sample)))[:size]
    detail = api.Detail(
        status="observed",
        variable=_X,
        active_subflow="Main",
        execution_status="ready",
        content=api.TextValue(type="text", value=text, complete=True),
    )
    request = Request(
        generation=1, sequence=1, command=Navigation(target=_TARGET, name=None, debug=_JOB)
    )
    response = Response(generation=1, sequence=1, scan=Scan(debug=detail))
    wire = frame(response)
    assert len(wire) < 512 * 1024
    assert Response.model_validate_json(wire[4:]).checked(request).debug == detail

    for other in (
        _READ_JOB,
        _JOB.model_copy(update={"offset": 0}),
        _JOB.model_copy(update={"variable": api.Selector(name="Y", scope="global")}),
    ):
        command = Navigation(target=_TARGET, name=None, debug=other)

        with pytest.raises(ValueError):
            response.checked(request.model_copy(update={"command": command}))


_READ_JOB = api.Read(session_id="internal", variables=[_X])


@pytest.mark.parametrize(
    "content",
    [
        {"type": "text", "value": "", "complete": True},
        {"type": "text", "value": "a" * (api.MAX_TEXT + 1), "complete": True},
        {"type": "text", "value": "abc", "complete": False},
        {"type": "boolean", "value": "True", "complete": True},
        {"type": "number", "value": 123, "complete": False},
        {"type": "datetime", "value": "2026", "complete": True},
        {"type": "list", "total": 1, "offset": 1, "items": ["a"], "complete": False},
        {"type": "list", "total": 2, "offset": 0, "items": ["a"], "complete": True},
    ],
)
def test_contradictions(content: dict[str, object]) -> None:
    """Reject inconsistent private receipts before transport."""
    with pytest.raises(ValidationError):
        api.Detail.model_validate(
            dict(
                status="observed",
                variable=_X,
                execution_status="paused",
                active_subflow="Main",
                content=content,
            )
        )

    with pytest.raises(ValidationError):
        api.Detail(
            status="protected",
            variable=_X,
            execution_status="ready",
            active_subflow="Main",
            content=api.BooleanValue(type="boolean", value=True, complete=True),
        )


def _grid(ui: Mock, field: Mock, case: str, secret: str, notify: Callable[[], None]) -> Mock:
    """Model WPF recycling and changes at the exact point of the value read."""
    grid = Mock(CurrentRowCount=321, CurrentColumnCount=2)
    grid.cell = Mock()
    changed = False
    replacement = False

    def grid_item(row: int, column: int) -> Mock:
        if not changed or replacement or case == "cell_identity":
            grid.cell = Mock(
                CurrentClassName="DataGridCell",
                CurrentControlType=ui.lib.UIA_CustomControlTypeId,
                CurrentProcessId=ui.pid,
                CurrentRow=row + int(case == "cell_before"),
                CurrentColumn=column,
                CurrentContainingGrid=field,
                CurrentIsReadOnly=True,
                CurrentIsPassword=False,
            )

            type(grid.cell).CurrentValue = PropertyMock(side_effect=cell_value)

        if changed and case == "cell_after":
            grid.cell.CurrentRow += 1

        current: Mock = grid.cell

        return current

    def cell_value() -> str:
        nonlocal changed, replacement

        cell = grid.cell
        changed = True
        notify()
        replacement = case in {"cell_row", "cell_column", "cell_grid", "cell_writable"}

        if case == "cell_row":
            cell.CurrentRow += 1

        elif case == "cell_column":
            cell.CurrentColumn = 0

        elif case == "cell_grid":
            cell.CurrentContainingGrid = Mock()

        elif case == "cell_pid":
            cell.CurrentProcessId += 1

        elif case == "cell_writable":
            cell.CurrentIsReadOnly = False

        elif case == "cell_password":
            cell.CurrentIsPassword = True

        elif case == "cell_rows":
            grid.CurrentRowCount += 1

        elif case == "cell_columns":
            grid.CurrentColumnCount += 1

        elif case == "cell_class":
            cell.CurrentClassName = "Other"

        elif case == "cell_role":
            cell.CurrentControlType = 0

        return secret + str(
            cell.CurrentRow + int(case == "cell_reorder" and grid.GetItem.call_count > 1)
        )

    grid.GetItem.side_effect = grid_item

    return grid


_COMMANDS = (
    C.VARIABLE_MORE_ACTIONS_CONTEXT_MENU_BUTTON,
    C.VARIABLE_EDIT,
    C.VARIABLE_VIEW,
    C.VIEWER_CLOSE,
    C.VARIABLE_CANCEL,
)


@pytest.mark.parametrize(
    "case",
    [
        *(
            f"{kind}_return_{change}"
            for kind in ("text", "cell")
            for change in (
                "stable",
                "on",
                "indeterminate",
                "offscreen",
                "removed",
                "replaced",
                "no_pattern",
                "exception",
                "persistent",
                "cleanup_failed",
                "cancel",
                "timeout",
            )
        ),
        *(
            f"{key.name}:{failure}"
            for key in _COMMANDS
            for failure in (
                "disabled",
                "late",
                "hidden",
                "replaced",
                "missing",
                "invalid",
                "accepted",
                "cancelled",
                "owner",
                "front",
            )
        ),
        *(
            "final_" + change
            for change in (
                "scope",
                "local",
                "group",
                "item",
                "list",
                "panel",
                "name",
                "tab",
                "state",
                "focus",
                "protected",
                "password",
                "preview",
                "cancel",
                "timeout",
                "environment",
                "window",
            )
        ),
        *(
            "cell_" + change
            for change in (
                "before",
                "row",
                "after",
                "column",
                "grid",
                "pid",
                "identity",
                "virtual",
                "writable",
                "password",
                "rows",
                "columns",
                "reorder",
                "cancel",
                "class",
                "role",
                "ok",
            )
        ),
        "success",
        "sensitive",
        "preview_password",
        "password",
        "during",
        "after",
        "toggle",
        "replace",
        "mismatch",
        "rename",
        "focus",
        "scope",
        "tab",
        "document",
        "execution",
        "environment",
        "recreate",
        "popup",
        "foreign",
        "external_close",
        "close_failed",
        "cancel",
        "provider",
        "timeout",
        "preexisting",
        "paused_number",
        "paused_date",
        "wrong_role",
        "ready_text",
        "reload_group",
        "reload_local",
        "reload_panel",
        "reload_tab",
        "reload_timeout",
        "reload_replaced",
        "reload_cancel",
        "reload_focus",
        "reload_scope",
        "reload_duplicate",
    ],
)
def test_viewer(case: str, caplog: pytest.LogCaptureFixture) -> None:
    """Send canaries through a simulated pair of sibling dialogs and both MCP projections."""
    ui = Mock()
    ui.name = "Main"
    ui.pid = 91
    ui.hwnd = 1
    ui.lib.ToggleState_Off = 0
    ui.uia.CompareElements.side_effect = lambda a, b: a is b
    ui.variant.side_effect = str
    node = Mock(
        CurrentProcessId=ui.pid,
        CurrentAutomationId=C.VARIABLES_LIST_ITEM,
        CurrentIsOffscreen=False,
        CurrentHasKeyboardFocus=True,
    )
    preview = Mock(
        CurrentClassName="TextBlock",
        CurrentIsPassword=case == "preview_password",
        CurrentIsOffscreen=False,
    )
    checkbox = Mock(CurrentControlType=ui.lib.UIA_CheckBoxControlTypeId, CurrentIsOffscreen=False)
    label = Mock(CurrentName="X")
    title = Mock(CurrentName="X", CurrentHelpText="X", CurrentIsPassword=False)
    kind = Mock(CurrentHelpText="Text value", CurrentIsPassword=False)
    field = Mock(
        CurrentClassName="TextBox", CurrentIsOffscreen=False, CurrentIsPassword=case == "password"
    )
    name = Mock(CurrentIsPassword=False, CurrentIsOffscreen=False)
    toggle = Mock(CurrentIsOffscreen=False)
    controls = {key: Mock(CurrentIsEnabled=True, CurrentIsOffscreen=False) for key in C}
    controls.update(
        {
            C.VARIABLE_TEXT_BLOCK: label,
            C.PREVIEW: preview,
            C.SENSITIVE: checkbox,
            C.VARIABLE_NAME: name,
            C.VARIABLE_SENSITIVITY: toggle,
            C.VIEWER_TEXT: field,
        }
    )

    for key, button in controls.items():
        if key in _COMMANDS:
            button.CurrentProcessId = ui.pid
            button.CurrentAutomationId = key

    command_name, _, failure = case.partition(":")
    target = C[command_name] if failure else None
    resolutions = 0
    armed = False
    final = False
    cell_case = case.startswith("cell_")
    interference = case.partition("_return_")[2]
    editor_toggle = Mock(CurrentToggleState=0)

    def returning() -> bool:
        return C.VIEWER_CLOSE in events and C.VARIABLE_CANCEL not in events

    if target and failure == "disabled":
        controls[target].CurrentIsEnabled = False

    ui.one.side_effect = lambda key, *_: controls[key]
    other = {C.NUMERIC_INPUT, C.VIEWER_BOOLEAN, C.VIEWER_LIST, C.VIEWER_NUMBER, C.VIEWER_DATE}

    if cell_case:
        other.remove(C.VIEWER_LIST)
        other.add(C.VIEWER_TEXT)
        controls[C.VIEWER_LIST] = field
        kind.CurrentHelpText = "List of Text values"

    elif case == "paused_number":
        other.remove(C.NUMERIC_INPUT)
        other.add(C.VIEWER_TEXT)
        controls[C.NUMERIC_INPUT].CurrentClassName = "NumericUpDown"
        controls[C.NUMERIC_TEXT] = field

    elif case == "paused_date":
        other.remove(C.VIEWER_DATE)
        other.add(C.VIEWER_TEXT)
        controls[C.VIEWER_DATE] = field

    ui.by_id.side_effect = lambda key, *_: [] if key in other else [controls[key]]
    listing = Mock()
    ui.find.side_effect = lambda *args, **kw: [title, kind] if kw else [listing]
    provider = Mock(CurrentIsSelected=True, CurrentIsModal=True, CurrentToggleState=0)

    samples = 0

    if case.startswith("reload_"):
        expanded = ui.lib.ExpandCollapseState_Expanded
        collapsed = ui.lib.ExpandCollapseState_Collapsed
        provider.CurrentExpandCollapseState = expanded

        def collapse() -> None:
            provider.CurrentExpandCollapseState = collapsed

        def expand() -> None:
            provider.CurrentExpandCollapseState = expanded

            if case == "reload_panel":
                controls[C.VARIABLES_SIDE_PANEL_ITEM] = Mock()

        def materialize(key: C, *_: object) -> list[Mock]:
            nonlocal samples

            if key in (C.FLOW_VARIABLES_EXPANDER, C.LOCAL_VARIABLES_EXPANDER):
                samples += 1

                if samples == 2 and case == "reload_scope":
                    provider.CurrentIsSelected = False

                elif samples == 2 and case == "reload_tab":
                    controls[C.GLOBAL_TAB] = Mock()

                if samples < 3:
                    return []

                if samples == 4 and case == "reload_replaced":
                    controls[key] = Mock()

                if case == "reload_duplicate":
                    return [controls[key], Mock()]

            return [] if key in other else [controls[key]]

        def unique(key: C, *args: object) -> Mock:
            (control,) = materialize(key, *args)
            return control

        provider.Collapse.side_effect = collapse
        provider.Expand.side_effect = expand
        ui.by_id.side_effect = materialize
        ui.one.side_effect = unique

    current = node
    provider.FindItemByProperty.side_effect = lambda start, *_: None if start else current
    sensitive = Mock(CurrentToggleState=int(case == "sensitive"))
    value = Mock(CurrentIsReadOnly=case in ("wrong_role", "ready_text", "reload_group"))
    changed = False
    secret = "SYNTHETIC_" + case
    events: list[C] = []
    windows = {
        i: Mock(
            CurrentNativeWindowHandle=i,
            CurrentAutomationId=C.DIALOG_WINDOW,
            CurrentProcessId=ui.pid,
        )
        for i in (2, 3, 4)
    }
    windows[2].CurrentClassName = "Popup"
    opened = [2] if case == "preexisting" else []

    def change_editor() -> None:
        if interference in ("on", "persistent", "cleanup_failed"):
            editor_toggle.CurrentToggleState = 1

        elif interference == "indeterminate":
            editor_toggle.CurrentToggleState = 2

        elif interference == "offscreen":
            toggle.CurrentIsOffscreen = True

        elif interference == "removed":
            del controls[C.VARIABLE_SENSITIVITY]

        elif interference == "replaced":
            controls[C.VARIABLE_SENSITIVITY] = Mock(CurrentIsOffscreen=False)

        if interference == "persistent":
            sensitive.CurrentToggleState = 1

    def transition(key: C) -> None:
        events.append(key)

        if key == C.VARIABLE_MORE_ACTIONS_CONTEXT_MENU_BUTTON:
            opened.append(2)

        elif key == C.VARIABLE_EDIT:
            opened[:] = [3]

        elif key == C.VARIABLE_VIEW:
            opened.append(4)

            if case == "provider":
                raise ValueError(secret)

        elif key == C.VIEWER_CLOSE and case == "close_failed":
            raise ValueError(secret)

        elif key == C.VARIABLE_CANCEL and interference == "cleanup_failed":
            raise ValueError(secret)

        else:
            opened.pop()

            if interference and key == C.VIEWER_CLOSE:
                change_editor()

            elif interference and key == C.VARIABLE_CANCEL:
                # Cancel discards transient editor state before the row is checked.
                controls[C.VARIABLE_SENSITIVITY] = toggle
                toggle.CurrentIsOffscreen = False
                editor_toggle.CurrentToggleState = 0

        if key == target and failure == "accepted":
            raise ValueError(secret)

    def on_cell_read() -> None:
        nonlocal changed
        changed = True

    grid = _grid(ui, field, case, secret, on_cell_read)

    def pattern(control: Mock, key: str) -> Mock | None:
        nonlocal armed, resolutions

        if key == "VirtualizedItem":
            return provider if control is grid.cell and changed and case == "cell_virtual" else None

        current_cell: Mock = grid.cell

        if control is current_cell:
            return control

        if key == "Grid":
            return grid

        if key == "Invoke":
            action = next(k for k, v in controls.items() if v is control)

            if action == target:
                resolutions += 1
                armed = resolutions >= (
                    2 if failure == "late" and target in (C.VIEWER_CLOSE, C.VARIABLE_CANCEL) else 1
                )

                if failure == "owner" and target == _COMMANDS[0]:
                    node.CurrentProcessId += 1

                if failure == "late" and resolutions == 2:
                    control.CurrentIsEnabled = False

                elif failure == "hidden":
                    control.CurrentIsOffscreen = True

                elif failure == "replaced":
                    controls[action] = Mock(CurrentIsEnabled=True, CurrentIsOffscreen=False)

                elif failure == "missing":
                    return Mock(spec=[])

                elif failure == "invalid":
                    return Mock(Invoke=None)

            return Mock(Invoke=lambda: transition(action))

        if interference and control is toggle and key == "Toggle":
            if returning() and interference == "no_pattern":
                return None

            if returning() and interference == "exception":
                raise ValueError(secret)

            return editor_toggle

        if control is checkbox:
            return sensitive

        if control is name:
            return Mock(CurrentValue="X")

        if control is field:
            return value

        return provider

    def front() -> int:
        if (
            (samples >= 2 and case == "reload_focus")
            or (armed and failure == "front")
            or (final and case == "final_focus")
            or (changed and case == "focus")
        ):
            return 9

        return opened[-1] if opened and opened != [2] else 1

    def read(_: int) -> str:
        nonlocal changed, current
        changed = True

        if case == "during":
            field.CurrentIsPassword = True

        elif case == "toggle":
            provider.CurrentToggleState = 1

        elif case == "replace":
            controls[C.VIEWER_TEXT] = Mock()

        elif case == "scope":
            provider.CurrentIsSelected = False

        elif case == "rename":
            label.CurrentName = "Y"

        elif case == "recreate":
            current = Mock()

        elif case == "external_close":
            opened.pop()

        elif case == "popup":
            opened.append(2)

        elif case == "foreign":
            windows[4].CurrentProcessId = 0

        return secret

    def second() -> str:
        if case == "after":
            field.CurrentIsPassword = True

        return "other" if case == "mismatch" else secret

    def check() -> None:
        if (
            (samples >= 2 and case == "reload_cancel")
            or (changed and case in ("cancel", "cell_cancel"))
            or (armed and failure == "cancelled")
            or (final and case == "final_cancel")
            or (returning() and interference == "cancel")
        ):
            raise RuntimeError(secret)

    def document() -> Mock:
        if (final and case == "final_environment") or (changed and case == "environment"):
            raise ValueError(secret)

        return Mock()

    def children(*args: object) -> list[Mock]:
        if target and armed and failure == "late":
            controls[target].CurrentIsEnabled = False

        return [windows[i] for i in opened]

    ui._pattern.side_effect = pattern
    ui.uia.ElementFromHandle.side_effect = windows.__getitem__
    ui.gui.GetForegroundWindow.side_effect = front
    ui.window.passive_tooltip.return_value = False
    ui.gui.IsWindowEnabled.side_effect = lambda h: h == front()
    ui.gui.IsWindow.side_effect = lambda h: h in opened
    ui.gui.GetWindow.side_effect = lambda *_: 0 if armed and failure == "owner" else 1
    ui.gui.EnumWindows.side_effect = lambda cb, _: [cb(h, None) for h in opened]
    value.DocumentRange.GetText.side_effect = read
    getter = PropertyMock(side_effect=second)
    type(value).CurrentValue = getter
    job = _JOB

    if case in ("final_local", "reload_local"):
        job = api.Inspection(
            session_id="internal", variable=api.Selector(name="X", scope="local", subflow="Main")
        )

    elif cell_case:
        job = api.Inspection(session_id="internal", variable=_X, path=[25])

    command = Navigation(target=_TARGET, name=None, debug=job)

    state = "ready" if case in ("ready_text", "reload_group") else "paused"

    def inventory(*args: object, **kwargs: object) -> Scan:
        nonlocal final, current, listing, state
        final = changed and not opened

        if final:
            if case in ("final_scope", "final_local"):
                provider.CurrentIsSelected = False

            elif case == "final_group":
                controls[C.FLOW_VARIABLES_EXPANDER] = Mock()

            elif case == "final_item":
                current = Mock()

            elif case == "final_list":
                listing = Mock()

            elif case == "final_panel":
                controls[C.VARIABLES_SIDE_PANEL_ITEM] = Mock()

            elif case == "final_name":
                label.CurrentName = "Y"

            elif case == "final_state":
                state = "running"

            elif case == "final_protected":
                sensitive.CurrentToggleState = 1

            elif case == "final_preview":
                controls[C.PREVIEW] = Mock()

            elif case == "final_password":
                preview.CurrentIsPassword = True

        lost = (changed and case == "document") or (final and case == "final_window")

        return Scan(windows=[] if lost else [_WINDOW])

    def wait(probe: Mock, **_options: float) -> object:
        result = probe()

        if not result:
            raise TimeoutError(secret)

        return result

    with (
        patch.object(native, "Workspace", return_value=ui),
        patch.object(
            native,
            "_inspect",
            side_effect=inventory,
        ),
        patch.object(
            native,
            "_tab",
            side_effect=lambda *_: (
                "Other"
                if (changed and case == "tab") or (final and case == "final_tab")
                else "Main",
                False,
            ),
        ),
        patch.object(
            native,
            "_state",
            side_effect=lambda *_: "running" if changed and case == "execution" else state,
        ),
        patch.object(
            native,
            "monotonic",
            side_effect=lambda: (
                float("inf")
                if (final and case == "final_timeout")
                or (case == "reload_timeout" and samples >= 2)
                else 0
            ),
        ),
        patch.object(
            inspection,
            "monotonic",
            side_effect=lambda: (
                float("inf")
                if (changed and case == "timeout") or (returning() and interference == "timeout")
                else 0
            ),
        ),
        patch.object(inspection, "child_windows", side_effect=children),
        patch.object(inspection, "wait", side_effect=wait),
    ):
        scan = native.execute(Mock(), Mock(), command, Mock(), check, document)

    result = scan.debug
    assert isinstance(result, api.Detail)
    allowed = case in ("success", "provider", "paused_number", "paused_date", "ready_text")
    allowed = allowed or failure == "accepted" or case == "cell_ok"
    allowed = allowed or case in ("reload_group", "reload_local")

    if case.startswith("reload_"):
        provider.Collapse.assert_called_once()
        provider.Expand.assert_called_once()

        if not allowed:
            assert not events
            value.DocumentRange.GetText.assert_not_called()

    if interference:
        allowed = interference == "stable"
        failed = interference == "cleanup_failed"
        assert events == list(_COMMANDS)
        assert opened == ([3] if failed else [])

        if not allowed:
            assert result.status == ("UI_UNCONFIRMED" if failed else "UNAVAILABLE")
            assert result.content is None

    if target:
        cleanup = target in (C.VIEWER_CLOSE, C.VARIABLE_CANCEL)
        expected_entries = failure == "accepted" or (failure == "cancelled" and cleanup)
        assert events.count(target) == int(expected_entries)

    assert (result.status == "observed") == allowed

    if allowed:
        assert result.content
        expected = {"paused_number": "number", "paused_date": "datetime"}
        assert result.content.type == ("list" if cell_case else expected.get(case, "text"))

    if case in ("password", "sensitive", "preview_password", "preexisting"):
        value.DocumentRange.GetText.assert_not_called()

    if case in ("during", "toggle", "replace", "cancel", "timeout"):
        getter.assert_not_called()

    if case in ("close_failed", "popup", "foreign", "focus"):
        assert result.status == "UI_UNCONFIRMED"

    if allowed or case in ("cancel", "timeout", "mismatch", "after", "toggle"):
        assert not opened and events[-2:] == [C.VIEWER_CLOSE, C.VARIABLE_CANCEL]

    if case == "external_close":
        assert not opened and C.VIEWER_CLOSE not in events and result.status == "UNAVAILABLE"

    assert len(events) == len(set(events))
    request = Request(generation=1, sequence=1, command=command)
    response = Response(generation=1, sequence=1, scan=scan)
    wire = frame(response)
    checked = Response.model_validate_json(wire[4:]).checked(request)

    async def project() -> str:
        scanner = AsyncMock()
        scanner.scan.return_value = checked
        sessions = Sessions(scanner)
        sessions._bindings["s"] = Session(_TARGET, None)
        params = types.CallToolRequestParams(
            name="desktop_variable_inspect",
            arguments={
                "session_id": "s",
                **job.variable.model_dump(exclude_none=True),
                **({"path": [25]} if cell_case else {}),
            },
        )
        direct = await sessions.debug_request(api.Inspect.model_validate(params.arguments))
        assert (secret in direct.model_dump_json()) == allowed

        reply = await server.session_call(sessions, params)
        await sessions.close()
        assert (secret in str(reply.content)) == allowed

        return str(reply.structured_content)

    for model in (scan, result, checked):
        assert secret not in str(model) and secret not in repr(model)

    for projection in (scan.model_dump_json(), response.model_dump_json()):
        assert (secret in projection) == allowed

    assert (secret.encode() in wire) == allowed
    assert (secret in asyncio.run(project())) == allowed
    assert secret not in caplog.text


@pytest.mark.parametrize(
    "case",
    [
        "page",
        "index",
        "first",
        "boundary",
        "next",
        "partial",
        "changed",
        "password",
        "wrong_row",
        "resized",
        "empty",
        "oversized",
        "changed_suffix",
    ],
)
def test_grid(case: str) -> None:
    """Request only the addressed text cells and reject inconsistent repeated samples."""
    ui = Mock()
    ui.pid = 1
    ui.lib.ToggleState_Off = 0
    ui.uia.CompareElements.side_effect = lambda a, b: a is b
    grid = Mock(CurrentRowCount=321, CurrentColumnCount=2, CurrentToggleState=0)
    field = Mock()
    indices = {"index": 320, "first": 0, "boundary": 24, "next": 25}
    index = case in indices
    start = 320 if case == "partial" else 25
    job = api.Inspection(
        session_id="s",
        variable=_X,
        path=[indices[case]] if index else None,
        offset=None if index else start,
        limit=None if index else 2,
    )
    viewer = Mock(CurrentNativeWindowHandle=ui.gui.GetForegroundWindow.return_value)
    seen: list[int] = []
    previous = Mock()

    def cell(row: int, column: int) -> Mock:
        nonlocal previous
        assert column == 1
        seen.append(row)

        if len(seen) % 2 == 0:
            return previous
        item = str(row)

        if case == "changed" and len(seen) > 2:
            item = "new"

        elif case == "resized":
            grid.CurrentRowCount += 1

        elif case == "oversized" and row == start:
            item = "x" * (api.MAX_PREVIEW + 1)

        elif case == "changed_suffix":
            item = "x" * api.MAX_PREVIEW + str(len(seen))

        elif case == "empty":
            item = ""

        previous = Mock(
            CurrentControlType=ui.lib.UIA_CustomControlTypeId,
            CurrentClassName="DataGridCell",
            CurrentProcessId=1,
            CurrentRow=row + int(case == "wrong_row"),
            CurrentColumn=1,
            CurrentIsReadOnly=True,
            CurrentIsPassword=case == "password",
            CurrentContainingGrid=field,
            CurrentValue=item,
        )

        return previous

    grid.GetItem.side_effect = cell

    def pattern(control: Mock, key: str) -> Mock | None:
        if key == "VirtualizedItem":
            return None

        return control if key in ("GridItem", "Value") else grid

    ui._pattern.side_effect = pattern
    ui.one.return_value.CurrentIsOffscreen = False
    reader = inspection.Viewer(ui, Mock(), job, Mock(), Mock(), Mock(), float("inf"))

    if not index and case not in ("page", "partial", "empty", "oversized"):
        with pytest.raises(Refused):
            reader._page(field, Mock(), Mock(), viewer, ui.one.return_value)

        return

    page = reader._page(field, Mock(), Mock(), viewer, ui.one.return_value)
    rows = [indices[case]] if index else list(range(start, min(321, start + 2)))
    assert seen == [row for row in rows for _ in range(2)] * 2
    if case == "oversized":
        assert page.clipped == [start] and page.truncated
        assert page.items == ["x" * api.MAX_PREVIEW, str(start + 1)]

    else:
        assert not page.clipped and not page.truncated
        assert page.items == (["", ""] if case == "empty" else [str(i) for i in rows])

    assert page.has_more == (rows[-1] < 320)
    assert page.next_offset == (rows[-1] + 1 if page.has_more else None)
    result = api.Detail(
        status="observed",
        variable=_X,
        active_subflow="Main",
        execution_status="paused",
        path=job.path,
        content=page,
    )
    assert result.compatible(job)
    assert not result.compatible(_JOB)


def test_worker_loss() -> None:
    """Do not infer cleanup from a missing receipt or reissue the request."""

    async def run() -> None:
        scanner = AsyncMock()
        scanner.scan.return_value = Scan(failure="AUTOMATION_TIMEOUT")
        sessions = Sessions(scanner)
        sessions._bindings["s"] = Session(_TARGET, None)
        stale = await sessions.debug_request(api.Inspect(session_id="s", variable_ref="obsolete"))
        assert stale.status == "STALE_REFERENCE"
        scanner.scan.assert_not_awaited()
        outcome = await sessions.debug_request(
            api.Inspect(session_id="s", name="X", scope="global")
        )
        assert outcome.status == "UI_UNCONFIRMED"
        scanner.scan.assert_awaited_once()
        await sessions.close()

    asyncio.run(run())


@pytest.mark.parametrize("case", ["direct", "duplicate", "removed", "owner", "replaced", "process"])
def test_sensitivity_scope(case: str) -> None:
    """Reject a different control or owner even when the original toggle still reports Off."""
    ui = Mock(pid=1)
    ui.uia.CompareElements.side_effect = lambda a, b: a is b
    editor = Mock()
    panel = Mock(CurrentClassName="ScrollViewer", CurrentProcessId=2 if case == "process" else 1)
    original = Mock()
    parent = ui.uia.RawViewWalker.GetParentElement
    parent.side_effect = [panel, editor, Mock() if case == "owner" else editor]
    reader = inspection.Viewer(ui, Mock(), _JOB, Mock(), Mock(), Mock(), float("inf"))

    if case == "process":
        with pytest.raises(Refused):
            reader._sensitivity(editor, original)

        return

    resolve = reader._sensitivity(editor, original)
    ui.find.return_value = [original]
    assert resolve() is original
    ui.find.assert_called_once_with(
        panel, "AutomationId", C.VARIABLE_SENSITIVITY.value, direct=True
    )

    if case == "direct":
        assert resolve() is original
        return

    ui.find.return_value = {
        "duplicate": [original, Mock()],
        "removed": [],
        "owner": [original],
        "replaced": [Mock()],
    }[case]

    with pytest.raises((Refused, ValueError)):
        resolve()


@pytest.mark.parametrize(
    "change",
    [
        {"operation": "cell", "column": True},
        {"operation": "row", "row": -1},
        {"operation": "page", "columns": []},
        {"operation": "page", "columns": [0, 0]},
        {"operation": "page", "columns": list(range(17))},
        {"operation": "tail", "offset": 1},
        {"operation": "info", "limit": 1},
        {"operation": "row", "column": "Id", "row": 0},
        {"operation": "head", "row": 2},
        {"operation": "page", "limit": -1},
        {"operation": "all"},
        {"group": "input", "variable_ref": "other"},
    ],
)
def test_projection_validation(change: dict[str, object]) -> None:
    """Reject ambiguous projections before dispatch."""
    schema = Draft202012Validator(api.Inspect.model_json_schema())
    assert not schema.is_valid({"session_id": "s", "name": "Items", "scope": "global", **change})

    with pytest.raises(ValidationError):
        api.Inspect.model_validate(
            {"session_id": "s", "name": "Items", "scope": "global", **change}
        )


def _table(
    count: int = 10000, headers: tuple[str, ...] = ("Id", "2", "C"), record: bool = False
) -> tuple[Grid, Mock]:
    field = Mock()
    provider = Mock(CurrentRowCount=count, CurrentColumnCount=len(headers) + int(not record))
    ui = Mock()
    grid = Grid(ui, field, provider, count, provider.CurrentColumnCount, Mock())
    names = Mock(Length=grid.width)
    labels = headers if record else ("#", *headers)
    names.GetElement.side_effect = lambda i: Mock(
        CurrentName=labels[i], CurrentClassName="DataGridColumnHeader"
    )
    ui._pattern = Mock(return_value=Mock(GetCurrentColumnHeaders=Mock(return_value=names)))
    read = Mock(side_effect=lambda i, j: str(i) if not j else f"{i}.{j}")
    return grid, read


@pytest.mark.parametrize(
    ("query", "start", "size"),
    [
        ({"operation": "head"}, 0, 5),
        ({"operation": "tail"}, 9995, 5),
        ({"operation": "page", "offset": 500, "limit": 10}, 500, 10),
        ({"operation": "row", "row": 8542}, 8542, 1),
        ({"operation": "page", "offset": 9998}, 9998, 2),
        ({"operation": "page", "offset": 10000}, 10000, 0),
    ],
)
def test_projection(query: dict[str, object], start: int, size: int) -> None:
    """Prove distant access by recording every grid coordinate."""
    job = api.Inspection.model_validate(
        {"session_id": "s", "variable": _X, "columns": [2, "2"], **query}
    )
    grid, read = _table()

    with patch.object(grid, "read", read):
        page = grid.table(job, False)

    assert page.matches(job) and not page.truncated and page.offset == start
    assert page.rows == [[f"{i}.3", f"{i}.2"] for i in range(start, start + size)]
    assert [c.args for c in read.call_args_list] == [
        (i, j) for i in range(start, start + size) for j in (0, 3, 2)
    ]
    assert not page.model_copy(update={"next_offset": 42}).matches(job)
    assert not page.model_copy(update={"columns": page.columns[::-1]}).matches(job)


def test_projection_info() -> None:
    """Keep metadata independent of row count, values and inferred types."""
    for count in (0, 1, 10000):
        grid, read = _table(count)

        with patch.object(grid, "read", read):
            info = grid.table(_JOB, False)

        read.assert_not_called()
        assert info.matches(_JOB) and info.row_count == count and info.rows is None

    grid, _ = _table(headers=tuple(map(str, range(150))))
    assert grid.table(_JOB, False).truncated

    with pytest.raises(Unavailable, match="width"):
        grid.table(_JOB.model_copy(update={"operation": "head"}), False)


@pytest.mark.parametrize("label", ["viewer_list_matrix", "viewer_list_general"])
def test_nested_list(label: str) -> None:
    """Open only the selected inner list, then read one display cell."""
    job = api.Inspection(session_id="s", variable=_X, path=[1, 0])
    ui = Mock()
    field = Mock(
        CurrentAutomationId=C.VIEWER_LIST, CurrentIsPassword=False, CurrentIsOffscreen=False
    )
    ui.find.return_value = [field]
    reader = inspection.Viewer(ui, Mock(), job, Mock(), Mock(), Mock(), float("inf"))
    outer = Mock(width=2, height=2, editable=False)
    inner = Mock(width=2, height=2, editable=False)
    inner.read.return_value = "C"

    def navigate(*args: object) -> None:
        assert args[-1] == "X[1]"
        reader.breadcrumb = "X[1]"

    with (
        patch.object(reader, "_authorize"),
        patch.object(reader, "_confirm_grid"),
        patch.object(
            reader,
            "_title",
            side_effect=[
                [Mock(CurrentHelpText=LABEL[label])],
                [Mock(CurrentHelpText=LABEL["viewer_list_text"])],
            ],
        ),
        patch.object(reader, "_grid", side_effect=[outer, inner]),
        patch.object(reader, "_more", side_effect=navigate),
    ):
        result = reader._navigate(Mock(), Mock(), Mock())

    assert isinstance(result, api.Property) and result.value == "C"
    outer.read.assert_not_called()
    inner.read.assert_called_once_with(0, 1)


def test_binary_metadata() -> None:
    """Bind the metadata key to the selected variable and omit the display payload."""
    ui = Mock()
    ui.find.return_value = [Mock(CurrentIsPassword=False, CurrentIsOffscreen=False)]
    reader = inspection.Viewer(ui, Mock(), _JOB, Mock(), Mock(), Mock(), float("inf"))
    grid = Mock(width=2, height=1)
    grid.read.side_effect = [".X", "Byte [0]", ".Other"]

    with (
        patch.object(reader, "_authorize"),
        patch.object(reader, "_confirm_grid"),
        patch.object(reader, "_title", return_value=[Mock(CurrentHelpText=LABEL["viewer_binary"])]),
        patch.object(reader, "_grid", return_value=grid),
    ):
        result = reader._navigate(Mock(), Mock(), Mock())
        assert isinstance(result, api.Structure) and result.byte_count == 0

        with pytest.raises(Refused):
            reader._navigate(Mock(), Mock(), Mock())


def test_cell_snapshot() -> None:
    """Renew structural evidence on each check and reject a recycled coordinate."""
    ui = Mock(pid=1)
    ui.uia = Mock(spec=Runtime, CompareElements=Mock())
    ui.uia.CompareElements.side_effect = lambda a, b: a is b
    owner = Mock()
    grid = Grid(ui, owner, Mock(), 10, 2, Mock())
    cell = Mock()
    ui._pattern.return_value.CurrentContainingGrid = owner
    snapshot = cell.BuildUpdatedCache.return_value
    snapshot.CachedProcessId = 1
    snapshot.CachedClassName = "DataGridCell"
    snapshot.CachedControlType = ui.lib.UIA_CustomControlTypeId
    snapshot.CachedIsPassword = False
    snapshot.GetCachedPropertyValue.side_effect = [False, 8, 1, False, 9, 1]
    grid.validate(cell, 8, 1)

    with pytest.raises(Refused):
        grid.validate(cell, 8, 1)

    assert cell.BuildUpdatedCache.call_count == 2
    assert "ValueValue" not in ui.uia.properties.call_args.args


def test_distant_column() -> None:
    """Read a single selected header twice and never scan the omitted columns."""
    grid, read = _table(headers=tuple(map(str, range(151))))
    job = api.Inspection(session_id="s", variable=_X, operation="cell", column=150, row=8542)
    assert isinstance(grid.ui._pattern, Mock)
    headers = grid.ui._pattern.return_value.GetCurrentColumnHeaders.return_value

    with patch.object(grid, "read", read):
        page = grid.table(job, False)

    assert page.matches(job) and page.rows == [["8542.151"]]
    assert [c.args[0] for c in headers.GetElement.call_args_list] == [0, 151, 0, 151]
    assert [c.args for c in read.call_args_list] == [(8542, 0), (8542, 151)]
    named = job.model_copy(update={"column": "150"})
    assert not page.matches(named)

    with pytest.raises(Unavailable, match="width"):
        grid.table(named, False)


def test_key_page() -> None:
    """Resolve only the requested key positions, without opening their values."""
    job = api.Inspection(session_id="s", variable=_X, operation="page", offset=25)
    reader = inspection.Viewer(Mock(), Mock(), job, Mock(), Mock(), Mock(), float("inf"))
    grid = Mock(width=2, height=40)
    grid.headers.return_value = [LABEL["viewer_name"], LABEL["viewer_value"]]
    grid.read.side_effect = lambda i, j, key: str(i) if key and j == 0 else None
    result = reader._properties(grid, {LABEL["viewer_object"]}, None, 0)
    assert isinstance(result, api.Structure)
    assert result.keys == ["25", "26", "27", "28", "29"] and grid.read.call_count == 5
    assert result.has_more and result.next_offset == 30 and not result.truncated
    receipt = api.Detail(
        status="observed",
        variable=_X,
        active_subflow="Main",
        execution_status="paused",
        content=result,
    )
    assert receipt.compatible(job)
    assert not receipt.compatible(job.model_copy(update={"offset": 26}))


def test_list_continuation() -> None:
    """Reject invented clipping, missing progress and inconsistent continuation."""
    page = dict(
        type="list",
        total=5,
        offset=2,
        items=["A", "B"],
        complete=False,
        has_more=True,
        next_offset=4,
    )
    api.ListPage.model_validate(page)

    for change in (
        {"next_offset": 5},
        {"has_more": False},
        {"items": [], "next_offset": 2},
        {"truncated": True, "clipped": [2]},
    ):
        with pytest.raises(ValidationError):
            api.ListPage.model_validate({**page, **change})


def test_record() -> None:
    """Resolve a standalone field without a source table or source row index."""
    grid, read = _table(1, ("", "Å.%[2]", "2"), True)
    job = api.Inspection(session_id="s", variable=_X, operation="cell", column="Å.%[2]")

    with patch.object(grid, "read", read):
        result = grid.table(job, True)

    assert result.matches(job) and result.rows == [["0.1"]]
    read.assert_called_once_with(0, 1)
    assert not result.matches(job.model_copy(update={"row": 0}))


@pytest.mark.parametrize(
    ("query", "reason"),
    [
        ({"operation": "cell", "column": "Id", "row": 0}, "ambiguous"),
        ({"operation": "cell", "column": "Unknown", "row": 0}, "column"),
        ({"operation": "cell", "column": 3, "row": 0}, "column"),
        ({"operation": "row", "row": 10000}, "index"),
        ({"operation": "cell", "column": 1}, "unsupported"),
        ({"operation": "head", "columns": [2, "2"]}, "ambiguous"),
    ],
)
def test_refusal(query: dict[str, object], reason: str) -> None:
    """Keep diagnostics independent of headers and cell content."""
    grid, _ = _table(headers=("Id", "Id", "2"))
    job = api.Inspection.model_validate({"session_id": "s", "variable": _X, **query})

    with pytest.raises(Unavailable, match=reason):
        grid.table(job, False)


def test_projection_budget() -> None:
    """Measure escaped UTF-8 and resume at the first omitted row."""
    grid, _ = _table(headers=tuple(map(str, range(api.MAX_COLUMNS))))
    value = '😀\x01"\\' * 600
    job = api.Inspection(session_id="s", variable=_X, operation="page", limit=25)

    with patch.object(grid, "read", lambda i, j: value if j else str(i)):
        page = grid.table(job, False)
        assert page.rows and page.truncated and page.next_offset == len(page.rows) < 25
        assert page.matches(job) and len(page.clipped) == len(page.rows) * grid.width - len(
            page.rows
        )
        assert page.rows[0][0] == value[: api.MAX_PREVIEW]
        second = grid.table(job.model_copy(update={"offset": page.next_offset}), False)

    assert second.offset == len(page.rows)
    detail = api.Detail(
        status="observed",
        variable=_X,
        active_subflow="Main",
        execution_status="ready",
        content=page,
    )
    assert detail.compatible(job)
    assert len(detail.model_dump_json().encode()) <= api.MAX_BYTES
    assert (
        len(server._success(detail, include_nulls=True).model_dump_json().encode())
        < 2 * 1024 * 1024
    )


def test_path_identity() -> None:
    """Do not evaluate property names or coerce textual indices."""
    job = api.Inspection(session_id="s", variable=_X, path=["Orders", 0, "A.B[%]'", "0"])
    detail = api.Detail(
        status="observed",
        variable=_X,
        active_subflow="Main",
        execution_status="paused",
        path=job.path,
        content=api.Property(type="display", value="", truncated=False),
    )
    assert detail.compatible(job)
    assert not detail.compatible(job.model_copy(update={"path": ["Orders", 0, "A.B[%]'", 0]}))
    assert not detail.compatible(job.model_copy(update={"group": "input"}))
    assert not detail.compatible(job.model_copy(update={"operation": "info"}))


@pytest.mark.parametrize("group", ["input", "output", "flow"])
def test_group_schema(group: str) -> None:
    """Keep named arguments separate from reference identity and literal paths."""
    schema = Draft202012Validator(api.Inspect.model_json_schema())
    args = {
        "session_id": "s",
        "group": group,
        "scope": "local",
        "name": "Orders",
        "subflow": "Calc",
        "path": ["Lines", 0],
        "operation": "head",
        "columns": [0, "0"],
    }
    schema.validate(args)
    assert api.Inspect.model_validate(args).group == group
    schema.validate(
        {"session_id": "s", "variable_ref": "V", "operation": "cell", "column": "Status"}
    )
    assert not schema.is_valid({"session_id": "s", "variable_ref": "V", "group": group})


@pytest.mark.parametrize("flag", [True, False])
def test_selection(flag: bool) -> None:
    """Never select or expand a Boolean entry to read it."""
    ui = Mock()
    field = Mock()
    item = Mock(CurrentName=f"[{flag}, {flag}]", CurrentClassName="ListBoxItem")
    selection = Mock(Length=1)
    selection.GetElement.return_value = item
    provider = Mock(CurrentSelectionContainer=field, CurrentIsSelected=True)
    provider.GetCurrentSelection.return_value = selection
    ui._pattern.return_value = provider
    ui.uia.CompareElements.side_effect = lambda a, b: a is b
    reader = inspection.Viewer(ui, Mock(), _JOB, Mock(), Mock(), Mock(), float("inf"), True)
    assert reader._selected(field, Mock()).value is flag
    provider.Select.assert_not_called()
    provider.CurrentSelectionContainer = Mock()

    with pytest.raises(Refused):
        reader._selected(field, Mock())


def test_virtual_cell() -> None:
    """Materialize just the selected item and validate the replacement twice."""
    grid, _ = _table()
    virtual = Mock()
    ui = Mock(pid=1)
    grid.ui = ui
    placeholder = Mock()
    cell = Mock(
        CurrentProcessId=1,
        CurrentControlType=ui.lib.UIA_CustomControlTypeId,
        CurrentClassName="DataGridCell",
        CurrentIsPassword=False,
        CurrentIsReadOnly=True,
        CurrentValue="ok",
        CurrentRow=8542,
        CurrentColumn=2,
        CurrentContainingGrid=grid.field,
    )
    ui.uia.CompareElements.side_effect = lambda a, b: a is b
    ui._pattern.side_effect = lambda e, k: (
        virtual if e is placeholder else None if k == "VirtualizedItem" else e
    )
    grid.provider.GetItem.side_effect = [placeholder, cell, cell]
    assert grid.read(8542, 2) == "ok"
    virtual.Realize.assert_called_once_with()
    assert all(c.args == (8542, 2) for c in grid.provider.GetItem.call_args_list)
