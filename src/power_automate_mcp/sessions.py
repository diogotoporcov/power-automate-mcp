"""Own opaque Designer bindings for one client connection."""

import asyncio
from secrets import token_urlsafe
from typing import Annotated, Literal, Protocol

from pydantic import Field, TypeAdapter, ValidationError

from .environment import Environment, Evidence, identify
from .models import Contract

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


class Window(Contract):
    """A passive observation, with no references to native objects."""

    identity: Identity
    active_tab: str | None
    blocked: bool
    foreground: bool
    evidence: Evidence


class Scan(Contract):
    """A complete scan or a fixed failure code."""

    windows: list[Window] = Field(default_factory=list)
    failure: Failure | None = None


class Scanner(Protocol):
    """Return one isolated scan. A cancelled request must never publish a later result."""

    async def scan(self) -> Scan:
        """Enumerate only verified Designer windows."""
        ...


class Designer(Contract):
    """Minimal information for deliberate selection."""

    flow: str = Field(description="Flow name observed on the verified Designer window.")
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


class Sessions:
    """Serialize scans and commit state only on the caller's event loop."""

    def __init__(
        self, scanner: Scanner, configured: str | None = None, timeout_s: float = 10
    ) -> None:
        """Set a deadline in seconds including time waiting for the scanner."""
        self._scanner = scanner
        try:
            self._configured = (
                TypeAdapter(Locale).validate_python(configured) if configured else None
            )
        except ValidationError:
            self._configured = None

        self._pending: set[asyncio.Task[Scan]] = set()
        self._timeout_s = timeout_s
        self._lock = asyncio.Lock()
        self._choices: dict[str, Identity] = {}
        self._bindings: dict[str, tuple[Identity, str | None]] = {}
        self._closed = False

    async def _read(self) -> Scan:
        async with self._lock:
            try:
                return await self._scanner.scan()
            except Exception:
                return Scan(failure="AUTOMATION_FAILED")

    async def _scan(self) -> Scan:
        if self._closed:
            return Scan(failure="AUTOMATION_UNAVAILABLE")

        task = asyncio.create_task(self._read())
        self._pending.add(task)
        task.add_done_callback(self._pending.discard)

        try:
            done, _ = await asyncio.wait({task}, timeout=self._timeout_s)

            if self._closed:
                return Scan(failure="AUTOMATION_UNAVAILABLE")

            if not done:
                return Scan(failure="AUTOMATION_TIMEOUT")

            result = task.result()

            # An interrupted identity check cannot identify which prior tokens remain safe.
            if result.failure == "TARGET_CHANGED":
                self._choices.clear()
                self._bindings.clear()

            return result
        finally:
            if not task.done():
                task.cancel()

    def _describe(self, window: Window, locale: str | None) -> Designer:
        availability: Literal["ready", "blocked", "unknown_tab"] = "ready"

        if window.blocked:
            availability = "blocked"
        elif not window.active_tab:
            availability = "unknown_tab"

        return Designer(
            flow=window.identity.flow,
            active_tab=window.active_tab,
            foreground=window.foreground,
            availability=availability,
            environment=identify(window.evidence, self._configured, locale),
        )

    async def discover(self, request: Discover) -> Discovery:
        """Replace the candidate list after a successful scan. Never allocate sessions."""
        result = await self._scan()

        if result.failure:
            return Discovery(status=result.failure, candidates=[])

        self._bindings = {
            k: pair
            for k, pair in self._bindings.items()
            if any(w.identity == pair[0] for w in result.windows)
        }
        self._choices.clear()
        candidates = []
        hint = (request.flow_hint or "").strip().casefold()

        for window in result.windows:
            if hint not in window.identity.flow.casefold():
                continue

            token = token_urlsafe(24)
            self._choices[token] = window.identity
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

        return await self._verify(target, request.locale, candidate=request.candidate_id)

    async def revalidate(self, session_id: str) -> Binding:
        """Never transfer an existing session to a replacement window."""
        binding = self._bindings.get(session_id)

        if not binding:
            return Binding(status="INVALID_SESSION")

        return await self._verify(*binding, session=session_id)

    async def _verify(
        self,
        target: Identity,
        locale: str | None,
        *,
        candidate: str | None = None,
        session: str | None = None,
    ) -> Binding:
        result = await self._scan()

        if result.failure:
            return Binding(status=result.failure)

        if candidate and candidate not in self._choices:
            return Binding(status="STALE_CANDIDATE")

        if session and session not in self._bindings:
            return Binding(status="INVALID_SESSION")

        matches = [w for w in result.windows if w.identity.hwnd == target.hwnd]

        if len(matches) != 1 or matches[0].identity != target:
            self._choices = {k: v for k, v in self._choices.items() if v != target}
            self._bindings = {k: v for k, v in self._bindings.items() if v[0] != target}

            if len(matches) > 1:
                return Binding(status="AMBIGUOUS_TARGET")

            return Binding(status="TARGET_CHANGED" if session else "STALE_CANDIDATE")

        window = matches[0]

        if window.blocked:
            return Binding(status="DESIGNER_BLOCKED")

        if not window.active_tab:
            return Binding(status="ACTIVE_TAB_UNKNOWN")

        token = session or token_urlsafe(24)
        self._bindings[token] = (target, locale)

        return Binding(
            status="BOUND",
            session_id=token,
            designer=self._describe(window, locale),
            capabilities=["session_metadata"],
        )

    async def close(self) -> None:
        """Discard every connection-scoped token and reject outstanding scans."""
        self._closed = True
        self._choices.clear()
        self._bindings.clear()

        for task in self._pending:
            task.cancel()

        if self._pending:
            await asyncio.wait(self._pending, timeout=1.5)
