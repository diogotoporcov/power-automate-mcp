"""Observe Designer search, native variable usages and diagnostic panels."""

import re
from collections import Counter
from collections.abc import Callable
from contextlib import suppress
from enum import StrEnum
from time import monotonic, sleep
from typing import Any, Final

from .. import deadlines
from ..designer import WORKSPACE as LABEL
from ..designer import Control as C
from ..designer import DesignerControl, designers
from ..environment import Language
from ..explore import Errors, Group, Hit, Result, Search, Variable, Variables
from .canvas import Canvas
from .navigation import NativeSurface
from .reading import Inactive
from .runtime import Runtime
from .uia import POPUP_CLASS, child_windows, elements

_PANEL_DEPTH: Final[int] = 12
_PAGE_BYTES: Final[int] = 1024 * 1024
_WAIT_S: Final[float] = 1.4
_POLL_S: Final[float] = 0.06
_CLEAR_DEBOUNCE_S: Final[float] = 0.32
_MESSAGE_TIMEOUT_MS: Final[int] = 400
_GROUPS: Final[dict[Group, tuple[C, C]]] = {
    "input": (C.INPUT_ARGUMENTS_EXPANDER, C.LOCAL_INPUT_ARGUMENTS_EXPANDER),
    "output": (C.OUTPUT_ARGUMENTS_EXPANDER, C.LOCAL_OUTPUT_ARGUMENTS_EXPANDER),
    "flow": (C.FLOW_VARIABLES_EXPANDER, C.LOCAL_VARIABLES_EXPANDER),
}


class Refused(Exception):
    """Carry only a fixed diagnostic."""


def require(test: object, reason: str = "VIEW_CHANGED") -> None:
    """Fail closed on contradictory native evidence."""
    if not test:
        raise Refused(reason)


def dispatch(action: Callable[[], object]) -> None:
    """Dispatch once. Only independent observation establishes acceptance."""
    with suppress(Exception):
        action()


def wait(
    probe: Callable[[], Any], reason: str = "UNCONFIRMED", *, timeout_s: float = _WAIT_S
) -> Any:
    """Bound readback after a potentially accepted command."""
    deadline = monotonic() + timeout_s

    while monotonic() < deadline:
        value = probe()

        if value:
            return value

        sleep(_POLL_S)

    raise Refused(reason)


def inventory(rows: list[Hit | Variable], complete: bool) -> Result:
    """Do not infer a total from a materialized subset."""
    return Result(
        status="listed" if complete else "partial",
        items=rows,
        complete=complete,
        total=len(rows) if complete else None,
        returned=len(rows),
    )


class Panels(Canvas):
    """Share a live identity guard with canvas operations in this worker."""

    environment: str | None = None
    preference: str | None = None
    language: Language = Language()

    def _action_total(self, root: Any) -> int | None:
        """Keep the language of exact visible counters local to the current job."""
        from .windows import _read_counts

        bar = self.one(C.STATUS_BAR, root)
        labels = [
            x.CurrentName or ""
            for x in elements(bar, self.lib.TreeScope_Descendants, self.uia.CreateTrueCondition())
            if not x.CurrentIsOffscreen
        ]
        (_, count, _), observation = _read_counts(labels)
        # Repeated reads in one compound command cannot clear a conflict.
        if not self.language.conflict:
            self.language = self.language.update(
                observation.observed, conflict=observation.conflict
            )

        return count

    def _observe_language(self) -> None:
        """Read counters once if the binding has no evidence for a textual operation."""
        if not self.language.observed and not self.language.conflict:
            self._action_total(self.root())

    def _localized(self, key: str) -> str:
        """Resolve in memory without trusting a preference as evidence."""
        language = self.language.observed

        if self.language.conflict or not language or self.preference not in (None, language):
            raise Refused("POSITION_UNAVAILABLE")

        pack = designers().get(language)

        if not pack or key not in pack.workspace:
            raise Refused("CONTROL_UNAVAILABLE")

        return pack.workspace[key]

    def _line_pattern(self) -> re.Pattern[str]:
        self._localized("line")
        pattern = designers()[self.language.observed or ""].line

        if pattern is None:
            raise Refused("CONTROL_UNAVAILABLE")

        return pattern

    def verify_environment(self) -> None:
        """Recheck the window context immediately before a draft effect."""
        from .windows import _environment_name

        require(
            _environment_name(self.uia, self.lib, self.front()) == self.environment, "VIEW_CHANGED"
        )

    def _root(self) -> Any:
        root = self.root()

        for window in child_windows(self.uia, self.lib, root):
            children = elements(window, self.lib.TreeScope_Children, self.uia.CreateTrueCondition())
            require(
                window.CurrentClassName == POPUP_CLASS
                and len(children) == 1
                and children[0].CurrentClassName == "ToolTip",
                "DESIGNER_BLOCKED",
            )

        return root

    def front(self) -> Any:
        """Reject loss of foreground and unexpected execution transitions."""
        root = self.root()
        require(
            self.gui.GetForegroundWindow() == self.hwnd and not self.window.minimized(),
            "FOCUS_CHANGED",
        )
        self.idle(root)

        return root

    def idle(self, root: Any) -> str:
        """Accept only a unique visible idle marker on the current status bar."""
        bar = self.one(C.STATUS_BAR, root)
        markers = [
            marker
            for node in self.find(bar, "ClassName", "TextBlock")
            if not node.CurrentIsOffscreen
            and (marker := node.CurrentAutomationId or "").startswith("Flow_status_")
        ]
        require(
            markers in ([C.FLOW_STATUS_READY], [C.FLOW_STATUS_ERRORS], [C.RUNTIME_ERROR]),
            "NOT_READY",
        )

        return str(markers[0])

    def find(self, parent: Any, prop: str, value: str | int, *, direct: bool = False) -> list[Any]:
        """Find descendants under the current verified process."""
        condition = self.uia.CreatePropertyCondition(
            getattr(self.lib, f"UIA_{prop}PropertyId"), value
        )
        nodes = elements(
            parent,
            self.lib.TreeScope_Children if direct else self.lib.TreeScope_Descendants,
            condition,
        )
        require(all(x.CurrentProcessId == self.pid for x in nodes))

        return nodes

    def by_id(self, key: StrEnum, parent: Any = None) -> list[Any]:
        """Locate a native identifier without interpreting display text."""
        if parent is None or parent.CurrentAutomationId == DesignerControl.MAIN_WINDOW:
            root = parent or self.root()
            views = self.find(root, "ClassName", "JobDesignerView", direct=True)
            require(len(views) == 1)
            view = views[0]

            if key in {C.FLOW_STATUS_READY, C.FLOW_STATUS_ERRORS, C.RUNTIME_ERROR, C.STATUS_BAR}:
                bars = self.find(view, "AutomationId", C.STATUS_BAR.value, direct=True)
                require(len(bars) == 1)

                if key == C.STATUS_BAR:
                    return bars

                parent = bars[0]

            elif key in {C.SEARCH_TOOLBAR_TEXT_BOX}:
                return self.find(view, "AutomationId", key.value, direct=True)

            elif key in {
                C.FIND_RESULTS_DATA_GRID,
                C.RESULTS_TITLE_TEXT_FIND_USAGE,
                C.RESULTS_KEYWORD_TEXT_FIND_USAGE,
                C.GLOBAL_VARIABLE_TITLE_TEXT_FIND_USAGE,
                C.GLOBAL_VARIABLE_EDITABLE_TEXT_FIND_USAGE,
                C.SIDE_PANEL_FIND_RESULTS_COUNT,
                C.ERRORS_PANEL_CLOSE_BUTTON,
            }:
                panels = [
                    x
                    for x in self.find(view, "ClassName", "SidePanel", direct=True)
                    if not x.CurrentAutomationId
                ]
                return [x for p in panels for x in self.find(p, "AutomationId", key.value)]

            elif key in {
                C.VARIABLES_SIDE_PANEL_ITEM,
                C.VARIABLES_PANEL_SEARCH_VARIABLES_SEARCH_BOX,
                C.VARIABLES_PANEL_FILTER_BUTTON,
                C.GLOBAL_TAB,
                C.LOCAL_TAB,
            } or key.value.endswith("Expander"):
                panels = self.find(view, "AutomationId", C.RIGHT_PANEL.value, direct=True)
                require(len(panels) == 1)
                parent = panels[0]

            else:
                parent = root

        return self.find(parent, "AutomationId", key.value)

    def one(self, key: StrEnum, parent: Any = None) -> Any:
        """Require exactly one control."""

        def locate() -> Any:
            matches = self.by_id(key, parent)
            require(len(matches) == 1, "CONTROL_UNAVAILABLE")

            return matches[0]

        if isinstance(self.uia, Runtime) and (
            parent is None or parent.CurrentAutomationId == DesignerControl.MAIN_WINDOW
        ):
            return self.uia.control(parent or self.root(), key.value, locate)

        return locate()

    def prepare_key(self, key: int) -> Callable[[], None]:
        """Resolve the provider and both argument lists before authorizing a key."""
        con = self.window.con
        send = self.gui.SendMessageTimeout
        require(callable(send), "COMMAND_UNAVAILABLE")
        down = (self.hwnd, con.WM_KEYDOWN, key, 0, con.SMTO_ABORTIFHUNG, _MESSAGE_TIMEOUT_MS)
        up = (self.hwnd, con.WM_KEYUP, key, 0, con.SMTO_ABORTIFHUNG, _MESSAGE_TIMEOUT_MS)

        def press() -> None:
            try:
                send(*down)

            finally:
                send(*up)

        return press

    def key_message(self, key: int) -> None:
        """Send a key pair only to the verified window."""
        press = self.prepare_key(key)
        require(self.gui.GetForegroundWindow() == self.hwnd, "FOCUS_CHANGED")
        press()

    def switch(self, name: str) -> None:
        """Resolve closed tabs with the existing navigator, then verify the logical name."""
        self.front()
        self.name = name
        self.key = None

        try:
            self._locate()

        except Inactive:
            result = NativeSurface(self.uia, self.lib, self.root, self.hwnd, self.pid).run(name)
            require(result.status in ("selected", "already_selected"), "SUBFLOW_UNCONFIRMED")
            self._locate()

        self.front()

    def menu(self, label: str, command: str) -> Any:
        """Open one top-level menu and find its localized child."""

        def parent() -> Any:
            nodes = [
                x
                for x in self.find(self.front(), "ClassName", "MenuItem")
                if x.CurrentName == label
            ]
            require(len(nodes) == 1, "PANEL_UNAVAILABLE")

            return nodes[0]

        exp = self._pattern(parent(), "ExpandCollapse")
        require(exp.CurrentExpandCollapseState == self.lib.ExpandCollapseState_Collapsed)
        dispatch(exp.Expand)

        def child() -> Any:
            rows = [
                x for x in self.find(parent(), "ClassName", "MenuItem") if x.CurrentName == command
            ]
            return rows[0] if len(rows) == 1 else None

        try:
            item = wait(child, "PANEL_UNAVAILABLE")
            require(item.CurrentIsEnabled, "COMMAND_DISABLED")

            return item

        except Exception:
            with suppress(Exception):
                self._pattern(parent(), "ExpandCollapse").Collapse()

            raise

    def _clear_results(self, grid: Any, name: str) -> None:
        panel = self.uia.RawViewWalker.GetParentElement(grid)
        tab = None

        for _ in range(_PANEL_DEPTH):
            if panel.CurrentClassName == "SidePanel":
                break

            if panel.CurrentClassName == "SidePanelItem":
                require(
                    tab is None
                    and panel.CurrentProcessId == self.pid
                    and panel.CurrentAutomationId == C.FIND_RESULTS_TAB
                    and not panel.CurrentIsOffscreen,
                    "RESULTS_CHANGED",
                )
                tab = panel

            panel = self.uia.RawViewWalker.GetParentElement(panel)

        require(
            panel and panel.CurrentClassName == "SidePanel" and panel.CurrentProcessId == self.pid
        )
        button = C.FIND_RESULTS_CLOSE if tab is not None else C.ERRORS_PANEL_CLOSE_BUTTON
        controls = self.find(
            tab if tab is not None else panel, "AutomationId", button.value, direct=True
        )
        require(len(controls) == 1, "RESULTS_UNCONFIRMED")
        close = controls[0]

        self.front()
        current = self._heading(name, True)
        require(
            current
            and self.uia.CompareElements(grid, current[0])
            and close.CurrentProcessId == self.pid
            and close.CurrentIsEnabled
            and not close.CurrentIsOffscreen,
            "RESULTS_CHANGED",
        )
        dispatch(self._pattern(close, "Invoke").Invoke)

        def dismissed() -> bool:
            return self._heading(name, True) is None

        wait(dismissed)

    lookup: Hit | None = None
    offset = 0
    page = ""
    limit = 0

    def search_root(self) -> Any:
        """Guard a targeted ValuePattern call independently of foreground ownership."""
        root = self._root()
        require(not self.window.minimized(), "NOT_READY")
        self.idle(root)

        return root

    usage_heading: tuple[C, C, str] | None = None

    _usage_path: tuple[Any, ...] = ()
    _unused: tuple[str, tuple[Any, ...], tuple[int, ...]] | None = None

    def _heading(self, query: str, usage: bool, *, root: Any = None) -> tuple[Any, int] | None:
        """Check the direct heading and counter without traversing result rows."""
        title = (
            C.GLOBAL_VARIABLE_TITLE_TEXT_FIND_USAGE if usage else C.RESULTS_TITLE_TEXT_FIND_USAGE
        )
        keyword = (
            C.GLOBAL_VARIABLE_EDITABLE_TEXT_FIND_USAGE
            if usage
            else C.RESULTS_KEYWORD_TEXT_FIND_USAGE
        )
        self._observe_language()
        heading = LABEL["usage"] if usage else self._localized("find")

        if usage and self.usage_heading:
            title, keyword, heading = self.usage_heading

        subflow = usage and self.usage_heading == (
            C.FUNCTION_TITLE,
            C.FUNCTION_KEY,
            LABEL["function_usage"],
        )
        if root is None:
            root = self.search_root()

        (view,) = self.find(root, "ClassName", "JobDesignerView", direct=True)
        match: tuple[Any, int] | None = None

        for panel in self.find(view, "ClassName", "SidePanel", direct=True):
            if panel.CurrentAutomationId or panel.CurrentIsOffscreen:
                continue

            tabs = self.find(panel, "AutomationId", C.FIND_RESULTS_TAB.value, direct=True)
            scope = panel

            if tabs:
                # Only subflows have verified management evidence on the tabbed surface.
                if usage and self.usage_heading and not subflow:
                    continue

                if len(tabs) != 1:
                    return None

                scope = tabs[0]

                if scope.CurrentIsOffscreen:
                    continue

                if scope.CurrentClassName != "SidePanelItem":
                    return None

            labels = self.find(scope, "ClassName", "TextBlock", direct=True)
            texts = [(x.CurrentAutomationId, x.CurrentName) for x in labels]
            identifiers = Counter(key for key, _ in texts)

            if usage and heading == LABEL["element_usage"]:
                # Element headings identify the title and target by text, not subflow IDs.
                names = [name for key, name in texts if key != C.SIDE_PANEL_FIND_RESULTS_COUNT]

                if heading not in names or query not in names:
                    continue

                if (
                    heading == query
                    or names.count(heading) != 1
                    or names.count(query) != 1
                    or any(identifiers[key] != 1 for key, name in texts if name in (heading, query))
                ):
                    return None

            elif (title, heading) not in texts or (keyword, query) not in texts:
                continue

            elif len(identifiers) != len(labels):
                return None

            if match is not None or identifiers[C.SIDE_PANEL_FIND_RESULTS_COUNT] != 1:
                return None

            count = next(name for key, name in texts if key == C.SIDE_PANEL_FIND_RESULTS_COUNT)
            views = self.find(scope, "ClassName", "FindResultsPanelView", direct=True)

            if not count or len(views) != 1:
                return None

            grids = self.find(views[0], "AutomationId", C.FIND_RESULTS_DATA_GRID.value, direct=True)

            if len(grids) != 1 or grids[0].CurrentIsOffscreen:
                return None

            pattern = self._pattern(grids[0], "Grid")

            if not pattern:
                return None

            total = pattern.CurrentRowCount

            if count.isdecimal():
                if int(count) != total:
                    return None

            elif tabs and total >= 0:
                unit = self._localized("result" if total == 1 else "results")

                if count != f"{total} {unit}":
                    return None

            else:
                return None

            if tabs and subflow and total == 0:
                empty = self.find(views[0], "AutomationId", C.FIND_RESULTS_EMPTY.value, direct=True)

                if (
                    len(empty) != 1
                    or empty[0].CurrentClassName != "TextBlock"
                    or empty[0].CurrentIsOffscreen
                ):
                    return None

            if usage and self.usage_heading:
                self._usage_path = (view, panel, scope, views[0], grids[0])

            match = grids[0], total

        return match

    def search(self, r: Search) -> Result:
        """Replace text directly or observe the already presented query afresh."""
        box = self.one(C.SEARCH_TOOLBAR_TEXT_BOX, self.search_root())
        value = self._pattern(box, "Value")
        same = value.CurrentValue == r.query
        presented = same and self._heading(r.query, False) is not None

        if not presented:
            require(not self.offset, "STALE_CURSOR")

            if same:
                # Identical input alone does not reopen a dismissed result panel.
                dispatch(lambda: value.SetValue(""))
                # The edit reports empty before the provider discards the old query.
                sleep(_CLEAR_DEBOUNCE_S)
                self.search_root()
                require(not value.CurrentValue)

            dispatch(lambda: value.SetValue(r.query))
            require(value.CurrentValue == r.query)

        result = self._results(r.query, False)
        require(
            self._pattern(self.one(C.SEARCH_TOOLBAR_TEXT_BOX), "Value").CurrentValue == r.query,
            "RESULTS_CHANGED",
        )
        return result

    def _texts(self, row: Any) -> list[tuple[str, str]]:
        condition = self.uia.CreatePropertyCondition(self.lib.UIA_ClassNamePropertyId, "TextBlock")
        fields = row.FindAllBuildCache(
            self.lib.TreeScope_Descendants,
            condition,
            self.uia.properties("Name", "AutomationId", "ProcessId"),
        )
        nodes = [fields.GetElement(i) for i in range(fields.Length)]
        require(all(x.CachedProcessId == self.pid for x in nodes))
        return [(x.CachedAutomationId, x.CachedName) for x in nodes]

    def _empty_grid(self, grid: Any) -> bool:
        # Recycled offscreen containers alone do not represent visible results.
        rows = self.find(grid, "ClassName", "DataGridRow")
        return (
            all(row.CurrentIsOffscreen for row in rows)
            and self._pattern(grid, "Grid").CurrentRowCount == 0
        )

    def _same_usage(self, path: tuple[Any, ...]) -> bool:
        return bool(path) and all(
            self.uia.CompareElements(old, current)
            for old, current in zip(path, self._usage_path, strict=True)
        )

    def recheck_usage(self, *, modal: bool = False) -> None:
        """Read the original query in place without disturbing its menu or prompt."""
        evidence = self._unused
        if evidence is None:
            raise Refused("RESULTS_UNCONFIRMED")

        query, path, identity = evidence

        if modal:
            root = self.uia.ElementFromHandle(self.hwnd)
            require(root.CurrentProcessId == self.pid, "VIEW_CHANGED")
            self.idle(root)

        else:
            root = self.front()

        current = self._heading(query, True, root=root)
        require(
            current
            and current[1] == 0
            and self._same_usage(path)
            and tuple(current[0].GetRuntimeId()) == identity
            and self._empty_grid(current[0]),
            "RESULTS_CHANGED",
        )

    def _results(self, query: str, usage: bool) -> Result:
        """Read rows once and bracket them with independent collection checks."""
        managed = usage and self.usage_heading is not None
        self._unused = None

        def coherent() -> tuple[Any, int] | None:
            current = self._heading(query, usage)

            if managed and current and current[1] == 0 and not self._empty_grid(current[0]):
                return None

            return current

        grid, total = wait(coherent, "RESULTS_UNCONFIRMED")
        path = self._usage_path
        pattern = self._pattern(grid, "Grid")
        identity = tuple(grid.GetRuntimeId())
        saved: tuple[str, tuple[int, ...], Result] | None = self.uia.pages.get(self.hwnd)
        first, last = 1, total

        if self.lookup:
            first = last = self.lookup.order
            require(last <= total, "STALE_REFERENCE")

        elif self.offset and saved:
            require(
                saved[:2] == (self.page, identity) and saved[2].total == total,
                "STALE_CURSOR",
            )
            first, last = self.offset + 1, min(total, self.offset + self.limit)
            require(first <= last, "STALE_CURSOR")

        records: dict[int, Hit] = {}
        missing = first
        attempted = 0

        while missing <= last:
            window_start = total + 1

            for row in self.find(grid, "ClassName", "DataGridRow"):
                order = self._property(row, "PositionInSet")
                require(type(order) is int and 1 <= order <= total, "LOADING")

                window_start = min(window_start, order)

                if not first <= order <= last:
                    continue

                texts = self._texts(row)
                if len(texts) < 3 or texts[2][0] != C.FIND_RESULTS_CONSTRUCT_TEXT_BLOCK:
                    require(order not in records, "RESULTS_CHANGED")
                    continue

                match = self._line_pattern().fullmatch(texts[1][1])
                hit = Hit(
                    order=order,
                    source="usage" if usage else "text",
                    subflow=texts[0][1] or None,
                    position=int(match[1]) if match else None,
                    label=texts[2][1],
                )

                # Materialization can expose the same ordinal with different evidence.
                require(order not in records or records[order] == hit, "RESULTS_CHANGED")
                records[order] = hit

            while missing in records:
                missing += 1

            if missing > last or attempted == missing:
                break

            # Some providers place the requested cell near the bottom of the viewport.
            # Keep one overlapping row on a stable projection. If it jumps past a gap,
            # request that exact gap on the next iteration.
            advance = max(0, attempted - window_start - 1) if attempted < missing else 0
            attempted = min(last, missing + advance)
            require(pattern.CurrentRowCount == total, "RESULTS_CHANGED")

            try:
                cell = pattern.GetItem(attempted - 1, 0)

            except Exception:
                break

            require(
                cell and self._pattern(cell, "GridItem").CurrentRow == attempted - 1,
                "RESULTS_CHANGED",
            )

        after = coherent()
        require(
            after
            and after[1] == total
            and self.uia.CompareElements(grid, after[0])
            and tuple(after[0].GetRuntimeId()) == identity,
            "RESULTS_CHANGED",
        )
        if managed and total == 0:
            require(self._same_usage(path), "RESULTS_CHANGED")
            self._unused = query, path, identity

        rows: list[Hit | Variable] = [records[k] for k in sorted(records)]

        if self.offset and saved:
            require(rows == saved[2].items[first - 1 : last], "STALE_CURSOR")
            return saved[2]

        result = inventory(rows, len(rows) == total).model_copy(update={"total": total})

        if not self.lookup:
            self.uia.pages.pop(self.hwnd, None)

            if (
                result.complete
                and total > self.limit
                and len(result.model_dump_json().encode()) <= _PAGE_BYTES
            ):
                self.uia.pages[self.hwnd] = (self.page, identity, result)

        return result

    def _variables_tab(self, r: Variables) -> C:
        if r.subflow:
            self.switch(r.subflow)

        panel = self._pattern(self.one(C.VARIABLES_SIDE_PANEL_ITEM, self.front()), "ExpandCollapse")

        if panel.CurrentExpandCollapseState == self.lib.ExpandCollapseState_Collapsed:
            dispatch(panel.Expand)

        tab = C.LOCAL_TAB if r.subflow else C.GLOBAL_TAB
        wait(lambda: self.by_id(tab, self.front()), "PANEL_UNAVAILABLE")
        node = self.one(tab)
        require(node.CurrentIsEnabled, "SCOPE_UNAVAILABLE")
        selection = self._pattern(node, "SelectionItem")

        if not selection.CurrentIsSelected:
            dispatch(selection.Select)

        wait(lambda: self._pattern(self.one(tab, self.front()), "SelectionItem").CurrentIsSelected)

        return tab

    def _materialize_global(self, tab: Any) -> None:
        """Recover an expanded global tab with neither groups nor an empty marker."""
        if self.by_id(C.GLOBAL_EMPTY, tab) or any(
            self.by_id(keys[0], tab) for keys in _GROUPS.values()
        ):
            return

        if self.by_id(C.VARIABLES_LIST_ITEM, tab):
            return

        owner = self.one(C.VARIABLES_SIDE_PANEL_ITEM, self.front())
        panel = self._pattern(owner, "ExpandCollapse")
        require(panel.CurrentExpandCollapseState == self.lib.ExpandCollapseState_Expanded)
        require(self.uia.CompareElements(tab, self.one(C.GLOBAL_TAB)))
        require(self._pattern(tab, "SelectionItem").CurrentIsSelected)
        require(not deadlines.expired(), "PANEL_UNAVAILABLE")

        dispatch(panel.Collapse)
        wait(lambda: panel.CurrentExpandCollapseState == self.lib.ExpandCollapseState_Collapsed)

        current = self.one(C.VARIABLES_SIDE_PANEL_ITEM, self.front())
        require(self.uia.CompareElements(owner, current))
        fresh = self._pattern(current, "ExpandCollapse")
        require(fresh.CurrentExpandCollapseState == self.lib.ExpandCollapseState_Collapsed)

        # Restore the original open panel even if the admission budget ran out.
        dispatch(fresh.Expand)

        def ready() -> bool:
            tabs = self.by_id(C.GLOBAL_TAB, self.front())

            if not tabs:
                return False

            (visible,) = tabs
            require(self._pattern(visible, "SelectionItem").CurrentIsSelected)

            return bool(
                self.by_id(C.GLOBAL_EMPTY, visible)
                or self.by_id(C.FLOW_VARIABLES_EXPANDER, visible)
            )

        wait(ready, "PANEL_UNAVAILABLE")
        require(self._unfiltered(), "PANEL_UNAVAILABLE")

    def _unfiltered(self) -> bool:
        self._observe_language()
        query = self._pattern(self.one(C.VARIABLES_PANEL_SEARCH_VARIABLES_SEARCH_BOX), "Value")
        filters = self.one(C.VARIABLES_PANEL_FILTER_BUTTON)

        return not query.CurrentValue and filters.CurrentHelpText == self._localized("filters")

    def _variable_nodes(self, container: Any, count: int) -> list[Any]:
        nodes = self.by_id(C.VARIABLES_LIST_ITEM, container)

        if len(nodes) >= count:
            return nodes

        lists = self.find(container, "ClassName", "ListBox")

        if len(lists) != 1:
            return nodes

        provider = self._pattern(lists[0], "ItemContainer")

        if not provider:
            return nodes

        items = []
        current = None
        seen = set()

        for _ in range(count):
            current = provider.FindItemByProperty(current, 0, self.variant())

            if not current:
                break

            identity = tuple(current.GetRuntimeId())
            require(identity not in seen, "VARIABLES_CHANGED")
            seen.add(identity)
            items.append(current)

        return items

    def _variable_name(self, node: Any) -> str:
        virtual = self._pattern(node, "VirtualizedItem")

        if virtual:
            self.front()
            dispatch(virtual.Realize)
            wait(lambda: not self._pattern(node, "VirtualizedItem"), "VARIABLE_UNAVAILABLE")

        require(
            node.CurrentProcessId == self.pid and node.CurrentAutomationId == C.VARIABLES_LIST_ITEM
        )
        name = self.one(C.VARIABLE_TEXT_BLOCK, node).CurrentName
        require(isinstance(name, str) and name, "VARIABLE_UNAVAILABLE")

        return str(name)

    def variables(self, r: Variables, target: Variable | None = None) -> Result:
        """Inspect group counters and name controls without consulting variable values."""
        tab = self._variables_tab(r)
        complete = self._unfiltered()
        rows: list[Hit | Variable] = []
        matching = []
        self.variable_peers: list[list[int]] = []

        if tab == C.GLOBAL_TAB and complete:
            self._materialize_global(self.one(tab))

        selected = self.one(tab)
        empty = self.by_id(C.GLOBAL_EMPTY if tab == C.GLOBAL_TAB else C.LOCAL_EMPTY, selected)

        if len(empty) == 1 and not empty[0].CurrentIsOffscreen:
            require(not target, "STALE_REFERENCE")
            require(
                not self.by_id(C.VARIABLES_LIST_ITEM, selected)
                and self._pattern(selected, "SelectionItem").CurrentIsSelected
            )

            if r.subflow:
                self._locate()

            return inventory([], complete and self._unfiltered())

        for group, ids in _GROUPS.items():
            if r.group and group != r.group:
                continue

            key = ids[int(bool(r.subflow))]
            container = self.one(key, self.one(tab))
            counter = key.value + "CountTextBlock"
            counts = self.find(container, "AutomationId", counter)
            require(len(counts) == 1 and counts[0].CurrentName.isdecimal(), "GROUP_UNAVAILABLE")
            count = int(counts[0].CurrentName)
            exp = self._pattern(container, "ExpandCollapse")

            if count and exp.CurrentExpandCollapseState == self.lib.ExpandCollapseState_Collapsed:
                self.front()
                dispatch(exp.Expand)

                def expanded(control: C = key) -> bool:
                    pattern = self._pattern(self.one(control), "ExpandCollapse")
                    return bool(
                        pattern.CurrentExpandCollapseState == self.lib.ExpandCollapseState_Expanded
                    )

                wait(expanded)

            container = self.one(key, self.one(tab))
            if target:
                labels = self.by_id(C.VARIABLE_TEXT_BLOCK, container)
                if len(labels) == count:
                    # Only inspect the designated name labels within the verified group.
                    for label in labels:
                        if label.CurrentName != target.name:
                            continue

                        parent = label

                        for _ in range(_PANEL_DEPTH):
                            parent = self.uia.RawViewWalker.GetParentElement(parent)
                            if not parent or self.uia.CompareElements(parent, container):
                                break

                            if parent.CurrentAutomationId == C.VARIABLES_LIST_ITEM:
                                matching.append(parent)
                                break

                    require(
                        self.find(container, "AutomationId", counter)[0].CurrentName == str(count)
                    )
                    continue

            native = self._variable_nodes(container, count)
            complete &= len(native) == count

            names: set[str] = set()

            for node in native:
                name = self._variable_name(node)
                require(node.CurrentName == name and name not in names, "VARIABLES_CHANGED")
                names.add(name)

                if r.query and r.query.casefold() not in name.casefold():
                    continue

                if target:
                    if name == target.name and group == target.group:
                        matching.append(node)

                    continue

                pins = self.by_id(C.PIN_CHECK_BOX, node)
                pinned = None

                if len(pins) == 1:
                    state = self._property(pins[0], "ToggleToggleState")

                    if type(state) is int and state in (
                        self.lib.ToggleState_On,
                        self.lib.ToggleState_Off,
                    ):
                        pinned = state == self.lib.ToggleState_On

                row = Variable(
                    name=name, scope=r.scope, group=group, subflow=r.subflow, pinned=pinned
                )
                rows.append(row)
                self.variable_peers.append(list(node.GetRuntimeId()))

            require(self.find(container, "AutomationId", counter)[0].CurrentName == str(count))

        require(self._pattern(self.one(tab, self.front()), "SelectionItem").CurrentIsSelected)

        if r.subflow:
            self._locate()

        if target:
            require(complete and len(matching) == 1, "STALE_REFERENCE")
            node = matching[0]
            require(
                self._variable_name(node) == target.name and self._unfiltered(), "STALE_REFERENCE"
            )

            if self.offset:
                return self._results(target.name, True)

            heading = self._heading(target.name, True)

            if heading:
                self._clear_results(heading[0], target.name)

            node.SetFocus()
            wait(
                lambda: (
                    node.CurrentHasKeyboardFocus
                    and self.by_id(C.VARIABLE_MORE_ACTIONS_CONTEXT_MENU_BUTTON, node)
                )
            )
            require(self.one(C.VARIABLE_TEXT_BLOCK, node).CurrentName == target.name)
            self.front()
            dispatch(
                self._pattern(
                    self.one(C.VARIABLE_MORE_ACTIONS_CONTEXT_MENU_BUTTON, node), "Invoke"
                ).Invoke
            )

            def commands() -> list[Any]:
                popups = child_windows(self.uia, self.lib, self.root())
                return [
                    item
                    for popup in popups
                    if popup.CurrentClassName == POPUP_CLASS and popup.CurrentProcessId == self.pid
                    for key in (C.FIND_USAGES_MENU_ITEM, C.VARIABLE_FIND_USAGES_CONTEXT_MENU_ITEM)
                    for item in self.by_id(key, popup)
                ]

            item = wait(commands)
            require(len(item) == 1 and item[0].CurrentIsEnabled, "COMMAND_DISABLED")
            self.front()
            dispatch(self._pattern(item[0], "Invoke").Invoke)

            return self._results(target.name, True)

        return inventory(rows, complete and self._unfiltered())

    def usages(self, variable: Variable) -> Result:
        """Replay the scoped native context command."""
        r = Variables(
            session_id="internal",
            scope=variable.scope,
            group=variable.group,
            subflow=variable.subflow,
        )
        return self.variables(r, variable)

    def diagnostics(self, r: Errors) -> Result:
        """Require a visible Errors list with an independently counted grid."""

        def panel() -> Any:
            matches = [
                x
                for x in self.find(self.front(), "ClassName", "SidePanel")
                if not x.CurrentIsOffscreen
                and (
                    x.CurrentName == LABEL["panel"]
                    or any(
                        grid.CurrentAutomationId == C.ERRORS_GRID
                        for grid in self.find(x, "ClassName", "DataGrid")
                    )
                )
            ]
            return matches[0] if len(matches) == 1 else None

        visible = panel()

        if not visible and self.idle(self.front()) == C.FLOW_STATUS_ERRORS:
            buttons = self.by_id(C.SHOW_ERRORS)
            require(len(buttons) == 1 and buttons[0].CurrentIsEnabled, "PANEL_UNAVAILABLE")
            toggle = self._pattern(buttons[0], "Toggle")
            require(
                toggle and toggle.CurrentToggleState == self.lib.ToggleState_Off,
                "PANEL_UNAVAILABLE",
            )
            dispatch(toggle.Toggle)
            wait(panel, "PANEL_UNAVAILABLE")

        elif not visible:
            item = self.menu(self.one(C.TOP_MENU_VIEW).CurrentName, LABEL["errors"])
            dispatch(self._pattern(item, "Invoke").Invoke)
            wait(panel, "PANEL_UNAVAILABLE")

        grids = self.find(panel(), "ClassName", "DataGrid")
        require(len(grids) == 1, "PANEL_UNAVAILABLE")
        grid = grids[0]
        require(
            not grid.CurrentIsOffscreen and grid.CurrentAutomationId != C.FIND_RESULTS_DATA_GRID
        )
        pattern = self._pattern(grid, "Grid")
        require(pattern, "LOADING")
        count = pattern.CurrentRowCount
        native = self.find(grid, "ClassName", "DataGridRow")

        if len(native) < count and grid.CurrentAutomationId == C.ERRORS_GRID:
            projected = []

            for index in range(count):
                try:
                    cell = pattern.GetItem(index, 0)
                    item = self.uia.ControlViewWalker.GetParentElement(cell)

                    if item.CurrentClassName != "DataGridRow" or item.CurrentProcessId != self.pid:
                        break

                    projected.append(item)

                except Exception:
                    break

            if len(projected) == count:
                native = projected

        rows: list[Hit | Variable] = []
        complete = len(native) == count

        headers = [
            x.CurrentName
            for x in self.find(grid, "ClassName", "DataGridColumnHeader")
            if x.CurrentName
        ]

        expected = {LABEL[key + "_column"] for key in ("type", "description", "subflow", "line")}
        complete &= expected.issubset(headers) and len(set(headers)) == len(headers)
        owner_panel = panel()
        require(owner_panel, "PANEL_UNAVAILABLE")

        require(
            not any(
                not x.CurrentIsOffscreen for x in self.find(owner_panel, "ClassName", "ProgressBar")
            ),
            "LOADING",
        )

        if grid.CurrentAutomationId == C.ERRORS_GRID:
            clear = self.by_id(C.CLEAR_ERROR_FILTERS, owner_panel)
            complete &= len(clear) == 1 and not clear[0].CurrentIsEnabled

        for control in self.find(owner_panel, "ClassName", "ComboBox") + self.find(
            owner_panel, "ClassName", "CheckBox"
        ):
            if not control.CurrentIsOffscreen and control.CurrentHelpText != LABEL["filters"]:
                complete = False

        for i, row in enumerate(native, 1):
            values = []
            cells = self.find(row, "ClassName", "DataGridCell")
            if len(cells) != len(headers) or len(set(headers)) != len(headers):
                complete = False
                continue

            for header, cell in zip(headers, cells, strict=True):
                if header not in expected:
                    values.append("")
                    continue

                labels = [
                    t.CurrentName
                    for t in self.find(cell, "ClassName", "TextBlock")
                    if t.CurrentName
                ]
                if header == LABEL["description_column"]:
                    values.append(" ".join(labels) if expected.issubset(headers) else "")
                else:
                    values.append(" ".join(labels) or cell.CurrentName)

            fields = dict(zip(headers, values, strict=True))
            kind = fields.get(LABEL["type_column"])
            owner = fields.get(LABEL["subflow_column"]) or None
            line = fields.get(LABEL["line_column"]) or ""
            # Expose the description cell only, never the provider's composite row name.
            label = fields.get(LABEL["description_column"]) or None
            position = int(line) if line.isdecimal() and int(line) > 0 else None

            if kind not in (LABEL["error"], LABEL["warning"]) or (r.subflow and not owner):
                complete = False
                continue

            hit = Hit(
                order=i,
                source="diagnostic",
                severity="error" if kind == LABEL["error"] else "warning",
                subflow=owner,
                position=position,
                label=label,
            )

            if (not r.subflow or owner == r.subflow) and (
                not r.severity or hit.severity == r.severity
            ):
                rows.append(hit)

        current = panel()
        require(current and self.uia.CompareElements(current, owner_panel), "LOADING")
        grids = self.find(current, "ClassName", "DataGrid")
        require(
            len(grids) == 1
            and self.uia.CompareElements(grid, grids[0])
            and count == pattern.CurrentRowCount
            and headers
            == [
                x.CurrentName
                for x in self.find(grids[0], "ClassName", "DataGridColumnHeader")
                if x.CurrentName
            ],
            "LOADING",
        )

        return inventory(rows, complete)
