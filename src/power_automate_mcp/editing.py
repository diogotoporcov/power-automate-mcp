"""Contracts for guarded Robin edits on a bound Designer."""

from hashlib import sha256
from typing import Annotated, ClassVar, Final, Literal, Self

from pydantic import Field, model_validator

from . import authoring
from .canvas import Block
from .management import Bound, Name, Position, Severity, Token
from .models import Contract

type Placement = Literal["start", "end", "before", "after"]
type Target = Literal["line", "block"]
type Source = Annotated[
    str, Field(min_length=1, max_length=1048576, pattern=r"^[^\x00]*[^\s\x00][^\x00]*$")
]


class Action(Bound):
    """Identify a logical margin or revalidate a single selected occurrence."""

    subflow: Name = Field(description="Exact logical subflow in the open draft.")
    position: Position | None = Field(None, description="One-based logical margin.")
    ref: Token | None = Field(
        None, description="Single occurrence selection_ref from action_select."
    )
    target: Target = Field("line", description="Use block only on a supported opening delimiter.")


class Destination(Action):
    """Resolve one insertion boundary."""

    placement: Placement = Field(description="Insert at an endpoint or relative to one anchor.")

    @model_validator(mode="after")
    def anchor(self) -> Self:
        """Forbid unrelated anchors on endpoints."""
        relative = self.placement in ("before", "after")

        if bool(self.position) + bool(self.ref) != int(relative) or (
            not relative and self.target != "line"
        ):
            raise ValueError("Invalid destination")

        return self


class Batch(Destination, authoring.Request):
    """Compile one structured action or ordered program for an insertion."""


class Insert(Destination):
    """Insert actions or existing Robin in one Paste.

    For structured edits supply actions
    directly with optional context and separator. Reference existing controls by native
    element_ref or var. Check uncertain effects before retrying.
    """

    robin: Source = Field(description="Pure Robin source, including any complete structures.")


class Paste(Destination):
    """Paste a verified action copy into this Designer's open draft."""

    copy_ref: Token = Field(description="Latest action copy receipt from this session.")


class Range(Action):
    """Address a single action, complete block or inclusive interval."""

    start: Position | None = Field(None, description="First margin of an inclusive interval.")
    end: Position | None = Field(None, description="Last margin of an inclusive interval.")

    @model_validator(mode="after")
    def scope(self) -> Self:
        """Reject implicit scope enlargement."""
        many = isinstance(self, Copy) and self.all
        sparse = isinstance(self, Copy | State) and bool(self.positions)

        if (
            isinstance(self, State)
            and self.positions
            and len(set(self.positions)) != len(self.positions)
        ):
            raise ValueError("Repeated position")

        if bool(self.position) + bool(self.ref) + bool(self.start) + many + sparse != 1:
            raise ValueError("Choose one source")

        if bool(self.start) != bool(self.end) or (
            self.start and self.end and self.end < self.start
        ):
            raise ValueError("Invalid interval")

        if self.target == "block" and not (self.position or self.ref):
            raise ValueError("Expected an opener")

        return self


class Copy(Range):
    """Replace clipboard contents with selected Robin and return a paste receipt."""

    all: bool = Field(False, description="Copy all actions instead of a range.")
    positions: list[Position] | None = Field(
        None, min_length=2, description="Distinct ordinary actions in visual order."
    )

    @model_validator(mode="after")
    def unique(self) -> Self:
        """Require distinct logical addresses."""
        if self.positions and len(set(self.positions)) != len(self.positions):
            raise ValueError("Repeated position")

        return self


class Delete(Range):
    """Remove only a structurally complete range from the open draft."""


class Replace(Range):
    """Insert before the original, then verify and delete it. May leave both in the draft."""

    robin: Source = Field(description="Complete replacement Robin fragment.")


class Duplicate(Range):
    """Duplicate actions in the draft, by default immediately after the source."""

    placement: Placement = Field(
        "after", description="Relative to source unless destination is given."
    )
    destination: Position | None = Field(
        None, description="Optional destination line for before or after."
    )

    @model_validator(mode="after")
    def endpoint(self) -> Self:
        """Reject conflicting destination operands."""
        if self.destination and self.placement in ("start", "end"):
            raise ValueError("Unexpected destination")

        return self


class Move(Range):
    """Move a balanced range by one adjacent ordinary action in the open draft."""

    direction: Literal["up", "down"] = Field(
        description="Swap with the preceding or following action."
    )


class Single(Action):
    """Require exactly one occurrence."""

    target: Literal["line"] = Field("line", description="Single occurrence only.")

    @model_validator(mode="after")
    def single(self) -> Self:
        """Reject ambiguous or missing addresses."""
        if bool(self.position) == bool(self.ref):
            raise ValueError("Expected one occurrence")

        return self


class Properties(Single):
    """Inspect one occurrence, including private names and notes, without returning Robin."""


class SetName(Single):
    """Rename one occurrence or explicitly pass null to reset its name."""

    name: Annotated[str, Field(min_length=1, pattern=r"^[^\r\n\x00]+$")] | None = Field(
        description="Custom display name or null for the default."
    )


class SetNote(Single):
    """Edit one action note through its form or explicitly pass null to clear it."""

    note: Annotated[str, Field(min_length=1, pattern=r"^[^\x00]+$")] | None = Field(
        description="Action note or null for removal."
    )


def valid_selection(request: Action, selection: list[int] | None) -> bool:
    """Only state operations on lines may consume multiple selected margins."""
    if not selection or selection != sorted(set(selection)):
        return False

    return len(selection) == 1 or (isinstance(request, State) and request.target == "line")


class State(Range):
    """Choose a desired state for compatible actions."""

    ref: Token | None = Field(None, description="Current single or multiple selection_ref.")
    enabled: bool = Field(description="Requested state for every selected occurrence.")
    positions: list[Position] | None = Field(
        None, min_length=2, description="Distinct ordinary actions."
    )


class SetEnabled(State):
    """Set action enablement in one native command when the selection is compatible."""


class SetLogging(State):
    """Set logging independently of action enablement."""


class Cut(Range):
    """Cut a complete interval and replace clipboard contents with verified Robin."""


class Relocate(Range):
    """Recreate at an original boundary, then delete the source. Can leave both copies."""

    placement: Placement = Field(description="Destination relative to the original margins.")
    destination: Position | None = Field(None, description="Original line for before or after.")
    destination_target: Target = Field(
        "line", description="Resolve a destination opener as a whole block."
    )

    @model_validator(mode="after")
    def anchor(self) -> Self:
        """Require a destination exactly for relative placements."""
        if bool(self.destination) != (self.placement in ("before", "after")) or (
            not self.destination and self.destination_target == "block"
        ):
            raise ValueError("Invalid destination")

        return self


class History(Bound):
    """Address the current native history for one subflow."""

    subflow: Name = Field(description="Subflow whose current native history to use.")
    ref: ClassVar[None] = None
    position: ClassVar[None] = None
    target: ClassVar[Target] = "line"


class Undo(History):
    """Undo one current native subflow step, possibly a manual edit. No MCP authorship check."""


class Redo(History):
    """Redo one current native subflow step, possibly a manual edit. No MCP authorship check."""


Inspection = Properties | SetEnabled | SetLogging | SetName | SetNote
Request = (
    Insert
    | Copy
    | Paste
    | Delete
    | Replace
    | Duplicate
    | Move
    | Inspection
    | Cut
    | Relocate
    | Undo
    | Redo
)
TOOLS: Final[dict[str, type[Bound]]] = {
    "desktop_action_insert": Insert,
    "desktop_action_copy": Copy,
    "desktop_action_paste": Paste,
    "desktop_action_delete": Delete,
    "desktop_action_replace": Replace,
    "desktop_action_duplicate": Duplicate,
    "desktop_action_move": Move,
    "desktop_action_properties": Properties,
    "desktop_action_set_enabled": SetEnabled,
    "desktop_action_set_logging": SetLogging,
    "desktop_action_set_name": SetName,
    "desktop_action_set_note": SetNote,
    "desktop_action_cut": Cut,
    "desktop_action_relocate": Relocate,
    "desktop_action_undo": Undo,
    "desktop_action_redo": Redo,
}


class Receipt(Contract):
    """Private evidence for Unicode text left by explicit action Copy."""

    generation: int
    owner: int
    digest: str = Field(pattern="^[a-f0-9]{64}$")
    count: Position

    @classmethod
    def observe(cls, mark: tuple[int, int], text: str, count: int) -> Self:
        """Keep a digest instead of retaining action source on the connection."""
        return cls(
            generation=mark[0], owner=mark[1], digest=sha256(text.encode()).hexdigest(), count=count
        )


class Issue(Contract):
    """Describe a diagnostic without returning user literals."""

    severity: Severity
    position: Position | None


class Timing(Contract):
    """Elapsed worker milliseconds through preparation, dispatch and observation."""

    prepare: int = Field(ge=0)
    dispatch: int = Field(ge=0)
    confirm: int = Field(ge=0)
    cleanup: int = Field(ge=0)


class Report(Contract):
    """Separate the draft effect from clipboard and diagnostic evidence."""

    timing_ms: Timing | None = Field(None, description="Worker phase durations in milliseconds.")
    status: str = Field(
        pattern="^[A-Za-z_]+$",
        description="Confirmed operation, partial replacement or refusal code.",
    )
    subflow: Name = Field(description="Requested logical subflow.")
    dispatched: bool | None = Field(
        None, description="Effect command attempted. Null after lost evidence."
    )
    changed: bool | None = Field(
        None, description="Confirmed draft change, independent of clipboard state."
    )
    previous_total: int | None = Field(None, ge=0, description="Original logical action count.")
    current_total: int | None = Field(None, ge=0, description="Last observed logical action count.")
    start: Position | None = Field(
        None, description="First affected margin, destination for a move."
    )
    count: Position | None = Field(
        None, description="Affected actions, inserted count for replacement."
    )
    removed: int | None = Field(None, ge=0, description="Confirmed deletions, null when unknown.")
    copy_ref: Token | None = Field(
        None, description="Current action receipt. Use the latest after Paste."
    )
    clipboard: Literal[
        "unused", "restored", "published", "failed", "partial", "external", "unknown"
    ] = Field("unknown", description="Clipboard outcome independent of the draft.")
    before: list[Issue] | None = Field(None, description="Observed diagnostics before editing.")
    after: list[Issue] | None = Field(None, description="Observed diagnostics after editing.")
    added: list[Issue] | None = Field(None, description="New diagnostics when comparable.")
    resolved: list[Issue] | None = Field(None, description="Removed diagnostics when comparable.")
    reason: str | None = Field(
        None, pattern="^[A-Z_]+$", description="Cause of incomplete confirmation."
    )


class Commands(Contract):
    """Evidence per operation. Null means insufficient evidence."""

    set_enabled: bool | None
    set_logging: bool | None
    rename: bool | None
    set_note: bool | None


class Details(Contract):
    """Describe a canvas occurrence without returning its operands."""

    position: Position
    display_name: str | None
    custom_name: str | None
    signature: str | None
    enabled: bool | None
    logging_enabled: bool | None
    note: str | None
    boundary: str | None
    block: Block | None
    capabilities: Commands
    available: Commands


class PropertyReport(Report):
    """Return occurrence evidence or verified state changes."""

    properties: Details | None = Field(None, description="Verified occurrence evidence.")
    incompatible: list[Position] | None = Field(
        None, description="Margins excluded by this command or selection shape."
    )
    inconclusive: list[Position] | None = Field(
        None, description="Margins without confirmation of the requested state."
    )
    modified: list[Position] | None = Field(None, description="Changed logical margins.")
    satisfied: list[Position] | None = Field(None, description="Already satisfied logical margins.")


def compatible(
    request: Request,
    report: Report,
    receipt: Receipt | None,
    previous: Receipt | None,
    selection: list[int] | None,
) -> bool:
    """Correlate reported effects with the operation, interval and logical delta."""
    from .robin import actions

    if report.copy_ref or report.subflow != request.subflow or report.dispatched is None:
        return False

    if isinstance(report, PropertyReport) != isinstance(request, Inspection):
        return False

    if report.status.isupper():
        if isinstance(report, PropertyReport):
            if report.properties or report.modified:
                return False

            if report.satisfied or report.incompatible or report.inconclusive:
                if not isinstance(request, State) or not report.previous_total:
                    return False

                first = request.start or request.position or (selection or [0])[0]
                last = report.previous_total if request.target == "block" else request.end or first
                targets = request.positions or (selection if request.target == "line" else None)
                observed = (
                    (report.satisfied or [])
                    + (report.incompatible or [])
                    + (report.inconclusive or [])
                )

                if len(set(observed)) != len(observed) or any(
                    n > report.previous_total or n not in (targets or range(first, last + 1))
                    for n in observed
                ):
                    return False

        return (
            not receipt
            and report.start is None
            and report.removed is None
            and report.dispatched == (report.status == "EFFECT_UNKNOWN")
            and not report.count
            and report.changed is (None if report.dispatched else False)
        )

    before, after, start, count = (
        report.previous_total,
        report.current_total,
        report.start,
        report.count,
    )

    if isinstance(request, History):
        return (
            report.status == ("undone" if isinstance(request, Undo) else "redone")
            and report.dispatched
            and report.changed is True
            and not receipt
            and before is not None
            and after is not None
            and not start
            and not count
        )

    if isinstance(request, Inspection | Relocate | Cut):
        return advanced_matches(request, report, receipt, selection)

    if (
        not report.dispatched
        or before is None
        or (after is None and report.status != "partial")
        or not start
        or not count
    ):
        return False

    anchor = request.position or (selection[0] if selection else None)
    expected = anchor
    length = 1

    if isinstance(request, Range):
        if request.start and request.end:
            expected = request.start
            length = request.end - request.start + 1

        elif isinstance(request, Copy) and request.all:
            expected, length = 1, before

        elif isinstance(request, Copy) and request.positions:
            expected, length = min(request.positions), len(request.positions)

        elif request.target == "block":
            length = (report.removed or 1) if isinstance(request, Replace) else count

        if not expected or expected + length - 1 > before:
            return False

        if request.target == "block" and length < 2 and report.status != "partial":
            return False

        if isinstance(request, Copy):
            return (
                report.status == "copied"
                and report.changed is False
                and start == expected
                and count == length
                and after == before
                and report.clipboard == "published"
                and receipt is not None
                and receipt.count == count
            )

        if isinstance(request, Move):
            expected += 1 if request.direction == "down" else -1

        if isinstance(request, Duplicate):
            anchor = request.destination or (
                expected + length - 1 if request.placement == "after" else expected
            )

    if not report.changed or (receipt and not isinstance(request, Paste)):
        return False

    if isinstance(request, Destination | Duplicate):
        if request.placement in ("start", "end"):
            expected = 1 if request.placement == "start" else before + 1

        elif anchor:
            expected = anchor + int(request.placement == "after")

            if (
                isinstance(request, Destination)
                and request.target == "block"
                and request.placement == "after"
            ):
                if start <= expected:
                    return False

                expected = start

    if start != expected or start > before + 1:
        return False

    if isinstance(request, Move):
        return (
            report.status == "moved"
            and count == length
            and before == after
            and start + count - 1 <= after
        )

    if isinstance(request, Delete):
        return (
            report.status == "deleted"
            and count == length == report.removed
            and after == before - count
        )

    if isinstance(request, Insert | Replace):
        try:
            if count != len(actions(request.robin)):
                return False

        except ValueError:
            return False

    if isinstance(request, Replace):
        if report.status == "partial":
            return report.reason is not None

        return (
            report.status == "replaced"
            and report.removed == length
            and after == before + count - length
        )

    if isinstance(request, Paste):
        if (
            not previous
            or count != previous.count
            or (
                receipt
                and (
                    receipt.digest != previous.digest
                    or receipt.count != count
                    or report.clipboard != "published"
                )
            )
        ):
            return False

        status = "pasted"

    elif isinstance(request, Duplicate):
        if count != length:
            return False

        status = "duplicated"

    else:
        status = "inserted"

    return report.status == status and after == before + count


def advanced_matches(
    request: Inspection | Relocate | Cut,
    report: Report,
    receipt: Receipt | None,
    selection: list[int] | None,
) -> bool:
    """Check original margins and evidence for new commands."""
    total, after = report.previous_total, report.current_total
    count, start = report.count, report.start
    first = request.position or (selection[0] if selection else None)
    sparse = request.positions if isinstance(request, State) else None

    if isinstance(request, State) and selection and len(selection) > 1:
        sparse = selection

    if isinstance(request, Range):
        first = min(sparse) if sparse else request.start or first

    if not total or not count or not start or not first or count > total:
        return False

    last = first + count - 1

    if sparse:
        if count != len(sparse) or max(sparse) > total:
            return False

    elif last > total or (
        request.target == "block"
        and count < 2
        or request.target == "line"
        and last != (request.end if isinstance(request, Range) and request.end else first)
    ):
        return False

    if isinstance(request, Cut):
        return bool(
            start == first
            and report.dispatched
            and report.changed
            and report.removed == count
            and after == total - count
            and (
                report.status == "cut"
                and receipt
                and receipt.count == count
                and report.clipboard == "published"
                or report.status == "partial"
                and not receipt
                and report.reason
            )
        )

    if receipt or report.changed is not report.dispatched:
        return False

    if isinstance(request, Relocate):
        anchor = request.destination
        gap = 1 if request.placement == "start" else total + 1

        if anchor:
            if anchor > total or first <= anchor <= last:
                return False

            gap = anchor + int(request.placement == "after")

            if request.destination_target == "block" and request.placement == "after":
                actual = start + count if report.status != "partial" and start > first else start

                if actual <= gap or actual > total + 1:
                    return False

                gap = actual

        if report.status == "partial":
            return bool(report.reason and report.dispatched and start == gap)

        final = gap - count if gap > last else gap

        return (
            after == total
            and start == final
            and (
                report.status == "relocated"
                and report.dispatched is True
                and final != first
                and report.removed == count
                or report.status == "unchanged"
                and report.dispatched is False
                and final == first
            )
        )

    if not isinstance(report, PropertyReport) or start != first or total != after:
        return False

    if report.incompatible:
        return False

    if report.inconclusive:
        return bool(
            isinstance(request, State)
            and report.status == "partial"
            and report.reason
            and report.dispatched
            and report.modified
            and not report.properties
            and sorted(report.modified + (report.satisfied or []) + report.inconclusive)
            == sorted(sparse or range(first, last + 1))
        )

    if isinstance(request, Properties):
        return bool(
            report.status == "observed"
            and not report.dispatched
            and report.properties
            and report.properties.position == first
        )

    changed = report.modified or []
    satisfied = report.satisfied or []

    return (
        report.properties is None
        and sorted(changed + satisfied) == sorted(sparse or range(first, last + 1))
        and bool(changed) == report.dispatched
        and report.status == ("updated" if changed else "unchanged")
    )
