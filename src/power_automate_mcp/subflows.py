"""Reconcile independent Designer observations and verify navigation outcomes."""

from collections.abc import Callable
from time import monotonic, sleep
from typing import Final, Literal, Protocol

from pydantic import Field

from .models import Contract

_VIEW_TIMEOUT_S: Final[float] = 0.8
_VIEW_POLL_INTERVAL_S: Final[float] = 0.05

type Problem = Literal[
    "MULTIPLE_ACTIVE_SUBFLOWS",
    "ACTIVE_SUBFLOW_CLOSED",
    "AMBIGUOUS_SUBFLOW",
    "INCOMPLETE_INVENTORY",
    "INCOMPLETE_TABS",
    "UNKNOWN_SELECTION",
    "TAB_NOT_IN_INVENTORY",
    "SELECTION_CONFLICT",
    "VIEW_CHANGED",
    "DROPDOWN_NOT_RESTORED",
    "SELECTION_UNCONFIRMED",
    "DESIGNER_BLOCKED",
    "FOCUS_REQUIRED",
    "CONTROL_UNAVAILABLE",
    "DROPDOWN_ALREADY_OPEN",
]
type Selection = Literal["none", "one", "unknown", "inconsistent"]
type Dropdown = Literal["unchanged", "restored", "open", "unknown"]


class ListSubflows(Contract):
    """Read one bounded page of a bound Designer view."""

    session_id: str = Field(min_length=1, max_length=100, description="Bound Designer session.")
    limit: int = Field(default=25, ge=1, le=100, description="Maximum entries per page.")
    cursor: str | None = Field(
        default=None,
        min_length=1,
        max_length=160,
        description="Continuation from this session and unchanged view.",
    )


class SelectSubflow(Contract):
    """Select one existing subflow by its exact logical name."""

    session_id: str = Field(min_length=1, max_length=100, description="Bound Designer session.")
    name: str = Field(
        min_length=1,
        description="Exact case-sensitive name, including whitespace.",
        examples=["Validate Customer"],
    )


class Entry(Contract):
    """Keep the logical NameText independent of the accessible list item name."""

    name: str
    display: str


class Tab(Contract):
    """A materialized tab, including offscreen entries."""

    display: str
    selected: bool | None


class Observation(Contract):
    """Raw, ordered evidence. A missing strip is different from an empty strip."""

    entries: list[Entry]
    expected_count: int | None
    inventory_read_failed: bool = False
    tabs: list[Tab]
    tabs_complete: bool
    selection: list[str] | None = None


class Subflow(Contract):
    """One observed name with independent membership and selection evidence."""

    name: str = Field(description="Logical name when available, otherwise observed tab label.")
    available: bool | None = Field(description="Present in the dropdown, null if unknown.")
    open: bool | None = Field(description="Present in the tab strip, null if unknown.")
    active: bool | None = Field(description="Confirmed selected tab, null if unresolved.")
    inventory_index: int | None = Field(
        default=None,
        ge=0,
        description="Zero-based position in the complete dropdown, before pagination.",
    )
    tab_index: int | None = Field(description="Zero-based observed tab position when known.")


class View(Contract):
    """Reconciled evidence before pagination."""

    items: list[Subflow]
    expected_count: int | None
    inventory_complete: bool
    tabs_complete: bool
    selection: Selection
    current: str | None
    diagnostics: list[Problem]

    @property
    def complete(self) -> bool:
        """Require consistent membership, both orders and a known selection."""
        return (
            self.inventory_complete
            and self.tabs_complete
            and self.selection in {"one", "none"}
            and "VIEW_CHANGED" not in self.diagnostics
            and all(item.available for item in self.items)
        )


def reconcile(raw: Observation, *, inventory_requested: bool = True) -> View:
    """Never split names at punctuation or interpret missing evidence as absence."""
    names = [item.name for item in raw.entries]
    labels: dict[str, set[str]] = {}

    for item in raw.entries:
        for label in (item.name, item.display):
            labels.setdefault(label, set()).add(item.name)

    def resolve(label: str) -> str:
        matches = labels.get(label, set())

        if len(matches) == 1:
            return next(iter(matches))

        return label

    tabs = [resolve(t.display) for t in raw.tabs]
    indices = {name: i for i, name in enumerate(tabs)}
    selected = [name for name, tab in zip(tabs, raw.tabs, strict=True) if tab.selected]
    problems: list[Problem] = []
    ambiguous = (
        len(set(names)) != len(names)
        or len(indices) != len(tabs)
        or any(len(v) > 1 for v in labels.values())
    )
    inventory = (
        not raw.inventory_read_failed
        and raw.expected_count == len(names)
        and all(names)
        and not ambiguous
    )
    complete_tabs = raw.tabs_complete and not ambiguous and all(tabs)

    if ambiguous:
        problems.append("AMBIGUOUS_SUBFLOW")

    if inventory_requested and not inventory:
        problems.append("INCOMPLETE_INVENTORY")

    if not complete_tabs:
        problems.append("INCOMPLETE_TABS")

    if inventory and set(tabs) - set(names):
        problems.append("TAB_NOT_IN_INVENTORY")

    evidence = None if raw.selection is None else [resolve(x) for x in raw.selection]
    uncertain = not complete_tabs or any(t.selected is None for t in raw.tabs)

    if len(selected) > 1 or (evidence is not None and len(evidence) > 1):
        problems.append("MULTIPLE_ACTIVE_SUBFLOWS")

    if evidence is not None:
        if complete_tabs and set(evidence) - set(tabs):
            problems.append("ACTIVE_SUBFLOW_CLOSED")

        elif not uncertain and evidence != selected:
            problems.append("SELECTION_CONFLICT")

    state: Selection
    current = None

    if any(
        p in problems
        for p in (
            "MULTIPLE_ACTIVE_SUBFLOWS",
            "ACTIVE_SUBFLOW_CLOSED",
            "SELECTION_CONFLICT",
            "AMBIGUOUS_SUBFLOW",
        )
    ):
        state = "inconsistent"

    elif uncertain:
        state = "unknown"
        problems.append("UNKNOWN_SELECTION")

    elif selected:
        state = "one"
        (current,) = selected

    else:
        state = "none"

    items = []

    ordered = [*names, *(t for t in tabs if t not in names)]

    for position, name in enumerate(ordered):
        index = indices.get(name) if not ambiguous else None
        opened = True if index is not None else False if complete_tabs else None
        active = name == current if state in {"one", "none"} else None

        items.append(
            Subflow(
                name=name,
                available=True if name in names else False if inventory else None,
                open=opened,
                active=active,
                inventory_index=position if inventory and position < len(names) else None,
                tab_index=index,
            )
        )

    return View(
        items=items,
        expected_count=raw.expected_count,
        inventory_complete=inventory,
        tabs_complete=complete_tabs,
        selection=state,
        current=current,
        diagnostics=problems,
    )


class Outcome(Contract):
    """Private result of one serialized operation."""

    status: Literal[
        "listed",
        "selected",
        "already_selected",
        "SUBFLOW_NOT_FOUND",
        "AMBIGUOUS_SUBFLOW",
        "INCOMPLETE_VIEW",
        "SELECTION_UNCERTAIN",
        "BLOCKED",
    ]
    view: View
    previous: str | None = None
    changed: bool | None = None
    dropdown: Dropdown = "unchanged"


class UnsafeView(Exception):
    """A failed navigation precondition with a fixed diagnostic."""

    def __init__(self, reason: Problem) -> None:
        """Keep native exception text out of the result."""
        self.reason = reason


class Surface(Protocol):
    """Synchronous controls owned by the native worker."""

    @property
    def dispatched(self) -> bool:
        """Whether this operation reached its first native selection call."""
        ...

    def observe(self) -> Observation:
        """Capture inventory, tabs and selection."""
        ...

    def activate(self, name: str, before: Observation) -> None:
        """Recheck the view and dispatch at most once."""
        ...

    def readback(self, before: Observation) -> Observation:
        """Reacquire tabs without reopening the dropdown."""
        ...

    def restore(self) -> Dropdown:
        """Restore only a dropdown opened by this operation."""
        ...


def _operate(surface: Surface, name: str | None, wait_s: float) -> Outcome:
    deadline = monotonic() + wait_s

    while True:
        raw = surface.observe()
        view = reconcile(raw)

        if not view.diagnostics or monotonic() >= deadline:
            break

        sleep(_VIEW_POLL_INTERVAL_S)

    if name is None:
        return Outcome(status="listed", view=view)

    initial = view.current

    if "AMBIGUOUS_SUBFLOW" in view.diagnostics:
        return Outcome(status="AMBIGUOUS_SUBFLOW", view=view, previous=initial, changed=False)

    if view.diagnostics:
        return Outcome(status="INCOMPLETE_VIEW", view=view, previous=initial, changed=False)

    if name == initial:
        return Outcome(status="already_selected", view=view, previous=initial, changed=False)

    if not any(item.name == name for item in view.items):
        return Outcome(status="SUBFLOW_NOT_FOUND", view=view, previous=initial, changed=False)

    return select_observed(
        surface,
        name,
        initial,
        lambda: surface.activate(name, raw),
        lambda: reconcile(surface.readback(raw)),
        wait_s,
    )


def select_observed(
    surface: Surface,
    name: str,
    initial: str | None,
    dispatch: Callable[[], None],
    read: Callable[[], View],
    wait_s: float = _VIEW_TIMEOUT_S,
) -> Outcome:
    """Dispatch once and verify from fresh evidence at the chosen observation scope."""
    reason: Problem = "CONTROL_UNAVAILABLE"

    try:
        dispatch()

    except UnsafeView as error:
        reason = error.reason

    except Exception:
        # A provider may fail during lookup or after accepting the native call.
        pass

    if not surface.dispatched:
        view = read()

        if reason not in view.diagnostics:
            view.diagnostics.append(reason)

        known = view.selection in {"one", "none"}

        if known and view.current != initial and "VIEW_CHANGED" not in view.diagnostics:
            view.diagnostics.append("VIEW_CHANGED")

        return Outcome(
            status="BLOCKED",
            view=view,
            previous=initial,
            changed=False if known and view.current == initial else None,
        )

    deadline = monotonic() + wait_s

    while True:
        view = read()

        if not view.diagnostics and view.current == name:
            return Outcome(status="selected", view=view, previous=initial, changed=True)

        if "VIEW_CHANGED" in view.diagnostics:
            break

        if view.current not in (None, initial, name):
            view.diagnostics.append("VIEW_CHANGED")
            break

        if monotonic() >= deadline:
            break

        sleep(_VIEW_POLL_INTERVAL_S)

    view.diagnostics.append("SELECTION_UNCONFIRMED")

    return Outcome(status="SELECTION_UNCERTAIN", view=view, previous=initial)


def navigate(surface: Surface, name: str | None, wait_s: float = _VIEW_TIMEOUT_S) -> Outcome:
    """Reconcile before acting and clean up even on native failure."""
    try:
        result = _operate(surface, name, wait_s)

    finally:
        dropdown = surface.restore()

    if dropdown in {"open", "unknown"}:
        result.view.diagnostics.append("DROPDOWN_NOT_RESTORED")

    return result.model_copy(update={"dropdown": dropdown})
