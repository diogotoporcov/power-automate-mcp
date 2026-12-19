"""Contracts for passive Designer view observations."""

from typing import Literal, Self

from pydantic import Field, model_validator

from .models import Contract


class DesignerStatusRequest(Contract):
    """Identify the bound Designer without changing its view."""

    session_id: str = Field(min_length=1, max_length=100, description="Bound Designer session.")


class PanelChanges(Contract):
    """Requested changes only; omitted properties are left untouched."""

    actions: bool | None = Field(default=None, description="Show or close Actions.")
    sidebar: Literal["variables", "ui_elements", "images", "closed"] | None = Field(
        default=None, description="Select or close the sidebar."
    )
    bottom: Literal["errors", "closed"] | None = Field(
        default=None, description="Select or close the bottom panel."
    )

    @model_validator(mode="after")
    def validate_changes(self) -> Self:
        """Distinguish omission from explicit null, including after transport."""
        if not self.model_fields_set:
            raise ValueError("Specify at least one panel change.")

        if any(getattr(self, name) is None for name in self.model_fields_set):
            raise ValueError("Panel changes cannot be null.")

        return self


class UpdateView(Contract):
    """Validate a complete partial-view request before any interaction."""

    session_id: str = Field(min_length=1, max_length=100, description="Bound Designer session.")
    active_subflow: str | None = Field(
        default=None, min_length=1, description="Exact subflow name."
    )
    panels: PanelChanges | None = Field(default=None, description="Requested panel changes.")

    @model_validator(mode="after")
    def validate_changes(self) -> Self:
        """Reject empty updates and explicit null without losing nested omissions."""
        changes = self.model_fields_set & {"active_subflow", "panels"}

        if not changes or any(getattr(self, name) is None for name in changes):
            raise ValueError("Specify at least one non-null view change.")

        return self


class Panels(Contract):
    """Panel states that can be established from current controls."""

    actions: bool | None = Field(default=None, description="Actions panel state, if known.")
    sidebar: Literal["variables", "ui_elements", "images", "closed"] | None = Field(
        default=None, description="Selected sidebar, if known."
    )
    bottom: Literal["errors", "closed"] | None = Field(
        default=None, description="Selected bottom panel, if known."
    )


class ViewEvidence(Contract):
    """Passive evidence; unknown values are represented by null."""

    panels: Panels = Field(default_factory=Panels, description="Observed panel states.")
    selected_actions: int | None = Field(
        default=None, ge=0, description="Selected actions, if known."
    )
    total_actions: int | None = Field(default=None, ge=0, description="Action count, if known.")
    total_subflows: int | None = Field(default=None, ge=0, description="Subflow count, if known.")
    run_delay_ms: int | None = Field(
        default=None, ge=0, description="Debug run delay in milliseconds."
    )
    execution_status: str | None = Field(default=None, description="Execution state, if known.")


class ViewUpdateResult(Contract):
    """Report confirmed and unconfirmed effects independently."""

    status: str = Field(description="Operation outcome.")
    changed: bool | None = Field(default=None, description="Whether any requested change occurred.")
    applied: list[str] = Field(default_factory=list, description="Fields confirmed changed.")
    refused: list[str] = Field(default_factory=list, description="Fields not dispatched.")
    unknown: list[str] = Field(default_factory=list, description="Fields with uncertain outcome.")
    active_subflow: str | None = Field(default=None, description="Confirmed active subflow.")
    panels: Panels = Field(default_factory=Panels, description="Observed panel states.")
