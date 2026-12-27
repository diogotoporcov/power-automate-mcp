"""Strict Designer persistence requests and evidence shared with the worker."""

from typing import Literal, Self

from pydantic import Field, model_validator

from .console import Context, FlowName
from .models import Contract
from .view import DesignerStatusRequest


class Persistence(Contract):
    """Local version evidence. Hidden history leaves pending changes unknown."""

    save_state: Literal["saved", "modified", "saving", "publishing", "unknown"] = "unknown"
    has_unsaved_changes: bool | None = None

    @model_validator(mode="after")
    def consistent(self) -> Self:
        """Only a materialized version can establish a clean or modified state."""
        expected = {"saved": False, "modified": True}.get(self.save_state)

        if self.has_unsaved_changes is not expected:
            raise ValueError("Conflicting persistence evidence")

        return self


class Close(DesignerStatusRequest):
    """Choose how to handle local changes before closing this Designer."""

    on_unsaved: Literal["refuse", "save", "discard"] = Field(
        default="refuse",
        description="Refuse pending changes or authorize saving or discarding before close.",
    )


class SaveAs(DesignerStatusRequest):
    """Create a personal flow in the connected Console environment."""

    name: FlowName = Field(description="Exact new flow name. Never overwrite or auto-rename.")

    @model_validator(mode="after")
    def exact(self) -> Self:
        """Reject names that need trimming."""
        if self.name != self.name.strip():
            raise ValueError("Unexpected outer whitespace")

        return self


type Operation = Literal["publish", "save", "save_as", "discard_changes", "close"]


class Command(Contract):
    """Normalized, connection-local native request."""

    operation: Operation
    on_unsaved: Literal["refuse", "save", "discard"] = "refuse"
    name: FlowName | None = None
    context: Context | None = None

    @model_validator(mode="after")
    def operands(self) -> Self:
        """Keep discard authority and Console evidence specific to their routes."""
        if self.operation != "close" and self.on_unsaved != "refuse":
            raise ValueError("Unexpected close policy")

        if self.operation == "save_as":
            if not self.context or not self.name or self.name != self.name.strip():
                raise ValueError("Missing Save as evidence")

        elif self.context or self.name:
            raise ValueError("Unexpected destination")

        return self


class Result(Contract):
    """Confirmed outcome and any completed step before a close failure."""

    status: Literal[
        "published",
        "saved",
        "already_saved",
        "discarded",
        "no_changes",
        "closed",
        "created",
        "SAVED_UNLISTED",
        "UNSAVED_CHANGES",
        "STATE_UNKNOWN",
        "COMMAND_DISABLED",
        "DESIGNER_BLOCKED",
        "INVALID_SESSION",
        "INVALID_CONSOLE",
        "TARGET_CHANGED",
        "NAME_CONFLICT",
        "EFFECT_UNKNOWN",
        "CLOSE_CANCELLED",
        "UNAVAILABLE",
    ] = Field(
        description="Verified outcome or fixed diagnostic. Reconcile EFFECT_UNKNOWN without replay."
    )
    dispatched: bool | None = Field(
        description="Document command attempted, null on transport loss."
    )
    session_id: str | None = Field(
        default=None,
        description="Fresh destination binding after Save as, when independently verified.",
    )
    completed_before_close: Literal["saved", "discarded"] | None = Field(
        default=None, description="Confirmed step even if subsequent close failed."
    )

    def compatible(self, command: Command) -> bool:
        """Reject receipts for an unrelated operation or unauthorized step."""
        if self.session_id is not None:
            return False

        routes = {
            "published": "publish",
            "saved": "save",
            "already_saved": "save",
            "discarded": "discard_changes",
            "no_changes": "discard_changes",
            "closed": "close",
            "created": "save_as",
            "SAVED_UNLISTED": "save_as",
            "NAME_CONFLICT": "save_as",
            "INVALID_CONSOLE": "save_as",
            "CLOSE_CANCELLED": "close",
            "UNSAVED_CHANGES": "close",
        }
        if routes.get(self.status, command.operation) != command.operation:
            return False

        if self.completed_before_close:
            expected = {"save": "saved", "discard": "discarded"}.get(command.on_unsaved)

            if (
                self.completed_before_close != expected
                or self.status not in ("closed", "CLOSE_CANCELLED", "EFFECT_UNKNOWN")
                or self.dispatched is not True
            ):
                return False

        if self.status == "UNSAVED_CHANGES" and command.on_unsaved != "refuse":
            return False

        if self.status == "EFFECT_UNKNOWN":
            return self.dispatched is not False

        effect = self.completed_before_close is not None or self.status in (
            "published",
            "saved",
            "discarded",
            "closed",
            "created",
            "SAVED_UNLISTED",
            "CLOSE_CANCELLED",
        )
        return self.dispatched is effect


TOOLS: dict[str, tuple[Operation, type[DesignerStatusRequest], str]] = {
    "desktop_designer_publish": (
        "publish",
        DesignerStatusRequest,
        "Publish the open Designer flow for Console and cloud runs. Can republish unchanged "
        "content. Verify an uncertain outcome before requesting another publication.",
    ),
    "desktop_designer_save": (
        "save",
        DesignerStatusRequest,
        "Save local Designer edits as a draft without publishing. May open version history. "
        "Reconcile uncertain results before any retry.",
    ),
    "desktop_designer_save_as": (
        "save_as",
        SaveAs,
        "Create a flow from the current Designer including local edits. Requires "
        "console_open on this connection. Verify the destination in My flows and rediscover "
        "Designers after submission.",
    ),
    "desktop_designer_discard_changes": (
        "discard_changes",
        DesignerStatusRequest,
        "Discard unsaved Designer changes in version history. Requires explicit "
        "authorization. Rediscover and bind again after discard.",
    ),
    "desktop_designer_close": (
        "close",
        Close,
        "Close this Designer. Refuses pending changes by default. Authorize saving "
        "or discarding explicitly. Check completed_before_close and rediscover after "
        "uncertainty.",
    ),
}
