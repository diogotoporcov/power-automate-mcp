"""Bounded Designer observations and explicit control of the current execution."""

import asyncio
from collections.abc import Awaitable, Callable
from time import monotonic
from typing import Final, Literal, Self

from pydantic import Field, model_validator

from . import deadlines
from .management import Position
from .models import Contract
from .view import DesignerStatusRequest

type Operation = Literal["run", "pause", "resume", "stop", "wait"]
type State = Literal[
    "ready", "errors", "runtime_error", "starting", "running", "paused", "stopping", "unknown"
]
type Condition = Literal["running", "paused", "idle"]
_MAX_WAIT_MS: Final[int] = 60000
_INTERVAL_S: Final[float] = 0.2


class Start(Contract):
    """Run from a verified margin with native defaults. Earlier actions are skipped."""

    subflow: Literal["Main"] = Field(description="Active Main tab.")
    position: Position = Field(description="Current one-based margin.")


class Timed(DesignerStatusRequest):
    """Start the open draft once. Waiting never authorizes a second invocation."""

    wait_ms: int = Field(
        0,
        ge=0,
        le=_MAX_WAIT_MS,
        description="Optional additional wait for idle after observing activity.",
    )


class Run(Timed):
    """Run normally or select an enabled margin in the active Main canvas."""

    start_from: Start | None = Field(
        None, description="Select a margin and skip earlier actions using native defaults."
    )


class Current(DesignerStatusRequest):
    """Authorize the current execution, including one started manually."""

    target: Literal["current"] = Field(
        description="Authorize the active execution at dispatch, including manual runs."
    )


class Resume(Current, Timed):
    """Continue the current pause, optionally watching for idle."""


class Wait(DesignerStatusRequest):
    """Watch this Designer, independently of who started it."""

    until: Condition = Field("idle", description="Window condition. Idle also includes errors.")
    timeout_ms: int = Field(
        10000, ge=1, le=_MAX_WAIT_MS, description="Maximum observation time in milliseconds."
    )


type Status = Literal[
    "observed",
    "requested",
    "EFFECT_UNKNOWN",
    "INVALID_SESSION",
    "TARGET_CHANGED",
    "DESIGNER_BLOCKED",
    "UNAVAILABLE",
    "COMMAND_DISABLED",
    "STATE_CONFLICT",
]


type Reason = Literal[
    "DESIGNER_UNCONFIRMED",
    "STATE_UNCONFIRMED",
    "STATE_CHANGED",
    "STATE_INCOMPATIBLE",
    "CONTROL_NOT_FOUND",
    "CONTROL_AMBIGUOUS",
    "CONTROL_OFFSCREEN",
    "CONTROL_UNCONFIRMED",
    "COMMAND_DISABLED",
    "START_ROLE_CONFLICT",
    "BREAKPOINT_UNCONFIRMED",
    "BREAKPOINT_UNSUPPORTED",
    "PROJECTION_CHANGED",
    "INVENTORY_INCOMPLETE",
    "NO_SCROLL_PROGRESS",
    "COVERAGE_GAP",
    "VIEW_RESTORE_UNCONFIRMED",
    "POSITION_UNAVAILABLE",
    "POSITION_UNCONFIRMED",
    "SELECTION_UNCONFIRMED",
    "LOCATION_UNCONFIRMED",
    "STEP_CONTEXT_REQUIRED",
    "SUBFLOW_CHANGED",
    "MENU_UNCONFIRMED",
    "PREPARATION_EXPIRED",
    "OBSERVATION_FAILED",
    "DISPATCH_UNCONFIRMED",
    "ACTIVITY_UNCONFIRMED",
    "TRANSITION_UNCONFIRMED",
    "RECEIPT_LOST",
    "WORKER_UNAVAILABLE",
]
type Phase = Literal[
    "worker", "observe", "select", "menu", "control", "revalidate", "dispatch", "confirm"
]
type Availability = Literal["available", "unavailable", "unknown"]


class Commands(Contract):
    """Passive estimates for toolbar commands. Rechecked at dispatch."""

    run: Availability
    resume: Availability
    pause: Availability
    stop: Availability
    run_from_here: Availability = Field(
        description="Unknown until the requested Main margin and menu are verified."
    )


class Result(Contract):
    """Observations do not establish the cause of idle or successful completion."""

    operation: Operation = Field(description="Requested Designer operation.")
    status: Status = Field(description="Request outcome, independent of flow success.")
    dispatched: bool | None = Field(
        description="Invocation attempted. Null means transport uncertainty."
    )
    phase: Phase | None = Field(None, description="Stage of a refusal or inconclusive observation.")
    reason: Reason | None = Field(
        None, description="Observed impediment. Never retry an uncertain effect automatically."
    )
    before: State = Field("unknown", description="State before a control request.")
    state: State = Field("unknown", description="Latest available Designer observation.")
    activity_observed: bool = Field(False, description="Activity confirmed after Run or Resume.")
    wait: Literal["met", "timeout", "unavailable"] | None = Field(
        None, description="Condition outcome when monitoring was requested."
    )

    @model_validator(mode="after")
    def consistent(self) -> Self:
        """Reject invented activity, effects on reads and mismatched dispatch outcomes."""
        if self.operation == "wait":
            if self.status not in (
                "observed",
                "INVALID_SESSION",
                "TARGET_CHANGED",
                "DESIGNER_BLOCKED",
                "UNAVAILABLE",
            ):
                raise ValueError("Unexpected wait status")

            if self.dispatched is not False or self.before != "unknown" or self.activity_observed:
                raise ValueError("Wait cannot dispatch")

        elif self.status == "observed":
            raise ValueError("Unexpected observation")

        if self.status == "requested":
            if self.dispatched is not True or not allowed(self.operation, self.before):
                raise ValueError("Unverified command")

        elif self.status == "EFFECT_UNKNOWN":
            if self.dispatched is False:
                raise ValueError("No possible effect")

        elif self.dispatched is not False:
            raise ValueError("Unexpected dispatch")

        if self.wait and self.operation != "wait" and not self.activity_observed:
            raise ValueError("Cannot monitor an unconfirmed start")

        if (
            self.status == "requested"
            and self.operation in ("run", "resume")
            and not self.activity_observed
        ):
            raise ValueError("Missing activity evidence")

        if self.activity_observed and (
            self.operation not in ("run", "resume") or self.status != "requested"
        ):
            raise ValueError("Unexpected activity")

        return self

    def compatible(self, operation: Operation) -> bool:
        """A worker reports one sample or command, never a composite wait."""
        return (
            self.operation == operation
            and self.wait is None
            and self.dispatched is not None
            and (not self.dispatched or allowed(operation, self.before))
            and (operation != "wait" or self.status == "observed" or self.state == "unknown")
            and (
                self.status != "requested"
                or self.operation not in ("run", "resume")
                or (
                    self.activity_observed
                    and (
                        self.state == "running"
                        or (self.operation == "run" and self.state == "paused")
                    )
                )
            )
        )


def allowed(operation: Operation, state: State) -> bool:
    """Require positive state evidence before resolving a toolbar command."""
    permitted = {
        "run": ("ready",),
        "resume": ("paused",),
        "pause": ("running",),
        "stop": ("running", "paused"),
        "wait": (),
    }
    return state in permitted[operation]


async def monitor(
    sample: Callable[[], Awaitable[Result]], request: DesignerStatusRequest, initial: Result | None
) -> Result:
    """Release both desktop locks between samples and preserve earlier evidence."""
    condition: Condition = "idle"

    if isinstance(request, Wait):
        budget = request.timeout_ms
        condition = request.until

    else:
        assert initial and isinstance(request, Timed)

        if not initial.activity_observed or not request.wait_ms:
            return initial

        budget = request.wait_ms

    deadline = monotonic() + budget / 1000
    result = initial or Result(operation="wait", status="UNAVAILABLE", dispatched=False)

    while (remaining := deadline - monotonic()) > 0:
        # A queued sample must not start after the monitor stops accepting replies.
        token = deadlines.current.set(deadlines.Deadline(deadline))

        try:
            async with asyncio.timeout(remaining):
                current = await sample()

        except TimeoutError:
            break

        finally:
            deadlines.current.reset(token)

        # A synchronous provider or busy event loop can deliver after the timer.
        if monotonic() >= deadline:
            break

        if current.status != "observed":
            if initial:
                return result.model_copy(update={"wait": "unavailable"})

            return current.model_copy(update={"wait": "unavailable", "state": result.state})

        if current.state != "unknown":
            result = initial.model_copy(update={"state": current.state}) if initial else current

            if current.state == condition or (
                condition == "idle" and current.state in ("ready", "errors", "runtime_error")
            ):
                return result.model_copy(update={"wait": "met"})

        await asyncio.sleep(min(_INTERVAL_S, max(0, deadline - monotonic())))

    return result.model_copy(update={"wait": "timeout"})


TOOLS: Final[dict[str, tuple[Operation, type[DesignerStatusRequest], str]]] = {
    "desktop_designer_run": (
        "run",
        Run,
        "Run the open Designer draft once, including unsaved edits. External effects possible."
        " start_from verifies a Main margin and uses native defaults. Never retry uncertainty.",
    ),
    "desktop_designer_pause": (
        "pause",
        Current,
        "Request pause of the currently running Designer. Check state for confirmation.",
    ),
    "desktop_designer_resume": (
        "resume",
        Resume,
        "Continue the current Designer pause once. External effects possible.",
    ),
    "desktop_designer_stop": (
        "stop",
        Current,
        "Stop the current Designer execution once. Partial external effects can remain.",
    ),
    "desktop_designer_wait": (
        "wait",
        Wait,
        "Observe this Designer until running, paused or idle. "
        "Idle includes errors and does not prove success. Timeout never stops execution.",
    ),
}
