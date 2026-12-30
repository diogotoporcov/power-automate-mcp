"""Strict Designer exploration requests and connection-local observation references."""

from collections import OrderedDict
from dataclasses import dataclass, replace
from hashlib import sha256
from secrets import token_urlsafe
from typing import Final, Literal, Self

from pydantic import Field, model_validator

from . import editing as ed
from . import management as m
from .management import Bound as Bound
from .management import Group as Group
from .management import Name as Name
from .management import Page as Page
from .management import Position as Position
from .management import Scope as Scope
from .management import Severity as Severity
from .management import Token as Token
from .models import Contract


class Search(Page):
    """Search native flow text."""

    query: str = Field(min_length=1, pattern=r"\S", description="Text for Search inside the flow.")


class Variables(Page):
    """Discover names without reading variable values."""

    scope: Scope = Field(default="global", description="Global or subflow-local variables.")
    subflow: Name | None = Field(default=None, description="Required only for local scope.")
    group: Group | None = Field(default=None, description="Restrict to one variable group.")
    query: Name | None = Field(default=None, description="Case-insensitive name substring.")

    @model_validator(mode="after")
    def owner(self) -> Self:
        """Keep local and global owners distinct."""
        if (self.scope == "local") != (self.subflow is not None):
            raise ValueError("Missing or unexpected owner")

        return self


class Usages(Page):
    """Ask the native variable context command."""

    variable_ref: Token = Field(description="Variable from desktop_variable_list.")


class Errors(Page):
    """Inspect diagnostics independently of Flow checker."""

    severity: Severity | None = Field(default=None, description="Optional diagnostic severity.")
    subflow: Name | None = Field(default=None, description="Exact owner filter.")


class Goto(Bound):
    """Provide either one hit or both location fields."""

    hit_ref: Token | None = Field(
        default=None, description="Revalidate a result before navigation."
    )
    subflow: Name | None = Field(default=None, description="Exact subflow for explicit navigation.")
    position: Position | None = Field(default=None, description="One-based logical margin.")

    @model_validator(mode="after")
    def location(self) -> Self:
        """Reject mixed addresses."""
        if self.hit_ref:
            if self.position or self.subflow:
                raise ValueError("Mixed address")

        elif not (self.position and self.subflow):
            raise ValueError("Incomplete address")

        return self


class Definition(Bound):
    """Copy the native subflow definition through the clipboard. May expose sensitive data."""

    subflow: Name = Field(description="Exact logical subflow name.")


class Expand(Definition):
    """Set the requested state at a block opening."""

    position: Position = Field(description="Logical position of the opening action.")
    expanded: bool = Field(description="True to expand or false to collapse.")


class Bounds(Definition):
    """Optional inclusive range."""

    start: Position | None = Field(default=None, description="First margin, required for range.")
    end: Position | None = Field(default=None, description="Last margin, required for range.")

    def check_range(self, required: bool) -> None:
        """Reject incomplete, reversed or unexpected intervals."""
        if required:
            if not self.start or not self.end or self.end < self.start:
                raise ValueError("Invalid interval")

        elif self.start or self.end:
            raise ValueError("Unexpected interval")


class Select(Bounds):
    """Replace or clear the selection."""

    mode: Literal["single", "range", "positions", "all", "clear"] = Field(
        description="Selection mode."
    )
    position: Position | None = Field(default=None, description="Required only for single.")
    positions: list[Position] | None = Field(
        default=None, min_length=1, description="Distinct margins for positions mode."
    )

    @model_validator(mode="after")
    def options(self) -> Self:
        """Require the exact operands of the chosen mode."""
        self.check_range(self.mode == "range")

        if (self.mode == "single") != bool(self.position) or (self.mode == "positions") != bool(
            self.positions
        ):
            raise ValueError("Incompatible mode")

        if self.positions and len(set(self.positions)) != len(self.positions):
            raise ValueError("Duplicate margin")

        return self


class Robin(Bounds):
    """Copy original action text through the clipboard. May expose sensitive data."""

    scope: Literal["selection", "range", "all"] = Field(
        description="Existing selection, inclusive range or entire body."
    )
    selection_ref: Token | None = Field(
        default=None, description="Optional previous selection to verify in selection mode."
    )

    @model_validator(mode="after")
    def options(self) -> Self:
        """Never establish a new selection for selection scope."""
        self.check_range(self.scope == "range")

        if self.selection_ref and self.scope != "selection":
            raise ValueError("Unexpected selection")

        return self


TOOLS: Final[dict[str, type[Bound]]] = {
    "desktop_flow_search": Search,
    "desktop_variable_list": Variables,
    "desktop_variable_find_usages": Usages,
    "desktop_error_list": Errors,
    "desktop_action_goto": Goto,
    "desktop_action_select": Select,
    "desktop_action_expand": Expand,
    "desktop_action_read_robin": Robin,
    "desktop_subflow_read": Definition,
}


ALL_TOOLS: Final[dict[str, type[Bound]]] = TOOLS | m.TOOLS | ed.TOOLS


class Variable(Contract):
    """Native name and owner only."""

    name: Name
    scope: Scope
    subflow: Name | None
    group: Group
    pinned: bool | None = None
    variable_ref: Token | None = None


class Hit(Contract):
    """One row in native order, including repeated locations."""

    order: Position
    source: Literal["text", "usage", "diagnostic"]
    subflow: Name | None
    position: Position | None
    label: str | None = None
    severity: Severity | None = None
    hit_ref: Token | None = None


class Result(Contract):
    """Separate coverage, navigation, selection and clipboard evidence."""

    status: str = Field(
        pattern=r"^[A-Za-z_]+$",
        description="Operational outcome. Uppercase means unconfirmed or refused.",
    )
    items: list[Hit | Variable] = Field(
        default_factory=list, description="Native rows in observed order."
    )
    returned: int = Field(default=0, ge=0, description="Rows in this page.")
    total: int | None = Field(default=None, ge=0, description="Known filtered inventory size.")
    complete: bool = Field(default=False, description="Full inventory observed before pagination.")
    next_cursor: Token | None = Field(
        default=None, description="Repeat filters with this continuation."
    )
    subflow: str | None = Field(default=None, description="Confirmed logical tab.")
    position: Position | None = Field(default=None, description="Confirmed margin.")
    highlighted: bool | None = Field(
        default=None, description="Independent search highlight evidence."
    )
    focused: bool | None = Field(default=None, description="Keyboard focus on addressed action.")
    selected: list[Position] | None = Field(default=None, description="Confirmed selected margins.")
    selection_ref: Token | None = Field(
        default=None, description="Revalidate this selection before copying."
    )
    previous: bool | None = Field(default=None, description="Prior expansion state.")
    expanded: bool | None = Field(default=None, description="Confirmed expansion state.")
    changed: bool | None = Field(default=None, description="Confirmed expansion change.")
    robin: str | None = Field(
        default=None, description="Original PAD text. May contain sensitive data."
    )
    clipboard: Literal[
        "unused", "restored", "published", "partial", "external", "failed", "unknown"
    ] = Field(
        default="unused",
        description="Independent clipboard outcome. A fresh copy may replace prior contents.",
    )


_REFERENCE_CAPACITY: Final[int] = 1024
_REFERENCE_BYTES: Final[int] = 24


class Managed(Result):
    """Panel rows or an observed change to the Designer."""

    entries: list[m.Entry] = Field(
        default_factory=list, description="Contextual rows in native order."
    )
    dispatched: bool | None = Field(
        default=False, description="Effect command sent, or unknown on interruption."
    )
    favorite: bool | None = Field(default=None, description="Confirmed final star state.")
    name: str | None = Field(default=None, description="Confirmed resulting name.")
    copy_ref: Token | None = Field(default=None, description="Private receipt for explicit Paste.")
    sort_by: m.SortBy | None = Field(default=None, description="Observed dropdown key.")
    sort_order: m.SortOrder | None = Field(default=None, description="Observed dropdown direction.")
    inventory: list[str] | None = Field(
        default=None, description="Dropdown order after the operation."
    )
    tabs: list[str] | None = Field(default=None, description="Open tabs in visual order.")


class MergeWarning(Contract):
    """Report only an observed native merge, without variable contents."""

    code: Literal["VARIABLES_MERGED"] = "VARIABLES_MERGED"
    message: Literal[
        "The Designer merged both variables. Review references, properties and sensitivity."
    ] = "The Designer merged both variables. Review references, properties and sensitivity."


MERGE_HINT: Final[str] = (
    "Name conflict. Set merge_if_exists to true to allow a supported native merge."
)


class VariableEditResult(Managed):
    """Describe a verified merge or an actionable name conflict."""

    warnings: list[MergeWarning] = Field(
        default_factory=list,
        max_length=1,
        description="Only a verified native merge produces a warning.",
    )
    message: (
        Literal["Name conflict. Set merge_if_exists to true to allow a supported native merge."]
        | None
    ) = Field(None, description="Consent guidance for a supported name conflict.")


class Edited(Result):
    """Carry a compact authoring report through the shared exploration channel."""

    report: ed.Report | ed.PropertyReport


class Job(Contract):
    """Typed worker command with resolved context."""

    offset: int = Field(default=0, ge=0)
    operation: str = ""
    request: (
        Search
        | Variables
        | Usages
        | Errors
        | Goto
        | Select
        | Expand
        | Robin
        | Definition
        | ed.Request
        | m.Request
    )

    variable: Variable | None = None
    source: Search | Usages | m.Usage | Errors | None = None
    entry: m.Entry | None = None
    peer: list[int] | None = None
    panel: m.Panel | None = None
    action_copy: ed.Receipt | None = None
    receipt: m.Receipt | None = None
    hit: Hit | None = None
    selection: list[Position] | None = None
    revision: str | None = None

    def digest(self) -> str:
        """Bind a new management reply to all operands on this private channel."""
        return sha256(self.model_dump_json().encode()).hexdigest()

    @model_validator(mode="before")
    @classmethod
    def route(cls, raw: object) -> object:
        """Require an explicit operation on the private wire even for overlapping shapes."""
        if not isinstance(raw, dict):
            return raw

        request = raw.get("request")
        op = raw.get("operation")

        if isinstance(request, Bound) and op is None:
            op = next((key for key, model in ALL_TOOLS.items() if type(request) is model), None)

        if not isinstance(op, str) or op not in ALL_TOOLS:
            raise ValueError("Unknown exploration route")

        return {**raw, "operation": op, "request": ALL_TOOLS[op].model_validate(request)}

    @model_validator(mode="after")
    def resolved(self) -> Self:
        """Check dependent private evidence before dispatch."""
        r = self.request

        if type(r) is not ALL_TOOLS[self.operation]:
            raise ValueError("Ambiguous operation")

        if self.source and self.source.session_id != r.session_id:
            raise ValueError("Mismatched replay session")

        if self.offset and not (isinstance(r, Page) and r.cursor):
            raise ValueError("Unexpected cursor offset")

        needs_action = isinstance(r, m.Favorite)
        needs_element = isinstance(
            r, m.DeleteElement | m.RenameElement | m.ElementUsages
        ) or isinstance(self.source, m.ElementUsages)
        needs_category = isinstance(r, m.Panel) and bool(r.category_ref)
        needs_group = isinstance(r, m.Elements) and bool(r.parent_ref)
        expected_kind = (
            "action"
            if needs_action
            else "category"
            if needs_category
            else "element"
            if needs_element
            else "group"
            if needs_group
            else None
        )

        if (
            (self.entry.kind if self.entry else None) != expected_kind
            or (needs_action != bool(self.panel) or isinstance(r, m.Paste) != bool(self.receipt))
            or (self.panel and self.panel.session_id != r.session_id)
        ):
            raise ValueError("Mismatched management evidence")

        using_hit = isinstance(r, Goto) and bool(r.hit_ref)
        using_variable = (
            isinstance(r, Usages)
            or isinstance(self.source, Usages)
            or (isinstance(r, m.VariableTarget) and bool(r.variable_ref))
        )
        using_selection = (isinstance(r, Robin) and bool(r.selection_ref)) or (
            isinstance(r, ed.Action) and bool(r.ref)
        )

        if isinstance(r, ed.Paste) != bool(self.action_copy) or (
            isinstance(r, ed.Action)
            and using_selection
            and not ed.valid_selection(r, self.selection)
        ):
            raise ValueError("Invalid edit evidence")

        if (
            using_hit != (self.source is not None)
            or using_hit != (self.hit is not None)
            or using_variable != (self.variable is not None)
            or using_selection != (self.selection is not None)
            or using_selection != (self.revision is not None)
        ):
            raise ValueError("Missing or unrelated evidence")

        return self


_FAILURES: Final[frozenset[str]] = frozenset(
    (
        "BACKUP_FAILED CLIPBOARD_BUSY CLIPBOARD_CHANGED COMMAND_DISABLED CONTROL_UNAVAILABLE "
        "COPY_TIMEOUT COPY_UNCONFIRMED COUNT_UNKNOWN DEFINITION_UNCONFIRMED DESIGNER_BLOCKED "
        "EMPTY_SELECTION EMPTY_SUBFLOW EXPANSION_UNCONFIRMED FOCUS_CHANGED FORMAT_UNAVAILABLE "
        "GROUP_UNAVAILABLE INPUT_BUSY INVALID_REQUEST LOADING NOT_EXPANDABLE NOT_READY "
        "PANEL_UNAVAILABLE POSITION_UNAVAILABLE RECURSIVE_COPY_UNCONFIRMED RESULTS_CHANGED "
        "RESULTS_UNCONFIRMED SCOPE_UNAVAILABLE SELECTION_CHANGED SELECTION_UNCONFIRMED "
        "STALE_REFERENCE SUBFLOW_COPY_UNAVAILABLE SUBFLOW_UNCONFIRMED UNCONFIRMED "
        "UNEXPECTED_DIALOG UNKNOWN_LOCATION UNSAFE_POINT VARIABLE_UNAVAILABLE VARIABLES_CHANGED "
        "VIEW_CHANGED STALE_CURSOR RESPONSE_TOO_LARGE COMMAND_UNAVAILABLE TARGET_NOT_FOUND "
        "AMBIGUOUS_TARGET NAME_CONFLICT INVALID_NAME MAIN_PROTECTED MANUAL_ORDER_REQUIRED "
        "DECISION_REQUIRED EFFECT_UNKNOWN AUTOMATION_FAILED INCOMPATIBLE_PROPERTY"
    ).split()
)


_EDIT_FAILURES: Final[frozenset[str]] = _FAILURES | frozenset(
    "INCOMPLETE_STRUCTURE INVALID_ROBIN UNRESOLVED_BLOCK SOURCE_CHANGED COUNT_CHANGED "
    "COUNT_UNCONFIRMED CONTENT_UNCONFIRMED CLIPBOARD_WRITE_FAILED BUDGET_EXHAUSTED".split()
)


def _matches_row(request: Page, row: Hit | Variable) -> bool:
    if isinstance(request, Variables):
        return (
            isinstance(row, Variable)
            and row.scope == request.scope
            and row.subflow == request.subflow
            and (not request.group or row.group == request.group)
            and (not request.query or request.query.casefold() in row.name.casefold())
        )

    if not isinstance(row, Hit):
        return False

    if isinstance(request, Errors):
        return (
            row.source == "diagnostic"
            and row.severity is not None
            and (not request.severity or request.severity == row.severity)
            and (not request.subflow or request.subflow == row.subflow)
        )

    return row.severity is None and row.source == (
        "usage" if isinstance(request, Usages | m.Usage) else "text"
    )


def _selection_matches(request: Select, selected: list[int] | None) -> bool:
    if selected is None or selected != sorted(set(selected)):
        return False

    if request.mode == "all":
        return bool(selected and selected[0] == 1)

    if request.start and request.end:
        return (
            len(selected) == request.end - request.start + 1
            and selected[0] == request.start
            and selected[-1] == request.end
        )

    return selected == sorted(request.positions or ([request.position] if request.position else []))


def _compatible_change(job: Job, result: Managed, receipt: m.Receipt | None) -> bool:
    r = job.request

    if not isinstance(r, m.Browse | m.Mutation) or result.copy_ref:
        return False

    fields = set(result.model_dump(exclude_defaults=True)) - {"status"}

    if isinstance(result, VariableEditResult):
        if not isinstance(r, m.EditVariable) or not r.name:
            return False

        if result.warnings:
            return (
                not receipt
                and r.merge_if_exists
                and result
                == VariableEditResult(
                    status="confirmed", changed=True, dispatched=True, warnings=[MergeWarning()]
                )
            )

        if result.message:
            return (
                not receipt
                and not r.merge_if_exists
                and result.status == "NAME_CONFLICT"
                and result.dispatched is False
                and result.changed is False
                and not fields - {"message", "changed"}
            )

    if result.status.isupper():
        return (
            result.status in _FAILURES
            and not receipt
            and not fields - {"dispatched", "changed"}
            and result.changed is not True
            and (result.dispatched is False or result.changed is None)
            and (result.status != "EFFECT_UNKNOWN" or result.dispatched is not False)
        )

    if isinstance(r, m.VariableCommand):
        return (
            not receipt
            and result.status == "confirmed"
            and not fields - {"changed", "dispatched"}
            and result.changed is not None
            and result.changed == result.dispatched
        )

    if isinstance(r, m.Browse):
        kinds = {"category", "action"} if isinstance(r, m.Panel) else {"group", "element"}

        return (
            not fields - {"entries", "returned", "total", "complete"}
            and not receipt
            and result.status == ("listed" if result.complete else "partial")
            and result.total == (result.returned if result.complete else None)
            and all(
                row.kind in kinds
                and not (row.category_ref or row.action_ref or row.element_ref or row.catalog_id)
                for row in result.entries
            )
        )

    if (
        result.status != "confirmed"
        or (result.changed is None and not (isinstance(r, m.Sort) and result.dispatched))
        or (result.changed is not None and result.changed != result.dispatched)
        or result.entries
        or fields
        - {
            "changed",
            "dispatched",
            "name",
            "inventory",
            "tabs",
            "subflow",
            "sort_by",
            "sort_order",
            "favorite",
        }
        or bool(receipt) != isinstance(r, m.Copy)
    ):
        return False

    if isinstance(r, m.Favorite):
        return result.favorite == r.favorite and not fields - {"changed", "dispatched", "favorite"}

    fields -= {"changed", "dispatched"}

    if isinstance(r, m.Copy):
        return bool(not fields and receipt and receipt.name == r.subflow and result.changed)

    if isinstance(r, m.DeleteElement):
        return result.changed is True and not fields

    if isinstance(r, m.RenameElement):
        return result.name == r.new_name and fields == {"name"}

    if isinstance(r, m.Sort | m.Move):
        if fields - {"inventory", "sort_by", "sort_order"}:
            return False

    elif isinstance(r, m.Close):
        if fields - {"tabs", "subflow"}:
            return False

    elif fields - {"inventory", "tabs", "name", "subflow"}:
        return False

    if isinstance(r, m.Sort):
        return bool(
            result.sort_by
            and result.sort_order
            and (not r.sort_by or r.sort_by == result.sort_by)
            and (not r.sort_order or r.sort_order == result.sort_order)
        )

    if isinstance(r, m.Close):
        if result.tabs is None or len(set(result.tabs)) != len(result.tabs):
            return False

        if result.tabs and result.subflow not in result.tabs:
            return False

        if r.scope == "others":
            return result.tabs == [r.subflow]

        if r.scope == "all":
            return not result.tabs and result.subflow is None

        if r.scope == "left":
            return result.tabs[:1] == [r.subflow]

        if r.scope == "right":
            return result.tabs[-1:] == [r.subflow]

        return r.subflow not in result.tabs and result.changed is True

    if not result.inventory or len(set(result.inventory)) != len(result.inventory):
        return False

    if isinstance(r, m.Delete):
        return result.changed is True and r.subflow not in result.inventory

    if isinstance(r, m.Move):
        return r.subflow in result.inventory and r.subflow != result.inventory[0]

    if isinstance(r, m.Edit):
        return (
            result.name == r.new_name
            and r.new_name in result.inventory
            and result.changed == (r.subflow != r.new_name)
            and (not result.changed or r.subflow not in result.inventory)
        )

    if isinstance(r, m.Paste):
        return bool(
            job.receipt
            and result.changed
            and result.name == job.receipt.paste_name
            and job.receipt.name in result.inventory
            and result.name in result.inventory
        )

    return bool(result.changed and result.name == r.name and result.name in result.inventory)


class Observation(Contract):
    """Private result with optional selection fingerprint."""

    peers: list[list[int]] = Field(default_factory=list)
    result: Result | Managed | VariableEditResult | Edited
    command_digest: str | None = None
    action_copy: ed.Receipt | None = None
    receipt: m.Receipt | None = None
    revision: str | None = None

    def compatible(self, job: Job) -> bool:
        """Match both the operation and its operands before projecting any worker data."""
        r = job.request
        result = self.result

        if self.peers and not (
            (
                (
                    isinstance(r, m.Elements)
                    and isinstance(result, Managed)
                    and len(self.peers) == len(result.entries)
                )
                or (isinstance(r, Variables) and len(self.peers) == len(result.items))
            )
            and all(0 < len(peer) <= 64 for peer in self.peers)
        ):
            return False

        if isinstance(r, ed.Request):
            return (
                isinstance(result, Edited)
                and self.command_digest == job.digest()
                and not self.revision
                and not self.logical_count
                and not self.receipt
                and (not result.status.isupper() or result.status in _EDIT_FAILURES)
                and (result.report.reason is None or result.report.reason in _EDIT_FAILURES)
                and result.status == result.report.status
                and result == Edited(status=result.status, report=result.report)
                and ed.compatible(
                    r, result.report, self.action_copy, job.action_copy, job.selection
                )
            )

        if isinstance(result, Edited) or self.action_copy:
            return False

        if isinstance(r, m.Request):
            if self.command_digest != job.digest():
                return False

        elif self.command_digest is not None:
            return False

        if isinstance(result, Managed):
            return (
                not self.revision
                and not self.logical_count
                and _compatible_change(job, result, self.receipt)
            )

        if self.receipt or (
            isinstance(r, m.Request)
            and not isinstance(r, m.Usage)
            and result.status != "RESPONSE_TOO_LARGE"
        ):
            return False

        fields = set(result.model_dump(exclude_defaults=True)) - {"status"}
        copying = type(r) in (Definition, Robin)

        if self.revision is not None and not (
            isinstance(r, Select) and result.status == "selected" and result.selected
        ):
            return False

        selecting_all = isinstance(r, Select) and r.mode == "all" and result.status == "selected"

        if self.logical_count is not None and not (
            selecting_all or (isinstance(r, Robin) and result.status == "copied")
        ):
            return False

        if result.status.isupper():
            if (
                result.status.startswith(
                    ("COPY_", "CLIPBOARD_", "DEFINITION_", "BACKUP_", "FORMAT_")
                )
                and not copying
            ):
                return False

            allowed = {"clipboard", "subflow"} if copying else set()
            if isinstance(r, Robin):
                allowed.add("selected")

            return (
                result.status in _FAILURES
                and not fields - allowed
                and (
                    not result.subflow
                    or (isinstance(r, Definition | Robin) and result.subflow == r.subflow)
                )
            )

        if isinstance(r, Page):
            orders = [row.order for row in result.items if isinstance(row, Hit)]
            return (
                orders == sorted(set(orders))
                and not fields - {"items", "total", "complete", "returned"}
                and result.status == ("listed" if result.complete else "partial")
                and (not result.complete or result.total == result.returned)
                and (result.total is None or result.returned <= result.total)
                and all(_matches_row(r, row) for row in result.items)
            )

        if isinstance(r, Goto):
            address = job.hit or r
            return (
                not fields - {"subflow", "position", "selected", "focused", "highlighted"}
                and result.status == "located"
                and result.position is not None
                and result.subflow == address.subflow
                and result.position == address.position
                and result.selected == [result.position]
            )

        if isinstance(r, m.Mutation) or result.subflow != r.subflow:
            return False

        if isinstance(r, Select):
            return (
                not fields - {"subflow", "selected"}
                and result.status == "selected"
                and _selection_matches(r, result.selected)
                and (
                    not selecting_all
                    or (result.selected is not None and self.logical_count == result.selected[-1])
                )
            )

        if isinstance(r, Expand):
            return (
                not fields - {"subflow", "position", "previous", "expanded", "changed"}
                and result.status == "confirmed"
                and result.position == r.position
                and result.previous is not None
                and result.expanded == r.expanded
                and result.changed == (result.previous != r.expanded)
            )

        if (
            not copying
            or result.status != "copied"
            or result.clipboard in {"external", "unused"}
            or not result.robin
            or fields - {"subflow", "selected", "clipboard", "robin"}
        ):
            return False

        from .robin import body_matches, definition_matches

        if isinstance(r, Robin):
            selected = result.selected

            if not selected or selected != sorted(set(selected)):
                return False

            if self.logical_count is not None and self.logical_count < len(selected):
                return False

            if r.scope == "range":
                if selected[0] != r.start or selected[-1] != r.end or not r.start or not r.end:
                    return False

                count = r.end - r.start + 1
                return (self.logical_count is None or self.logical_count == count) and body_matches(
                    result.robin, count
                )

            if r.scope == "all" and (selected[0] != 1 or selected[-1] != self.logical_count):
                return False

            if job.selection and selected != job.selection:
                return False

            return body_matches(result.robin, self.logical_count or len(selected))

        return result.selected is None and definition_matches(result.robin, r.subflow)

    logical_count: Position | None = None

    @model_validator(mode="after")
    def consistent(self) -> Self:
        """Keep failed observations free of code and private reference tokens."""
        result = self.result

        if (
            (not isinstance(result, Edited) and result.status == "copied") != bool(result.robin)
            or result.returned
            != len(result.entries if isinstance(result, Managed) else result.items)
            or (isinstance(result, Managed) and result.items)
        ):
            raise ValueError("Invalid private result")

        if result.selected and len(set(result.selected)) != len(result.selected):
            raise ValueError("Repeated selection position")

        if (
            result.next_cursor
            or result.selection_ref
            or any(
                row.variable_ref if isinstance(row, Variable) else row.hit_ref
                for row in result.items
            )
        ):
            raise ValueError("Unexpected reference")

        return self


class Stale(Exception):
    """A reference cannot be replayed safely."""


@dataclass(frozen=True)
class _Saved:
    request: Bound
    entry: m.Entry | None = None
    peer: list[int] | None = None
    action_copy: ed.Receipt | None = None
    receipt: m.Receipt | None = None
    variable: Variable | None = None
    hit: Hit | None = None
    selection: list[int] | None = None
    revision: str | None = None


class References:
    """Bound memory and never reassign a token to a different observation."""

    def __init__(self) -> None:
        """Start a fresh connection."""
        self.records: OrderedDict[str, tuple[str, _Saved, int, str]] = OrderedDict()

    def retain(self, sessions: set[str]) -> None:
        """Discard only records whose original binding is gone."""
        for key, (_, saved, _, _) in list(self.records.items()):
            if saved.request.session_id not in sessions:
                del self.records[key]

    def _put(self, kind: str, job: _Saved, index: int = 0, digest: str = "") -> str:
        key = token_urlsafe(_REFERENCE_BYTES)
        self.records[key] = kind, job, index, digest

        if len(self.records) > _REFERENCE_CAPACITY:
            self.records.popitem(last=False)

        return key

    def resolve(self, r: Bound) -> tuple[Job, int, str]:
        """Check session, reference kind, filters and owner before entering the worker."""
        fields: dict[str, object] = {"request": r}
        offset = 0
        digest = ""

        def get(key: str, kind: str) -> tuple[_Saved, int, str]:
            record = self.records.get(key)

            if not record or record[0] != kind or record[1].request.session_id != r.session_id:
                raise Stale

            return record[1:]

        if isinstance(r, m.Favorite):
            record = get(r.action_ref, "action")[0]
            fields.update(entry=record.entry, panel=record.request)

        elif isinstance(r, m.Panel) and r.category_ref:
            category = get(r.category_ref, "category")[0]
            origin = category.request

            if not isinstance(origin, m.Panel) or (origin.view, origin.query) != (r.view, r.query):
                raise Stale

            fields["entry"] = category.entry

        elif isinstance(r, m.Elements) and r.parent_ref:
            fields["entry"] = get(r.parent_ref, "group")[0].entry

        elif isinstance(r, m.RenameElement | m.DeleteElement | m.ElementUsages):
            target = get(r.element_ref, "element")[0]
            fields.update(entry=target.entry, peer=target.peer)

        elif isinstance(r, ed.Paste):
            fields["action_copy"] = get(r.copy_ref, "action_copy")[0].action_copy

        elif isinstance(r, m.Paste):
            fields["receipt"] = get(r.copy_ref, "copy")[0].receipt

        elif isinstance(r, Usages | m.VariableTarget) and r.variable_ref:
            prior_variable = get(r.variable_ref, "variable")[0]
            fields["variable"] = prior_variable.variable

            if isinstance(r, m.VariableTarget):
                fields["peer"] = prior_variable.peer

        elif isinstance(r, Goto) and r.hit_ref:
            saved = get(r.hit_ref, "hit")[0]

            if not isinstance(saved.request, Search | Usages | Errors | m.Usage):
                raise Stale

            fields["source"] = saved.request
            fields["variable"] = saved.variable
            fields["hit"] = saved.hit
            fields["entry"] = saved.entry

        elif isinstance(r, Robin) and r.selection_ref:
            saved = get(r.selection_ref, "selection")[0]

            if not isinstance(saved.request, Select) or saved.request.subflow != r.subflow:
                raise Stale

            fields["selection"] = saved.selection
            fields["revision"] = saved.revision

        if isinstance(r, ed.Action) and r.ref:
            saved = get(r.ref, "selection")[0]

            if (
                not isinstance(saved.request, Select)
                or saved.request.subflow != r.subflow
                or not ed.valid_selection(r, saved.selection)
            ):
                raise Stale

            fields.update(selection=saved.selection, revision=saved.revision)

        if isinstance(r, Page) and r.cursor:
            prior, offset, digest = get(r.cursor, "cursor")

            if prior.request != r.model_copy(update={"cursor": None}):
                raise Stale

        return Job.model_validate({**fields, "offset": offset}), offset, digest

    def publish(self, job: Job, offset: int, expected: str, observation: Observation) -> Result:
        """Page a fresh inventory and retain only the evidence needed for replay."""
        r = job.request
        result = observation.result

        if isinstance(result, Edited):
            if observation.action_copy:
                key = self._put("action_copy", _Saved(r, action_copy=observation.action_copy))
                report = result.report.model_copy(update={"copy_ref": key})

                return result.model_copy(update={"report": report})

            return result

        if isinstance(r, Select) and result.selected and observation.revision:
            saved = _Saved(r, selection=result.selected, revision=observation.revision)
            return result.model_copy(update={"selection_ref": self._put("selection", saved)})

        if isinstance(r, m.Mutation) and isinstance(result, Managed):
            if result.dispatched and not isinstance(r, m.Copy | m.Favorite | m.Sort | m.Close):
                for token, (_, prior, _, _) in list(self.records.items()):
                    if prior.request.session_id == r.session_id:
                        del self.records[token]

            if observation.receipt:
                key = self._put("copy", _Saved(r, receipt=observation.receipt))
                return result.model_copy(update={"copy_ref": key})

        if not isinstance(r, Page) or result.status.isupper():
            return result

        digest = sha256(result.model_dump_json().encode()).hexdigest()

        if expected and expected != digest:
            raise Stale

        saved = _Saved(
            r.model_copy(update={"cursor": None}), variable=job.variable, entry=job.entry
        )
        stop = offset + r.limit

        if isinstance(result, Managed):
            entries = result.entries[offset:stop]

            for index, entry in enumerate(entries):
                field = {"action": "action_ref", "category": "category_ref"}.get(
                    entry.kind, "element_ref"
                )
                peer = observation.peers[offset + index] if observation.peers else None
                key = self._put(entry.kind, replace(saved, entry=entry, peer=peer))
                entries[index] = entry.model_copy(update={field: key})

            cursor = (
                self._put("cursor", saved, stop, digest) if stop < len(result.entries) else None
            )

            return result.model_copy(
                update={"entries": entries, "returned": len(entries), "next_cursor": cursor}
            )

        items = result.items[offset:stop]

        for i, row in enumerate(items):
            if isinstance(row, Variable):
                peer = observation.peers[offset + i] if observation.peers else None
                key = self._put("variable", replace(saved, variable=row, peer=peer))
                items[i] = row.model_copy(update={"variable_ref": key})

            elif row.subflow and row.position:
                key = self._put("hit", replace(saved, hit=row))
                items[i] = row.model_copy(update={"hit_ref": key})

        cursor = self._put("cursor", saved, stop, digest) if stop < len(result.items) else None

        return result.model_copy(
            update={"items": items, "returned": len(items), "next_cursor": cursor}
        )
