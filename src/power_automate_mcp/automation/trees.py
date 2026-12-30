"""Read scoped native tree levels and operate on one revalidated leaf."""

from collections.abc import Callable
from contextlib import suppress
from functools import partial
from importlib import import_module
from time import monotonic
from typing import Any, Final, Literal

from .. import deadlines
from .. import management as m
from ..designer import WORKSPACE as LABEL
from ..designer import Control as C
from ..explore import Job, Managed, Result
from .panels import Refused, dispatch, require, wait
from .selection import Selection
from .uia import POPUP_CLASS, child_windows

# WPF exposed intermediate (even empty) collections for about 200 ms.
_SEARCH_SETTLE_S: Final[float] = 0.35
_MAX_DEPTH: Final[int] = 24
_MAX_REALIZATIONS: Final[int] = 32
type Rows = list[tuple[m.Entry, Any]]


def classify(path: list[str]) -> Literal["desktop", "web"] | None:
    """Use only known repository ancestors, never a leaf name or a selector."""
    if any(part.startswith(LABEL["web_page"]) for part in path):
        return "web"

    if (
        path
        and path[0] == LABEL["computer"]
        and any(part.startswith(LABEL["window"]) for part in path)
    ):
        return "desktop"

    return None


def repository_role(name: str) -> Literal["computer", "window", "page"] | None:
    """Recognize localized grouping templates while leaving custom names unclassified."""
    if name == LABEL["computer"]:
        return "computer"

    if name.startswith(LABEL["window"]):
        return "window"

    if name.startswith(LABEL["web_page"]):
        return "page"

    return None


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
        require(not deadlines.expired(), "COMMAND_UNAVAILABLE")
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

    def current_menu(self) -> Any:
        """Inspect ownership without claiming a replacement menu for cleanup."""
        found = [
            x
            for popup in child_windows(self.uia, self.lib, self.root())
            if popup.CurrentClassName == POPUP_CLASS and popup.CurrentProcessId == self.pid
            for x in self.find(popup, "ClassName", "ContextMenu")
        ]
        require(len(found) <= 1, "AMBIGUOUS_TARGET")

        return found[0] if found else None

    def context_popup(self) -> Any:
        """Accept a single context menu belonging to this Designer."""
        self.open_menu = wait(self.current_menu, "COMMAND_UNAVAILABLE")

        return self.open_menu

    def dismiss(self) -> None:
        """Dismiss an auxiliary menu only while it is still ours."""
        with suppress(Exception):
            if (
                getattr(self, "open_menu", None)
                and not self.open_menu.CurrentIsOffscreen
                and (current := self.current_menu())
                and self.uia.CompareElements(self.open_menu, current)
            ):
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
        self._open_panel(C.ACTION_PANEL)
        key = C.ALL if r.view == "all" else C.FAVORITES

        def tab() -> Any:
            return self.one(key, self.one(C.ACTION_PANEL))

        def selected() -> bool:
            return bool(self._pattern(tab(), "SelectionItem").CurrentIsSelected)

        def search() -> Any:
            return self._pattern(self.one(C.ACTION_SEARCH, self.one(C.ACTION_PANEL)), "Value")

        def tree() -> Any:
            trees = self.by_id(C.ACTION_TREE, tab())
            require(len(trees) <= 1, "PANEL_UNAVAILABLE")

            return trees[0] if trees else None

        changed = not selected()

        if changed:
            require(not replay, "STALE_REFERENCE")
            dispatch(self._pattern(tab(), "SelectionItem").Select)
            wait(selected)

        edit = search()

        if edit.CurrentValue != r.query:
            require(not replay, "STALE_REFERENCE")
            dispatch(lambda: edit.SetValue(r.query))
            changed = True

        current = wait(tree, "PANEL_UNAVAILABLE")

        if changed:
            started = monotonic()
            previous = None

            def stable() -> Any:
                nonlocal previous
                candidate = tree()

                if not candidate:
                    previous = None
                    return None

                rows = self._children(candidate)
                snapshot = [(x.CachedAutomationId, x.CachedName) for x in rows]
                same = snapshot == previous
                previous = snapshot

                if same and monotonic() - started >= _SEARCH_SETTLE_S:
                    return candidate

                return None

            current = wait(stable, "RESULTS_UNCONFIRMED")

        require(search().CurrentValue == r.query and selected(), "RESULTS_CHANGED")
        require(self.uia.CompareElements(current, tree()), "RESULTS_CHANGED")

        return current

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

    def _level(self, parent: Any, path: list[str], panel: m.Panel | None) -> Rows:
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
                kind=("action" if leaf else "category")
                if panel
                else ("element" if leaf else "group"),
                technology=None if panel else classify(path if leaf else [*path, node.CachedName]),
                role=None if panel or leaf else repository_role(node.CachedName),
                available=bool(node.CachedIsEnabled),
                favorite=True if leaf and panel and panel.view == "favorites" else None,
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

    def _walk(self, parent: Any, path: list[str], panel: m.Panel | None, deep: bool) -> Rows:
        rows: Rows = []

        for entry, node in self._level(parent, path, panel):
            rows.append((entry, node))

            if deep and entry.kind in ("category", "group"):
                self._expand_tree(node)
                children = self._walk(node, [*path, entry.name], panel, deep)

                if not children:
                    self.complete = False

                rows.extend(children)

        return rows

    def _branch(
        self, tree: Any, panel: m.Panel | None, path: list[str], *, category_id: str | None = None
    ) -> Any:
        for index, name in enumerate(path):
            level = self._level(tree, path[:index], panel)
            expected = category_id if panel and index == len(path) - 1 else None
            matches = [
                (row, node)
                for row, node in level
                if row.kind in ("category", "group")
                and (row.automation_id == expected if expected else row.name == name)
            ]
            require(matches, "STALE_REFERENCE")
            require(len(matches) == 1, "AMBIGUOUS_TARGET")
            entry, candidate = matches[0]
            require(entry.name == name, "STALE_REFERENCE")

            if realized := self._pattern(candidate, "VirtualizedItem"):
                dispatch(realized.Realize)

            tree = candidate
            self._expand_tree(tree)

        return tree

    def _repository(self) -> Any:
        panel = self._open_panel(C.REPOSITORY)
        edit = self._pattern(self.one(C.ELEMENT_SEARCH, panel), "Value")

        if edit.CurrentValue:
            dispatch(lambda: edit.SetValue(""))
            wait(lambda: edit.CurrentValue == "")

        trees = self.by_id(C.ELEMENT_TREE, panel)

        if not trees:
            self._observe_language()
            messages = self.find(panel, "Name", self._localized("empty_elements"))
            require(
                len(messages) == 1
                and messages[0].CurrentControlType == self.lib.UIA_TextControlTypeId
                and not messages[0].CurrentIsOffscreen
                and not self.by_id(C.ELEMENT_TREE, panel),
                "PANEL_UNAVAILABLE",
            )

            return None

        require(len(trees) == 1, "AMBIGUOUS_TARGET")

        return trees[0]

    def verified_peer(self, entry: m.Entry, expected: list[int] | None) -> Any:
        """Check the live tree identity in addition to the displayed path."""
        node = resolve(self._element_rows(entry), entry)
        require(expected and list(node.GetRuntimeId()) == expected, "STALE_REFERENCE")

        return node

    def browse(self, r: m.Browse, parent: m.Entry | None) -> Managed:
        """Preserve native category descendants and the repository's contextual names."""
        self.complete = True
        panel = r if isinstance(r, m.Panel) else None
        tree = self._actions(panel, replay=bool(r.cursor)) if panel else self._repository()
        rows: Rows = []

        if tree:
            path = [*parent.path, parent.name] if parent else []
            root = self._branch(
                tree, panel, path, category_id=parent.automation_id if parent else None
            )

            if parent:
                require(
                    (root.CurrentAutomationId or None) == parent.automation_id, "STALE_REFERENCE"
                )

            deep = not parent and (panel is None or len(r.query) >= 2)
            rows = self._walk(root, path, panel, deep)

            if panel:
                require(
                    self.uia.CompareElements(tree, self._actions(panel, replay=True)),
                    "RESULTS_CHANGED",
                )

            if not rows and (parent or not panel):
                self.complete = False

        elif parent:
            raise Refused("STALE_REFERENCE")

        entries = []
        self.peers: list[list[int]] = []
        for row, node in rows:
            if panel:
                entries.append(row)

            elif r.query.casefold() in row.name.casefold():
                entries.append(row)
                self.peers.append(list(node.GetRuntimeId()))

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

    def _element_rows(self, entry: m.Entry) -> Rows:
        self.complete = True
        tree = self._repository()
        require(tree, "STALE_REFERENCE")
        parent = self._branch(tree, None, entry.path)
        rows = self._level(parent, entry.path, None)
        require(self.complete, "RESULTS_UNCONFIRMED")

        return rows

    def _element_command(self, node: Any, key: str) -> Callable[[], object]:
        selection = self._pattern(node, "SelectionItem")
        require(selection, "COMMAND_UNAVAILABLE")
        dispatch(selection.Select)
        wait(lambda: selection.CurrentIsSelected)
        menu = self.context(node)
        require(selection.CurrentIsSelected)
        commands = [
            x
            for x in self.find(menu, "ClassName", "MenuItem", direct=True)
            if x.CurrentName == LABEL[key]
            and (key != "delete" or x.CurrentAutomationId == C.DELETE_ELEMENT)
        ]
        require(len(commands) == 1, "COMMAND_UNAVAILABLE")
        self.front()

        return self.invoke(commands[0])

    def usage_page(self, name: str) -> Result | None:
        """Reuse a matching page only while the original grid is still observable."""
        prior = self._heading(name, True)

        if self.offset:
            saved = self.uia.pages.get(self.hwnd)
            require(prior and saved and saved[0] == self.page, "STALE_CURSOR")

            return self._results(name, True)

        if prior:
            self._clear_results(prior[0], name)

        return None

    def element_usages(self, entry: m.Entry) -> Result:
        """Resolve the contextual leaf before asking the native usage provider."""
        self.usage_heading = C.FUNCTION_TITLE, C.FUNCTION_KEY, LABEL["element_usage"]

        if page := self.usage_page(entry.name):
            return page

        node = resolve(self._element_rows(entry), entry)
        command = self._element_command(node, "usages")
        require(node.CurrentName == entry.name)
        dispatch(command)

        return self._results(entry.name, True)

    def confirm_delete(self, dialog: Any, title: str, message: str) -> None:
        """Submit only the exact single-target prompt in the same owned modal."""
        handle = dialog.CurrentNativeWindowHandle
        texts = self.find(dialog, "ClassName", "TextBox")
        buttons = self.by_id(C.BUTTON, dialog)
        actions = [x for x in buttons if x.CurrentName == LABEL["delete"]]
        require(
            len(texts) == 1
            and texts[0].CurrentName == message
            and len(actions) == 1
            and len(buttons) == 2
            and any(x.CurrentName == LABEL["cancel"] for x in buttons),
            "DECISION_REQUIRED",
        )
        action = self.invoke(actions[0])
        self.recheck_usage(modal=True)
        require(
            self._owned(title).CurrentNativeWindowHandle == handle
            and texts[0].CurrentName == message
            and actions[0].CurrentIsEnabled
            and actions[0].CurrentProcessId == self.pid
        )
        self.send(action)

    def _remove_element(self, node: Any, entry: m.Entry) -> None:
        command = self._element_command(node, "delete")
        self.recheck_usage()
        self.front()
        require(node.CurrentName == entry.name)
        # The initial Delete can already have effects even if no modal appears.
        self.send(command)
        wait(lambda: self.gui.GetForegroundWindow() != self.hwnd, "EFFECT_UNKNOWN")
        handle = self.gui.GetForegroundWindow()
        require(self.gui.GetWindow(handle, self.window.con.GW_OWNER) == self.hwnd, "FOCUS_CHANGED")
        title = self.uia.ElementFromHandle(handle).CurrentName
        key = next(
            (k for k in ("element_delete", "screen_delete", "app_delete") if LABEL[k] == title),
            None,
        )

        if not key:
            raise Refused("UNEXPECTED_DIALOG")

        dialog = self._owned(key)
        require(dialog and dialog.CurrentNativeWindowHandle == handle)

        try:
            require(key == "element_delete", "DECISION_REQUIRED")
            self.confirm_delete(dialog, key, LABEL["element_message"].format(name=entry.name))
            wait(lambda: not self.gui.IsWindowVisible(handle), "EFFECT_UNKNOWN")

        finally:
            with suppress(Exception):
                if (
                    self.gui.IsWindowVisible(handle)
                    and self._owned(key).CurrentNativeWindowHandle == handle
                ):
                    (cancel,) = [
                        x for x in self.by_id(C.BUTTON, dialog) if x.CurrentName == LABEL["cancel"]
                    ]
                    dispatch(self.invoke(cancel))
                    wait(lambda: not self.gui.IsWindowVisible(handle))

    def change_element(self, r: m.RenameElement | m.DeleteElement, entry: m.Entry) -> Managed:
        """Only submit inline edits and never accept an unrecognized consequence."""
        deleting = isinstance(r, m.DeleteElement)

        if deleting:
            self.lookup = None
            self.offset = 0
            self.limit = 1
            self.page = ""
            usage = self.element_usages(entry)
            require(usage.complete and usage.total == 0, "DECISION_REQUIRED")

        rows = self._element_rows(entry)
        node = resolve(rows, entry)
        require(entry.path and entry.kind == "element", "COMMAND_UNAVAILABLE")
        expected = [row.name for row, _ in rows]
        require(expected.count(entry.name) == 1, "AMBIGUOUS_TARGET")
        expected.remove(entry.name)

        if isinstance(r, m.RenameElement):
            if entry.name == r.new_name:
                return Managed(status="confirmed", changed=False, name=entry.name)

            require(all(x.casefold() != r.new_name.casefold() for x in expected), "NAME_CONFLICT")
            expected.append(r.new_name)
            command = self._element_command(node, "rename")
            require(node.CurrentName == entry.name)
            dispatch(command)
            editors = wait(lambda: self.find(node, "ClassName", "TextBox"), "COMMAND_UNAVAILABLE")
            require(len(editors) == 1 and editors[0].CurrentHasKeyboardFocus)
            value = self._pattern(editors[0], "Value")
            require(value.CurrentValue == entry.name)
            self.front()
            self.send(partial(value.SetValue, r.new_name))
            require(value.CurrentValue == r.new_name and editors[0].CurrentHasKeyboardFocus)
            # Preserve the final focus guard. A Windows error after the key message
            # can still be reconciled against the sibling inventory.
            try:
                self.key_message(self.window.con.VK_RETURN)

            except Refused:
                raise

            except Exception:
                pass

        else:
            self._remove_element(node, entry)

        wait(
            lambda: sorted(x.name for x, _ in self._element_rows(entry)) == sorted(expected),
            "EFFECT_UNKNOWN",
        )

        return Managed(
            status="confirmed",
            changed=True,
            dispatched=True,
            name=r.new_name if isinstance(r, m.RenameElement) else None,
        )
