"""Inspect the PAD environment panel and verify intentional Console transitions."""

from collections import Counter
from time import monotonic, sleep
from typing import Any, Final

from ..console import Blocked, EnvironmentItem, Job, Operation
from ..sessions import Scan
from ..subflows import UnsafeView
from .console import Desktop, Shell, labels
from .interaction import WindowInteraction
from .library import visible
from .uia import NO_SCROLL_PERCENT

_MODAL_MANAGER: Final = "ModalManager"
_SIDE_PANEL: Final = "SidePanel"
_MESSAGE_TIMEOUT_MS: Final = 500
_PANEL_S: Final = 1.5
_SCROLL_LIMIT: Final = 32
_SCROLL_POLL_S: Final = 0.1
_END_PERCENT: Final = 100.0


def entries(rows: list[tuple[str, bool]], active: str, complete: bool) -> list[EnvironmentItem]:
    """Never infer identity from a position or the list's transient selection."""
    counts = Counter(name for name, _ in rows)

    return [
        EnvironmentItem(
            name=name,
            enabled=enabled,
            active=(name == active if complete and counts[name] == 1 else None),
        )
        for name, enabled in rows
    ]


def resolve(items: list[EnvironmentItem], complete: bool, job: Job) -> EnvironmentItem:
    """Require fresh, unambiguous membership even when given a reference."""
    matches = [item for item in items if item.name == job.name]

    if len(matches) > 1:
        raise Blocked("AMBIGUOUS_ENVIRONMENT")

    if not complete:
        raise Blocked("INCOMPLETE_VIEW")

    if not matches:
        raise Blocked("STALE_REFERENCE" if job.by_reference else "NOT_FOUND")

    if sum(item.active is True for item in items) != 1:
        raise Blocked("AMBIGUOUS_ENVIRONMENT")

    return matches[0]


class _KeyPreparationError(OSError):
    """Message construction failed before Windows could receive either event."""


def _key(d: Desktop, node: Any, key: int, *, effect: bool = False) -> None:
    assert d.context
    hwnd = d.context.hwnd
    pid = d.context.pid

    if not node.CurrentIsEnabled:
        raise Blocked("COMMAND_DISABLED")

    if not visible(node) or node.CurrentProcessId != d.context.pid:
        raise Blocked("NOT_MATERIALIZED")

    try:
        WindowInteraction(d.gui, d.con, hwnd, d.root).acquire()

    except UnsafeView:
        raise Blocked("FOCUS_REQUIRED") from None

    try:
        send = d.gui.SendMessageTimeout
        timeout = d.con.SMTO_ABORTIFHUNG
        down = (hwnd, d.con.WM_KEYDOWN, key, d.api.MAKELONG(1, 0), timeout, _MESSAGE_TIMEOUT_MS)
        flags = d.con.KF_REPEAT | d.con.KF_UP
        up = (hwnd, d.con.WM_KEYUP, key, d.api.MAKELONG(1, flags), timeout, _MESSAGE_TIMEOUT_MS)

    except Exception as error:
        raise _KeyPreparationError() from error

    if not callable(send):
        raise _KeyPreparationError()

    def check_window() -> None:
        if not d.gui.IsWindow(hwnd) or d.proc.GetWindowThreadProcessId(hwnd)[1] != pid:
            raise Blocked("CONTEXT_CHANGED")

    node.SetFocus()
    d.root()
    check_window()

    if (
        d.gui.GetForegroundWindow() != hwnd
        or not d.uia.CompareElements(node, d.uia.GetFocusedElement())
        or node.CurrentProcessId != d.context.pid
        or not node.CurrentIsEnabled
        or not visible(node)
    ):
        raise Blocked("FOCUS_REQUIRED")

    if effect and (
        key != d.con.VK_RETURN or not d.selected(node) or node.CurrentName != d.job.name
    ):
        raise Blocked("STALE_REFERENCE")

    if monotonic() >= d.deadline:
        raise Blocked("LOADING")

    # The provider may accept key-down before reporting an error. Never replay it.
    if effect:
        d.sent = True

    try:
        send(*down)

    except Exception:
        pass

    check_window()

    try:
        send(*up)

    except Exception:
        pass


def _side(d: Desktop, root: Any) -> Any:
    # The panel is a sibling of the workspace. Avoid scanning a virtualized library.
    for cls in (_MODAL_MANAGER, _MODAL_MANAGER, _SIDE_PANEL):
        condition = d.uia.CreatePropertyCondition(d.lib.UIA_ClassNamePropertyId, cls)
        root = root.FindFirst(d.lib.TreeScope_Children, condition)

        if not root:
            return None

    return root if visible(root) else None


class Panel:
    """Track only changes made by this request to the verified environment panel."""

    def __init__(self, d: Desktop) -> None:
        """Preserve an existing search and avoid closing another side panel."""
        self.d = d
        self.opened = False
        self.previous: str | None = None
        self.query: str | None = None
        self.scroll: float | None = None

    def _panel(self) -> Any:
        side = _side(self.d, self.d.root())

        if not side:
            return None

        node = self.d.find(side, Shell.PANEL)

        return node if visible(node) else None

    def _field(self, panel: Any) -> Any:
        if not panel:
            raise Blocked("BLOCKED")

        control = self.d.required(panel, Shell.SEARCH)
        value = self.d.pattern(control, "Value")

        if not value:
            raise Blocked("UNAVAILABLE")

        if not control.CurrentIsEnabled or value.CurrentIsReadOnly:
            raise Blocked("COMMAND_DISABLED")

        return value

    def open(self, query: str) -> None:
        """Open with a directed event and check the actual side panel."""
        d = self.d
        root = d.root()
        side = _side(d, root)

        if side:
            panel = d.find(side, Shell.PANEL)

            if not visible(panel):
                raise Blocked("BLOCKED")

        else:
            button = d.find(root, Shell.ENV_BUTTON)

            if not button:
                raise Blocked("UNAVAILABLE")

            _key(d, button, d.con.VK_SPACE)
            self.opened = True

            def opening() -> Any:
                # The workspace can briefly lose its account or environment label
                # during layout. Retry observation only, never the Space event.
                try:
                    return self._panel()

                except Blocked as issue:
                    if issue.status != "LOADING":
                        raise

                    return None

            panel = d.wait(opening, "NOT_MATERIALIZED", _PANEL_S)

        field = self._field(panel)
        self.previous = field.CurrentValue
        self.query = query

        if self.previous != query:
            field.SetValue(query)

    def restore(self) -> bool:
        """Do not clear a concurrent user edit or dismiss an unexpected dialog."""
        d = self.d

        try:
            panel = self._panel()

            if not panel:
                return not self.opened and self.previous is None

            if self.previous is not None:
                field = self._field(panel)

                if field.CurrentValue != self.query:
                    return False

                if self.previous != self.query:
                    field.SetValue(self.previous)

                    if field.CurrentValue != self.previous:
                        return False

                elif self.scroll is not None:
                    box = d.required(panel, Shell.BOX)
                    scroll = d.pattern(box, "Scroll")
                    scroll.SetScrollPercent(NO_SCROLL_PERCENT, self.scroll)

                    if scroll.CurrentVerticalScrollPercent != self.scroll:
                        return False

            if self.opened:
                d.dispatch(d.required(_side(d, d.root()), Shell.CLOSE_PANEL))
                d.wait(lambda: True if not self._panel() else None, "BLOCKED", _PANEL_S)

            return True

        except Exception:
            return False

    def _read(self) -> tuple[list[tuple[str, bool]], bool] | None:
        d = self.d
        panel = self._panel()

        if not panel or self._field(panel).CurrentValue != self.query:
            raise Blocked("CONTEXT_CHANGED")

        box = d.find(panel, Shell.BOX)

        if not box or not box.CurrentIsEnabled:
            return None

        found: dict[int, tuple[str, bool]] = {}
        total = None
        scroll = d.pattern(box, "Scroll")

        if scroll and scroll.CurrentVerticallyScrollable:
            if self.scroll is None:
                self.scroll = scroll.CurrentVerticalScrollPercent

            if scroll.CurrentVerticalScrollPercent > 0:
                scroll.SetScrollPercent(NO_SCROLL_PERCENT, 0.0)
                sleep(_SCROLL_POLL_S)

        for _ in range(_SCROLL_LIMIT):
            rows = d.nodes(box, "ListItem")

            if not rows:
                empty = d.find(panel, Shell.EMPTY)

                if not found and visible(empty) and empty.CurrentName in labels("no_environments"):
                    return [], True

                return None

            positions: set[int] = set()

            for node in rows:
                pos = node.GetCurrentPropertyValue(d.lib.UIA_PositionInSetPropertyId)
                size = node.GetCurrentPropertyValue(d.lib.UIA_SizeOfSetPropertyId)
                row = (node.CurrentName, bool(node.CurrentIsEnabled))

                if not row[0] or (self.query and self.query.casefold() not in row[0].casefold()):
                    return None

                if (
                    not isinstance(pos, int)
                    or not isinstance(size, int)
                    or not 1 <= pos <= size
                    or pos in positions
                ):
                    return [
                        (n.CurrentName, bool(n.CurrentIsEnabled)) for n in rows if n.CurrentName
                    ], False

                positions.add(pos)

                if (total is not None and total != size) or (pos in found and found[pos] != row):
                    raise Blocked("CONTEXT_CHANGED")

                total = size
                found[pos] = row

            if len(found) == total or not scroll or not scroll.CurrentVerticallyScrollable:
                break

            percent = scroll.CurrentVerticalScrollPercent
            step = scroll.CurrentVerticalViewSize

            if percent >= _END_PERCENT or step <= 0 or monotonic() >= d.deadline:
                break

            d.root()
            scroll.SetScrollPercent(NO_SCROLL_PERCENT, min(_END_PERCENT, percent + step))
            sleep(_SCROLL_POLL_S)

        return [found[i] for i in sorted(found)], len(found) == total

    def inventory(self) -> tuple[list[EnvironmentItem], bool]:
        """Confirm repeated results, including a visible empty-result marker."""
        d = self.d
        assert d.context and d.context.environment
        previous = None

        def stable() -> tuple[list[tuple[str, bool]], bool] | None:
            nonlocal previous

            try:
                current = self._read()

            except Blocked as reason:
                if reason.status != "LOADING":
                    raise

                current = None

            if current is not None and current == previous:
                return current

            previous = current
            return None

        rows, complete = d.wait(stable, "LOADING")

        if not self.query and not any(name == d.context.environment for name, _ in rows):
            complete = False

        return entries(rows, d.context.environment, complete), complete

    def switch(self, target: EnvironmentItem) -> None:
        """Resolve the materialized row again and submit exactly once."""
        d = self.d

        if not target.enabled:
            raise Blocked("COMMAND_DISABLED")

        panel = self._panel()

        if not panel or self._field(panel).CurrentValue != self.query:
            raise Blocked("CONTEXT_CHANGED")

        box = d.required(panel, Shell.BOX)
        rows = [n for n in d.nodes(box, "ListItem") if n.CurrentName == target.name]

        if len(rows) != 1 or not visible(rows[0]):
            field = self._field(panel)

            if field.CurrentValue != self.query:
                raise Blocked("CONTEXT_CHANGED")

            self.query = target.name
            field.SetValue(self.query)
            items, complete = self.inventory()

            if not complete or sum(item.name == target.name for item in items) != 1:
                raise Blocked("INCOMPLETE_VIEW")

            box = d.required(self._panel(), Shell.BOX)
            rows = [n for n in d.nodes(box, "ListItem") if n.CurrentName == target.name]

        if len(rows) != 1 or not visible(rows[0]):
            raise Blocked("NOT_MATERIALIZED")

        node = rows[0]
        root = d.root()
        refresh = d.find(root, Shell.REFRESH) if d.page != "home" else None

        if refresh and not refresh.CurrentIsEnabled:
            raise Blocked("LOADING")

        button = d.required(root, Shell.ENV_BUTTON)

        if not button.CurrentIsEnabled:
            raise Blocked("COMMAND_DISABLED")

        d.dispatch(node, "SelectionItem")
        d.wait(lambda: True if d.selected(node) else None, "NOT_MATERIALIZED", _PANEL_S)
        _key(d, node, d.con.VK_RETURN, effect=True)


def _transition(d: Desktop, name: str) -> bool | None:
    assert d.context

    try:
        root = d.check(d.context.hwnd, destination=name)

    except Blocked as reason:
        if reason.status == "LOADING":
            return None

        raise

    button = d.find(root, Shell.ENV_BUTTON)

    if not button or not button.CurrentIsEnabled or _side(d, root):
        return None

    page = d.active(root)

    if not page or d.context.environment != name:
        return None

    fresh = d.root()

    if d.active(fresh) != page or not d.required(fresh, Shell.ENV_BUTTON).CurrentIsEnabled:
        return None

    if page != "home":
        refresh = d.find(fresh, Shell.REFRESH)

        if refresh and not refresh.CurrentIsEnabled:
            return None

    d.page = page

    return True


def environments(d: Desktop, job: Job) -> Scan:
    """Restore read-only exploration and rotate scope only on confirmed selection."""
    panel = Panel(d)
    restored = None
    problem = None

    try:
        panel.open(job.query)
        items, complete = panel.inventory()

        if job.operation == Operation.SWITCH:
            target = resolve(items, complete, job)

            if not target.active:
                panel.switch(target)
                d.wait(lambda: _transition(d, target.name), "ENVIRONMENT_UNCONFIRMED")
                return d.result("selected", changed=True)

    except Blocked as reason:
        problem = reason.status

    except _KeyPreparationError:
        problem = "AUTOMATION_FAILED"

    finally:
        if not d.sent:
            restored = panel.restore()

    if not d.sent and (not problem or problem == "AUTOMATION_FAILED"):
        # Restoration can coincide with an external environment change.
        d.root()

    if problem:
        return d.result(problem, restored=restored)

    if job.operation == Operation.SWITCH:
        return d.result("selected", changed=False, restored=restored)

    return d.result(
        "listed" if complete else "partial",
        environments=items,
        complete=complete,
        restored=restored,
    )
