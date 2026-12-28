"""Keep bounded native references on the worker MTA, never observed application values."""

from collections import OrderedDict
from collections.abc import Callable
from typing import Any, Final

from ..designer import Control, SubflowControl
from ..explore import Result

_MAX_WINDOWS: Final[int] = 8
_MAX_CONDITIONS: Final[int] = 128
_MAX_ANCESTORS: Final[int] = 12
_STABLE: Final[frozenset[str]] = frozenset(
    {
        Control.SEARCH_TOOLBAR_TEXT_BOX,
        Control.RIGHT_PANEL,
        Control.STATUS_BAR,
        Control.VARIABLES_SIDE_PANEL_ITEM,
        Control.FLOW_STATUS_READY,
        SubflowControl.TAB_CONTROL,
        "ActionsSidePanelItem",
        "ExecutionDelayEditorDelayNumericUpDown",
    }
)


class Runtime:
    """Delegate native calls while retaining only verified structural controls."""

    def __init__(self, automation: Any, library: Any) -> None:
        """Own all references until replacement, eviction or MTA shutdown."""
        self.automation = automation
        self.library = library
        self.roots: OrderedDict[int, tuple[int, str, Any]] = OrderedDict()
        self.controls: dict[tuple[int, str], Any] = {}
        self.conditions: OrderedDict[tuple[int, str | int], Any] = OrderedDict()
        self.pages: dict[int, tuple[str, tuple[int, ...], Result]] = {}
        self.cache_requests: dict[tuple[str, ...], Any] = {}

    def __getattr__(self, name: str) -> Any:
        """Delegate ordinary UIA calls to the single native instance."""
        return getattr(self.automation, name)

    def close(self) -> None:
        """Release subordinate COM references before leaving the apartment."""
        self.pages.clear()
        self.controls.clear()
        self.roots.clear()
        self.conditions.clear()
        self.cache_requests.clear()

    def invalidate(self, hwnd: int) -> None:
        """Remove exactly one window and its structural controls."""
        self.pages.pop(hwnd, None)
        self.roots.pop(hwnd, None)
        self.controls = {k: v for k, v in self.controls.items() if k[0] != hwnd}

    def root(self, hwnd: int, pid: int, created: str) -> Any:
        """Reuse only an accessible root of the independently checked process lifetime."""
        cached = self.roots.get(hwnd)

        if cached and cached[:2] == (pid, created):
            try:
                node = cached[2]

                if node.CurrentProcessId == pid and node.CurrentNativeWindowHandle == hwnd:
                    self.roots.move_to_end(hwnd)
                    return node

            except Exception:
                pass

        self.invalidate(hwnd)
        node = self.automation.ElementFromHandle(hwnd)

        if node.CurrentProcessId != pid or node.CurrentNativeWindowHandle != hwnd:
            raise ValueError("Unexpected UIA root")

        self.roots[hwnd] = (pid, created, node)

        if len(self.roots) > _MAX_WINDOWS:
            self.invalidate(next(iter(self.roots)))

        return node

    def attached(self, node: Any, ancestor: Any, pid: int, key: str) -> bool:
        """Check a request-local control against its original owner without a subtree scan."""
        if node.CurrentProcessId != pid or node.CurrentAutomationId != key:
            return False

        walker = self.automation.RawViewWalker

        for _ in range(_MAX_ANCESTORS):
            node = walker.GetParentElement(node)

            if not node:
                break

            if self.automation.CompareElements(node, ancestor):
                return True

        return False

    def control(self, root: Any, key: str, locate: Callable[[], Any]) -> Any:
        """Reacquire a stale control without replaying an interaction."""
        if key not in _STABLE:
            return locate()

        hwnd = root.CurrentNativeWindowHandle
        binding = self.roots.get(hwnd)

        if not binding or binding[2] is not root:
            return locate()

        token = hwnd, key
        cached = self.controls.get(token)

        if cached is not None:
            try:
                if self.attached(cached, root, binding[0], key):
                    return cached

            except Exception:
                pass

            self.controls.pop(token, None)

        node = locate()

        if node and node.CurrentProcessId == binding[0] and node.CurrentAutomationId == key:
            self.controls[token] = node

        return node

    def CreatePropertyCondition(self, prop: int, value: Any) -> Any:
        """Reuse structural conditions only, excluding names and user values."""
        if prop not in (
            self.library.UIA_AutomationIdPropertyId,
            self.library.UIA_ClassNamePropertyId,
            self.library.UIA_ControlTypePropertyId,
        ) or not isinstance(value, str | int):
            return self.automation.CreatePropertyCondition(prop, value)

        key = prop, value

        if key not in self.conditions:
            self.conditions[key] = self.automation.CreatePropertyCondition(prop, value)

            if len(self.conditions) > _MAX_CONDITIONS:
                self.conditions.popitem(last=False)

        return self.conditions[key]

    def properties(self, *names: str) -> Any:
        """Reuse immutable cache definitions, never the returned property values."""
        if names not in self.cache_requests:
            request = self.automation.CreateCacheRequest()
            request.TreeScope = self.library.TreeScope_Element
            request.TreeFilter = self.automation.RawViewCondition

            for name in names:
                request.AddProperty(getattr(self.library, f"UIA_{name}PropertyId"))

            self.cache_requests[names] = request

        return self.cache_requests[names]
