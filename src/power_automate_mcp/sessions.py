"""Own opaque Designer bindings for one client connection."""

import asyncio
import hmac
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from secrets import token_urlsafe
from time import monotonic
from typing import Annotated, Final, Literal, Protocol, Self

from pydantic import Field, TypeAdapter, ValidationError, model_validator

from . import deadlines, debugging, editing, explore
from . import execution as runtime
from . import lifecycle as life
from .access import UNRESTRICTED, Policy, Refusal
from .canvas import (
    PAGE_SIZE,
    CanvasOutcome,
    CanvasPage,
    CanvasRequest,
    Interval,
    Occurrence,
    ReadActions,
    ReadProblem,
    Restoration,
)
from .console import Blocked, Job, Operation, References, Result
from .console import Observation as ConsoleObservation
from .environment import Environment, Evidence, Language, identify
from .models import Contract
from .subflows import Dropdown, ListSubflows, Outcome, Problem, Selection, SelectSubflow, Subflow
from .view import DesignerStatusRequest, UpdateView, ViewEvidence, ViewUpdateResult

_EXPLORATION_TIMEOUT_S: Final[float] = 45.0
_COMPOUND_TIMEOUT_S: Final[float] = 240.0
_SCAN_TIMEOUT_S: Final[float] = 10.0
_POSITIONAL_TIMEOUT_S: Final[float] = 17.0
_STARTUP_TIMEOUT_S: Final[float] = 35.0
_SHUTDOWN_TIMEOUT_S: Final[float] = 1.5
_TOKEN_BYTES: Final[int] = 24
_SIGNING_KEY_BYTES: Final[int] = 32
_MAX_ACTION_CURSORS: Final[int] = 64
_MAX_CURSOR_DIGITS: Final[int] = 10
_DIGEST: Final[str] = "sha256"

type Locale = Annotated[str, Field(pattern=r"^[a-z]{2}(?:-[A-Z]{2})?$")]
type Failure = Literal[
    "UNSUPPORTED_PLATFORM",
    "DESKTOP_UNAVAILABLE",
    "ACCESS_DENIED",
    "AUTOMATION_UNAVAILABLE",
    "AUTOMATION_TIMEOUT",
    "AUTOMATION_FAILED",
    "TARGET_CHANGED",
    "AUTOMATION_DISABLED",
]
type NavigationFailure = Failure | Literal["DESIGNER_BLOCKED", "INVALID_SESSION"]


class Discover(Contract):
    """Narrow the list without selecting or activating a window."""

    flow_hint: str | None = Field(
        default=None,
        min_length=1,
        max_length=200,
        pattern=r"\S",
        description="Optional case-insensitive substring of the flow name.",
        examples=["Example"],
    )


class Bind(Contract):
    """Request a new binding to one previously observed target."""

    candidate_id: str = Field(
        min_length=1,
        max_length=100,
        description="Opaque identifier returned by discovery on this connection.",
    )
    locale: Locale | None = Field(
        default=None, description="Preferred resource language.", examples=["en-US"]
    )


class Identity(Contract):
    """Private process, window and flow evidence. Never serialize to an MCP client."""

    pid: int
    created: str
    executable: str
    desktop_session: int
    hwnd: int
    flow: str
    runtime_id: list[int]
    environment_name: str | None = None

    def compatible(self, environment: str | None) -> bool:
        """Unknown environments still count when checking for ambiguous windows."""
        return not environment or not self.environment_name or self.environment_name == environment


def _copy_destination(before: list[Identity], source: Identity, candidate: Identity) -> bool:
    """Accept a retitled source or a new window without recycled lifetime evidence."""
    if (
        source not in before
        or not source.environment_name
        or candidate.environment_name != source.environment_name
        or candidate.desktop_session != source.desktop_session
        or candidate.executable != source.executable
    ):
        return False

    for prior in before:
        if prior.flow.casefold() == candidate.flow.casefold() and prior.compatible(
            candidate.environment_name
        ):
            return False

        if prior.hwnd == candidate.hwnd and prior != source:
            return False

        if prior.pid == candidate.pid and (
            prior.created != candidate.created or prior.executable != candidate.executable
        ):
            return False

    if candidate.hwnd == source.hwnd:
        return candidate == source.model_copy(update={"flow": candidate.flow})

    return True


class Window(Contract):
    """A passive observation, with no references to native objects."""

    identity: Identity
    active_tab: str | None
    no_selection: bool = False
    blocked: bool
    foreground: bool
    evidence: Evidence
    language: Language = Language()
    persistence: life.Persistence = Field(default_factory=life.Persistence)
    commands: runtime.Commands | None = None
    view: ViewEvidence = Field(default_factory=ViewEvidence)


class Navigation(Contract):
    """Pass only a verified identity and an optional exact name to the helper."""

    target: Identity
    name: str | None
    canvas: CanvasRequest | None = None
    update: UpdateView | None = None
    exploration: explore.Job | None = None
    preference: str | None = None
    language: Language = Language()
    debug: debugging.Request | None = None
    execution: runtime.Operation | None = None
    start_from: runtime.Start | None = None
    lifecycle: life.Command | None = None
    inspect: Literal["bind", "status"] | None = None

    @model_validator(mode="after")
    def route(self) -> Self:
        """Reject competing worker routes and unnamed canvas operations."""
        if self.start_from and self.execution != "run":
            raise ValueError("Unexpected start position")

        if self.execution and self.debug:
            raise ValueError("Conflicting commands")

        if (self.execution or self.debug) and (
            self.lifecycle
            or self.inspect
            or self.exploration
            or self.canvas
            or self.update
            or self.name is not None
        ):
            raise ValueError("Unexpected execution operand")

        if self.lifecycle and (
            self.inspect or self.exploration or self.canvas or self.update or self.name is not None
        ):
            raise ValueError("Unexpected lifecycle operand")

        if self.inspect and (
            self.exploration or self.canvas or self.update or self.name is not None
        ):
            raise ValueError("Unexpected inspection operand")

        if self.update and (self.name is not None or self.canvas):
            raise ValueError("Unexpected view operand")

        if (self.exploration and (self.canvas or self.name is not None or self.update)) or (
            self.canvas and not self.name
        ):
            raise ValueError("Invalid worker route")

        return self


class SubflowResult(Contract):
    """Bounded page or confirmed selection with explicit uncertainty."""

    status: (
        NavigationFailure
        | Literal[
            "listed",
            "selected",
            "already_selected",
            "SUBFLOW_NOT_FOUND",
            "AMBIGUOUS_SUBFLOW",
            "INCOMPLETE_VIEW",
            "SELECTION_UNCERTAIN",
            "BLOCKED",
            "STALE_CURSOR",
        ]
    ) = Field(description="Outcome. Reinspect uncertain selections before retrying.")
    items: list[Subflow] = Field(
        default_factory=list, description="Inventory page in observed order."
    )
    inventory_complete: bool = Field(
        default=False,
        description="Full inventory observed before paging. False on passive confirmation.",
    )
    tabs_complete: bool = Field(default=False, description="Coverage of the open tab collection.")
    selection: Selection = Field(default="unknown", description="Quality of active tab evidence.")
    previous: str | None = Field(default=None, description="Confirmed selection before navigation.")
    current: str | None = Field(
        default=None, description="Confirmed active subflow after inspection."
    )
    changed: bool | None = Field(
        default=None, description="Confirmed selection change, null if uncertain or listing."
    )
    view_revision: str | None = Field(
        default=None,
        description="Session-specific revision, null without a complete and consistent view.",
    )
    next_cursor: str | None = Field(
        default=None, description="Continuation token, null on the last observed page."
    )
    dropdown: Dropdown = Field(
        default="unknown", description="Residual dropdown state after inspection."
    )
    diagnostics: list[Problem] = Field(
        default_factory=list, description="Evidence gaps or navigation safeguards."
    )


class ActionResult(Contract):
    """Return structural evidence for one bounded interval in the active tab."""

    status: (
        NavigationFailure
        | Literal[
            "complete",
            "partial",
            "STALE_CURSOR",
            "SELECT_SUBFLOW_FIRST",
            "CANVAS_UNAVAILABLE",
            "VIEW_CHANGED",
        ]
    ) = Field(description="Page outcome. Select the exact subflow before retrying an inactive tab.")
    subflow: str | None = Field(default=None, description="Confirmed active subflow.")
    requested: Interval | None = Field(default=None, description="Original inclusive bounds.")
    processed: Interval | None = Field(
        default=None, description="Page examined, clipped at a verified end."
    )
    logical_total: int | None = Field(
        default=None, description="Last confirmed logical position, or null if unknown."
    )
    items: list[Occurrence] = Field(
        default_factory=list, description="Numbered occurrences in margin order."
    )
    gaps: list[int] = Field(
        default_factory=list, description="Unresolved positions in the processed interval."
    )
    complete: bool = Field(
        default=False,
        description="Every in-bounds page position located, even if names are unknown.",
    )
    revision: str | None = Field(
        default=None, description="Opaque structural observation revision for this page only."
    )
    next_cursor: str | None = Field(
        default=None,
        description="Continue this interval after the processed page, including any reported gaps.",
    )
    diagnostics: list[ReadProblem] = Field(
        default_factory=list, description="Coverage, view or interaction findings."
    )
    restoration: Restoration = Field(
        default="unknown",
        description="Canvas changes are left in place. Window activation is separate.",
    )


class Scan(Contract):
    """A complete scan or a fixed failure code."""

    windows: list[Window] = Field(default_factory=list)
    failure: NavigationFailure | None = None
    outcome: Outcome | None = None
    canvas: CanvasOutcome | None = None
    debug: debugging.Result | debugging.Detail | None = None
    execution: runtime.Result | None = None
    lifecycle: life.Result | None = None
    save_as_before: list[Identity] | None = None
    console: ConsoleObservation | None = None
    update: ViewUpdateResult | None = None
    exploration: explore.Observation | None = None
    language: Language = Language()

    @model_validator(mode="after")
    def check_inventory(self) -> Self:
        """Only a confirmed copy can carry a private window inventory."""
        if self.execution and self.debug:
            raise ValueError("Conflicting commands")

        if (self.execution or self.debug) and (
            self.failure
            or self.windows
            or self.lifecycle
            or self.console
            or self.canvas
            or self.outcome
            or self.update
            or self.exploration
        ):
            raise ValueError("Conflicting execution response")

        if self.save_as_before is not None and (
            not self.lifecycle or self.lifecycle.status != "created" or self.failure
        ):
            raise ValueError("Unexpected Save as evidence")

        return self

    def matches_console(self, job: Job) -> bool:
        """Validate native and injected scans before projecting references or bindings."""
        if any(
            x is not None
            for x in (
                self.canvas,
                self.exploration,
                self.outcome,
                self.update,
                self.lifecycle,
                self.execution,
                self.debug,
            )
        ):
            return False

        if self.failure:
            return self.console is None and not self.windows

        if not self.console or not self.console.compatible(job):
            return False

        if self.console.result.status not in ("editing", "created"):
            return not self.windows

        if not job.context or len(self.windows) != 1:
            return False

        identity = self.windows[0].identity
        expected = job.name if job.operation == Operation.EDIT else job.destination
        return identity.flow == expected and identity.compatible(job.context.environment)


class DesignerStatus(Contract):
    """Passive status of a revalidated Designer."""

    status: str = Field(description="Outcome of identity validation and observation.")
    flow: str | None = Field(default=None, description="Bound flow name.")
    environment_name: str | None = Field(default=None, description="Designer's environment name.")
    active_subflow: str | None = Field(default=None, description="Observed active subflow.")
    persistence: life.Persistence | None = Field(
        default=None, description="Passive local draft evidence. Unknown when history is hidden."
    )
    commands: runtime.Commands | None = Field(
        None,
        description="Passive execution capabilities. Unknown without sufficient evidence. "
        "See debug status for steps.",
    )
    view: ViewEvidence | None = Field(default=None, description="Available view evidence.")


class Scanner(Protocol):
    """Return one isolated scan. A cancelled request must never publish a later result."""

    async def scan(self, request: Navigation | None = None) -> Scan:
        """Enumerate only verified Designer windows."""
        ...


class Designer(Contract):
    """Minimal information for deliberate selection."""

    flow: str = Field(description="Flow name observed on the verified Designer window.")
    environment_name: str | None = Field(
        default=None,
        description="Environment display name from this Designer's title bar, when available.",
    )
    active_tab: str | None = Field(description="Selected subflow when uniquely observed.")
    foreground: bool = Field(description="Whether this window was in the foreground at capture.")
    availability: Literal["ready", "blocked", "unknown_tab"] = Field(
        description="Passive binding readiness, independent of authoring support."
    )
    environment: Environment = Field(description="Observed build, mode and locale evidence.")


class Candidate(Designer):
    """An unbound choice scoped to this connection."""

    candidate_id: str = Field(description="Opaque selection token for desktop_session_bind.")


class Discovery(Contract):
    """An empty list never implies that Desktop is uninstalled."""

    status: Literal["FOUND", "MULTIPLE_DESIGNERS", "DESIGNER_NOT_FOUND"] | Failure = Field(
        description="Discovery outcome. Select a candidate explicitly even for one match."
    )
    candidates: list[Candidate] = Field(description="Verified windows matching the flow hint.")


class Binding(Contract):
    """A read-only binding or a reason why validation failed."""

    status: (
        Literal[
            "BOUND",
            "INVALID_CANDIDATE",
            "STALE_CANDIDATE",
            "INVALID_SESSION",
            "AMBIGUOUS_TARGET",
            "DESIGNER_BLOCKED",
            "ACTIVE_TAB_UNKNOWN",
        ]
        | Failure
    ) = Field(description="Revalidation outcome. Rediscover stale targets.")
    session_id: str | None = Field(default=None, description="Connection-local token on success.")
    designer: Designer | None = Field(default=None, description="Freshly verified target metadata.")
    capabilities: list[Literal["session_metadata"]] = Field(
        default_factory=list, description="Permitted read-only capabilities."
    )


@dataclass(eq=False)
class Session:
    """Keep a language observation only for this exact window and binding."""

    target: Identity
    preference: str | None
    language: Language = Language()


class Sessions:
    """Serialize scans and commit state only on the caller's event loop."""

    def __init__(
        self,
        scanner: Scanner,
        configured: str | None = None,
        timeout_s: float = _SCAN_TIMEOUT_S,
        *,
        policy: Policy = UNRESTRICTED,
        console_scan: Callable[[Job], Awaitable[Scan]] | None = None,
    ) -> None:
        """Set a deadline in seconds including time waiting for the scanner."""
        self.policy = policy
        self._scanner = scanner
        self._console_scan = console_scan
        self._console = References()
        self._explore = explore.References()
        self._secret = token_urlsafe(_SIGNING_KEY_BYTES).encode()

        try:
            self._configured = (
                TypeAdapter(Locale).validate_python(configured) if configured else None
            )

        except ValidationError:
            self._configured = None

        self._pending: set[asyncio.Task[Scan] | asyncio.Task[Result]] = set()
        self._timeout_s = timeout_s
        self._lock = asyncio.Lock()
        self._choices: dict[str, Window] = {}
        self._bindings: dict[str, Session] = {}
        self._pages: dict[str, tuple[str, str, Interval, CanvasPage]] = {}
        self._closed = False

    async def _read(
        self,
        command: Navigation | None,
        session: str | None,
        on_created: Callable[[Scan], None],
        passive: asyncio.Event | None = None,
    ) -> Scan:
        async with self._lock:
            deadline = deadlines.current.get()
            assert deadline

            if deadlines.expired():
                return Scan(failure="AUTOMATION_TIMEOUT")

            deadline.undispatched = False

            try:
                if command:
                    if (
                        session is not None or not command.inspect
                    ) and session not in self._bindings:
                        return Scan(failure="INVALID_SESSION")

                    binding = self._bindings.get(session) if session else None

                    if binding and binding.target != command.target:
                        return Scan(failure="INVALID_SESSION")

                    if binding and command.exploration:
                        command = command.model_copy(update={"language": binding.language})

                    if command.lifecycle and binding:
                        return await self._run_lifecycle(command, binding, on_created)

                    if passive is not None:
                        # Drain an in-flight observation even when the caller stops waiting.
                        # The transport retains its own watchdog and the same desktop lock.
                        assert command.execution == "wait"
                        passive.set()

                        async with asyncio.timeout(self._timeout_s):
                            return await self._scanner.scan(command)

                    result = await self._scanner.scan(command)

                    if binding and result.exploration and command.exploration:
                        if result.exploration.compatible(command.exploration):
                            binding.language = binding.language.update(
                                result.language.observed, conflict=result.language.conflict
                            )

                    return result

                return await self._scanner.scan()

            except Exception:
                return Scan(failure="AUTOMATION_FAILED")

    async def _scan(self, command: Navigation | None = None, session: str | None = None) -> Scan:
        if self._closed:
            return Scan(failure="AUTOMATION_UNAVAILABLE")

        # Destination discovery shares the deadline but cannot undo a confirmed copy.
        created: Scan | None = None

        def confirmed(scan: Scan) -> None:
            nonlocal created
            created = scan

        if command:
            target = command.target
            self.policy.require(target.environment_name, target.flow)

        timeout = self._timeout_s

        if (
            command
            and (command.start_from or isinstance(command.debug, debugging.SetBreakpoint))
            and timeout == _SCAN_TIMEOUT_S
        ):
            timeout = _POSITIONAL_TIMEOUT_S

        if (
            command
            and (
                isinstance(command.debug, debugging.Inspection)
                or (isinstance(command.debug, debugging.Breakpoints) and command.debug.scan_from)
            )
            and timeout == _SCAN_TIMEOUT_S
        ):
            timeout = _EXPLORATION_TIMEOUT_S

        if command and command.lifecycle and timeout == _SCAN_TIMEOUT_S:
            timeout = _STARTUP_TIMEOUT_S

        if command and command.exploration and timeout == _SCAN_TIMEOUT_S:
            request = command.exploration.request
            timeout = (
                _COMPOUND_TIMEOUT_S
                if isinstance(request, editing.Replace | editing.Relocate)
                else _EXPLORATION_TIMEOUT_S
            )

        expires_at = monotonic() + timeout
        passive = asyncio.Event() if command and command.execution == "wait" else None
        monitor = deadlines.current.get()

        if passive and monitor:
            expires_at = min(expires_at, monitor.expires_at)

        deadline = deadlines.Deadline(expires_at, asyncio.current_task())
        task = deadline.start(self._read(command, session, confirmed, passive))
        self._pending.add(task)
        task.add_done_callback(self._pending.discard)

        try:
            done, _ = await asyncio.wait({task}, timeout=deadline.remaining())

            if self._closed:
                return Scan(failure="AUTOMATION_UNAVAILABLE")

            result = task.result() if done else created or Scan(failure="AUTOMATION_TIMEOUT")

            if (
                deadline.undispatched
                and result.failure in ("AUTOMATION_TIMEOUT", "AUTOMATION_FAILED")
                and command
            ):
                if command.execution:
                    return Scan(
                        execution=runtime.Result(
                            operation=command.execution,
                            status="UNAVAILABLE",
                            dispatched=False,
                            phase="worker",
                            reason="WORKER_UNAVAILABLE",
                        )
                    )

                if isinstance(command.debug, debugging.Inspection):
                    return Scan(debug=debugging.Detail(status="UNAVAILABLE"))

                if command.debug:
                    return Scan(
                        debug=debugging.Result(
                            status="UNAVAILABLE",
                            dispatched=False,
                            phase="worker",
                            reason="WORKER_UNAVAILABLE",
                        )
                    )

                if command.lifecycle:
                    return Scan(lifecycle=life.Result(status="UNAVAILABLE", dispatched=False))

            if result.failure == "TARGET_CHANGED":
                if command:
                    self._forget_target(command.target)

                else:
                    self._forget_designers()

            return result

        finally:
            # Queued samples can be dropped. Once submitted, the tracked task consumes
            # its own reply or retires a broken transport. close() can still cancel it.
            if not task.done() and (deadline.undispatched or not (passive and passive.is_set())):
                task.cancel()

    def _describe(
        self, window: Window, locale: str | None, language: Language | None = None
    ) -> Designer:
        availability: Literal["ready", "blocked", "unknown_tab"] = "ready"

        if window.blocked:
            availability = "blocked"
        elif not window.active_tab and not window.no_selection:
            availability = "unknown_tab"

        return Designer(
            flow=window.identity.flow,
            environment_name=window.identity.environment_name,
            active_tab=window.active_tab,
            foreground=window.foreground,
            availability=availability,
            environment=identify(window.evidence, self._configured, locale, resolved=language),
        )

    async def discover(self, request: Discover) -> Discovery:
        """Replace the candidate list after a successful scan. Never allocate sessions."""
        result = await self._scan()

        if result.failure == "DESIGNER_BLOCKED" or result.failure == "INVALID_SESSION":
            return Discovery(status="AUTOMATION_FAILED", candidates=[])

        if result.failure:
            return Discovery(status=result.failure, candidates=[])

        self._bindings = {
            k: pair
            for k, pair in self._bindings.items()
            if any(w.identity == pair.target for w in result.windows)
        }
        self._retain_references()
        self._choices.clear()
        candidates = []
        hint = (request.flow_hint or "").strip().casefold()

        for window in result.windows:
            if not self.policy.visible(window.identity.environment_name, window.identity.flow):
                continue

            if hint not in window.identity.flow.casefold():
                continue

            token = token_urlsafe(_TOKEN_BYTES)
            self._choices[token] = window
            info = self._describe(window, None)
            candidates.append(Candidate(candidate_id=token, **info.model_dump()))

        if not candidates:
            return Discovery(status="DESIGNER_NOT_FOUND", candidates=[])

        return Discovery(
            status="MULTIPLE_DESIGNERS" if len(candidates) > 1 else "FOUND",
            candidates=candidates,
        )

    async def bind(self, request: Bind) -> Binding:
        """Recheck the entire identity and allocate a fresh token on every success."""
        target = self._choices.get(request.candidate_id)

        if target is None:
            return Binding(status="INVALID_CANDIDATE")

        return await self._verify(target.identity, request.locale, candidate=request.candidate_id)

    async def revalidate(self, session_id: str) -> Binding:
        """Never transfer an existing session to a replacement window."""
        binding = self._bindings.get(session_id)

        if not binding:
            return Binding(status="INVALID_SESSION")

        return await self._verify(binding.target, binding.preference, session=session_id)

    async def status(self, request: DesignerStatusRequest) -> DesignerStatus:
        """Read only the currently bound window after fresh identity validation."""
        binding = self._bindings.get(request.session_id)

        if binding is None:
            return DesignerStatus(status="INVALID_SESSION")

        result = await self._scan(
            Navigation(target=binding.target, name=None, inspect="status"), request.session_id
        )
        checked = self._bind_scan(
            result, binding.target, binding.preference, session=request.session_id
        )

        if checked.status != "BOUND":
            return DesignerStatus(status=checked.status)

        window = next(w for w in result.windows if w.identity == binding.target)
        return DesignerStatus(
            status="observed",
            flow=window.identity.flow,
            environment_name=window.identity.environment_name,
            active_subflow=window.active_tab,
            persistence=window.persistence,
            commands=window.commands,
            view=window.view,
        )

    def _resolve_variables(self, request: debugging.Variables) -> debugging.Read:
        selectors = []

        for item in request.variables:
            if isinstance(item, debugging.Selector):
                selectors.append(item)
                continue

            usage = explore.Usages(session_id=request.session_id, variable_ref=item.variable_ref)
            job, _, _ = self._explore.resolve(usage)
            variable = job.variable

            if not variable or variable.group != "flow":
                raise explore.Stale

            selectors.append(
                debugging.Selector(
                    name=variable.name, scope=variable.scope, subflow=variable.subflow
                )
            )

        return debugging.Read(session_id="internal", variables=selectors)

    async def _inspect_variable(self, request: debugging.Inspect) -> debugging.Detail:
        binding = self._bindings.get(request.session_id)

        if not binding:
            return debugging.Detail(status="INVALID_SESSION")

        group = request.group

        if request.variable_ref:
            usage = explore.Usages(session_id=request.session_id, variable_ref=request.variable_ref)

            try:
                source, _, _ = self._explore.resolve(usage)

            except explore.Stale:
                return debugging.Detail(status="STALE_REFERENCE")

            item = source.variable

            if not item:
                return debugging.Detail(status="STALE_REFERENCE")

            group = item.group
            variable = debugging.Selector(name=item.name, scope=item.scope, subflow=item.subflow)

        else:
            assert request.name and request.scope
            variable = debugging.Selector(
                name=request.name, scope=request.scope, subflow=request.subflow
            )

        job = debugging.Inspection(
            session_id="internal",
            variable=variable,
            group=group,
            **request.model_dump(include=set(debugging.Range.model_fields) - {"group"}),
        )
        command = Navigation(
            target=binding.target,
            name=None,
            debug=job,
            preference=binding.preference,
            language=binding.language,
        )
        scan = await self._scan(command, request.session_id)

        if self._bindings.get(request.session_id) is not binding:
            return debugging.Detail(status="TARGET_CHANGED")

        if isinstance(scan.debug, debugging.Detail) and scan.debug.compatible(job):
            return scan.debug

        if scan.failure in ("INVALID_SESSION", "TARGET_CHANGED", "DESIGNER_BLOCKED"):
            return debugging.Detail(status=scan.failure)

        return debugging.Detail(status="UI_UNCONFIRMED")

    async def debug_request(
        self, request: debugging.Request | debugging.Variables | debugging.Inspect
    ) -> debugging.Result | debugging.Detail:
        """Keep the binding token in the parent and serialize one bounded request."""
        if isinstance(request, debugging.Inspect):
            return await self._inspect_variable(request)

        binding = self._bindings.get(request.session_id)

        if not binding:
            return debugging.Result(status="INVALID_SESSION", dispatched=False)

        try:
            job = (
                self._resolve_variables(request)
                if isinstance(request, debugging.Variables)
                else request.model_copy(update={"session_id": "internal"})
            )

        except explore.Stale:
            return debugging.Result(status="STALE_REFERENCE", dispatched=False)

        command = Navigation(
            target=binding.target,
            name=None,
            debug=job,
            preference=binding.preference,
            language=binding.language,
        )
        scan = await self._scan(command, request.session_id)

        if (
            isinstance(job, debugging.Read)
            and self._bindings.get(request.session_id) is not binding
        ):
            return debugging.Result(status="TARGET_CHANGED", dispatched=False)

        if isinstance(scan.debug, debugging.Result) and scan.debug.compatible(job):
            return scan.debug

        if scan.failure in ("INVALID_SESSION", "TARGET_CHANGED", "DESIGNER_BLOCKED"):
            return debugging.Result(status=scan.failure, dispatched=False)

        if isinstance(job, debugging.Step | debugging.SetBreakpoint):
            return debugging.Result(
                status="EFFECT_UNKNOWN", dispatched=None, phase="worker", reason="RECEIPT_LOST"
            )

        return debugging.Result(status="UNAVAILABLE", dispatched=False)

    async def execution_request(
        self, operation: runtime.Operation, request: DesignerStatusRequest
    ) -> runtime.Result:
        """Serialize individual samples while leaving the connection available between them."""
        session = request.session_id
        binding = self._bindings.get(session)

        if not binding:
            return runtime.Result(operation=operation, status="INVALID_SESSION", dispatched=False)

        async def issue(op: runtime.Operation = "wait") -> runtime.Result:
            command = Navigation(
                target=binding.target,
                name=None,
                execution=op,
                start_from=request.start_from
                if isinstance(request, runtime.Run) and op == "run"
                else None,
                language=binding.language,
                preference=binding.preference,
            )
            scan = await self._scan(command, session)

            if scan.execution and scan.execution.compatible(op):
                return scan.execution

            if scan.failure in ("INVALID_SESSION", "TARGET_CHANGED", "DESIGNER_BLOCKED"):
                return runtime.Result(operation=op, status=scan.failure, dispatched=False)

            if op == "wait":
                return runtime.Result(operation=op, status="UNAVAILABLE", dispatched=False)

            return runtime.Result(
                operation=op,
                status="EFFECT_UNKNOWN",
                dispatched=None,
                phase="worker",
                reason="RECEIPT_LOST",
            )

        first = None if operation == "wait" else await issue(operation)

        if isinstance(request, runtime.Timed | runtime.Wait):
            return await runtime.monitor(issue, request, first)

        assert first
        return first

    async def lifecycle_request(
        self, operation: life.Operation, request: DesignerStatusRequest
    ) -> life.Result:
        """Resolve the session before queuing a single serialized operation."""
        binding = self._bindings.get(request.session_id)

        if not binding:
            return life.Result(status="INVALID_SESSION", dispatched=False)

        if isinstance(request, life.SaveAs):
            self.policy.require(binding.target.environment_name, request.name)

        if operation == "save_as" and not self._console.context:
            return life.Result(status="INVALID_CONSOLE", dispatched=False)

        job = life.Command(
            operation=operation,
            on_unsaved=request.on_unsaved if isinstance(request, life.Close) else "refuse",
            name=request.name if isinstance(request, life.SaveAs) else None,
            context=self._console.context if operation == "save_as" else None,
        )
        command = Navigation(target=binding.target, name=None, lifecycle=job)
        scan = await self._scan(command, request.session_id)

        if scan.lifecycle:
            if self.policy.flows.active and scan.lifecycle.status == "NAME_CONFLICT":
                raise Refusal("DESTINATION_UNAVAILABLE", scan.lifecycle.dispatched)

            return scan.lifecycle

        if scan.failure in ("INVALID_SESSION", "TARGET_CHANGED", "DESIGNER_BLOCKED"):
            return life.Result(status=scan.failure, dispatched=False)

        return life.Result(status="EFFECT_UNKNOWN", dispatched=None)

    async def _run_lifecycle(
        self, command: Navigation, binding: Session, on_created: Callable[[Scan], None]
    ) -> Scan:
        """Expire affected document evidence before releasing the desktop lock."""
        job = command.lifecycle
        assert job

        if job.context and job.context != self._console.context:
            return Scan(lifecycle=life.Result(status="INVALID_CONSOLE", dispatched=False))

        result = None

        try:
            scan = await self._scanner.scan(
                command.model_copy(update={"language": binding.language})
            )

            if scan.failure:
                if scan.failure in ("TARGET_CHANGED", "DESIGNER_BLOCKED"):
                    result = life.Result(status=scan.failure, dispatched=False)

                return scan

            if not scan.lifecycle or not scan.lifecycle.compatible(job) or scan.windows:
                return Scan(failure="AUTOMATION_FAILED")

            result = scan.lifecycle

            if result.status == "created" and scan.save_as_before:
                on_created(scan)
                self._forget_target(binding.target)

                try:
                    fresh = await self._scanner.scan()

                except Exception:
                    return scan

                task = asyncio.current_task()
                candidates = [
                    w.identity
                    for w in fresh.windows
                    if w.identity.flow == job.name
                    and w.identity.compatible(binding.target.environment_name)
                ]

                if (
                    not self._closed
                    and not fresh.failure
                    and not (task and task.cancelling())
                    and len(candidates) == 1
                    and _copy_destination(scan.save_as_before, binding.target, candidates[0])
                ):
                    rebound = self._bind_scan(fresh, candidates[0], binding.preference)
                    result = result.model_copy(update={"session_id": rebound.session_id})
                    return Scan(lifecycle=result)

            return scan

        finally:
            if not result or result.status == "TARGET_CHANGED" or result.dispatched is not False:
                if job.operation not in ("save", "publish") or (
                    result and result.status == "TARGET_CHANGED"
                ):
                    self._forget_target(binding.target)

                if job.operation != "discard_changes":
                    self._console.invalidate_flow(binding.target.flow, job.name)

    async def update_view(self, request: UpdateView) -> ViewUpdateResult:
        """Send all requested view changes in one serialized worker operation."""
        binding = self._bindings.get(request.session_id)

        if not binding:
            return ViewUpdateResult(status="INVALID_SESSION")

        command = Navigation(target=binding.target, name=None, update=request)
        result = await self._scan(command, request.session_id)

        if result.failure:
            return ViewUpdateResult(status=result.failure, changed=None)

        if self._bindings.get(request.session_id) != binding:
            return ViewUpdateResult(status="INVALID_SESSION", changed=None)

        return result.update or ViewUpdateResult(status="AUTOMATION_FAILED", changed=None)

    async def _verify(
        self,
        target: Identity,
        locale: str | None,
        *,
        candidate: str | None = None,
        session: str | None = None,
    ) -> Binding:
        result = await self._scan(Navigation(target=target, name=None, inspect="bind"), session)

        if result.failure:
            return Binding(status=result.failure)

        return self._bind_scan(result, target, locale, candidate, session)

    def _bind_scan(
        self,
        result: Scan,
        target: Identity,
        locale: str | None,
        candidate: str | None = None,
        session: str | None = None,
    ) -> Binding:
        if result.failure:
            return Binding(status=result.failure)

        if candidate and candidate not in self._choices:
            return Binding(status="STALE_CANDIDATE")

        if session and session not in self._bindings:
            return Binding(status="INVALID_SESSION")

        matches = [w for w in result.windows if w.identity.hwnd == target.hwnd]

        if len(matches) != 1 or matches[0].identity != target:
            self._forget_target(target)

            if len(matches) > 1:
                return Binding(status="AMBIGUOUS_TARGET")

            return Binding(status="TARGET_CHANGED" if session else "STALE_CANDIDATE")

        if not self.policy.visible(target.environment_name, target.flow):
            self._forget_target(target)
            return Binding(status="TARGET_CHANGED")

        window = matches[0]

        if window.blocked:
            return Binding(status="DESIGNER_BLOCKED")

        if not window.active_tab and not window.no_selection:
            return Binding(status="ACTIVE_TAB_UNKNOWN")

        token = session or token_urlsafe(_TOKEN_BYTES)
        binding = self._bindings.get(token) or Session(target, locale)
        discovery = self._choices[candidate].evidence if candidate else None
        binding.language = binding.language.reconcile(window.evidence, window.language, discovery)
        self._bindings[token] = binding

        return Binding(
            status="BOUND",
            session_id=token,
            designer=self._describe(window, locale, binding.language),
            capabilities=["session_metadata"],
        )

    def _forget_target(self, target: Identity) -> None:
        self._choices = {k: v for k, v in self._choices.items() if v.identity != target}
        self._bindings = {k: v for k, v in self._bindings.items() if v.target != target}
        self._retain_references()

    def _retain_references(self) -> None:
        self._pages = {k: v for k, v in self._pages.items() if v[0] in self._bindings}
        self._explore.retain(set(self._bindings))

    def _forget_designers(self) -> None:
        self._choices.clear()
        self._bindings.clear()
        self._pages.clear()
        self._explore.records.clear()

    def _expire_scope(self) -> None:
        self._console.expire()
        self._forget_designers()

    async def console(self, op: Operation, args: Contract) -> Result:
        """Serialize Console and Designer work without reacquiring the operation lock."""
        if self._closed or self._console_scan is None:
            return Result(status="AUTOMATION_UNAVAILABLE")

        long_operation = op in (
            Operation.OPEN,
            Operation.EDIT,
            Operation.CREATE,
            Operation.TEMPLATE,
            Operation.RUN,
            Operation.STOP,
            Operation.COPY,
            Operation.RENAME,
        )
        timeout = (
            _STARTUP_TIMEOUT_S
            if long_operation and self._timeout_s == _SCAN_TIMEOUT_S
            else self._timeout_s
        )
        deadline = deadlines.Deadline(monotonic() + timeout, asyncio.current_task())
        confirmed: Result | None = None

        def remember(result: Result) -> None:
            nonlocal confirmed
            confirmed = result.model_copy(update={"status": "BIND_FAILED"})

        task = deadline.start(self._console_request(op, args, remember))
        self._pending.add(task)
        task.add_done_callback(self._pending.discard)

        try:
            done, _ = await asyncio.wait({task}, timeout=deadline.remaining())

            if self._closed:
                return Result(status="AUTOMATION_UNAVAILABLE", dispatched=None)

            if not done:
                return confirmed or Result(
                    status="AUTOMATION_TIMEOUT", dispatched=False if deadline.undispatched else None
                )

            return task.result()

        finally:
            if not task.done():
                task.cancel()

    async def _console_request(
        self, op: Operation, args: Contract, remember: Callable[[Result], None]
    ) -> Result:
        submitted = False

        try:
            async with self._lock:
                if self._closed:
                    return Result(status="AUTOMATION_UNAVAILABLE")

                deadline = deadlines.current.get()
                assert deadline

                if deadlines.expired():
                    return Result(status="AUTOMATION_TIMEOUT", dispatched=False)

                job = self._console.prepare(op, args, self.policy)
                deadline.undispatched = False
                assert self._console_scan

                submitted = True
                before = self._console.token

                try:
                    scan = await self._console_scan(job)

                except (Exception, asyncio.CancelledError):
                    if op == Operation.SWITCH:
                        self._expire_scope()

                    raise

                if not scan.matches_console(job):
                    if op == Operation.SWITCH:
                        self._expire_scope()
                        return Result(status="CONTEXT_CHANGED", dispatched=None)

                    return Result(status="AUTOMATION_FAILED", dispatched=None)

                if op == Operation.SWITCH and (scan.failure or not scan.console):
                    self._expire_scope()

                task = asyncio.current_task()

                if self._closed or (task and task.cancelling()):
                    if op == Operation.SWITCH:
                        self._expire_scope()

                    return Result(status="AUTOMATION_UNAVAILABLE", dispatched=None)

                if scan.failure:
                    return Result(
                        status=scan.failure,
                        dispatched=False
                        if deadline.undispatched
                        or scan.failure
                        in ("AUTOMATION_DISABLED", "UNSUPPORTED_PLATFORM", "DESKTOP_UNAVAILABLE")
                        else None,
                    )

                if not scan.console:
                    return Result(status="AUTOMATION_FAILED", dispatched=None)

                try:
                    result = self._console.project(job, args, scan.console, self.policy)

                except Refusal:
                    self._expire_scope()
                    raise

                if before and self._console.token != before:
                    if op == Operation.SWITCH and result.status == "selected" and result.changed:
                        # Keep only independently labelled Designers. The next operation
                        # revalidates the original title bar and native window identity.
                        self._choices.clear()
                        self._pages.clear()
                        self._bindings = {
                            token: pair
                            for token, pair in self._bindings.items()
                            if pair.target.environment_name
                        }

                    else:
                        self._forget_designers()

                if result.status not in ("editing", "created"):
                    return result

                remember(result)
                expected = job.name if op == Operation.EDIT else job.destination

                identity = scan.windows[0].identity
                environment = job.context.environment if job.context else None

                try:
                    fresh = await self._scanner.scan()

                except Exception:
                    return result.model_copy(update={"status": "BIND_FAILED"})

                candidates = [
                    w
                    for w in fresh.windows
                    if w.identity.flow == expected and w.identity.compatible(environment)
                ]

                if (
                    self._closed
                    or (task and task.cancelling())
                    or not identity.compatible(environment)
                    or len(candidates) != 1
                ):
                    return result.model_copy(update={"status": "BIND_FAILED"})

                existing = next(
                    (
                        token
                        for token, pair in self._bindings.items()
                        if pair.target == identity and pair.preference is None
                    ),
                    None,
                )
                binding = self._bind_scan(fresh, identity, None, session=existing)

                if not binding.session_id:
                    return result.model_copy(update={"status": "BIND_FAILED"})

                return result.model_copy(update={"session_id": binding.session_id})

        except Refusal:
            raise

        except Blocked as problem:
            return Result(status=problem.status)

        except TimeoutError:
            return Result(status="AUTOMATION_TIMEOUT", dispatched=None if submitted else False)

        except Exception:
            return Result(status="AUTOMATION_FAILED", dispatched=None if submitted else False)

    async def subflows(self, request: ListSubflows | SelectSubflow) -> SubflowResult:
        """Reobserve every page and reject continuations from a different view or binding."""
        session = request.session_id
        binding = self._bindings.get(session)

        if not binding:
            return SubflowResult(status="INVALID_SESSION")

        command = Navigation(
            target=binding.target, name=request.name if isinstance(request, SelectSubflow) else None
        )
        result = await self._scan(command, session)

        if result.failure:
            return SubflowResult(status=result.failure)

        if session not in self._bindings:
            return SubflowResult(status="INVALID_SESSION")

        outcome = result.outcome

        if outcome is None:
            return SubflowResult(status="AUTOMATION_FAILED")

        view = outcome.view
        # Partial pages still need a cursor bound to all observed evidence. Only complete
        # views have a public revision, independent of incidental operation diagnostics.
        complete = view.complete and outcome.status != "SELECTION_UNCERTAIN"

        if complete:
            evidence = view.model_dump_json(include={"items", "selection", "current"})

        else:
            evidence = view.model_dump_json()

        payload = session.encode() + evidence.encode()
        fingerprint = hmac.digest(self._secret, payload, _DIGEST).hex()
        page = []
        more = None

        if isinstance(request, ListSubflows):

            def token(offset: int) -> str:
                return hmac.digest(self._secret, f"{fingerprint}:{offset}".encode(), _DIGEST).hex()

            start = 0

            if request.cursor:
                position, _, signature = request.cursor.partition(".")

                if (
                    not position.isascii()
                    or not position.isdecimal()
                    or len(position) > _MAX_CURSOR_DIGITS
                    or signature != token(int(position))
                ):
                    return SubflowResult(status="STALE_CURSOR", dropdown=outcome.dropdown)

                start = int(position)

            end = start + request.limit
            page = view.items[start:end]

            if end < len(view.items):
                more = f"{end}.{token(end)}"

        return SubflowResult(
            status=outcome.status,
            items=page,
            inventory_complete=view.inventory_complete,
            tabs_complete=view.tabs_complete,
            selection=view.selection,
            previous=outcome.previous,
            current=view.current,
            changed=outcome.changed,
            view_revision=fingerprint if complete else None,
            next_cursor=more,
            dropdown=outcome.dropdown,
            diagnostics=view.diagnostics,
        )

    async def explore(self, request: explore.Bound) -> explore.Result:
        """Run a compound Designer request under one scanner lock."""
        session = request.session_id
        binding = self._bindings.get(session)

        if not binding:
            return explore.Result(status="INVALID_SESSION")

        try:
            job, offset, digest = self._explore.resolve(request)

            try:
                scan = await self._scan(
                    Navigation(
                        target=binding.target,
                        name=None,
                        exploration=job,
                        preference=binding.preference or self._configured,
                    ),
                    session,
                )

            finally:
                if isinstance(request, editing.Request) and not isinstance(
                    request, editing.Copy | editing.Properties
                ):
                    affected = {
                        key
                        for key, value in self._bindings.items()
                        if value.target == binding.target
                    }
                    self._pages = {
                        key: value for key, value in self._pages.items() if value[0] not in affected
                    }
                    self._explore.retain(set(self._bindings) - affected)

            if scan.failure or not scan.exploration:
                return explore.Result(
                    status=scan.failure or "AUTOMATION_FAILED", clipboard="unknown"
                )

            if self._bindings.get(session) != binding:
                return explore.Result(status="INVALID_SESSION")

            if not scan.exploration.compatible(job):
                return explore.Result(status="AUTOMATION_FAILED")

            return self._explore.publish(job, offset, digest, scan.exploration)

        except explore.Stale:
            return explore.Result(status="STALE_REFERENCE")

    async def actions(self, request: ReadActions) -> ActionResult:
        """Bind continuation evidence and references to one connection and exact name."""
        deadline = monotonic() + self._timeout_s
        session = request.session_id
        binding = self._bindings.get(session)

        if not binding:
            return ActionResult(status="INVALID_SESSION", restoration="unnecessary")

        previous = None

        if request.cursor:
            saved = self._pages.get(request.cursor)

            if not saved or saved[:2] != (session, request.subflow):
                return ActionResult(status="STALE_CURSOR", restoration="unnecessary")

            _, _, requested, previous = saved
            start = previous.interval.end + 1

        else:
            start = request.start or 1
            requested = Interval(start=start, end=request.end or start + PAGE_SIZE - 1)

        page = Interval(start=start, end=min(requested.end, start + PAGE_SIZE - 1))
        command = Navigation(
            target=binding.target,
            name=request.subflow,
            canvas=CanvasRequest(interval=page, previous=previous, deadline=deadline),
        )
        result = await self._scan(command, session)

        if result.failure:
            return ActionResult(status=result.failure, requested=requested)

        if self._bindings.get(session) != binding:
            return ActionResult(status="INVALID_SESSION", requested=requested)

        outcome = result.canvas

        if outcome is None:
            return ActionResult(status="AUTOMATION_FAILED", requested=requested)

        observed = outcome.page

        if not observed:
            failure: Literal[
                "STALE_CURSOR", "VIEW_CHANGED", "CANVAS_UNAVAILABLE", "SELECT_SUBFLOW_FIRST"
            ] = "CANVAS_UNAVAILABLE"

            if "STALE_CURSOR" in outcome.diagnostics:
                failure = "STALE_CURSOR"

            elif "VIEW_CHANGED" in outcome.diagnostics:
                failure = "VIEW_CHANGED"

            elif "SELECT_SUBFLOW_FIRST" in outcome.diagnostics:
                failure = "SELECT_SUBFLOW_FIRST"

            return ActionResult(
                status=failure,
                requested=requested,
                diagnostics=outcome.diagnostics,
                restoration=outcome.restoration,
            )

        total = observed.total
        end = page.end if total is None else min(page.end, total)
        processed = Interval(start=start, end=end) if end >= start else None
        positions = [a.position for a in observed.items]

        if (
            observed.interval != page
            or positions != sorted(set(positions))
            or any(not start <= n <= end for n in positions)
        ):
            return ActionResult(status="AUTOMATION_FAILED", requested=requested)

        gaps = [n for n in range(start, end + 1) if n not in positions]
        diagnostics = list(outcome.diagnostics)

        if gaps:
            diagnostics.append("INCOMPLETE_RANGE")

        if end < page.end or total == end and requested.end > end:
            diagnostics.append("END_OF_SUBFLOW")

        payload = json.dumps([session, request.subflow, observed.model_dump()]).encode()
        revision = hmac.digest(self._secret, payload, _DIGEST).hex()
        items = [
            Occurrence(
                **a.model_dump(),
                ref=hmac.digest(self._secret, f"{revision}:{a.position}".encode(), _DIGEST).hex(),
            )
            for a in observed.items
        ]
        cursor = None

        if (
            page.end < requested.end
            and (total is None or page.end < total)
            and outcome.restoration in ("unnecessary", "restored", "not_restored")
        ):
            if len(self._pages) >= _MAX_ACTION_CURSORS:
                self._pages.pop(next(iter(self._pages)))

            cursor = token_urlsafe(_TOKEN_BYTES)
            self._pages[cursor] = (session, request.subflow, requested, observed)

        return ActionResult(
            status="partial" if gaps else "complete",
            subflow=request.subflow,
            requested=requested,
            processed=processed,
            logical_total=total,
            items=items,
            gaps=gaps,
            complete=not gaps,
            revision=revision,
            next_cursor=cursor,
            diagnostics=diagnostics,
            restoration=outcome.restoration,
        )

    async def close(self) -> None:
        """Discard every connection-scoped token and reject outstanding scans."""
        self._closed = True
        self._expire_scope()

        for task in self._pending:
            task.cancel()

        if self._pending:
            await asyncio.wait(self._pending, timeout=_SHUTDOWN_TIMEOUT_S)

        close = getattr(self._scanner, "close", None)

        if asyncio.iscoroutinefunction(close):
            await close()
