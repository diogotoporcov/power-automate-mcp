"""Define portable Designer identities separately from English presentation evidence."""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from functools import cache
from types import MappingProxyType
from typing import Final

from pydantic import Field

from .models import Contract
from .resources import ENGLISH_LOCALE, native_files, read_resource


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

    STEP_OVER = "StepOverFlowButton"
    STEP_OUT = "StepOutFlowButton"
    STEP_FLOW = "StepFlowButton"
    PAUSING = "Flow_status_pausing"
    SENSITIVE = "SensitiveCheckBox"
    ARGUMENT_EDIT = "EditArgumentVariableMenuItem"
    ARGUMENT_CANCEL = "ArgumentVariableCancelButton"
    VARIABLE_EDIT = "VariableEditContextMenuItem"
    ADD_VARIABLE = "VariablesPanelInputOutputVariablesAddArgumentButton"
    ADD_INPUT = "VariablesPanelInputOutputVariablesInputMenuItem"
    ADD_OUTPUT = "VariablesPanelInputOutputVariablesOutputMenuItem"
    VARIABLE_SAVE = "FlowVariableSaveButton"
    ARGUMENT_SAVE = "ArgumentVariableCreateButton"
    ARGUMENT_DELETE = "DeleteArgumentVariableMenuItem"
    VARIABLE_RESET = "VariableResetToDefaultContextMenuItem"
    VARIABLES_MENU = "VariablesContextButton"
    CLEAR_VALUES = "VariablesContextMenuClearValuesMenuItem"
    VARIABLE_TYPE = "VariableDefaultDataTypeDropDown"
    VARIABLE_DEFAULT = "VariableDefaultValueTextBox"
    VARIABLE_NUMBER = "PART_TextBox"
    VARIABLE_SUBTYPE = "VariableSubtypeTextBox"
    VARIABLE_JSON = "VisualizerToggleSwitchButton"
    VARIABLE_BOOLEAN = "VariableDefaultValueComboBox"
    VARIABLE_EXTERNAL = "VariableFriendlyNameTextBox"
    VARIABLE_DESCRIPTION = "VariableDescriptionTextBox"
    VARIABLE_OPTIONAL = "VariableIsOptionalToggleButton"
    VARIABLE_NAME = "VariableNameTextBox"
    VARIABLE_SENSITIVITY = "VariableSensitivityToggleButton"
    VARIABLE_CANCEL = "FlowVariableCancelButton"
    VARIABLE_VIEW = "ViewVariableValue"
    VIEWER_CLOSE = "DialogViewModelBaseCancelButton"
    VIEWER_TEXT = "ViewerTextBox"
    NUMERIC_INPUT = "ValueNumericUpDown"
    NUMERIC_TEXT = "PART_TextBox"
    VIEWER_NUMBER = "NumericDefinitionViewModelValue"
    VIEWER_BOOLEAN = "BooleanDefinitionViewModelValue"
    VIEWER_DATE = "DateTimeDefinitionViewModelValue"
    VIEWER_MORE = "OpenVisualizerButton"
    VIEWER_EDIT_GRID = "MainDataGrid"
    VIEWER_ROW = "DataRowDefinitionViewModel"
    VIEWER_LIST = "ListDefinitionDataGrid"
    PREVIEW = "VariablePreviewTextBlock"
    STATUS_BAR = "StatusBar"
    HISTORY = "VersionsHistorySidePanelItem"
    VERSIONS = "VersionsListBox"
    UNSAVED = "UnsavedChangesTextBlock"
    DISCARD = "DiscardChangesButton"
    SAVING = "Flow_status_saving_process"
    SAVED = "Flow_status_saved"
    PUBLISH = "PublishFlowButton"
    DRAFT = "SaveDraftFlowButton"
    RIGHT_PANEL = "RightSidePanel"
    SEARCH_TOOLBAR_TEXT_BOX = "SearchToolbarTextBox"
    FIND_RESULTS_TAB = "BottomPanelFindResultsTab"
    FIND_RESULTS_CLOSE = "BottomPanelCloseButton"
    FIND_RESULTS_DATA_GRID = "FindResultsDataGrid"
    FIND_RESULTS_EMPTY = "FindResultsNoSearchResultsText"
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
    LOCAL_EMPTY = "LocalVariablesEmptyPlaceholder"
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
    RUNTIME_ERROR = "Flow_status_runtime_error"
    FLOW_STATUS_ERRORS = "Flow_status_errors"
    START = "StartButton"
    RUN_HERE = "ProgramItemContextMenuItemStartFromHere"
    RUN_FLOW = "StartFlowButton"
    PAUSE_FLOW = "PauseFlowButton"
    STOP_FLOW = "StopFlowButton"
    PARSING = "Flow_status_parsing"
    RUNNING = "Flow_status_running"
    PAUSED = "Flow_status_paused"
    STOPPING = "Flow_status_stopping"
    FLOW_STATUS_READY = "Flow_status_ready"


class _Labels(Contract):
    anchors: dict[str, str] = Field(default_factory=dict)
    workspace: dict[str, str] = Field(default_factory=dict)
    counts: dict[str, list[str]] = Field(default_factory=dict)
    subflow_count: str | None = None
    action_count: str | None = None
    singular: str | None = None
    blocks: dict[str, str] = Field(default_factory=dict)
    actions: list[str] = Field(default_factory=list)


@dataclass(frozen=True)
class DesignerLabels:
    """Immutable evidence from one Designer resource, without an active session."""

    anchors: Mapping[str, str]
    workspace: Mapping[str, str]
    counts: Mapping[tuple[str, bool], str]
    dropdown: re.Pattern[str] | None
    line: re.Pattern[str] | None
    block_count: re.Pattern[str] | None
    singular: str | None
    blocks: Mapping[str, str]
    actions: frozenset[str]


def _pattern(source: str | None, groups: int = 1) -> re.Pattern[str] | None:
    if source is None:
        return None

    try:
        pattern = re.compile(source)

    except re.error as error:
        raise ValueError("Invalid Designer pattern") from error

    if pattern.groups != groups:
        raise ValueError("Unexpected Designer capture groups")

    return pattern


@cache
def designer_labels(language: str) -> DesignerLabels:
    """Prepare one bundled pack. The language can only index discovered resources."""
    labels = _Labels.model_validate(read_resource(native_files()["designer"][language]))
    counts: dict[tuple[str, bool], str] = {}

    if (
        not any(
            (
                labels.anchors,
                labels.workspace,
                labels.counts,
                labels.actions,
                labels.blocks,
                labels.subflow_count,
                labels.action_count,
            )
        )
        or bool(labels.action_count) != bool(labels.singular)
        or any(not name.strip() for name in labels.actions)
        or len(set(labels.actions)) != len(labels.actions)
    ):
        raise ValueError("Incomplete Designer resource")

    for mapping in (labels.anchors, labels.workspace, labels.blocks):
        if any(not key.strip() or not value.strip() for key, value in mapping.items()):
            raise ValueError("Empty Designer label")

    for key, forms in labels.counts.items():
        if key not in {"selected", "actions", "subflows"} or len(forms) != 2:
            raise ValueError("Invalid counter forms")

        for singular, form in zip((True, False), forms, strict=True):
            if not form.strip() or (form, singular) in counts:
                raise ValueError("Ambiguous counter form")

            counts[form, singular] = key

    return DesignerLabels(
        MappingProxyType(labels.anchors),
        MappingProxyType(labels.workspace),
        MappingProxyType(counts),
        _pattern(labels.subflow_count),
        _pattern(labels.workspace.get("line")),
        _pattern(labels.action_count, 2),
        labels.singular,
        MappingProxyType(labels.blocks),
        frozenset(labels.actions) | frozenset(labels.blocks) | frozenset(labels.blocks.values()),
    )


@cache
def designers() -> Mapping[str, DesignerLabels]:
    """Load native evidence independently of action aliases."""
    return MappingProxyType({lang: designer_labels(lang) for lang in native_files()["designer"]})


@cache
def anchor_ids() -> tuple[str, ...]:
    """Include a shared identifier once even when its display text differs."""
    return tuple(dict.fromkeys(key for pack in designers().values() for key in pack.anchors))


def subflow_count(text: str) -> re.Match[str] | None:
    """Require all matching dropdown patterns to agree on the count."""
    found = None

    for pack in designers().values():
        if pack.dropdown and (match := pack.dropdown.fullmatch(text)):
            if not match[1] or not match[1].isdecimal() or len(match[1]) > 9:
                return None

            if found and found[1] != match[1]:
                return None

            found = match

    return found


# Canonical evidence for the existing structural reader and static Robin checks.
_canonical = designer_labels(ENGLISH_LOCALE)
WORKSPACE: Final[Mapping[str, str]] = _canonical.workspace
BLOCKS: Final[Mapping[str, str]] = _canonical.blocks
ACTION_LABELS: Final[frozenset[str]] = _canonical.actions


def action_count(text: str) -> int | None:
    """Accept a canonical block count only with matching grammatical number."""
    match = _canonical.block_count.fullmatch(text) if _canonical.block_count else None

    if not match:
        return None

    count = int(match[1])

    return count if (match[2] == _canonical.singular) == (count == 1) else None
