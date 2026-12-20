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
    FIND_RESULTS_DATA_GRID = "FindResultsDataGrid"
    RESULTS_TITLE_TEXT_FIND_USAGE = "ResultsTitleTextFindUsage"
    RESULTS_KEYWORD_TEXT_FIND_USAGE = "ResultsKeywordTextFindUsage"
    GLOBAL_VARIABLE_TITLE_TEXT_FIND_USAGE = "GlobalVariableTitleTextFindUsage"
    GLOBAL_VARIABLE_EDITABLE_TEXT_FIND_USAGE = "GlobalVariableEditableTextFindUsage"
    SIDE_PANEL_FIND_RESULTS_COUNT = "SidePanelFindResultsCount"
    FIND_RESULTS_CONSTRUCT_TEXT_BLOCK = "FindResultsConstructTextBlock"
    ERRORS_PANEL_CLOSE_BUTTON = "ErrorsPanelCloseButton"
    VARIABLES_SIDE_PANEL_ITEM = "VariablesSidePanelItem"
    VARIABLES_PANEL_SEARCH_VARIABLES_SEARCH_BOX = "VariablesPanelSearchVariablesSearchBox"
    VARIABLES_PANEL_FILTER_BUTTON = "VariablesPanelFilterButton"
    GLOBAL_TAB = "GlobalTab"
    GLOBAL_EMPTY = "GlobalVariablesEmptyPlaceholder"
    LOCAL_TAB = "LocalTab"
    INPUT_ARGUMENTS_EXPANDER = "InputArgumentsExpander"
    OUTPUT_ARGUMENTS_EXPANDER = "OutputArgumentsExpander"
    FLOW_VARIABLES_EXPANDER = "FlowVariablesExpander"
    LOCAL_INPUT_ARGUMENTS_EXPANDER = "LocalInputArgumentsExpander"
    LOCAL_OUTPUT_ARGUMENTS_EXPANDER = "LocalOutputArgumentsExpander"
    LOCAL_VARIABLES_EXPANDER = "LocalVariablesExpander"
    VARIABLES_LIST_ITEM = "VariablesListItem"
    VARIABLE_TEXT_BLOCK = "VariableTextBlock"
    PIN_CHECK_BOX = "PinCheckBox"
    VARIABLE_MORE_ACTIONS_CONTEXT_MENU_BUTTON = "VariableMoreActionsContextMenuButton"
    FIND_USAGES_MENU_ITEM = "FindUsagesMenuItem"
    VARIABLE_FIND_USAGES_CONTEXT_MENU_ITEM = "VariableFindUsagesContextMenuItem"
    TOP_MENU_VIEW = "TopMenu_View"
    DIALOG_WINDOW = "DialogWindow"
    VALUE_TEXT = "ValueText"
    BUTTON = "Button"
    SUB_FLOW_ITEM_CONTEXT_BUTTON_MORE_ACTIONS = "SubFlowItemContextButtonMoreActions"
    SUB_FLOW_ITEM_CONTEXT_MENU_COPY = "SubFlowItemContextMenuCopy"
    ACTION_PANEL = "ActionsSidePanelItem"
    ALL = "HomeTab"
    FAVORITES = "FavoritesTab"
    ACTION_TREE = "ActionsTreeView"
    ACTION_SEARCH = "SearchActionsSearchBox"
    STAR = "ItemFavoriteButton"
    REPOSITORY = "ControlsRepoSidePanelItem"
    DELETE_ELEMENT = "DeleteSelectorMenuItem"
    ELEMENT_TREE = "LocalRepositoryTreeView"
    ELEMENT_SEARCH = "SearchBox"
    NEW = "FunctionsAreaViewNewSubFlowButton"
    SUBFLOW_FIELD = "SubFlowNameTextBox"
    SCOPE = "SubflowScopeComboBox"
    FIXED_SCOPE = "SubflowScopeTextBlock"
    SAVE = "SubFlowEditDataTemplateOKButton"
    CANCEL = "SubFlowEditDataTemplateCancelButton"
    SORT = "SortButton"
    ORIGINAL = "SortByOriginalOrderMenuItem"
    NAME = "SortByNameMenuItem"
    ASC = "SortAscendingMenuItem"
    DESC = "SortDescendingMenuItem"
    FIND = "SubFlowItemContextMenuFindUsages"
    EDIT = "SubFlowItemContextMenuRename"
    PASTE = "SubFlowItemContextMenuPaste"
    UP = "SubFlowItemContextMenuMoveUp"
    DOWN = "SubFlowItemContextMenuMoveDown"
    TOP = "SubFlowItemContextMenuMoveToTop"
    BOTTOM = "SubFlowItemContextMenuMoveToBottom"
    DELETE = "SubFlowItemContextMenuDelete"
    CLOSE_TAB = "PART_CloseButton"
    FUNCTION_TITLE = "FunctionTextBlockFindUsage"
    FUNCTION_KEY = "FunctionTextFindUsage"
    ENABLE_ACTIONS = "ProgramItemContextMenuItemEnableActions"
    ENABLE_LOGGING = "ProgramItemContextMenuItemEnableActionsLogging"
    RENAME_ACTION = "ProgramItemContextMenuRenameAction"
    RESET_ACTION = "ProgramItemContextMenuResetCustomName"
    RENAME_BOX = "RenameTextBox"
    NOTE_BOX = "ActionNoteEditTextBox"
    ACTION_SAVE = "ActionDialogButtonSaveButton"
    ACTION_CANCEL = "ActionDialogButtonCloseButton"
    MOVE_ACTIONS_UP = "ProgramItemContextMenuItemMoveActionsUp"
    MOVE_ACTIONS_DOWN = "ProgramItemContextMenuItemMoveActionsDown"
    ERRORS_GRID = "ErrorsGrid"
    ERROR_COUNT = "ErrorCountTextBlock"
    SHOW_ERRORS = "ShowOrHideErrorsButton"
    CLEAR_ERROR_FILTERS = "ErrorsPanelClearAllFiltersButton"
    FLOW_STATUS_ERRORS = "Flow_status_errors"
    FLOW_STATUS_READY = "Flow_status_ready"


class _Labels(Contract):
    workspace: dict[str, str]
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
WORKSPACE: Final = _labels.workspace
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
