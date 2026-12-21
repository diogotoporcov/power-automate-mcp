"""Validate partial view updates before they reach native automation."""

from unittest.mock import Mock, patch

import pytest
from pydantic import ValidationError

from power_automate_mcp.automation.windows import _status_counts, _update_view, _view_evidence
from power_automate_mcp.view import Panels, UpdateView, ViewEvidence


@pytest.mark.parametrize(
    "changes",
    [
        {"panels": {"actions": False}},
        {"panels": {"sidebar": "variables"}},
        {"active_subflow": "Main", "panels": {"sidebar": "closed", "bottom": "closed"}},
    ],
)
def test_partial_view_transport_preserves_omissions(changes: dict[str, object]) -> None:
    """The nested request survives the private JSON boundary without inserting nulls."""
    original = UpdateView.model_validate({"session_id": "S", **changes})
    restored = UpdateView.model_validate_json(original.model_dump_json(exclude_unset=True))

    assert restored.model_dump(exclude_unset=True) == original.model_dump(exclude_unset=True)


@pytest.mark.parametrize(
    "changes",
    [
        {},
        {"active_subflow": None},
        {"panels": None},
        {"panels": {}},
        {"panels": {"actions": None}},
        {"panels": {"sidebar": "unknown"}},
        {"panels": {"flow": "other"}},
        {"run_delay_ms": 50},
    ],
)
def test_partial_view_rejects_invalid_changes(changes: dict[str, object]) -> None:
    """Reject incomplete, read-only and ambiguous fields before dispatch."""
    with pytest.raises(ValidationError):
        UpdateView.model_validate({"session_id": "S", **changes})


def test_status_counters_require_consistent_labels() -> None:
    """Repeated UIA labels agree, while conflicting or malformed values stay unknown."""
    assert _status_counts(["1 Selected action", "10 Actions", "10 Actions", "2 Subflows"]) == (
        1,
        10,
        2,
    )
    assert _status_counts(["0 Selected action", "10 Actions", "11 Actions", "1 Subflow"]) == (
        None,
        None,
        1,
    )


@pytest.mark.parametrize("opened", [None, "ImagesRepoSidePanelItem"])
def test_sidebar_expansion_is_distinct_from_selection(opened: str | None) -> None:
    """A selected sidebar icon is not evidence that its panel is open."""
    library = Mock(
        UIA_SelectionItemPatternId="selection",
        UIA_ExpandCollapsePatternId="expansion",
        ExpandCollapseState_Expanded=1,
        ExpandCollapseState_Collapsed=0,
    )
    uia = Mock()
    uia.CreatePropertyCondition.side_effect = lambda _property, value: value
    panel = Mock(CurrentName="Synthetic panel text")
    keys = (
        "VariablesSidePanelItem",
        "ControlsRepoSidePanelItem",
        "ImagesRepoSidePanelItem",
        "CopilotSidePanelItem",
        "VersionsHistorySidePanelItem",
    )
    items = {}

    for key in keys:
        selected = Mock(CurrentIsSelected=key == "ImagesRepoSidePanelItem")
        expanded = Mock(CurrentExpandCollapseState=int(key == opened))
        item = Mock(CurrentClassName="SidePanelItem", CurrentProcessId=7)
        item.GetCurrentPattern.side_effect = lambda pattern, s=selected, e=expanded: Mock(
            QueryInterface=Mock(return_value=s if pattern == "selection" else e)
        )
        items[key] = item

    def single(node: Mock) -> Mock:
        return Mock(Length=1, GetElement=lambda i: node)

    panel.CurrentProcessId = 7
    panel.FindAll.side_effect = lambda _scope, condition: single(items[condition])
    view = Mock(CurrentProcessId=7)
    view.FindAll.return_value = single(panel)
    root = Mock(CurrentProcessId=7)
    root.FindFirst.return_value = None
    root.FindAll.return_value = single(view)
    result = _view_evidence(uia, library, root, panels_only=True)

    assert result.panels.sidebar == ("images" if opened else "closed")

    panel.FindAll.side_effect = None
    panel.FindAll.return_value = Mock(Length=2)
    assert _view_evidence(uia, library, root, panels_only=True).panels.sidebar is None


@pytest.mark.parametrize(
    ("previous", "wanted", "method"),
    [("variables", "closed", "Invoke"), ("closed", "images", "Expand")],
)
def test_sidebar_dispatches_verified_native_command(
    previous: str, wanted: str, method: str
) -> None:
    """Close through the panel button and reopen through the requested item."""
    item = Mock(CurrentProcessId=42, CurrentIsEnabled=True)
    root = Mock()
    root.FindFirst.return_value = item
    before = ViewEvidence.model_validate({"panels": {"sidebar": previous}})
    after = ViewEvidence.model_validate({"panels": {"sidebar": wanted}})
    request = UpdateView.model_validate({"session_id": "S", "panels": {"sidebar": wanted}})

    with (
        patch("power_automate_mcp.automation.windows._tab", return_value=("Main", False)),
        patch(
            "power_automate_mcp.automation.windows._view_evidence",
            side_effect=[before, before, after, after],
        ),
    ):
        result = _update_view(Mock(), Mock(), lambda: root, 1, 42, request)

    command = getattr(item.GetCurrentPattern.return_value.QueryInterface.return_value, method)
    command.assert_called_once_with()
    assert result.status == "updated" and result.applied == ["panels.sidebar"]
    assert result.panels.sidebar == wanted


@pytest.mark.parametrize("initial", [True, False])
def test_final_panel_state_wins(initial: bool) -> None:
    """Never confirm a setting lost after dispatch or a passive no-op."""
    item = Mock(CurrentProcessId=42, CurrentIsEnabled=True)
    root = Mock()
    root.FindFirst.return_value = item
    values = [True, True, False, True] if initial else [False, True]
    states = [ViewEvidence(panels=Panels(actions=v)) for v in values]
    request = UpdateView.model_validate({"session_id": "S", "panels": {"actions": False}})

    with (
        patch("power_automate_mcp.automation.windows._tab", return_value=("Review", False)),
        patch("power_automate_mcp.automation.windows._view_evidence", side_effect=states),
    ):
        result = _update_view(Mock(), Mock(), lambda: root, 1, 42, request)

    collapse = item.GetCurrentPattern.return_value.QueryInterface.return_value.Collapse
    assert collapse.call_count == int(initial)
    assert result.status == "partial" and result.changed is None
    assert result.unknown == ["panels.actions"] and not result.applied
    assert result.panels.actions is True and result.active_subflow == "Review"


@pytest.mark.parametrize("current", ["Review", "Main"])
def test_check_subflow_before_dispatch_and_after_update(current: str) -> None:
    """Refuse panel dispatch on an unexpected tab and report the actual final selection."""
    item = Mock(CurrentProcessId=42, CurrentIsEnabled=True)
    root = Mock()
    root.FindFirst.return_value = item
    request = UpdateView.model_validate(
        {"session_id": "S", "active_subflow": "Review", "panels": {"actions": False}}
    )
    values = [True, True, False, False] if current == "Review" else [True, True]
    states = [ViewEvidence(panels=Panels(actions=v)) for v in values]
    with (
        patch("power_automate_mcp.automation.windows.NativeSurface") as native,
        patch(
            "power_automate_mcp.automation.windows._tab",
            side_effect=[(current, False), ("Main", False)],
        ),
        patch("power_automate_mcp.automation.windows._view_evidence", side_effect=states),
    ):
        outcome = native.return_value.run.return_value
        outcome.view.current = "Review"
        outcome.status = "selected"
        outcome.changed = True
        result = _update_view(Mock(), Mock(), lambda: root, 1, 42, request)

    collapse = item.GetCurrentPattern.return_value.QueryInterface.return_value.Collapse
    assert collapse.call_count == int(current == "Review")
    assert result.status == "partial" and result.active_subflow == "Main"
    assert result.unknown == ["active_subflow"]
    if current == "Review":
        assert result.applied == ["panels.actions"] and result.changed is True

    else:
        assert result.refused == ["panels.actions"] and result.changed is None


@pytest.mark.parametrize("label", ["", "Status: Pronto", "Status: Ready", "???"])
def test_status_identity(label: str) -> None:
    """Only one visible marker of the expected type can establish an idle state."""
    from power_automate_mcp.automation.windows import _execution_status

    lib = Mock()
    ready = Mock(
        CurrentName=label,
        CurrentClassName="TextBlock",
        CurrentControlType=lib.UIA_TextControlTypeId,
        CurrentIsOffscreen=False,
        CurrentAutomationId="Flow_status_ready",
    )
    stopping = Mock(CurrentAutomationId="Flow_status_stopping", CurrentIsOffscreen=True)

    assert _execution_status([ready, stopping], lib) == "ready"
    assert _execution_status([ready, ready], lib) is None

    stopping.CurrentIsOffscreen = False
    assert _execution_status([ready, stopping], lib) is None
    assert _execution_status([stopping], lib) is None

    ready.CurrentAutomationId = "Flow_status_errors"
    assert _execution_status([ready], lib) == "errors"

    ready.CurrentControlType = lib.UIA_ButtonControlTypeId
    assert _execution_status([ready], lib) is None


def test_brazilian_status() -> None:
    """Preserve grammatical agreement and distinguish totals from selections."""
    assert _status_counts(["0 Ações selecionadas", "0 Ações", "1 Subfluxo"]) == (0, 0, 1)
    assert _status_counts(["1 Ação selecionada", "1 Ação", "2 Subfluxos"]) == (1, 1, 2)
    assert _status_counts(["28 Ações selecionadas", "28 Ações"]) == (28, 28, None)
    assert _status_counts(["1 Ações", "2 Ação", "1 Subfluxos"]) == (None, None, None)
    assert _status_counts(["1 Ação", "1 Action"]) == (None, None, None)
    assert _status_counts(["1 Ação", "2 Ações"]) == (None, None, None)
