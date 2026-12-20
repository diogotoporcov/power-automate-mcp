"""Define portable Designer identities separately from English presentation evidence."""

import re
from enum import StrEnum
from importlib.resources import files
from typing import Final

from .models import Contract


class DesignerControl(StrEnum):
    """Identify the Designer root and its language anchors."""

    MAIN_WINDOW = "DesignerMainWindow"
    MINIMIZE = "PART_MinButton"
    PRESENCE = "CoPresenceControl"
    VARIABLES = "Variables"
    LOOPS = "LanguageConstructs.Loops"
    UI_AUTOMATION = "UIAutomation"
    BROWSER_AUTOMATION = "WebAutomation"


class SubflowControl(StrEnum):
    """Identify subflow navigation controls by their native AutomationIds."""

    TAB_CONTROL = "SubflowTabControl"
    DROPDOWN_BUTTON = "SubFlowDropDownButton"
    LIST_VIEW = "SubFlowListView"
    NAME_TEXT = "NameText"


class CanvasControl(StrEnum):
    """Identify structural row children independently of their localized names."""

    LIST = "ProgramItemsListBoxActions"
    MARGIN = "LineNumberText"
    TITLE = "ProgramItemTemplateActionTitle"
    FRIENDLY = "ProgramItemTemplateFriendlyNameTextBlock"
    TOGGLE = "ProgramItemTemplateToggleButton"
    MENU = "ProgramItemTemplateContextMenuButton"


class Control(StrEnum):
    """Scope Designer workspace controls by their native identifiers."""

    STATUS_BAR = "StatusBar"
    RIGHT_PANEL = "RightSidePanel"
    SEARCH_TOOLBAR_TEXT_BOX = "SearchToolbarTextBox"
    VARIABLES_SIDE_PANEL_ITEM = "VariablesSidePanelItem"
    FLOW_STATUS_READY = "Flow_status_ready"


class _Labels(Contract):
    variables: str
    loops: str
    ui_automation: str
    browser_automation: str
    subflow_count: str
    action_count: str
    singular: str
    blocks: dict[str, str]
    actions: list[str]


ENGLISH_LOCALE: Final = "en-US"
_labels = _Labels.model_validate_json(
    files(__package__).joinpath("data", "designer", f"{ENGLISH_LOCALE}.json").read_bytes()
)
ENGLISH_ANCHORS: Final = {
    DesignerControl.VARIABLES: _labels.variables,
    DesignerControl.LOOPS: _labels.loops,
    DesignerControl.UI_AUTOMATION: _labels.ui_automation,
    DesignerControl.BROWSER_AUTOMATION: _labels.browser_automation,
}
SUBFLOW_COUNT: Final = re.compile(_labels.subflow_count)
BLOCKS: Final = _labels.blocks
ACTION_LABELS: Final = frozenset(_labels.actions) | BLOCKS.keys() | set(BLOCKS.values())
_ACTION_COUNT: Final = re.compile(_labels.action_count)


def action_count(text: str) -> int | None:
    """Accept only a complete localized counter with matching grammatical number."""
    match = _ACTION_COUNT.fullmatch(text)

    if not match:
        return None

    count = int(match[1])

    return count if (match[2] == _labels.singular) == (count == 1) else None
