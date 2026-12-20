"""Read scoped native tree levels and operate on one revalidated leaf."""

from collections.abc import Callable
from contextlib import suppress
from importlib import import_module
from time import monotonic
from typing import Any, Final

from .. import management as m
from ..designer import Control as C
from ..explore import Job, Managed
from .panels import Refused, dispatch, require, wait
from .selection import Selection
from .uia import POPUP_CLASS, child_windows

# WPF exposed intermediate (even empty) collections for about 200 ms.
_SEARCH_SETTLE_S: Final = 0.35
_MAX_DEPTH: Final = 24
_MAX_REALIZATIONS: Final = 32
type Rows = list[tuple[m.Entry, Any]]


def resolve(rows: Rows, entry: m.Entry) -> Any:
    """Disallow indistinguishable siblings even if only one appears enabled."""
    matches = [
        node
        for row, node in rows
        if (row.path, row.name, row.kind, row.automation_id)
        == (entry.path, entry.name, entry.kind, entry.automation_id)
    ]
    require(matches, "STALE_REFERENCE")
    require(len(matches) == 1, "AMBIGUOUS_TARGET")

    return matches[0]


class Trees(Selection):
    """Keep dynamic UIA objects local to one guarded observation."""

    sent = False
    receipt: m.Receipt | None = None

    def send(self, action: Callable[[], object]) -> None:
        """Mark the boundary before a potentially accepted native effect."""
        self.sent = True
        dispatch(action)

    def invoke(self, item: Any) -> Callable[[], object]:
        """Prepare a single available command."""
        require(item.CurrentProcessId == self.pid and item.CurrentIsEnabled, "COMMAND_DISABLED")
        pattern = self._pattern(item, "Invoke")
        require(pattern, "COMMAND_UNAVAILABLE")

        action: Callable[[], object] = pattern.Invoke

        return action

    def context(self, node: Any) -> Any:
        """Open only the focused row's menu through a directed application key."""
        node.SetFocus()
        wait(lambda: node.CurrentHasKeyboardFocus, "FOCUS_CHANGED")
        self.front()
        require(node.CurrentHasKeyboardFocus, "FOCUS_CHANGED")
        self.key_message(self.window.con.VK_APPS)

        return self.context_popup()

    def context_popup(self) -> Any:
        """Accept a single context menu belonging to this Designer."""

        def menus() -> list[Any]:
            return [
                x
                for popup in child_windows(self.uia, self.lib, self.root())
                if popup.CurrentClassName == POPUP_CLASS and popup.CurrentProcessId == self.pid
                for x in self.find(popup, "ClassName", "ContextMenu")
            ]

        found = wait(menus, "COMMAND_UNAVAILABLE")
        require(len(found) == 1, "AMBIGUOUS_TARGET")
        self.open_menu = found[0]

        return found[0]

    def dismiss(self) -> None:
        """Dismiss an auxiliary menu only while it is still ours."""
        with suppress(Exception):
            if getattr(self, "open_menu", None) and not self.open_menu.CurrentIsOffscreen:
                self.front()
                self.key_message(self.window.con.VK_ESCAPE)

    def _open_panel(self, key: C) -> Any:
        node = self.one(key)
        pattern = self._pattern(node, "ExpandCollapse")
        require(pattern, "PANEL_UNAVAILABLE")

        if pattern.CurrentExpandCollapseState == self.lib.ExpandCollapseState_Collapsed:
            self.front()
            dispatch(pattern.Expand)
            wait(
                lambda: (
                    self._pattern(self.one(key), "ExpandCollapse").CurrentExpandCollapseState
                    == self.lib.ExpandCollapseState_Expanded
                ),
                "PANEL_UNAVAILABLE",
            )

        return self.one(key)

    def _actions(self, r: m.Panel, *, replay: bool = False) -> Any:
        panel = self._open_panel(C.ACTION_PANEL)
        key = C.ALL if r.view == "all" else C.FAVORITES
        tab = self._pattern(self.one(key, panel), "SelectionItem")
        changed = not tab.CurrentIsSelected

        if changed:
            require(not replay, "STALE_REFERENCE")
            dispatch(tab.Select)
            wait(lambda: self._pattern(self.one(key, panel), "SelectionItem").CurrentIsSelected)

        edit = self._pattern(self.one(C.ACTION_SEARCH, panel), "Value")

        if edit.CurrentValue != r.query:
            require(not replay, "STALE_REFERENCE")
            dispatch(lambda: edit.SetValue(r.query))
            changed = True

        trees = wait(lambda: self.by_id(C.ACTION_TREE, self.one(key, panel)), "PANEL_UNAVAILABLE")
        require(len(trees) == 1, "PANEL_UNAVAILABLE")
        tree = trees[0]

        if changed:
            started = monotonic()
            previous = None

            def stable() -> bool:
                nonlocal previous
                rows = self._children(tree)
                current = [(x.CachedAutomationId, x.CachedName) for x in rows]
                same = current == previous
                previous = current

                return (
                    same
                    and monotonic() - started >= _SEARCH_SETTLE_S
                    and edit.CurrentValue == r.query
                )

            wait(stable, "RESULTS_UNCONFIRMED")

        require(edit.CurrentValue == r.query and tab.CurrentIsSelected, "RESULTS_CHANGED")

        return tree

    def _children(self, parent: Any) -> list[Any]:
        containers = self.find(parent, "ClassName", "GroupItem", direct=True) or [parent]
        nodes: list[Any] = []
        condition = self.uia.CreatePropertyCondition(
            self.lib.UIA_ControlTypePropertyId, self.lib.UIA_TreeItemControlTypeId
        )
        cache = self.uia.properties(
            "Name",
            "AutomationId",
            "ProcessId",
            "IsEnabled",
            "SizeOfSet",
            "PositionInSet",
            "ExpandCollapseExpandCollapseState",
        )

        for container in containers:
            found = container.FindAllBuildCache(self.lib.TreeScope_Children, condition, cache)
            nodes.extend(found.GetElement(i) for i in range(found.Length))

        return nodes

    def _materialized(self, parent: Any) -> list[Any]:
        """Join virtual pages only when set ordinals and overlapping identities agree."""
        observed: dict[int, Any] = {}
        size = None

        for _ in range(_MAX_REALIZATIONS):
            nodes = self._children(parent)

            if not nodes:
                break

            page: set[int] = set()
            previous = len(observed)

            for node in nodes:
                total = node.GetCachedPropertyValue(self.lib.UIA_SizeOfSetPropertyId)
                index = node.GetCachedPropertyValue(self.lib.UIA_PositionInSetPropertyId)

                if not (type(total) is int and type(index) is int and 1 <= index <= total):
                    self.complete = False

                    return nodes

                if size is None:
                    size = total

                require(total == size and index not in page, "RESULTS_CHANGED")
                page.add(index)
                old = observed.get(index)
                require(
                    old is None
                    or (old.CachedName, old.CachedAutomationId)
                    == (node.CachedName, node.CachedAutomationId),
                    "RESULTS_CHANGED",
                )
                observed[index] = node

            if len(observed) == size or previous == len(observed):
                break

            container = self._pattern(parent, "ItemContainer")

            if not container:
                break

            missing = next(i for i in range(1, total + 1) if i not in observed)
            variant = import_module("comtypes.automation").VARIANT()

            try:
                item = container.FindItemByProperty(observed.get(missing - 1), 0, variant)
                pattern = self._pattern(item, "VirtualizedItem") if item else None

                if not pattern:
                    break

                self.front()
                dispatch(pattern.Realize)

            except Refused:
                raise

            except Exception:
                break

        if observed and len(observed) != size:
            self.complete = False

        return [observed[key] for key in sorted(observed)]

    def _level(self, parent: Any, path: list[str], panel: m.Panel) -> Rows:
        require(len(path) < _MAX_DEPTH, "RESULTS_UNCONFIRMED")
        nodes = self._materialized(parent)
        rows: Rows = []

        for index, node in enumerate(nodes, 1):
            require(node.CachedProcessId == self.pid and node.CachedName, "RESULTS_UNCONFIRMED")
            size = node.GetCachedPropertyValue(self.lib.UIA_SizeOfSetPropertyId)
            position = node.GetCachedPropertyValue(self.lib.UIA_PositionInSetPropertyId)

            if size != len(nodes) or position != index:
                self.complete = False

            state = node.GetCachedPropertyValue(
                self.lib.UIA_ExpandCollapseExpandCollapseStatePropertyId
            )
            require(
                state
                in (
                    self.lib.ExpandCollapseState_LeafNode,
                    self.lib.ExpandCollapseState_Collapsed,
                    self.lib.ExpandCollapseState_Expanded,
                ),
                "RESULTS_UNCONFIRMED",
            )
            leaf = state == self.lib.ExpandCollapseState_LeafNode
            row = m.Entry(
                name=node.CachedName,
                path=path,
                automation_id=node.CachedAutomationId or None,
                kind="action" if leaf else "category",
                available=bool(node.CachedIsEnabled),
                favorite=True if leaf and panel.view == "favorites" else None,
            )
            rows.append((row, node))

        return rows

    def _expand_tree(self, node: Any) -> None:
        pattern = self._pattern(node, "ExpandCollapse")

        if pattern.CurrentExpandCollapseState == self.lib.ExpandCollapseState_Collapsed:
            self.front()
            dispatch(pattern.Expand)
            wait(
                lambda: pattern.CurrentExpandCollapseState == self.lib.ExpandCollapseState_Expanded
            )

    def _walk(self, parent: Any, path: list[str], panel: m.Panel, deep: bool) -> Rows:
        rows: Rows = []

        for entry, node in self._level(parent, path, panel):
            rows.append((entry, node))

            if deep and entry.kind == "category":
                self._expand_tree(node)
                children = self._walk(node, [*path, entry.name], panel, deep)

                if not children:
                    self.complete = False

                rows.extend(children)

        return rows

    def _branch(self, tree: Any, panel: m.Panel, path: list[str]) -> Any:
        for index, name in enumerate(path):
            matches = [
                node
                for row, node in self._level(tree, path[:index], panel)
                if row.name == name and row.kind == "category"
            ]
            require(matches, "STALE_REFERENCE")
            require(len(matches) == 1, "AMBIGUOUS_TARGET")
            candidate = matches[0]

            if realized := self._pattern(candidate, "VirtualizedItem"):
                dispatch(realized.Realize)

            tree = candidate
            self._expand_tree(tree)

        return tree

    def browse(self, r: m.Panel, parent: m.Entry | None) -> Managed:
        """Preserve native category descendants."""
        self.complete = True
        panel = r
        tree = self._actions(panel, replay=bool(r.cursor))
        rows: Rows = []

        if tree:
            path = [*parent.path, parent.name] if parent else []
            root = self._branch(tree, panel, path)

            if parent:
                require(
                    (root.CurrentAutomationId or None) == parent.automation_id, "STALE_REFERENCE"
                )

            deep = not parent and len(r.query) >= 2
            rows = self._walk(root, path, panel, deep)

            require(
                self.uia.CompareElements(tree, self._actions(panel, replay=True)),
                "RESULTS_CHANGED",
            )

            if parent and not rows:
                self.complete = False

        elif parent:
            raise Refused("STALE_REFERENCE")

        entries = [row for row, _ in rows]

        return Managed(
            status="listed" if self.complete else "partial",
            entries=entries,
            complete=self.complete,
            returned=len(entries),
            total=len(entries) if self.complete else None,
        )

    def _star(self, node: Any) -> Any:
        require(node.CurrentIsEnabled, "COMMAND_DISABLED")
        node.SetFocus()
        wait(
            lambda: node.CurrentHasKeyboardFocus and self.by_id(C.STAR, node), "COMMAND_UNAVAILABLE"
        )
        star = self.one(C.STAR, node)
        require(star.CurrentIsEnabled, "COMMAND_DISABLED")

        return self._pattern(star, "Toggle")

    def favorite(self, r: m.Favorite, job: Job) -> Managed:
        """Use keyboard focus to materialize the star without moving the pointer."""
        panel, entry = job.panel, job.entry

        if not panel or not entry or not entry.automation_id:
            raise Refused("STALE_REFERENCE")

        self.complete = True
        tree = self._actions(panel, replay=True)
        branch = self._branch(tree, panel, entry.path)
        node = resolve(self._level(branch, entry.path, panel), entry)
        star = self._star(node)
        before = star.CurrentToggleState
        require(
            before in (self.lib.ToggleState_On, self.lib.ToggleState_Off), "RESULTS_UNCONFIRMED"
        )
        changed = (before == self.lib.ToggleState_On) != r.favorite

        if changed:
            self.front()
            require(
                node.CurrentAutomationId == entry.automation_id
                and node.CurrentName == entry.name
                and node.CurrentHasKeyboardFocus
                and star.CurrentToggleState == before
            )
            self.send(star.Toggle)
            wanted = self.lib.ToggleState_On if r.favorite else self.lib.ToggleState_Off

            def confirmed() -> bool:
                try:
                    return bool(star.CurrentToggleState == wanted)

                except Exception:
                    if panel.view != "favorites" or r.favorite:
                        return False

                    self._actions(panel, replay=True)
                    self.complete = True
                    siblings = self._level(branch, entry.path, panel)

                    return (
                        self.complete
                        and bool(siblings)
                        and not any(row.automation_id == entry.automation_id for row, _ in siblings)
                    )

            wait(confirmed, "EFFECT_UNKNOWN")

        return Managed(
            status="confirmed", favorite=r.favorite, changed=changed, dispatched=self.sent
        )
