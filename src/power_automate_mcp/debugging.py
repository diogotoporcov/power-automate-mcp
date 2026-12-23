"""Explicit debugging requests and bounded observations of the open draft."""

from typing import Annotated, Final, Literal, Self

from pydantic import Field, model_validator

from .execution import Availability, Phase, Reason, State
from .management import Position, Token
from .models import Contract
from .view import DesignerStatusRequest

MAX_ROWS: Final = 100
MAX_VARIABLES: Final = 25
MAX_PREVIEW: Final = 2048
MAX_TEXT: Final = 65536
MAX_PAGE: Final = 25
_MAX_GRID_ROWS: Final = (1 << 31) - 1  # UI Automation GridPattern uses a signed 32-bit row count.


class Context(DesignerStatusRequest):
    """Observe the active canvas and toolbar without opening menus."""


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


class Breakpoints(DesignerStatusRequest):
    """List breakpoints on a fully observable active canvas."""

    subflow: str = Field(min_length=1, max_length=128, description="Exact active tab name.")


class SetBreakpoint(Breakpoints):
    """Select one verified action and request its desired breakpoint state."""

    position: Position = Field(description="One-based action on the active flat canvas.")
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


class Range(Contract):
    """Address a bounded slice of a text list, or a single zero-based index."""

    path: list[Annotated[int, Field(ge=0, le=_MAX_GRID_ROWS - 1)]] | None = Field(
        None, min_length=1, max_length=1, description="One text list index, without pagination."
    )
    offset: int | None = Field(
        None, ge=0, le=_MAX_GRID_ROWS - 1, description="First text list index."
    )
    limit: int | None = Field(None, ge=1, le=MAX_PAGE, description="Maximum text list items.")

    @model_validator(mode="after")
    def exclusive(self) -> Self:
        """Preserve the distinction between scalar requests and explicit ranges."""
        if self.path and (self.offset is not None or self.limit is not None):
            raise ValueError("Choose an index or a range")

        return self

    @property
    def start(self) -> int:
        """Return the requested zero-based index."""
        return self.path[0] if self.path else self.offset or 0

    @property
    def count(self) -> int:
        """Bound the number of cells read."""
        return 1 if self.path else self.limit or MAX_PAGE


class Inspect(DesignerStatusRequest, Range):
    """Inspect one flow variable on the selected tab by name or reference."""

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
            if self.model_fields_set.intersection({"name", "scope", "subflow"}):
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

    @model_validator(mode="after")
    def bounds(self) -> Self:
        """Reject impossible page boundaries."""
        if self.offset + len(self.items) > self.total:
            raise ValueError("Page exceeds grid")

        return self


type Content = TextValue | DisplayValue | BooleanValue | ListPage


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
    content: Content | None = Field(None, description="Value viewer data only. May be residual.")

    @model_validator(mode="after")
    def consistent(self) -> Self:
        """Require identity and execution context for every positive observation."""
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

        if request.variable != self.variable:
            return False

        if isinstance(self.content, ListPage):
            page = self.content

            return (
                page.offset == request.start
                and (not request.path or page.offset < page.total)
                and len(page.items) == min(request.count, page.total - page.offset)
            )

        return self.content is None or (
            request.path is None and request.offset is None and request.limit is None
        )


class Location(Contract):
    """One native row. A marker does not prove execution or completion."""

    position: Position
    action: str | None = Field(None, max_length=128)
    breakpoint: bool | None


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
        None, max_length=MAX_ROWS, description="Verified rows or null when unavailable."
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

        if isinstance(request, Breakpoints):
            if self.breakpoints is None or self.active_subflow != request.subflow:
                return False

            if isinstance(request, SetBreakpoint):
                present = any(row.position == request.position for row in self.breakpoints)
                return (
                    self.status in ("changed", "unchanged")
                    and self.execution_status == "ready"
                    and present == request.enabled
                )

            return self.status == "observed" and self.execution_status == "ready"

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
        "Observe Designer execution and the Running marker. Enabled flags describe buttons. "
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
        "Read Designer breakpoints on a fully visible canvas of up to 100 rows. Unavailable "
        "does not mean empty.",
    ),
    "desktop_breakpoint_set": (
        SetBreakpoint,
        "Set one breakpoint on a Ready Designer canvas. May change selection, focus and menus.",
    ),
    "desktop_variable_inspect": (
        Inspect,
        "Open and cancel Designer dialogs for one potentially sensitive flow variable. "
        "Requires foreground and selected scope. May move focus. Values can be residual. "
        "Check for open dialogs after interruption. Never retry automatically.",
    ),
    "desktop_variable_read": (
        Variables,
        "Focus named flow variables on the visible Designer tab. Returns potentially "
        "sensitive, localized, possibly residual previews, never an atomic snapshot.",
    ),
}
