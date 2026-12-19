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


class _Labels(Contract):
    variables: str
    loops: str
    ui_automation: str
    browser_automation: str
    subflow_count: str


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
