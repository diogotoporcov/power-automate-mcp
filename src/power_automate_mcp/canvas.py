"""Bound structural observations to Designer margins and one connection."""

from typing import Final, Literal, Self

from pydantic import Field, field_validator, model_validator

from .designer import ACTION_LABELS
from .models import Contract

PAGE_SIZE: Final[int] = 25

type Restoration = Literal["unnecessary", "restored", "partial", "unknown", "not_restored"]
type ReadProblem = Literal[
    "SELECT_SUBFLOW_FIRST",
    "CANVAS_UNAVAILABLE",
    "VIEW_CHANGED",
    "STALE_CURSOR",
    "BUDGET_EXHAUSTED",
    "INCOMPLETE_RANGE",
    "FOCUS_REQUIRED",
    "RESTORATION_UNCONFIRMED",
    "END_OF_SUBFLOW",
    "CONTROL_UNAVAILABLE",
]


class ReadActions(Contract):
    """Read one-based inclusive positions or continue an earlier interval."""

    session_id: str = Field(min_length=1, max_length=100, description="Bound Designer session.")
    subflow: str = Field(min_length=1, description="Exact active subflow name.", examples=["Main"])
    start: int | None = Field(
        default=None, ge=1, description="First margin. Defaults to one.", examples=[6]
    )
    end: int | None = Field(
        default=None,
        ge=1,
        description="Inclusive last margin. Requires start. Defaults to 25 positions.",
        examples=[10],
    )
    cursor: str | None = Field(
        default=None,
        min_length=1,
        max_length=160,
        description="Resume the same interval without start or end.",
    )

    @model_validator(mode="after")
    def validate_interval(self) -> Self:
        """Reject ambiguous continuations and reversed ranges."""
        if self.cursor is not None and self.model_fields_set & {"start", "end"}:
            raise ValueError("Continue without bounds.")

        if self.end is not None and (self.start is None or self.end < self.start):
            raise ValueError("Specify an ordered interval.")

        return self


class Interval(Contract):
    """An inclusive range of margin numbers."""

    start: int = Field(ge=1, description="First logical position.")
    end: int = Field(ge=1, description="Last logical position.")


class Block(Contract):
    """Structural evidence at first inspection, before opening this block."""

    expanded: bool | None = Field(description="Initial verified toggle state, null if unclear.")
    action_count: int | None = Field(
        ge=0, description="Observed interior count, excluding the two delimiters."
    )
    end_position: int | None = Field(
        ge=1, description="Observed matching end margin, null without corroboration."
    )


class Action(Contract):
    """One independently numbered occurrence, including structural delimiters."""

    position: int = Field(ge=1, description="One-based Designer margin.")
    name: str | None = Field(
        description="Recognized display label, null for unrecognized or private text."
    )
    block: Block | None = Field(
        description="Initial evidence for a recognized opener, when available."
    )

    @field_validator("name")
    @classmethod
    def safe_label(cls, value: str | None) -> str | None:
        """Keep arbitrary template text out of the result even across the worker pipe."""
        return value if value in ACTION_LABELS else None


class Occurrence(Action):
    """A connection-scoped observation, independent of catalog membership."""

    ref: str = Field(description="Opaque reference scoped to this binding and page revision.")


class CanvasPage(Contract):
    """Private page evidence for comparison inside the next worker."""

    interval: Interval
    items: list[Action]
    total: int | None = Field(default=None, ge=0)
    # Keep navigation and projection witnesses off the public wire.
    tab: list[int]
    canvas: list[int]
    visible: list[Action]
    projected_size: int | None
    scroll: float = 0.0
    indexed: bool = True
    terminal_visible: bool = False
    visible_ordinals: list[int | None] = Field(default_factory=list)
    expanded: list[int] = Field(default_factory=list)


class CanvasRequest(Contract):
    """One page, with an absolute monotonic deadline shared with the parent."""

    interval: Interval
    previous: CanvasPage | None
    deadline: float


class CanvasOutcome(Contract):
    """Discard incompatible samples instead of combining different views."""

    page: CanvasPage | None = None
    restoration: Restoration = "unnecessary"
    diagnostics: list[ReadProblem] = Field(default_factory=list)
