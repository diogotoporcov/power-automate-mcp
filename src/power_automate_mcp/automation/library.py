"""Read and reconcile PAD library collections independently of the Designer."""

from collections.abc import Iterator
from dataclasses import dataclass
from hashlib import sha256
from time import monotonic, sleep
from typing import Any, Final

from ..console import Blocked, Group, Row, State
from .console import Desktop, LibraryControl, Shell, labels, state_index, state_languages
from .uia import NO_SCROLL_PERCENT

_GROUPS: Final[dict[tuple[bool, str], tuple[LibraryControl, LibraryControl]]] = {
    (False, "mine"): (LibraryControl.FLOWS, LibraryControl.FLOW_GRID),
    (False, "shared"): (LibraryControl.SHARED, LibraryControl.SHARED_GRID),
    (True, "mine"): (LibraryControl.TEMPLATES, LibraryControl.CARDS),
    (True, "shared"): (LibraryControl.SHARED_TEMPLATES, LibraryControl.SHARED_CARDS),
}
_FILTER_SETTLE_S: Final[float] = 0.75
_SCROLL_POLL_S: Final[float] = 0.08
_FILTER_POLL_S: Final[float] = 0.12
_PAGE_LIMIT: Final[int] = 24
_END_PERCENT: Final[float] = 100.0


@dataclass
class View:
    """Ordered rows and independent evidence of full coverage."""

    rows: list[Row]
    complete: bool


def resolve(view: View, name: str, expected: Row | None = None) -> Row:
    """Never turn an incomplete, ambiguous or stale match into an action."""
    matches = [r for r in view.rows if r.name == name]

    if len(matches) > 1:
        raise Blocked("AMBIGUOUS_FLOW")

    if not view.complete:
        raise Blocked("INCOMPLETE_VIEW")

    if not matches:
        raise Blocked("STALE_REFERENCE" if expected else "NOT_FOUND")

    row = matches[0]

    if expected and (
        row.stamp != expected.stamp or row.group != expected.group or row.name != expected.name
    ):
        raise Blocked("STALE_REFERENCE")

    return row


def _walk(node: Any) -> Iterator[Any]:
    yield node
    children = node.GetCachedChildren()

    if children:
        for index in range(children.Length):
            yield from _walk(children.GetElement(index))


def visible(node: Any) -> bool:
    """Ignore collapsed WPF template children."""
    if not node or node.CurrentIsOffscreen:
        return False

    rect = node.CurrentBoundingRectangle

    return bool(rect.right > rect.left and rect.bottom > rect.top)


def premium_required(d: Desktop, tab: Any, group: Group = "shared") -> bool:
    """Require the visible upgrade view and its corroborating action."""
    view = d.find(tab, LibraryControl.PREMIUM_VIEW.value)

    if not visible(view):
        return False

    title = d.find(
        view, LibraryControl.ISOLATED.value if group == "mine" else LibraryControl.PREMIUM.value
    )
    upgrade = d.find(view, LibraryControl.PREMIUM_BUTTON.value)

    return bool(
        visible(title)
        and visible(upgrade)
        and title.CurrentControlType == d.lib.UIA_TextControlTypeId
        and upgrade.CurrentControlType == d.lib.UIA_ButtonControlTypeId
    )


class Library:
    """Reacquire group, filter, ordinal and row evidence after each transition."""

    def __init__(self, desk: Desktop) -> None:
        """Cache only structural and label fields inside the target list."""
        self.desk = desk
        self.cache = desk.uia.CreateCacheRequest()
        self.cache.TreeScope = desk.lib.TreeScope_Subtree
        self.cache.TreeFilter = desk.uia.ControlViewCondition

        for name in (
            "Name",
            "AutomationId",
            "ControlType",
            "PositionInSet",
            "SizeOfSet",
            "RuntimeId",
        ):
            self.cache.AddProperty(getattr(desk.lib, f"UIA_{name}PropertyId"))

        self.templates = False
        self.group: Group = "mine"
        self.query = ""

    def scope(self) -> Any:
        """Reject group changes and blocked libraries."""
        d = self.desk
        root = d.root()
        tab = d.required(root, _GROUPS[self.templates, self.group][0])

        if not d.selected(tab):
            raise Blocked("CONTEXT_CHANGED")

        if self.group == "shared" and premium_required(d, tab):
            raise Blocked("PREMIUM_REQUIRED")

        return tab

    def field(self, root: Any) -> Any:
        """Use only the library-specific search field."""
        key = LibraryControl.TEMPLATE_SEARCH if self.templates else LibraryControl.FLOW_SEARCH
        node = self.desk.required(root, key)

        if not node.CurrentIsEnabled:
            raise Blocked("LOADING")

        value = self.desk.pattern(node, "Value")

        if not value:
            raise Blocked("UNAVAILABLE")

        return value

    def select(self, templates: bool, group: Group, query: str) -> bool:
        """Navigate internally and initiate a new search generation when necessary."""
        d = self.desk
        self.templates = templates
        self.group = group
        self.query = query

        # ready() already checked the active page. Revalidate the group and
        # search field below, including on repeated reads during confirmation.
        if templates and d.page != "templates":
            d.navigate("templates")

        elif not templates and d.page != "flows":
            d.navigate("flows")

        key = _GROUPS[templates, group][0]
        node = d.required(d.root(), key)
        changed = not d.selected(node)

        if changed:
            d.dispatch(node, "SelectionItem")
            d.wait(lambda: True if d.selected(d.required(d.root(), key)) else None)

        tab = self.scope()

        if not templates and group == "mine" and premium_required(d, tab, group):
            raise Blocked("PREMIUM_REQUIRED")

        verify_membership = False

        def ready() -> Any:
            nonlocal verify_membership
            root = d.root()
            button = d.find(root, Shell.REFRESH)

            if button and not button.CurrentIsEnabled:
                grid = d.find(tab, _GROUPS[templates, group][1])

                if templates or not grid or not grid.CurrentIsEnabled or not visible(grid):
                    return None

                # Refresh also remains disabled throughout a Console execution.
                if not any(
                    d.find(grid, key) for key in (LibraryControl.PAUSE, LibraryControl.RESUME)
                ):
                    return None

                verify_membership = True

            return self.field(root)

        value = d.wait(ready)

        if value.CurrentValue != query:
            value.SetValue(query)
            changed = True

        return changed or verify_membership

    def grid(self) -> Any:
        """Reject filter drift before using materialized rows."""
        d = self.desk
        tab = self.scope()

        assert d.context

        if self.field(d.uia.ElementFromHandle(d.context.hwnd)).CurrentValue != self.query:
            raise Blocked("CONTEXT_CHANGED")

        return d.find(tab, _GROUPS[self.templates, self.group][1])

    def _row(self, node: Any) -> Row | None:
        names = []
        stamp = []
        state: State = "unknown"
        active: set[str] = set()

        for child in _walk(node):
            aid = child.CachedAutomationId
            text = child.CachedName

            if aid == LibraryControl.NAME:
                names.append(text)

            elif aid == LibraryControl.STATUS:
                state = state_index().get(text, "unknown")
                language = state_languages().get(text)

                if language:
                    if self.desk.language and self.desk.language != language:
                        self.desk.language_conflict = True

                    self.desk.language = language

            elif aid in (LibraryControl.PAUSE, LibraryControl.RESUME):
                active.add(aid)

            elif (
                self.templates
                and not aid
                and child.CachedControlType == self.desk.lib.UIA_TextControlTypeId
                and text
            ):
                stamp.append(text)

        if len(names) != 1 or not names[0]:
            return None

        if state == "editing" and len(active) == 1:
            state = "running" if LibraryControl.PAUSE in active else "paused"

        # Relative timestamps change while the same item remains materialized.
        identity = (
            stamp
            if self.templates
            else node.GetCachedPropertyValue(self.desk.lib.UIA_RuntimeIdPropertyId)
        )

        if not self.templates and not identity:
            return None

        digest = sha256(repr((names[0], self.group, identity)).encode()).hexdigest()

        return Row(name=names[0], group=self.group, state=state, stamp=digest)

    def _page(self, grid: Any) -> tuple[dict[int, tuple[Row, Any]], int | None]:
        d = self.desk
        kind = (
            d.lib.UIA_ListItemControlTypeId if self.templates else d.lib.UIA_DataItemControlTypeId
        )
        snapshot = grid.BuildUpdatedCache(self.cache)
        found: dict[int, tuple[Row, Any]] = {}
        sizes: set[int | None] = set()

        for node in _walk(snapshot):
            if node.CachedControlType != kind:
                continue

            index = node.GetCachedPropertyValue(d.lib.UIA_PositionInSetPropertyId)
            size = node.GetCachedPropertyValue(d.lib.UIA_SizeOfSetPropertyId)
            row = self._row(node)

            if not row or not isinstance(index, int) or index <= 0 or index in found:
                sizes.add(None)
                continue

            sizes.add(size)
            found[index] = (row, node)

        count = next(iter(sizes)) if len(sizes) == 1 else None

        if not isinstance(count, int) or count < max(found, default=1):
            count = None

        return found, count

    def _scroll(self, grid: Any) -> Any:
        control = self.desk.pattern(grid, "Scroll")

        if not control and self.templates:
            viewer = self.desk.find(self.scope(), LibraryControl.SCROLLER)
            control = self.desk.pattern(viewer, "Scroll") if viewer else None

        return control

    def _collect(self, target: Row | None = None) -> tuple[View, Any]:
        d = self.desk
        found: dict[int, Row] = {}
        total = None
        moved = False
        previous = None

        for _ in range(_PAGE_LIMIT):
            grid = self.grid()

            if not grid:
                if found or previous is not None:
                    return View([found[i] for i in sorted(found)], False), None

                tab = self.scope()
                key = LibraryControl.NO_TEMPLATES if self.templates else LibraryControl.NO_FLOWS
                marker = d.find(tab, key)
                empty = visible(marker)

                if not empty:
                    placeholder = d.find(tab, LibraryControl.EMPTY)
                    text_key = "empty_templates" if self.templates else "empty_flows"
                    empty = visible(placeholder) and placeholder.CurrentName in labels(text_key)

                    # The Store Templates tab reuses the flow search empty view.
                    if self.templates and not empty and visible(placeholder):
                        message = d.find(placeholder, LibraryControl.NO_FLOWS.value)
                        empty = (
                            visible(message)
                            and message.CurrentControlType == d.lib.UIA_TextControlTypeId
                        )

                    elif self.templates and not empty and self.group == "mine":
                        message = d.find(tab, LibraryControl.EMPTY_TEMPLATES)
                        empty = visible(message) and message.CurrentName in labels(
                            "empty_owned_templates"
                        )

                # Confirm the same group and filter still lack a materialized grid.
                return View([], empty and not self.grid()), None

            page, count = self._page(grid)

            if total is not None and total != count:
                raise Blocked("CONTEXT_CHANGED")

            total = count

            for pos, (row, node) in page.items():
                if pos in found and found[pos] != row:
                    raise Blocked("CONTEXT_CHANGED")

                found[pos] = row

                if target and row == target and not node.CurrentIsOffscreen:
                    return View([row], False), node

            if previous == list(page) or (not target and total and len(found) == total):
                break

            previous = list(page)
            scroll = self._scroll(grid)

            if not scroll or not scroll.CurrentVerticallyScrollable or monotonic() >= d.deadline:
                break

            percent = scroll.CurrentVerticalScrollPercent
            step = scroll.CurrentVerticalViewSize

            if not moved and percent > 0:
                to = 0.0

            elif percent >= _END_PERCENT or step <= 0:
                break

            else:
                to = (
                    min(_END_PERCENT, percent + step * _END_PERCENT / (_END_PERCENT - step))
                    if step < _END_PERCENT
                    else _END_PERCENT
                )

            scroll.SetScrollPercent(NO_SCROLL_PERCENT, to)
            moved = True
            sleep(_SCROLL_POLL_S)

        return View([found[i] for i in sorted(found)], bool(total and len(found) == total)), None

    def read(self, templates: bool, group: Group, query: str = "") -> View:
        """Confirm filter readback and repeated membership after a search change."""
        changed = self.select(templates, group, query)
        started = monotonic()
        previous = None

        while True:
            view, _ = self._collect()
            matched = [r for r in view.rows if query.casefold() in r.name.casefold()]

            if view.rows and not view.complete and len(matched) == len(view.rows):
                return view

            if len(matched) == len(view.rows) and (
                not changed or (previous == view and monotonic() - started >= _FILTER_SETTLE_S)
            ):
                return view

            if monotonic() >= self.desk.deadline:
                return View([], False)

            previous = view
            sleep(_FILTER_POLL_S)

    def started(self, row: Row) -> Row | None:
        """Sample the selected item before a slower walk of the filtered inventory."""
        d = self.desk
        grid = self.grid()

        if not grid or not (selection := d.pattern(grid, "Selection")):
            return None

        items = selection.GetCurrentSelection()

        if items.Length != 1:
            return None

        item = items.GetElement(0)
        current = self._row(item.BuildUpdatedCache(self.cache))

        if current and current.name == row.name and current.state == "running" and d.selected(item):
            return current

        return None

    def current(self, row: Row) -> Row:
        """Observe status in the verified filter without navigating during dispatch."""
        view, _ = self._collect()

        return resolve(view, row.name)

    def locate(self, target: Row) -> Any:
        """Require the same materialized row immediately before a command."""
        _, node = self._collect(target)

        if not node:
            raise Blocked("NOT_MATERIALIZED")

        return node
