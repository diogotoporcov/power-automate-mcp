"""Classify every public name explicitly and freeze the advertised dispatch boundary."""

from enum import Enum, auto
from typing import Final

from mcp import types

from .access import Category
from .modes import Mode


class Effect(Enum):
    """Describe the strongest effect of any supported invocation."""

    LOCAL = auto()
    OBSERVE = auto()
    WAIT = auto()
    ADD = auto()
    CHANGE = auto()

    def allowed(self, mode: Mode) -> bool:
        """Decide access without consulting client hints or request arguments."""
        return (
            mode == Mode.FULL
            or self == Effect.LOCAL
            or (mode == Mode.READ_ONLY and self == Effect.OBSERVE)
        )

    def annotations(self) -> types.ToolAnnotations:
        """Omit inapplicable mutation hints on passive tools."""
        if self in (Effect.LOCAL, Effect.OBSERVE, Effect.WAIT):
            return types.ToolAnnotations(read_only_hint=True, open_world_hint=self != Effect.LOCAL)

        # Even desired-state updates can repeat navigation or replace clipboard contents.
        return types.ToolAnnotations(
            read_only_hint=False,
            open_world_hint=True,
            destructive_hint=self == Effect.CHANGE,
            idempotent_hint=False,
        )


# Verifying an edit can copy existing Robin with embedded UI resources.
_TRANSFER: Final[tuple[Category, ...]] = ("clipboard", "action_source", "ui_elements")
_EDIT: Final[tuple[Category, ...]] = (*_TRANSFER, "diagnostics")

_TOOLS: Final[dict[str, tuple[Effect, tuple[Category, ...]]]] = {
    "desktop_action_search": (Effect.LOCAL, ()),
    "desktop_action_describe": (Effect.LOCAL, ()),
    "desktop_regex_validate": (Effect.LOCAL, ()),
    "desktop_regex_match": (Effect.LOCAL, ()),
    "desktop_regex_replace": (Effect.LOCAL, ()),
    "desktop_action_serialize": (Effect.LOCAL, ()),
    "desktop_session_discover": (Effect.OBSERVE, ()),
    "desktop_session_bind": (Effect.OBSERVE, ()),
    "desktop_designer_status": (Effect.OBSERVE, ()),
    "desktop_flow_create": (Effect.ADD, ()),
    "desktop_flow_copy": (Effect.ADD, ()),
    "desktop_template_create": (Effect.ADD, ()),
    "desktop_subflow_create": (Effect.ADD, ()),
    "desktop_subflow_paste": (Effect.ADD, _TRANSFER),
    "desktop_subflow_list": (Effect.CHANGE, ()),
    "desktop_subflow_select": (Effect.CHANGE, ()),
    "desktop_action_read": (Effect.CHANGE, ()),
    "desktop_designer_run": (Effect.CHANGE, ()),
    "desktop_designer_pause": (Effect.CHANGE, ()),
    "desktop_designer_resume": (Effect.CHANGE, ()),
    "desktop_designer_stop": (Effect.CHANGE, ()),
    "desktop_designer_debug_status": (Effect.CHANGE, ()),
    "desktop_breakpoint_list": (Effect.CHANGE, ()),
    "desktop_breakpoint_set": (Effect.CHANGE, ()),
    "desktop_designer_step": (Effect.CHANGE, ()),
    "desktop_variable_create": (Effect.CHANGE, ("variable_values",)),
    "desktop_variable_edit": (Effect.CHANGE, ("variable_values",)),
    "desktop_variable_delete": (Effect.CHANGE, ("variable_values",)),
    "desktop_variable_set_pinned": (Effect.CHANGE, ("variable_values",)),
    "desktop_variable_reset": (Effect.CHANGE, ("variable_values",)),
    "desktop_variable_clear_values": (Effect.CHANGE, ("variable_values",)),
    "desktop_variable_read": (Effect.ADD, ("variable_values",)),
    "desktop_variable_inspect": (Effect.ADD, ("variable_values",)),
    "desktop_designer_wait": (Effect.WAIT, ()),
    "desktop_designer_publish": (Effect.CHANGE, ()),
    "desktop_designer_save": (Effect.CHANGE, ()),
    "desktop_designer_save_as": (Effect.ADD, ()),
    "desktop_designer_discard_changes": (Effect.CHANGE, ()),
    "desktop_designer_close": (Effect.CHANGE, ()),
    "desktop_designer_update_view": (Effect.CHANGE, ()),
    "desktop_console_open": (Effect.CHANGE, ()),
    "desktop_console_navigate": (Effect.CHANGE, ()),
    "desktop_console_refresh": (Effect.CHANGE, ()),
    "desktop_flow_list": (Effect.CHANGE, ()),
    "desktop_flow_edit": (Effect.CHANGE, ()),
    "desktop_flow_rename": (Effect.CHANGE, ()),
    "desktop_flow_run": (Effect.CHANGE, ()),
    "desktop_flow_stop": (Effect.CHANGE, ()),
    "desktop_template_list": (Effect.CHANGE, ()),
    "desktop_environment_current": (Effect.CHANGE, ()),
    "desktop_environment_list": (Effect.CHANGE, ()),
    "desktop_environment_select": (Effect.CHANGE, ()),
    "desktop_flow_search": (Effect.CHANGE, ("action_source", "ui_elements")),
    "desktop_variable_list": (Effect.CHANGE, ()),
    "desktop_variable_find_usages": (Effect.CHANGE, ("action_source",)),
    "desktop_error_list": (Effect.CHANGE, ("diagnostics", "action_source", "ui_elements")),
    "desktop_action_goto": (Effect.CHANGE, ()),
    "desktop_action_select": (Effect.CHANGE, ()),
    "desktop_action_expand": (Effect.CHANGE, ()),
    "desktop_action_read_robin": (Effect.CHANGE, _TRANSFER),
    "desktop_subflow_read": (Effect.CHANGE, _TRANSFER),
    "desktop_action_panel_search": (Effect.CHANGE, ()),
    "desktop_action_set_favorite": (Effect.CHANGE, ()),
    "desktop_ui_element_list": (Effect.CHANGE, ("ui_elements",)),
    "desktop_ui_element_find_usages": (Effect.CHANGE, ("ui_elements", "action_source")),
    "desktop_ui_element_rename": (Effect.CHANGE, ("ui_elements",)),
    "desktop_ui_element_delete": (Effect.CHANGE, ("ui_elements",)),
    "desktop_subflow_edit": (Effect.CHANGE, ()),
    "desktop_subflow_find_usages": (Effect.CHANGE, ("action_source",)),
    "desktop_subflow_copy": (Effect.CHANGE, _TRANSFER),
    "desktop_subflow_move": (Effect.CHANGE, ()),
    "desktop_subflow_sort": (Effect.CHANGE, ()),
    "desktop_subflow_delete": (Effect.CHANGE, ()),
    "desktop_subflow_close": (Effect.CHANGE, ()),
    "desktop_action_insert": (Effect.CHANGE, _EDIT),
    "desktop_action_copy": (Effect.CHANGE, _TRANSFER),
    "desktop_action_paste": (Effect.CHANGE, _EDIT),
    "desktop_action_delete": (Effect.CHANGE, _EDIT),
    "desktop_action_replace": (Effect.CHANGE, _EDIT),
    "desktop_action_duplicate": (Effect.CHANGE, _EDIT),
    "desktop_action_move": (Effect.CHANGE, _EDIT),
    "desktop_action_properties": (Effect.CHANGE, _TRANSFER),
    "desktop_action_set_enabled": (Effect.CHANGE, _TRANSFER),
    "desktop_action_set_logging": (Effect.CHANGE, _TRANSFER),
    "desktop_action_set_name": (Effect.CHANGE, _TRANSFER),
    "desktop_action_set_note": (Effect.CHANGE, _TRANSFER),
    "desktop_action_cut": (Effect.CHANGE, _EDIT),
    "desktop_action_relocate": (Effect.CHANGE, _TRANSFER),
    "desktop_action_undo": (Effect.CHANGE, _TRANSFER),
    "desktop_action_redo": (Effect.CHANGE, _TRANSFER),
}


EFFECTS: Final[dict[str, Effect]] = {name: effect for name, (effect, _) in _TOOLS.items()}


def categories(name: str) -> tuple[Category, ...]:
    """Include indirect clipboard reads used to verify edits."""
    return _TOOLS[name][1]


def advertised(tools: list[types.Tool], mode: Mode) -> list[types.Tool]:
    """Reject duplicate, stale or missing classifications before serving requests."""
    names = {tool.name for tool in tools}

    if len(names) != len(tools) or names != EFFECTS.keys():
        raise ValueError("Tool registry and operational classifications disagree.")

    result = []

    for tool in tools:
        effect = EFFECTS[tool.name]

        if effect.allowed(mode):
            tool.annotations = effect.annotations()
            result.append(tool)

    return result
