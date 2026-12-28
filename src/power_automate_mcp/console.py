"""Console requests, scoped references and evidence returned by the Windows helper."""

from collections import Counter
from collections.abc import Sequence
from enum import StrEnum
from secrets import token_urlsafe
from typing import Annotated, Final, Literal, Self

from pydantic import Field, TypeAdapter, model_validator

from .access import UNRESTRICTED, Policy, Refusal
from .models import Contract

_MAX_PAGES: Final[int] = 64
_MAX_REFERENCES: Final[int] = 1024

type Page = Literal["home", "flows", "templates"]
type Group = Literal["mine", "shared"]
type State = Literal["stopped", "running", "editing", "stopping", "paused", "unknown"]
type Name = Annotated[str, Field(min_length=1, max_length=256, pattern=r"\S")]
type FlowName = Annotated[str, Field(min_length=1, max_length=100, pattern=r"\S")]
type Token = Annotated[str, Field(min_length=1, max_length=128)]
type Mode = Literal["sequence", "flowchart"]
type Status = Literal[
    "current",
    "selected",
    "AMBIGUOUS_ENVIRONMENT",
    "ENVIRONMENT_UNCONFIRMED",
    "PREMIUM_REQUIRED",
    "FOCUS_REQUIRED",
    "opened",
    "reused",
    "navigated",
    "refreshed",
    "listed",
    "partial",
    "editing",
    "created",
    "renamed",
    "unchanged",
    "copied",
    "SAVED_UNLISTED",
    "started",
    "input_required",
    "already_stopped",
    "stopped",
    "ended",
    "stop_requested",
    "template_created",
    "REFRESH_UNCONFIRMED",
    "NOT_INSTALLED",
    "AUTH_REQUIRED",
    "LOADING",
    "AMBIGUOUS_CONSOLE",
    "INVALID_CONSOLE",
    "CONTEXT_CHANGED",
    "ACCESS_DENIED",
    "BLOCKED",
    "COMMAND_DISABLED",
    "NOT_MATERIALIZED",
    "UNAVAILABLE",
    "INCOMPLETE_VIEW",
    "AMBIGUOUS_FLOW",
    "NOT_FOUND",
    "STALE_REFERENCE",
    "STALE_CURSOR",
    "NAME_CONFLICT",
    "MODE_UNAVAILABLE",
    "TEMPLATE_UNAVAILABLE",
    "DESIGNER_AMBIGUOUS",
    "BIND_FAILED",
    "RUN_CHANGED",
    "UNKNOWN_STATE",
    "EFFECT_UNKNOWN",
    "AUTOMATION_FAILED",
    "AUTOMATION_DISABLED",
    "AUTOMATION_TIMEOUT",
    "UNSUPPORTED_PLATFORM",
    "DESKTOP_UNAVAILABLE",
    "AUTOMATION_UNAVAILABLE",
    "TARGET_CHANGED",
    "DESIGNER_BLOCKED",
    "INVALID_SESSION",
]


class Operation(StrEnum):
    """Public Console operations with distinct postconditions."""

    OPEN = "desktop_console_open"
    NAVIGATE = "desktop_console_navigate"
    REFRESH = "desktop_console_refresh"
    FLOWS = "desktop_flow_list"
    EDIT = "desktop_flow_edit"
    CREATE = "desktop_flow_create"
    RENAME = "desktop_flow_rename"
    COPY = "desktop_flow_copy"
    RUN = "desktop_flow_run"
    STOP = "desktop_flow_stop"
    TEMPLATES = "desktop_template_list"
    TEMPLATE = "desktop_template_create"
    CURRENT = "desktop_environment_current"
    ENVIRONMENTS = "desktop_environment_list"
    SWITCH = "desktop_environment_select"


class Open(Contract):
    """Find or activate the installed Console."""


class Bound(Contract):
    """Require an observed Console context."""

    console_id: Token = Field(
        description="Opaque Console token from desktop_console_open on this connection."
    )


class Navigate(Bound):
    """Select an explicit workspace page."""

    page: Page = Field(description="Destination in the Console navigation pane.")


class Grouped(Bound):
    """Select the ownership group within one library."""

    group: Group = Field(
        default="mine", description="Own or shared items. Use the same group as the listing."
    )


class Listing(Grouped):
    """Read a bounded library page."""

    query: str = Field(
        default="",
        max_length=256,
        description="Case-insensitive name fragment. Empty requests all visible to this group.",
    )
    limit: int = Field(default=25, ge=1, le=100, description="Maximum rows returned on this page.")
    cursor: Token | None = Field(
        default=None, description="Continuation from this listing. Repeat its query and group."
    )


class EnvironmentListing(Bound):
    """Search the environment panel independently of flow groups."""

    query: str = Field(
        default="", max_length=256, description="Case-insensitive environment name fragment."
    )
    limit: int = Field(default=25, ge=1, le=100, description="Maximum environments on this page.")
    cursor: Token | None = Field(
        default=None, description="Continuation for the same query and Console."
    )


class SelectEnvironment(Bound):
    """Authorize a single environment transition."""

    name: Name | None = Field(default=None, description="Exact unique environment name.")
    environment_ref: Token | None = Field(
        default=None, description="Opaque reference from desktop_environment_list."
    )

    @model_validator(mode="after")
    def selector(self) -> Self:
        """Require exactly one destination."""
        if (self.name is None) == (self.environment_ref is None):
            raise ValueError("Choose one environment selector")

        return self


class Target(Grouped):
    """Choose exactly one flow selector."""

    flow_ref: Token | None = Field(
        default=None, description="Opaque flow reference. Supply this or an exact name."
    )
    name: Name | None = Field(
        default=None, description="Exact flow name in this group. Duplicates block the operation."
    )

    @model_validator(mode="after")
    def unique(self) -> Self:
        """Reject absent and competing selectors."""
        if (self.name is None) == (self.flow_ref is None):
            raise ValueError("Choose one selector")

        return self


class Rename(Target):
    """Set an exact replacement name."""

    new_name: FlowName = Field(
        description="New flow name (up to 100 characters). Never overwrites a destination."
    )


class Copy(Target):
    """Create an independent Console copy."""

    new_name: Name | None = Field(
        default=None,
        description="Optional requested name. A generated name is reported if the UI assigns one.",
    )


class Create(Bound):
    """Open a new automation without saving or publishing."""

    name: FlowName = Field(description="Name for the new automation (up to 100 characters).")
    mode: Mode | None = Field(
        default=None,
        description="Required Designer mode if specified. Omit to retain the offered mode.",
    )
    power_fx: bool | None = Field(
        default=None,
        description="Required Power Fx setting if specified, including explicit false.",
    )


class Blank(Create):
    """Start without an existing template."""

    source: Literal["blank"] = Field(description="Open a blank automation.")


class FromTemplate(Create):
    """Require an unambiguous template library reference."""

    source: Literal["template"] = Field(description="Use a selectable published template.")
    template_ref: Token = Field(description="Reference from desktop_template_list.")


CREATION: Final[TypeAdapter[Blank | FromTemplate]] = TypeAdapter(
    Annotated[Blank | FromTemplate, Field(discriminator="source")]
)


class Template(Grouped):
    """Authorize one new template, without publishing it."""

    source: Literal["blank", "flow"] = Field(
        description="Use a new automation or an existing identified flow."
    )
    name: Name = Field(description="New template name in My templates.")
    flow_ref: Token | None = Field(
        default=None, description="Source flow reference when source is flow."
    )
    flow_name: Name | None = Field(
        default=None, description="Exact source flow name instead of a reference."
    )

    @model_validator(mode="after")
    def variant(self) -> Self:
        """Keep template names separate from source selectors."""
        if sum(x is not None for x in (self.flow_name, self.flow_ref)) != int(
            self.source == "flow"
        ):
            raise ValueError("Invalid template source")

        return self


TOOLS: Final[dict[Operation, tuple[type[Contract], str]]] = {
    Operation.OPEN: (
        Open,
        "Reuse or start Power Automate Console and return its context. May "
        "restore the window. Never signs in.",
    ),
    Operation.NAVIGATE: (
        Navigate,
        "Select Home, Flows or Templates and verify the page and content.",
    ),
    Operation.REFRESH: (
        Bound,
        "Refresh the active library. Check status for completion and list again "
        "for new references.",
    ),
    Operation.FLOWS: (
        Listing,
        "Navigate to Flows and find flows by name. May change filters and "
        "scroll. Check complete and next_cursor.",
    ),
    Operation.EDIT: (
        Target,
        "Open or reuse the exact flow Designer. Use session_id with "
        "desktop_subflow_list. May change focus.",
    ),
    Operation.CREATE: (
        Create,
        "Create a blank or template-based flow and bind its Designer. No "
        "explicit save or publication.",
    ),
    Operation.RENAME: (Rename, "Rename one exact flow persistently. Check for collisions first."),
    Operation.COPY: (
        Copy,
        "Copy the published flow to a new draft. Check SAVED_UNLISTED before retrying.",
    ),
    Operation.RUN: (
        Target,
        "Start the published flow. May open Properties. When execution_identified is true, "
        "keep the returned flow_ref for Stop on this connection. "
        "Does not supply inputs or wait for success.",
    ),
    Operation.STOP: (
        Target,
        "Request Stop only for an identified Console run. Use the flow_run result "
        "reference. An unverified run is left active.",
    ),
    Operation.TEMPLATES: (
        Listing,
        "Search own or shared templates. Library presence does not prove creation eligibility.",
    ),
    Operation.TEMPLATE: (
        Template,
        "Save one new template from a blank automation or flow. May open a "
        "Designer. Never publish or overwrite.",
    ),
    Operation.CURRENT: (Bound, "Read the active environment label from the verified Console."),
    Operation.ENVIRONMENTS: (
        EnvironmentListing,
        "List environments by name. May focus the Console. Check complete, active and next_cursor.",
    ),
    Operation.SWITCH: (
        SelectEnvironment,
        "Switch to one exact environment. Use the returned console_id and list again. "
        "Never dismiss dialogs or close Designers.",
    ),
}


class EnvironmentItem(Contract):
    """Environment evidence exposed by the Console panel."""

    name: str = Field(description="Observed environment display name.")
    active: bool | None = Field(
        description="Match to the active label, null for ambiguous evidence."
    )
    enabled: bool = Field(description="Whether the panel row was enabled.")
    environment_ref: str | None = Field(
        default=None,
        description="Connection-local reference for a unique name in a complete inventory.",
    )


class Item(Contract):
    """Public library row without Windows identifiers."""

    name: str = Field(description="Observed display name.")
    group: Group = Field(description="Ownership group in the Console.")
    state: State = Field(
        description="Observed flow status, unknown for a template or unreadable label."
    )
    flow_ref: str | None = Field(default=None, description="Connection-local flow reference.")
    template_ref: str | None = Field(
        default=None, description="Connection-local template reference."
    )
    selectable: bool | None = Field(
        default=None, description="Availability in the creation picker, null when unverified."
    )


class RunItem(Item):
    """Describe the execution associated with the reference at startup."""

    execution_identified: bool = Field(
        description="Run verified this execution for Stop. Stop checks the identity again."
    )


class Result(Contract):
    """Report effects independently from readiness, persistence and membership."""

    status: Status = Field(description="Outcome. Inspect uncertain effects before any retry.")
    console_id: str | None = Field(
        default=None, description="Bound Console context. Reopen on context loss."
    )
    page: Page | None = Field(default=None, description="Last confirmed Console page.")
    environment: str | None = Field(
        default=None, description="Observed environment label when available."
    )
    changed: bool | None = Field(
        default=None, description="Confirmed requested change, false on a no-op, null when unknown."
    )
    dispatched: bool | None = Field(
        default=False,
        description="Whether submission was attempted. Null after loss of worker evidence.",
    )
    session_id: str | None = Field(
        default=None, description="Verified Designer binding for subflow calls on this connection."
    )
    environments: list[EnvironmentItem] = Field(
        default_factory=list, description="Environment page. Use environment for the active label."
    )
    restored: bool | None = Field(
        default=None,
        description="Whether the previous panel and search were restored, null when inapplicable.",
    )
    items: Sequence[Item] = Field(
        default_factory=list, description="Library entries or verified target observations."
    )
    complete: bool | None = Field(
        default=None,
        description="Coverage of the observed query before pagination. Null outside listings.",
    )
    next_cursor: str | None = Field(
        default=None, description="Next observed page, independent of coverage."
    )
    listed: bool | None = Field(
        default=None, description="Destination membership independently observed in the library."
    )
    saved: bool | None = Field(
        default=None, description="Confirmed persistence evidence, null if unknown."
    )
    published: bool | None = Field(
        default=None,
        description="Publication state if established. Creation never requests publication.",
    )
    requested_name_matched: bool | None = Field(
        default=None, description="Whether the actual copy name matches a requested name."
    )


class RunResult(Result):
    """Only a confirmed start returns a flow reference with execution evidence."""

    items: list[RunItem] = Field(default_factory=list, description="Started flow, if observed.")


class Context(Contract):
    """Private Console lifetime and observed scope."""

    hwnd: int
    pid: int
    created: str
    runtime: list[int]
    environment: str | None
    account: str


class Row(Contract):
    """Private evidence. A row coordinate alone cannot authorize a command."""

    name: str
    group: Group
    state: State = "unknown"
    stamp: str = ""
    flow_key: str | None = None
    run: str | None = None
    selectable: bool | None = None

    @property
    def execution_identity(self) -> tuple[str, str] | None:
        """Return the private association needed to revalidate a Console execution."""
        return (self.flow_key, self.run) if self.flow_key and self.run else None


class Job(Contract):
    """Normalized request for the isolated process."""

    operation: Operation
    context: Context | None = None
    group: Group = "mine"
    page: Page | None = None
    query: str = ""
    name: str | None = None
    destination: str | None = None
    by_reference: bool = False
    expected: Row | None = None
    template: Row | None = None
    mode: Mode | None = None
    power_fx: bool | None = None

    def authorize(self, policy: Policy) -> None:
        """Check resolved references and both endpoints before worker submission."""
        if self.operation == Operation.OPEN:
            return

        environment = self.context.environment if self.context else None
        policy.require(environment)

        if self.operation == Operation.SWITCH:
            policy.require(self.name)
            return

        if self.name is not None:
            policy.require(environment, self.name)

        if self.template:
            policy.require(environment, self.template.name)

        if self.destination is not None:
            policy.require(environment, self.destination)

        # PAD can copy immediately, without opening a naming dialog.
        if self.operation == Operation.COPY and policy.restricts_destinations(environment):
            raise Refusal("IDENTITY_INSUFFICIENT")


_FLOW_COMMANDS: Final[frozenset[Operation]] = frozenset(
    {Operation.EDIT, Operation.RENAME, Operation.COPY, Operation.RUN, Operation.STOP}
)
_LIBRARY_COMMANDS: Final[frozenset[Operation]] = _FLOW_COMMANDS | {
    Operation.CREATE,
    Operation.TEMPLATE,
}
_EFFECTS: Final[frozenset[Operation]] = _LIBRARY_COMMANDS | {
    Operation.OPEN,
    Operation.REFRESH,
    Operation.SWITCH,
}
_COMMON_FAILURES: Final[frozenset[str]] = frozenset(
    {
        "AUTH_REQUIRED",
        "LOADING",
        "AMBIGUOUS_CONSOLE",
        "INVALID_CONSOLE",
        "CONTEXT_CHANGED",
        "ACCESS_DENIED",
        "BLOCKED",
        "COMMAND_DISABLED",
        "NOT_MATERIALIZED",
        "UNAVAILABLE",
        "AUTOMATION_FAILED",
        "DESKTOP_UNAVAILABLE",
    }
)
_FAILURE_OPERATIONS: Final[dict[str, frozenset[Operation]]] = {
    "NOT_INSTALLED": frozenset({Operation.OPEN}),
    "REFRESH_UNCONFIRMED": frozenset({Operation.REFRESH}),
    "AMBIGUOUS_ENVIRONMENT": frozenset({Operation.SWITCH}),
    "ENVIRONMENT_UNCONFIRMED": frozenset({Operation.SWITCH}),
    "FOCUS_REQUIRED": frozenset({Operation.ENVIRONMENTS, Operation.SWITCH, Operation.RENAME}),
    "INCOMPLETE_VIEW": _LIBRARY_COMMANDS | {Operation.SWITCH, Operation.FLOWS, Operation.TEMPLATES},
    "PREMIUM_REQUIRED": _LIBRARY_COMMANDS | {Operation.FLOWS, Operation.TEMPLATES},
    "AMBIGUOUS_FLOW": _LIBRARY_COMMANDS,
    "STALE_REFERENCE": _LIBRARY_COMMANDS | {Operation.SWITCH},
    "NOT_FOUND": _LIBRARY_COMMANDS | {Operation.SWITCH},
    "NAME_CONFLICT": frozenset(
        {Operation.RENAME, Operation.COPY, Operation.CREATE, Operation.TEMPLATE}
    ),
    "MODE_UNAVAILABLE": frozenset({Operation.CREATE, Operation.TEMPLATE}),
    "TEMPLATE_UNAVAILABLE": frozenset({Operation.CREATE, Operation.TEMPLATE}),
    "DESIGNER_AMBIGUOUS": frozenset({Operation.CREATE, Operation.EDIT, Operation.TEMPLATE}),
    "BIND_FAILED": frozenset({Operation.CREATE, Operation.EDIT, Operation.TEMPLATE}),
    "RUN_CHANGED": frozenset({Operation.STOP}),
    "UNKNOWN_STATE": frozenset({Operation.RUN, Operation.STOP}),
}


class Observation(Contract):
    """One helper result. Only explicitly projected fields reach the client."""

    result: Result
    context: Context | None = None
    rows: list[Row] = Field(default_factory=list)

    def compatible(self, job: Job) -> bool:
        """Check native evidence before the connection issues any public capabilities."""
        r = self.result
        op = job.operation
        fields = set(r.model_dump(exclude_defaults=True)) - {
            "status",
            "page",
            "changed",
            "dispatched",
        }

        if op in (Operation.ENVIRONMENTS, Operation.SWITCH):
            fields.discard("restored")

        if op != Operation.RUN and any(row.run or row.flow_key for row in self.rows):
            return False

        if (
            op == Operation.STOP
            and r.dispatched
            and (
                not job.expected
                or job.expected.state not in ("running", "paused")
                or not job.expected.execution_identity
            )
        ):
            return False

        if r.status.isupper():
            return self._failure(job, fields)

        if not self.context or not self.context.environment or not r.page:
            return False

        if op == Operation.SWITCH:
            if not job.context or not job.name:
                return False

            changed = job.name != job.context.environment
            return (
                r.status == "selected"
                and not fields
                and not self.rows
                and r.changed is changed
                and r.dispatched is changed
                and self.context == job.context.model_copy(update={"environment": job.name})
            )

        if op != Operation.OPEN and self.context != job.context:
            return False

        if op in (Operation.FLOWS, Operation.TEMPLATES, Operation.ENVIRONMENTS):
            return self._listing(job, fields)

        if op == Operation.TEMPLATE:
            return (
                r.status == "template_created"
                and r.saved is True
                and r.changed is True
                and self._template(job, fields - {"saved"})
            )

        if op in (Operation.RUN, Operation.STOP, Operation.COPY, Operation.RENAME):
            return self._flow(job, fields)

        if fields or self.rows:
            return False

        if op == Operation.OPEN:
            opened = r.status == "opened"
            return (
                r.status in ("opened", "reused") and r.dispatched is opened and r.changed is opened
            )

        if op == Operation.NAVIGATE:
            return (
                r.status == "navigated"
                and r.page == job.page
                and r.changed is not None
                and r.dispatched is False
            )

        if op == Operation.REFRESH:
            return (
                r.status == "refreshed"
                and r.page in ("flows", "templates")
                and r.dispatched is True
                and r.changed is None
            )

        if op == Operation.CURRENT:
            return r.status == "current" and r.dispatched is False and r.changed is None

        if op == Operation.EDIT:
            return (
                r.status == "editing"
                and r.page == "flows"
                and r.changed is not None
                and r.changed == r.dispatched
            )

        return (
            op == Operation.CREATE
            and r.status == "created"
            and r.changed is True
            and r.dispatched is True
            and r.page == ("templates" if job.template else "flows")
        )

    def _listing(self, job: Job, fields: set[str]) -> bool:
        r = self.result

        if (
            r.complete is None
            or r.status != ("listed" if r.complete else "partial")
            or r.changed is not None
            or r.dispatched is not False
        ):
            return False

        query = job.query.casefold()

        if job.operation == Operation.ENVIRONMENTS:
            if self.rows or fields - {"complete", "environments"} or not self.context:
                return False

            counts = Counter(item.name for item in r.environments)

            for item in r.environments:
                active = (
                    item.name == self.context.environment
                    if r.complete and counts[item.name] == 1
                    else None
                )

                if (
                    not item.name
                    or item.environment_ref is not None
                    or item.active is not active
                    or query not in item.name.casefold()
                ):
                    return False

            return True

        templates = job.operation == Operation.TEMPLATES
        return (
            fields == {"complete"}
            and r.page == ("templates" if templates else "flows")
            and all(
                row.name
                and row.group == job.group
                and query in row.name.casefold()
                and (
                    row.state == "unknown" and row.run is None
                    if templates
                    else row.selectable is None
                )
                for row in self.rows
            )
        )

    def _template(self, job: Job, fields: set[str]) -> bool:
        return (
            fields == {"listed"}
            and self.result.page == "templates"
            and self.result.dispatched is True
            and self.result.listed is True
            and len(self.rows) == 1
            and self.rows[0].group == "mine"
            and self.rows[0].name == job.destination
            and self.rows[0].state == "unknown"
            and self.rows[0].run is None
        )

    def _flow(self, job: Job, fields: set[str]) -> bool:
        r = self.result
        op = job.operation

        if r.page != "flows" or not job.name:
            return False

        if r.status in ("input_required", "stop_requested"):
            return (
                not fields
                and not self.rows
                and r.changed is None
                and r.dispatched is True
                and op == (Operation.RUN if r.status == "input_required" else Operation.STOP)
            )

        if len(self.rows) != 1:
            return False

        row = self.rows[0]

        if not row.name or row.group != job.group or row.selectable is not None:
            return False

        if op in (Operation.RENAME, Operation.COPY):
            if op == Operation.RENAME and job.name == job.destination:
                return (
                    not fields
                    and r.status == "unchanged"
                    and row.name == job.name
                    and r.changed is False
                    and r.dispatched is False
                )

            return (
                not fields - {"listed", "requested_name_matched"}
                and r.listed is True
                and r.status == ("renamed" if op == Operation.RENAME else "copied")
                and r.changed is True
                and r.dispatched is True
                and row.name != job.name
                and (job.destination is None or row.name == job.destination)
                and r.requested_name_matched is (True if job.destination else None)
            )

        if fields or row.name != job.name:
            return False

        if op == Operation.RUN:
            return (
                r.status == "started"
                and r.dispatched is True
                and r.changed is True
                and row.state == "running"
                and (not row.run or row.execution_identity is not None)
            )

        if row.state != "stopped":
            return False

        if r.dispatched is False:
            previously_running = job.expected and job.expected.state in ("running", "paused")
            return r.changed is False and r.status == (
                "ended" if previously_running else "already_stopped"
            )

        return r.dispatched is True and (
            (r.status == "stopped" and r.changed is True)
            or (r.status == "ended" and r.changed is None)
        )

    def _failure(self, job: Job, fields: set[str]) -> bool:
        r = self.result

        if r.changed is not None:
            return False

        if r.status == "SAVED_UNLISTED":
            return (
                job.operation == Operation.COPY
                and self.context == job.context
                and r.page == "flows"
                and r.dispatched is True
                and r.saved is True
                and fields == {"saved"}
                and not self.rows
            )

        if r.status == "EFFECT_UNKNOWN" and job.operation == Operation.TEMPLATE and self.rows:
            return self.context == job.context and self._template(job, fields)

        if fields or self.rows:
            return False

        if (
            job.operation != Operation.OPEN
            and self.context != job.context
            and r.status != "CONTEXT_CHANGED"
        ):
            # The requested label can appear before the new page becomes ready.
            if not (
                job.operation == Operation.SWITCH
                and r.dispatched
                and job.context
                and job.name
                and self.context == job.context.model_copy(update={"environment": job.name})
            ):
                return False

        if r.status == "EFFECT_UNKNOWN":
            return r.dispatched is not False and job.operation in _EFFECTS

        if (
            r.status in ("REFRESH_UNCONFIRMED", "ENVIRONMENT_UNCONFIRMED")
            and r.dispatched is not True
        ):
            return False

        if r.dispatched and job.operation not in _EFFECTS:
            return False

        return r.status in _COMMON_FAILURES or job.operation in _FAILURE_OPERATIONS.get(
            r.status, ()
        )


class Blocked(Exception):
    """A fixed diagnostic prior to an operation or after verification."""

    def __init__(self, status: Status) -> None:
        """Keep provider details outside the transport."""
        self.status = status


class References:
    """Keep one active context and bounded library evidence per connection."""

    def __init__(self) -> None:
        """Start without a Console."""
        self.token: str | None = None
        self.context: Context | None = None
        self.refs: dict[str, tuple[bool, Row]] = {}
        self.environments: dict[str, str] = {}
        self.pages: dict[str, tuple[Job, list[Row], list[EnvironmentItem], bool | None, int]] = {}

    def invalidate(self) -> None:
        """Discard every observation tied to the previous library view."""
        self.environments.clear()
        self.refs.clear()
        self.pages.clear()

    def invalidate_flow(self, name: str, destination: str | None) -> None:
        """Drop affected flow rows and dependent pages while retaining unrelated references."""
        self.refs = {
            key: pair
            for key, pair in self.refs.items()
            if pair[0] or pair[1].name not in (name, destination)
        }
        self.pages = {
            key: page
            for key, page in self.pages.items()
            if page[0].operation != Operation.FLOWS
            or (destination is None and all(row.name != name for row in page[1]))
        }

    def expire(self) -> None:
        """Forget the complete scope when its identity can no longer be trusted."""
        self.invalidate()
        self.context = None
        self.token = None

    def prepare(self, op: Operation, args: Contract, policy: Policy = UNRESTRICTED) -> Job:
        """Resolve tokens under the shared operation lock."""
        if op == Operation.OPEN:
            return Job(operation=op)

        if not isinstance(args, Bound) or args.console_id != self.token or not self.context:
            raise Blocked("INVALID_CONSOLE")

        group = args.group if isinstance(args, Grouped) else "mine"
        name = None
        destination = None
        expected = None
        template = None

        if isinstance(args, SelectEnvironment):
            name = args.name

            if args.environment_ref:
                name = self.environments.get(args.environment_ref)

                if not name:
                    raise Blocked("STALE_REFERENCE")

        if isinstance(args, Target | Template):
            name = args.flow_name if isinstance(args, Template) else args.name

            if args.flow_ref:
                ref = self.refs.get(args.flow_ref)

                if not ref or ref[0] or ref[1].group != group:
                    raise Blocked("STALE_REFERENCE")

                expected = ref[1]
                name = expected.name

        if isinstance(args, Rename | Copy):
            destination = args.new_name

        if isinstance(args, Template | Create):
            destination = args.name

        if isinstance(args, FromTemplate):
            ref = self.refs.get(args.template_ref)

            if not ref or not ref[0]:
                raise Blocked("STALE_REFERENCE")

            template = ref[1]

        job = Job(
            operation=op,
            context=self.context,
            name=name,
            group=group,
            expected=expected,
            template=template,
            destination=destination,
            mode=args.mode if isinstance(args, Create) else None,
            power_fx=args.power_fx if isinstance(args, Create) else None,
            page=args.page if isinstance(args, Navigate) else None,
            by_reference=isinstance(args, SelectEnvironment) and args.environment_ref is not None,
            query=args.query if isinstance(args, Listing | EnvironmentListing) else "",
        )

        if isinstance(args, Listing | EnvironmentListing) and args.cursor:
            cursor = self.pages.get(args.cursor)

            if not cursor or cursor[0] != job:
                raise Blocked("STALE_CURSOR")

        job.authorize(policy)

        if op in (
            Operation.REFRESH,
            Operation.CREATE,
            Operation.TEMPLATE,
            Operation.RENAME,
            Operation.COPY,
        ):
            # Expire observations before dispatch, including lost worker replies.
            self.invalidate()

        return job

    def project(
        self, job: Job, args: Contract, obs: Observation, policy: Policy = UNRESTRICTED
    ) -> Result:
        """Page fresh observations and issue opaque references only for this context."""
        result = obs.result
        op = job.operation

        if policy.flows.active and result.status == "NAME_CONFLICT":
            # PAD also detects case-insensitive collisions with hidden resources.
            raise Refusal("DESTINATION_UNAVAILABLE", result.dispatched)

        if obs.context and not policy.environment(obs.context.environment):
            if result.status == "EFFECT_UNKNOWN":
                raise Refusal("EFFECT_UNKNOWN", result.dispatched)

            reason = "RESOURCE_DENIED" if obs.context.environment else "IDENTITY_INSUFFICIENT"
            raise Refusal(reason, result.dispatched)

        if op == Operation.SWITCH and result.status == "selected" and result.changed:
            if (
                not job.context
                or job.context != self.context
                or not job.name
                or job.name == job.context.environment
                or not result.dispatched
                or obs.context != job.context.model_copy(update={"environment": job.name})
            ):
                self.expire()
                return Result(status="CONTEXT_CHANGED", dispatched=result.dispatched)

            self.invalidate()
            self.context = obs.context
            self.token = token_urlsafe()

        elif op == Operation.SWITCH and result.dispatched is not False:
            self.expire()
            return result.model_copy(update={"console_id": None})

        elif op == Operation.OPEN and obs.context and result.status in ("opened", "reused"):
            if self.context != obs.context:
                self.invalidate()
                self.context = obs.context
                self.token = token_urlsafe()

        elif op == Operation.OPEN or result.status in ("AUTH_REQUIRED", "AMBIGUOUS_CONSOLE"):
            self.expire()

            return result

        elif result.status == "CONTEXT_CHANGED" or (obs.context and obs.context != self.context):
            self.expire()

            return Result(status="CONTEXT_CHANGED", dispatched=result.dispatched)

        offset = 0
        environment = self.context.environment if self.context else None
        rows = [row for row in obs.rows if policy.visible(environment, row.name)]

        if len(rows) != len(obs.rows) and op not in (Operation.FLOWS, Operation.TEMPLATES):
            raise Refusal(
                "EFFECT_UNKNOWN" if result.dispatched is not False else "RESOURCE_DENIED",
                result.dispatched,
            )

        cursor = None
        environments = [entry for entry in result.environments if policy.environment(entry.name)]

        if isinstance(args, Listing | EnvironmentListing) and result.status in (
            "listed",
            "partial",
        ):
            snapshot = (job, rows, environments, result.complete)

            if args.cursor:
                page = self.pages.get(args.cursor)

                if not page or page[:4] != snapshot:
                    raise Blocked("STALE_CURSOR")

                offset = page[4]

            end = offset + args.limit

            if end < len(rows) + len(environments):
                cursor = token_urlsafe()
                self.pages[cursor] = (*snapshot, end)

                if len(self.pages) > _MAX_PAGES:
                    del self.pages[next(iter(self.pages))]

            rows = rows[offset:end]
            environments = environments[offset:end]

        choices = []

        for entry in environments:
            if result.complete and entry.active is not None:
                key = token_urlsafe()
                self.environments[key] = entry.name
                entry = entry.model_copy(update={"environment_ref": key})

                if len(self.environments) > _MAX_REFERENCES:
                    del self.environments[next(iter(self.environments))]

            choices.append(entry)

        items: list[Item] = []
        templates = op in (Operation.TEMPLATES, Operation.TEMPLATE)
        started = op == Operation.RUN and result.status == "started"

        for row in rows:
            token = token_urlsafe()
            self.refs[token] = (templates, row)

            if len(self.refs) > _MAX_REFERENCES:
                del self.refs[next(iter(self.refs))]

            item = Item(
                name=row.name,
                group=row.group,
                state=row.state,
                flow_ref=None if templates else token,
                template_ref=token if templates else None,
                selectable=row.selectable,
            )

            if started:
                item = RunItem(
                    **item.model_dump(), execution_identified=row.execution_identity is not None
                )

            items.append(item)

        public = dict(
            console_id=self.token,
            items=items,
            environments=choices,
            next_cursor=cursor,
            environment=self.context.environment if self.context else None,
        )

        if started:
            return RunResult.model_validate(result.model_dump() | public)

        return result.model_copy(update=public)
