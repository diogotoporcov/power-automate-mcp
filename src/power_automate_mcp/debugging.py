"""Explicit debugging requests and bounded observations of the open draft."""

from typing import Annotated, Any, Final, Literal, Self

from pydantic import ConfigDict, Field, model_validator

from .execution import Availability, Phase, Reason, State
from .management import Group, Position, Token
from .models import Contract
from .view import DesignerStatusRequest

MAX_VARIABLES: Final[int] = 25
MAX_PREVIEW: Final[int] = 2048
MAX_TEXT: Final[int] = 65536
MAX_PAGE: Final[int] = 25
_MAX_GRID_ROWS: Final[int] = (
    1 << 31
) - 1  # UI Automation GridPattern uses a signed 32-bit row count.


class Context(DesignerStatusRequest):
    """Observe the active canvas and toolbar."""

    resolve_breakpoint: bool = Field(
        False, description="Allow temporary scrolling to verify the paused action's breakpoint."
    )


class Step(DesignerStatusRequest):
    """Invoke one native step. Even one action can have external effects."""

    target: Literal["new", "current"] = Field(description="Require Ready or Paused respectively.")
    mode: Literal["next", "over", "out"] = Field(
        description="Over and Out require a paused, marked context and stepping mode."
    )

    @model_validator(mode="after")
    def origin(self) -> Self:
        """Only Next may start a new run."""
        if self.target == "new" and self.mode != "next":
            raise ValueError("Only Next starts execution")

        return self


class BreakpointRequest(DesignerStatusRequest):
    """List breakpoints on the active canvas."""

    subflow: str = Field(min_length=1, max_length=128, description="Exact active tab name.")


class Breakpoints(BreakpointRequest):
    """Observe passively unless the caller requests a scrolling scan."""

    scan_from: Position | None = Field(
        None,
        description="Allow scrolling. Start at 1. Continue at last + 1 only if last < total.",
    )


class SetBreakpoint(BreakpointRequest):
    """Select one verified action and request its desired breakpoint state."""

    position: Position = Field(description="One-based action on the active canvas.")
    enabled: bool = Field(description="Desired breakpoint state.")


class Selector(Contract):
    """Exact flow variable in one scope. Arguments are excluded."""

    name: str = Field(min_length=1, max_length=128)
    scope: Literal["global", "local"]
    subflow: str | None = Field(None, min_length=1, max_length=128)

    @model_validator(mode="after")
    def owner(self) -> Self:
        """Local selectors require an owner and global selectors exclude one."""
        if (self.scope == "local") != (self.subflow is not None):
            raise ValueError("Invalid variable owner")

        return self


class Reference(Contract):
    """Resolve metadata from this connection before requesting a preview."""

    variable_ref: Token = Field(description="Flow variable from desktop_variable_list.")


class Variables(DesignerStatusRequest):
    """Read exact selectors or connection-local references on one tab."""

    variables: list[Selector | Reference] = Field(
        min_length=1, max_length=MAX_VARIABLES, description="Ordered flow variables or references."
    )


class Read(DesignerStatusRequest):
    """Request only named previews from one selected Variables tab."""

    variables: list[Selector] = Field(
        min_length=1, max_length=MAX_VARIABLES, description="Exact flow variables in request order."
    )

    @model_validator(mode="after")
    def same_tab(self) -> Self:
        """Never switch scopes during a batch."""
        if len({v.subflow for v in self.variables}) != 1:
            raise ValueError("Use one scope and owner per call")

        return self


DEFAULT_PAGE: Final[int] = 5
MAX_COLUMNS: Final[int] = 16
MAX_HEADERS: Final[int] = 128
MAX_DEPTH: Final[int] = 8
MAX_BYTES: Final[int] = 512 * 1024
CONTEXT_BYTES: Final[int] = 2048  # Escaped tab name and fixed receipt fields.
MAX_KEY: Final[int] = 256
Index = Annotated[int, Field(ge=0, le=_MAX_GRID_ROWS - 1)]
Key = Annotated[str, Field(max_length=MAX_KEY)]
Segment = Index | Key
Path = Annotated[list[Segment], Field(min_length=1, max_length=MAX_DEPTH)]


class Range(Contract):
    """Address a literal path, then select a bounded projection."""

    group: Group = Field(
        "flow", description="With name and scope only. A reference already identifies its group."
    )
    path: Path | None = Field(None, description="Literal keys and zero-based positions.")
    operation: Literal["info", "head", "tail", "page", "row", "cell", "properties"] | None = Field(
        None,
        description="Tables default to info. Use row and column for a table cell.",
    )
    offset: Index | None = Field(None, description="Zero-based start of a page.")
    limit: int | None = Field(
        None, ge=1, le=MAX_PAGE, description="Head, tail or page size. Defaults to five."
    )
    columns: list[Segment] | None = Field(
        None,
        min_length=1,
        max_length=MAX_COLUMNS,
        description="Ordered, unique headers or positions.",
        json_schema_extra={"uniqueItems": True},
    )
    row: Index | None = Field(
        None, description="Zero-based table row. Omit for a standalone DataRow."
    )
    column: Segment | None = Field(
        None, description="Exact header or zero-based position for cell."
    )

    @model_validator(mode="after")
    def projection(self) -> Self:
        """Leave field and row availability to the observed representation."""
        op = self.operation

        if op == "properties" and (self.path or self.columns):
            raise ValueError("Configuration has no object path")

        if (self.column is not None) != (op == "cell"):
            raise ValueError("Only cell requires column")

        if (op == "row" and self.row is None) or (
            self.row is not None and op not in ("cell", "row")
        ):
            raise ValueError("Invalid row selection")

        if self.offset is not None and op not in (None, "page"):
            raise ValueError("Offset requires a page")

        if self.limit is not None and op not in (None, "head", "tail", "page"):
            raise ValueError("Invalid page limit")

        if self.columns and (op in ("info", "cell") or len(set(self.columns)) != len(self.columns)):
            raise ValueError("Invalid column selection")

        return self

    @property
    def metadata(self) -> bool:
        """Tables default to metadata unless a range was requested."""
        return (
            self.operation in (None, "info")
            and self.offset is None
            and self.limit is None
            and self.columns is None
        )

    def key_span(self, total: int) -> tuple[int, int]:
        """Keep the shallow metadata limit separate from explicit key pages."""
        return (0, min(MAX_PAGE, total)) if self.metadata else self.span(total)

    def span(self, total: int) -> tuple[int, int]:
        """Return the requested start and exclusive stop, preserving source order."""
        size = self.limit or DEFAULT_PAGE
        start = self.offset or 0

        if self.operation == "tail":
            start = max(total - size, 0)

        elif self.operation in ("row", "cell"):
            start = self.row or 0
            size = 1

        return start, min(total, start + size)


def _inspection_schema(schema: dict[str, Any]) -> None:
    """Express selector and projection alternatives without duplicating field definitions."""
    null = {"type": "null"}
    named = {"variable_ref": null, "name": {"type": "string"}}
    selectors = [
        {
            "required": ["variable_ref"],
            "properties": {
                "variable_ref": {"type": "string"},
                "name": False,
                "scope": False,
                "subflow": False,
                "group": False,
            },
        },
        {
            "required": ["name", "scope"],
            "properties": {**named, "scope": {"const": "global"}, "subflow": null},
        },
        {
            "required": ["name", "scope", "subflow"],
            "properties": {**named, "scope": {"const": "local"}, "subflow": {"type": "string"}},
        },
    ]
    rules = []

    for op, allowed in {
        "info": (),
        "properties": (),
        "head": ("limit", "columns"),
        "tail": ("limit", "columns"),
        "page": ("offset", "limit", "columns"),
        "row": ("row", "columns"),
        "cell": ("row", "column"),
    }.items():
        fields: dict[str, object] = {
            key: null
            for key in ("row", "column", "columns", "offset", "limit")
            if key not in allowed
        }
        required = []

        if op == "properties":
            fields["path"] = null

        if op in ("cell", "row"):
            key = "column" if op == "cell" else "row"
            fields[key] = {"not": null}
            required.append(key)

        rules.append(
            {
                "if": {"required": ["operation"], "properties": {"operation": {"const": op}}},
                "then": {"properties": fields, "required": required},
            }
        )

    rules.append(
        {
            "if": {"properties": {"operation": null}},
            "then": {"properties": {"row": null, "column": null}},
        }
    )
    schema["allOf"] = [{"oneOf": selectors}, *rules]


class Inspect(DesignerStatusRequest, Range):
    """Inspect one variable on the selected tab by name or reference."""

    model_config = ConfigDict(json_schema_extra=_inspection_schema)

    variable_ref: Token | None = Field(
        None, description="Connection-local flow variable reference."
    )
    name: str | None = Field(None, min_length=1, max_length=128, description="Exact flow variable.")
    scope: Literal["global", "local"] | None = Field(None, description="Required with name.")
    subflow: str | None = Field(None, min_length=1, max_length=128, description="Local owner only.")

    @model_validator(mode="after")
    def selector(self) -> Self:
        """Reject mixed or incomplete selectors."""
        if self.variable_ref is not None:
            if self.model_fields_set.intersection({"name", "scope", "subflow", "group"}):
                raise ValueError("Reference excludes explicit selector")

        elif not self.name or not self.scope or (self.scope == "local") != bool(self.subflow):
            raise ValueError("Expected an exact selector")

        return self


class Inspection(DesignerStatusRequest, Range):
    """Carry only resolved metadata to the worker."""

    variable: Selector

    @property
    def variables(self) -> list[Selector]:
        """Share the preview reader's panel and scope checks."""
        return [self.variable]


type Request = Step | SetBreakpoint | Breakpoints | Read | Inspection | Context


class TextValue(Contract):
    """Exact agreement of two bounded native viewer readings."""

    type: Literal["text"]
    value: str = Field(min_length=1, max_length=MAX_TEXT)
    complete: Literal[True]


class DisplayValue(Contract):
    """Native rendering without a precision or timezone claim."""

    type: Literal["number", "datetime"]
    value: str = Field(min_length=1, max_length=256)
    complete: Literal[False]


class BooleanValue(Contract):
    """Recognized native Boolean field and spelling."""

    type: Literal["boolean"]
    value: bool
    complete: Literal[True]


class ListPage(Contract):
    """Ordered grid display strings, without a lossless cell guarantee."""

    type: Literal["list"]
    offset: int = Field(ge=0)
    total: int = Field(ge=0, le=_MAX_GRID_ROWS)
    items: list[Annotated[str, Field(max_length=MAX_PREVIEW)]] = Field(max_length=MAX_PAGE)
    complete: Literal[False]
    clipped: list[int] = Field(default_factory=list, max_length=MAX_PAGE)
    truncated: bool = False
    has_more: bool = False
    next_offset: int | None = Field(None, ge=0)

    @model_validator(mode="after")
    def bounds(self) -> Self:
        """Reject impossible page boundaries."""
        end = self.offset + len(self.items)

        if (
            end > self.total
            or self.has_more != (end < self.total)
            or self.next_offset != (end if self.has_more else None)
            or self.has_more
            and not self.items
            or self.truncated != bool(self.clipped)
            or self.clipped != sorted(set(self.clipped))
            or any(
                not self.offset <= i < end or len(self.items[i - self.offset]) != MAX_PREVIEW
                for i in self.clipped
            )
        ):
            raise ValueError("Inconsistent list page")

        return self


class Column(Contract):
    """One visible field, excluding the native index gutter."""

    index: Index
    name: Key


class Table(Contract):
    """Ordered display strings. Offset identifies the first contiguous row."""

    type: Literal["datatable", "datarow"]
    row_count: int = Field(ge=0, le=_MAX_GRID_ROWS)
    column_count: int = Field(ge=0, le=_MAX_GRID_ROWS)
    columns: list[Column] = Field(max_length=MAX_HEADERS)
    offset: Index | None = None
    rows: list[list[Annotated[str, Field(max_length=MAX_PREVIEW)]]] | None = Field(
        None, max_length=MAX_PAGE
    )
    has_more: bool = False
    next_offset: Index | None = None
    truncated: bool = False
    clipped: list[tuple[Index, Index]] = Field(
        default_factory=list, max_length=MAX_COLUMNS * MAX_PAGE
    )
    complete: Literal[False] = False

    def matches(self, job: Inspection) -> bool:
        """Check shape, coordinates, projection and continuation before delivery."""
        record = self.type == "datarow"
        indices = [c.index for c in self.columns]

        if record and (self.row_count != 1 or job.row is not None):
            return False

        if len(indices) != len(set(indices)) or any(i >= self.column_count for i in indices):
            return False

        if job.metadata:
            return (
                self.rows is None
                and self.offset is None
                and self.next_offset is None
                and not self.has_more
                and not self.clipped
                and indices == list(range(min(self.column_count, MAX_HEADERS)))
                and self.truncated == (self.column_count > MAX_HEADERS)
            )

        if self.rows is None or not indices or len(indices) > MAX_COLUMNS:
            return False

        if job.operation == "cell" and not record and job.row is None:
            return False

        wanted = [job.column] if job.column is not None else job.columns

        if wanted is None:
            if len(indices) != self.column_count or indices != list(range(len(indices))):
                return False

        elif self.column_count > MAX_HEADERS and any(isinstance(k, str) for k in wanted):
            return False

        elif len(wanted) != len(indices) or any(
            k != (c.index if isinstance(k, int) else c.name)
            for k, c in zip(wanted, self.columns, strict=True)
        ):
            return False

        start, stop = job.span(self.row_count)
        end = start + len(self.rows)
        more = end < self.row_count and job.operation not in ("row", "cell")

        if (
            start != self.offset
            or end > stop
            or (not self.rows and (start != self.row_count or job.operation in ("row", "cell")))
        ):
            return False

        return (
            all(len(row) == len(indices) for row in self.rows)
            and self.has_more == more
            and self.next_offset == (end if more else None)
            and self.truncated == bool(self.clipped or end < stop)
            and all(
                start <= i < end
                and j in indices
                and len(self.rows[i - start][indices.index(j)]) == MAX_PREVIEW
                for i, j in self.clipped
            )
        )


class Structure(Contract):
    """Shallow metadata without values."""

    type: Literal[
        "object",
        "list_info",
        "binary",
        "file",
        "folder",
        "text_info",
        "number_info",
        "boolean_info",
        "datetime_info",
    ]
    byte_count: int | None = Field(None, ge=0)
    total: int | None = Field(None, ge=0, le=_MAX_GRID_ROWS)
    keys: list[Key] = Field(default_factory=list, max_length=MAX_PAGE)
    offset: int = Field(0, ge=0)
    has_more: bool = False
    next_offset: int | None = Field(None, ge=0)
    truncated: bool = False

    @model_validator(mode="after")
    def shape(self) -> Self:
        """Exclude unrelated metadata from each representation."""
        keyed = self.type in ("object", "file", "folder")

        if self.byte_count is not None and self.type != "binary":
            raise ValueError("Unexpected byte count")

        if (keyed or self.type == "list_info") != (self.total is not None):
            raise ValueError("Unexpected item count")

        count = (self.total or 0) if keyed else 0

        end = self.offset + len(self.keys)

        if (
            end > count
            or self.has_more != (end < count)
            or self.next_offset != (end if self.has_more else None)
            or self.has_more
            and not self.keys
            or self.truncated
            and not self.has_more
        ):
            raise ValueError("Unexpected property keys")

        return self


class Property(Contract):
    """Display evidence only, without inferring an underlying type."""

    type: Literal["display"]
    value: str = Field(max_length=MAX_PREVIEW)
    truncated: bool
    complete: Literal[False] = False


class Configuration(Contract):
    """Configuration without any current or default value."""

    type: Literal["properties"] = "properties"
    data_type: str | None = None
    external_name: str | None = None
    description: str | None = None
    optional: bool | None = None
    sensitive: bool
    pinned: bool | None = None
    default_field: bool = False
    has_default: bool | None = None

    @model_validator(mode="after")
    def protected(self) -> Self:
        """Disallow free-form metadata on sensitive observations."""
        if self.sensitive and (
            self.external_name is not None
            or self.description is not None
            or self.has_default is not None
        ):
            raise ValueError("Unexpected sensitive metadata")

        return self


type Content = (
    Configuration
    | TextValue
    | DisplayValue
    | BooleanValue
    | ListPage
    | Table
    | Structure
    | Property
)


class Detail(Contract):
    """One viewer observation or a refusal with no data."""

    status: Literal[
        "observed",
        "protected",
        "UNAVAILABLE",
        "INVALID_SESSION",
        "STALE_REFERENCE",
        "TARGET_CHANGED",
        "DESIGNER_BLOCKED",
        "UI_UNCONFIRMED",
    ] = Field(description="Check for a remaining menu or dialog after UI_UNCONFIRMED.")
    variable: Selector | None = Field(None, description="Verified flow variable.")
    execution_status: Literal["ready", "paused", "runtime_error"] | None = Field(
        None, description="Observed state, independent of value provenance."
    )
    active_subflow: str | None = Field(
        None, min_length=1, max_length=128, description="Verified active Designer tab."
    )
    group: Group = Field("flow", description="Group of the verified selector, when present.")
    path: Path | None = Field(None, description="Observed path relative to the variable.")
    reason: (
        Literal["index", "column", "ambiguous", "property", "unsupported", "width", "budget"] | None
    ) = Field(None, description="Selection or observation limit when known.")
    content: Content | None = Field(None, description="Value viewer data only. May be residual.")

    @model_validator(mode="after")
    def consistent(self) -> Self:
        """Require identity and execution context for every positive observation."""
        if (self.path and not self.content) or (self.reason and self.status != "UNAVAILABLE"):
            raise ValueError("Unverified inspection")

        if (self.status == "observed") != (self.content is not None):
            raise ValueError("Unexpected viewer data")

        if self.status in ("observed", "protected"):
            if not self.variable or not self.execution_status or not self.active_subflow:
                raise ValueError("Missing context")

            if self.variable.subflow not in (None, self.active_subflow):
                raise ValueError("Wrong local owner")

        elif self.variable or self.execution_status or self.active_subflow:
            raise ValueError("Unverified context")

        return self

    def compatible(self, request: Request) -> bool:
        """Correlate the exact selector and page with the original request."""
        if not isinstance(request, Inspection):
            return False

        if self.status.isupper():
            return self.status in ("UNAVAILABLE", "UI_UNCONFIRMED")

        if request.variable != self.variable or request.group != self.group:
            return False

        if self.content is None:
            return True

        if self.path != request.path or len(self.model_dump_json().encode()) > MAX_BYTES:
            return False

        page = self.content

        if request.operation == "properties" or isinstance(page, Configuration):
            return request.operation == "properties" and isinstance(page, Configuration)

        if isinstance(page, Table):
            return page.matches(request)

        if isinstance(page, Structure):
            if page.type in ("object", "file", "folder"):
                total = page.total or 0
                start, stop = request.key_span(total)

                return (
                    request.operation in (None, "info", "head", "tail", "page")
                    and not request.columns
                    and page.offset == start
                    and len(page.keys) == stop - start
                    and page.truncated == (request.metadata and stop < total)
                )

            return request.metadata and (
                request.operation == "info"
                or page.type in ("object", "binary", "file", "folder", "list_info")
            )

        if isinstance(page, ListPage):
            start, stop = request.span(page.total)

            if request.path and isinstance(request.path[-1], int) and request.metadata:
                start = request.path[-1]
                stop = start + 1

            return (
                request.operation in (None, "head", "tail", "page")
                and not request.columns
                and page.offset == start
                and len(page.items) == stop - start
            )

        return (
            request.metadata
            and request.operation is None
            and (bool(request.path) if isinstance(page, Property) else not request.path)
        )


class Location(Contract):
    """One native row. A marker does not prove execution or completion."""

    position: Position
    action: str | None = Field(None, max_length=128)
    breakpoint: bool | None


class BreakpointPage(Contract):
    """One verified contiguous interval, never a global negative result."""

    first: Position
    last: Position
    total: Position
    items: list[Location]

    @model_validator(mode="after")
    def coverage(self) -> Self:
        """Exclude gaps in the reported interval and invalid positive evidence."""
        positions = [row.position for row in self.items]

        if (
            not self.first <= self.last <= self.total
            or (self.first == 1 and self.last == self.total)
            or positions != sorted(set(positions))
            or any(not self.first <= n <= self.last for n in positions)
            or not all(row.breakpoint for row in self.items)
        ):
            raise ValueError("Invalid partial breakpoint inventory")

        return self


class Preview(Contract):
    """Localized display text only. A preview never certifies a complete typed value."""

    variable: Selector
    status: Literal["displayed", "protected", "unavailable"]
    preview: str | None = Field(None, max_length=MAX_PREVIEW)
    complete: Literal[False] = False

    @model_validator(mode="after")
    def protected(self) -> Self:
        """Unavailable items must never carry data."""
        if (self.status == "displayed") != (self.preview is not None):
            raise ValueError("Inconsistent preview")

        return self


class Steps(Contract):
    """Next from Ready or the current pause. Over and Out require a verified pause."""

    next: Availability
    over: Availability
    out: Availability


class Result(Contract):
    """Verified observations or a conservative refusal without provider details."""

    status: Literal[
        "observed",
        "partial",
        "unchanged",
        "changed",
        "activity_observed",
        "pause_observed",
        "position_changed",
        "STALE_REFERENCE",
        "INVALID_SESSION",
        "TARGET_CHANGED",
        "DESIGNER_BLOCKED",
        "COMMAND_DISABLED",
        "UNAVAILABLE",
        "STATE_CONFLICT",
        "EFFECT_UNKNOWN",
    ] = Field(description="Observation or command outcome. Never implies flow success.")
    dispatched: bool | None = Field(description="Effect command attempted. Null if transport lost.")
    commands: Steps | None = Field(
        None, description="Step capabilities including marker and context checks."
    )
    reason: Reason | None = Field(None, description="Observed impediment to the command.")
    phase: Phase | None = Field(None, description="Stage of a refusal or inconclusive observation.")
    execution_status: State | Literal["pausing"] = Field(
        "unknown", description="Last verified execution state."
    )
    active_subflow: str | None = Field(
        None, max_length=128, description="Visible tab, independent of the call stack."
    )
    location: Location | None = Field(None, description="Running marker on the active canvas only.")
    next_enabled: bool | None = Field(None, description="Native Step button availability only.")
    over_enabled: bool | None = Field(None, description="Native Step over button, if visible.")
    out_enabled: bool | None = Field(None, description="Native Step out button, not authorization.")
    breakpoints: list[Location] | None = Field(
        None, description="Complete verified inventory only. Null does not mean empty."
    )
    breakpoint_page: BreakpointPage | None = Field(
        None, description="Partial coverage only. Continue at last + 1 while last is below total."
    )
    breakpoint_target: Location | None = Field(
        None, description="Verified state of the requested occurrence after Set."
    )
    variables: list[Preview] | None = Field(
        None,
        max_length=MAX_VARIABLES,
        description="Ordered display previews, never a typed snapshot.",
    )

    @model_validator(mode="after")
    def consistent(self) -> Self:
        """Keep command receipts separate from reads."""
        if self.status == "EFFECT_UNKNOWN":
            if self.dispatched is False:
                raise ValueError("Missing possible dispatch")

        elif self.dispatched is not (
            self.status in ("changed", "position_changed", "activity_observed", "pause_observed")
        ):
            raise ValueError("Invalid dispatch evidence")

        if (self.status == "partial") != (self.breakpoint_page is not None):
            raise ValueError("Missing partial coverage")

        if self.breakpoint_page is not None and self.breakpoints is not None:
            raise ValueError("Conflicting breakpoint coverage")

        if self.breakpoints is not None:
            positions = [row.position for row in self.breakpoints]

            if positions != sorted(set(positions)) or not all(
                row.breakpoint for row in self.breakpoints
            ):
                raise ValueError("Invalid breakpoint inventory")

        return self

    def compatible(self, request: Request) -> bool:
        """Check each worker receipt against the submitted operation and targets."""
        if isinstance(request, Inspection) or self.dispatched is None:
            return False

        if self.commands and (not isinstance(request, Context) or self.status != "observed"):
            return False

        if self.breakpoint_target is not None:
            if (
                not isinstance(request, SetBreakpoint)
                or self.status not in ("changed", "unchanged")
                or self.breakpoint_target.position != request.position
                or self.breakpoint_target.breakpoint is not request.enabled
            ):
                return False

        controls = (self.next_enabled, self.over_enabled, self.out_enabled)

        if not isinstance(request, Context) and any(x is not None for x in controls):
            return False

        if self.status.isupper():
            return (
                self.variables is None
                and self.breakpoints is None
                and self.location is None
                and all(x is None for x in controls)
                and self.active_subflow is None
                and (not self.dispatched or isinstance(request, Step | SetBreakpoint))
                and (self.status != "COMMAND_DISABLED" or isinstance(request, Step))
                and (self.status != "STATE_CONFLICT" or isinstance(request, Step))
                and self.status not in ("INVALID_SESSION", "STALE_REFERENCE")
            )

        if not isinstance(request, Context) and self.location is not None:
            return False

        if isinstance(request, Read):
            return (
                self.status == "observed"
                and self.breakpoints is None
                and self.active_subflow is not None
                and self.execution_status in ("ready", "paused", "runtime_error")
                and [v.variable for v in self.variables or []] == request.variables
                and request.variables[0].subflow in (None, self.active_subflow)
            )

        if self.variables is not None:
            return False

        if isinstance(request, BreakpointRequest):
            if self.active_subflow != request.subflow or self.execution_status != "ready":
                return False

            if isinstance(request, SetBreakpoint):
                if self.breakpoints is None:
                    return self.breakpoint_target is not None

                present = any(row.position == request.position for row in self.breakpoints)
                return (
                    self.status in ("changed", "unchanged")
                    and self.execution_status == "ready"
                    and present == request.enabled
                )

            if not isinstance(request, Breakpoints):
                return False

            if self.breakpoint_page:
                return self.breakpoints is None and request.scan_from == self.breakpoint_page.first

            return (
                self.status == "observed"
                and self.breakpoints is not None
                and request.scan_from in (None, 1)
            )

        if self.breakpoints is not None:
            return False

        if isinstance(request, Step):
            paused = "pause_observed" if request.target == "new" else "position_changed"
            return (self.status == paused and self.execution_status == "paused") or (
                self.status == "activity_observed" and self.execution_status == "running"
            )

        return (
            self.status == "observed"
            and self.active_subflow is not None
            and (self.location is None or self.execution_status in ("running", "paused"))
        )


TOOLS: Final[dict[str, tuple[type[Request | Variables | Inspect], str]]] = {
    "desktop_designer_debug_status": (
        Context,
        "Observe Designer execution and the Running marker. Optional resolve_breakpoint allows "
        "temporary scrolling while paused. Enabled flags describe buttons. "
        "Commands include step prerequisites. No values or run identity.",
    ),
    "desktop_designer_step": (
        Step,
        "Step the Designer once. Only Next starts from Ready. "
        "Current requires a verified pause location. Over and Out can run "
        "many actions with destructive external effects. Never retry blindly.",
    ),
    "desktop_breakpoint_list": (
        Breakpoints,
        "List Ready Designer breakpoints passively or allow scrolling with scan_from=1. "
        "Continue at scan_from=last+1 only while last < total. An empty page covers only "
        "its interval. Pages are independent observations. Restart after edits or inconsistency.",
    ),
    "desktop_breakpoint_set": (
        SetBreakpoint,
        "Set one Ready Designer breakpoint. Check breakpoint_target. "
        "May navigate, select and open menus. Never repeat an uncertain toggle.",
    ),
    "desktop_variable_inspect": (
        Inspect,
        "Inspect one Designer variable. Use properties for configuration or "
        "info, head, tail, page, row or cell for values. "
        "Page list items, property names or table rows with next_offset. Check clipped for cuts. "
        "Values may be sensitive. "
        "Requires foreground and selected scope. May move focus. Values can be residual. "
        "Check for open dialogs after interruption. Never retry automatically.",
    ),
    "desktop_variable_read": (
        Variables,
        "Focus named flow variables on the visible Designer tab. Returns potentially "
        "sensitive, localized, possibly residual previews, never an atomic snapshot.",
    ),
}
