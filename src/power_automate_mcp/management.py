"""Typed panel and subflow commands and their observable identities."""

from typing import Annotated, Final, Literal

from pydantic import Field

from .designer import WORKSPACE
from .models import Contract

type Token = Annotated[str, Field(min_length=1, max_length=100)]
type Name = Annotated[str, Field(min_length=1, max_length=256, pattern=r"\S")]
type Position = Annotated[int, Field(ge=1, le=2147483647)]
type Scope = Literal["global", "local"]
type Group = Literal["input", "output", "flow"]
type Severity = Literal["warning", "error"]


class Bound(Contract):
    """Operate on one bound window."""

    session_id: Token = Field(description="Opaque Designer session on this connection.")


class Page(Bound):
    """Repeat the same filters with the returned continuation."""

    limit: int = Field(default=25, ge=1, le=100, description="Maximum records returned.")
    cursor: Token | None = Field(default=None, description="Continue a verified inventory.")


type SortBy = Literal["original_order", "name"]
type SortOrder = Literal["ascending", "descending"]
type Direction = Literal["up", "down", "top", "bottom"]
type CloseScope = Literal["current", "others", "left", "right", "all"]


class Panel(Page):
    """Browse installed actions or search the native hierarchy, including category matches."""

    query: str = Field(
        default="", max_length=256, description="Native search text. Empty browses categories."
    )
    view: Literal["all", "favorites"] = Field(default="all", description="Actions panel tab.")
    category_ref: Token | None = Field(
        default=None, description="List children of this category in the same search."
    )


class Favorite(Bound):
    """Set one action star. This changes the user's favorites across flows."""

    action_ref: Token = Field(description="Individual action from the Actions panel.")
    favorite: bool = Field(description="Desired star state.")


class Elements(Page):
    """Browse the UI elements repository, optionally searching descendants."""

    query: str = Field(default="", max_length=256, description="Case-insensitive name fragment.")
    parent_ref: Token | None = Field(
        default=None, description="Restrict to this repository branch."
    )


class ElementUsages(Page):
    """Find native references to one repository element."""

    element_ref: Token = Field(description="Repository entry from desktop_ui_element_list.")


class DeleteElement(Bound):
    """Delete only an explicitly authorized unused repository leaf."""

    element_ref: Token = Field(description="Exact repository leaf to delete.")


class RenameElement(Bound):
    """Rename one repository leaf in the Designer."""

    element_ref: Token = Field(description="Exact repository leaf to rename.")
    new_name: Name = Field(description="Requested element name.")


class Create(Bound):
    """Create a subflow in the open draft."""

    name: Name = Field(description="New subflow name.")
    scope: Scope | None = Field(
        default=None, description="Optional creation scope. Omit for the native default."
    )


class Target(Bound):
    """Address a unique logical subflow."""

    subflow: Name = Field(description="Exact subflow name.")


class Edit(Target):
    """Edit the subflow name, preserving its scope."""

    new_name: Name = Field(description="Requested subflow name.")


class SubflowUsages(Page):
    """Find native usages through the subflow dropdown."""

    subflow: Name = Field(description="Exact subflow to locate.")


class Copy(Target):
    """Copy a whole subflow, replacing the system clipboard and leaving its contents there."""


class Paste(Bound):
    """Paste a complete subflow previously copied from this Designer on this connection."""

    copy_ref: Token = Field(
        description="Receipt from desktop_subflow_copy for the current clipboard."
    )


class Move(Target):
    """Move a subflow in manual order without changing presentation settings."""

    direction: Direction = Field(description="Manual position change.")


class Sort(Bound):
    """Inspect or update the dropdown sort settings independently."""

    sort_by: SortBy | None = Field(default=None, description="Sort key. Omit to preserve.")
    sort_order: SortOrder | None = Field(
        default=None, description="Sort direction. Omit to preserve."
    )


class Delete(Target):
    """Permanently delete the explicitly authorized unused subflow and its contents."""


class Close(Target):
    """Close tabs relative to an open tab without deleting subflows."""

    scope: CloseScope = Field(default="current", description="Tab set relative to the named tab.")


TOOLS: Final[dict[str, type[Bound]]] = {
    "desktop_action_panel_search": Panel,
    "desktop_action_set_favorite": Favorite,
    "desktop_ui_element_list": Elements,
    "desktop_ui_element_find_usages": ElementUsages,
    "desktop_ui_element_rename": RenameElement,
    "desktop_ui_element_delete": DeleteElement,
    "desktop_subflow_create": Create,
    "desktop_subflow_edit": Edit,
    "desktop_subflow_find_usages": SubflowUsages,
    "desktop_subflow_copy": Copy,
    "desktop_subflow_paste": Paste,
    "desktop_subflow_move": Move,
    "desktop_subflow_sort": Sort,
    "desktop_subflow_delete": Delete,
    "desktop_subflow_close": Close,
}

Usage = ElementUsages | SubflowUsages
Browse = Panel | Elements
Mutation = (
    Favorite
    | DeleteElement
    | RenameElement
    | Create
    | Edit
    | Copy
    | Paste
    | Move
    | Sort
    | Delete
    | Close
)
Request = Browse | Usage | Mutation


class Entry(Contract):
    """One contextual native row. Path excludes the row itself."""

    name: Name
    path: list[str]
    kind: Literal["category", "action", "group", "element"]
    automation_id: str | None = None
    catalog_id: str | None = None
    technology: Literal["desktop", "web"] | None = None
    role: Literal["computer", "window", "page"] | None = None
    available: bool | None = None
    favorite: bool | None = None
    action_ref: Token | None = None
    category_ref: Token | None = None
    element_ref: Token | None = None


class Receipt(Contract):
    """Private clipboard generation, owner and original subflow."""

    generation: int
    owner: int
    name: Name

    @property
    def paste_name(self) -> str:
        """Return the only generated name verified for an unambiguous paste."""
        return self.name + WORKSPACE["copy_suffix"]


def remaining(names: list[str], target: str, scope: CloseScope) -> list[str]:
    """Derive expected survivors from the observed tab strip."""
    index = names.index(target)

    match scope:
        case "current":
            return names[:index] + names[index + 1 :]

        case "others":
            return [target]

        case "left":
            return names[index:]

        case "right":
            return names[: index + 1]

        case "all":
            return []
