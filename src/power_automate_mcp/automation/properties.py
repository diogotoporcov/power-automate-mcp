"""Inspect native occurrence commands and verify metadata edits by independent recopy."""

from typing import TYPE_CHECKING, Any

from .. import editing as ed
from ..canvas import Block
from ..designer import WORKSPACE, CanvasControl, Control
from ..robin import boundary, metadata, signature
from .functions import Functions
from .panels import Refused, require

if TYPE_CHECKING:
    from .authoring import Editor


def visible(ui: Functions, menu: Any, key: Control) -> Any:
    """Exclude hidden templates and ambiguous controls."""
    items = [
        x
        for x in ui.by_id(key, menu)
        if not x.CurrentIsOffscreen and x.CurrentClassName == "MenuItem"
    ]

    return items[0] if len(items) == 1 else None


def offered(item: Any) -> bool:
    """Report only a visible, enabled menu item."""
    return bool(item and item.CurrentIsEnabled and not item.CurrentIsOffscreen)


def state(item: Any, logging: bool) -> bool | None:
    """Infer current state only from an available localized inverse command."""
    if not offered(item):
        return None

    kind = "logging" if logging else "action"

    if item.CurrentName == WORKSPACE["enable_" + kind]:
        return False

    if item.CurrentName == WORKSPACE["disable_" + kind]:
        return True

    return None


def describe(editor: "Editor", menu: Any, row: str) -> ed.Details:
    """Corroborate Robin states with the actual menu for this occurrence."""
    ui = editor.ui
    attrs, body = metadata(row)
    enable = visible(ui, menu, Control.ENABLE_ACTIONS)
    log = visible(ui, menu, Control.ENABLE_LOGGING)
    rename = visible(ui, menu, Control.RENAME_ACTION)
    enabled = state(enable, False)
    logging = state(log, True)
    native = signature(body)
    node = ui.selected_nodes()[0]
    labels = ui.by_id(CanvasControl.FRIENDLY, node)
    display = labels[0].CurrentName if len(labels) == 1 else None
    block = ui.selection_rows[editor.start].action.block

    if editor.scope:
        block = Block(
            expanded=block.expanded if block else None,
            action_count=len(editor.scope.rows) - 2,
            end_position=editor.scope.last,
        )

    if enabled == body.startswith("DISABLE "):
        enabled = None

    if logging is not None and attrs.get("@@EnableLogging", "True") != str(logging):
        logging = None

    available = ed.Commands(
        set_enabled=offered(enable), set_logging=offered(log), rename=offered(rename), set_note=None
    )
    caps = ed.Commands(
        set_enabled=available.set_enabled or None,
        set_logging=available.set_logging or None,
        rename=available.rename or None,
        set_note=True if native == "SET" or "@@CustomNote" in attrs else None,
    )

    return ed.Details(
        position=editor.start,
        display_name=display or ui.selection_rows[editor.start].action.name,
        custom_name=attrs.get("@@CustomName"),
        signature=native,
        enabled=enabled,
        logging_enabled=logging,
        note=attrs.get("@@CustomNote"),
        boundary=boundary(row) or None,
        block=block,
        capabilities=caps,
        available=available,
    )


def open_menu(editor: "Editor", wanted: list[int], total: int) -> Any:
    """Open the selected context menu and revalidate its owner."""
    ui = editor.ui
    ui.unmodified()
    editor.guard(total, wanted, editor.revision)
    editor.clip.unchanged()
    ui.key_message(ui.window.con.VK_APPS)
    menu = ui.context_popup()
    ui.verify_environment()
    editor.check_reference()
    editor.guard(total, wanted, editor.revision, menu=True)

    return menu


def inspect_or_update(
    editor: "Editor", request: ed.Inspection, first: int, last: int, total: int
) -> str:
    """Plan a single desired-state dispatch and verify every selected operand."""
    ui = editor.ui
    sparse = (
        sorted(request.positions) if isinstance(request, ed.State) and request.positions else None
    )

    if (
        editor.job.selection
        and len(editor.job.selection) != last - first + 1
        and request.target == "line"
    ):
        sparse = editor.job.selection

    wanted = sparse or list(range(first, last + 1))
    rows = editor.read(first, last, total, sparse)
    editor.count = len(rows)

    if editor.scope:
        editor.scope.verify(rows, ui.selection_ids)

    if isinstance(request, ed.Properties):
        if boundary(rows[0]) in {"IF", "BLOCK", "LOOP", "**REGION"}:
            original = ui.selection_ids[first]
            editor.block(first, total)
            assert editor.scope
            require(
                editor.scope.identities[0] == original and editor.scope.rows[0] == rows[0],
                "SOURCE_CHANGED",
            )
            require(
                editor.read(first, last, total) == rows and ui.selection_ids[first] == original,
                "SOURCE_CHANGED",
            )

        menu = open_menu(editor, wanted, total)
        editor.details = describe(editor, menu, rows[0])

        return "observed"

    decoded = [metadata(row) for row in rows]

    if isinstance(request, ed.State):
        editor.incompatible = [
            n
            for n, row, (_, body) in zip(wanted, rows, decoded, strict=True)
            if signature(body) in {None, "**REGION", "**ENDREGION"} or (sparse and boundary(row))
        ]
        require(not editor.incompatible, "COMMAND_UNAVAILABLE")

    if isinstance(request, ed.SetEnabled):
        editor.check(rows)

    expected = []
    changed: list[int] = []
    satisfied: list[int] = []

    for n, before in zip(wanted, decoded, strict=True):
        attrs, body = before[0].copy(), before[1]
        token = signature(body)
        require(token and not token.startswith("**"), "COMMAND_UNAVAILABLE")

        if isinstance(request, ed.SetEnabled):
            body = (
                body.removeprefix("DISABLE ")
                if request.enabled
                else "DISABLE " + body.removeprefix("DISABLE ")
            )
            key = Control.ENABLE_ACTIONS

        elif isinstance(request, ed.SetLogging):
            require(attrs.get("@@EnableLogging", "True") in ("True", "False"), "UNCONFIRMED")
            key = Control.ENABLE_LOGGING

            if request.enabled and attrs.get("@@EnableLogging") == "False":
                attrs.pop("@@EnableLogging")

            elif not request.enabled:
                attrs["@@EnableLogging"] = "False"

        expected.append((attrs, body))

        if before == expected[-1]:
            satisfied.append(n)
        else:
            changed.append(n)

    _apply_menu(editor, request, total, wanted, key, changed, satisfied)

    if changed:
        require(editor.sent, "UNCONFIRMED")
        editor.observe(total)
        observed = editor.read(first, last, total, sparse)
        actual = [metadata(row) for row in observed]

        if isinstance(request, ed.State):
            editor.modified = []
            editor.inconclusive = []

            for n, seen, goal in zip(wanted, actual, expected, strict=True):
                if seen == goal:
                    editor.modified.append(n)
                else:
                    editor.inconclusive.append(n)

        require(actual == expected, "CONTENT_UNCONFIRMED")

    editor.modified = changed
    editor.satisfied = satisfied

    return "updated" if changed else "unchanged"


def _apply_menu(
    editor: "Editor",
    request: ed.SetEnabled | ed.SetLogging,
    total: int,
    wanted: list[int],
    key: Control,
    changed: list[int],
    satisfied: list[int],
) -> None:
    ui = editor.ui
    logging = isinstance(request, ed.SetLogging)

    menu = open_menu(editor, wanted, total)
    item = visible(ui, menu, key)

    if isinstance(request, ed.State):
        if changed and satisfied:
            editor.satisfied = satisfied
            editor.incompatible = changed
            raise Refused("AMBIGUOUS_TARGET")

        require(
            state(item, logging) is (not request.enabled if changed else request.enabled),
            "COMMAND_UNAVAILABLE",
        )

    if changed:
        require(offered(item), "COMMAND_DISABLED")
        action = ui.invoke(item)
        ui.verify_environment()
        editor.check_reference()
        editor.guard(total, wanted, editor.revision, menu=True)
        require(offered(item), "COMMAND_DISABLED")

        if isinstance(request, ed.State):
            require(state(item, logging) is (not request.enabled), "SOURCE_CHANGED")
            editor.inconclusive = changed

        editor.dispatch(action, editor.revision)
