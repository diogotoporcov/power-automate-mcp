"""Run the real stdio transport over a synthetic Designer for process-level tests."""

import asyncio

from power_automate_mcp.catalog import load_catalog
from power_automate_mcp.environment import Evidence
from power_automate_mcp.server import serve
from power_automate_mcp.sessions import Identity, Navigation, Scan, Sessions, Window
from power_automate_mcp.subflows import Dropdown, Entry, Observation, Tab, navigate


class Designer:
    """Model a fifth subflow that is initially closed."""

    def __init__(self) -> None:
        """Initialize deterministic synthetic evidence."""
        self.target = Identity(
            pid=1,
            created="start",
            executable="synthetic_canary_987",
            desktop_session=1,
            hwnd=1,
            flow="Example",
            runtime_id=[1],
        )
        self.names = ["Main", "Review", "Validate Customer", "Check", "End"]
        self.tabs = ["Main", "Check", "Review", "End"]
        self.current = "Main"
        self.dispatched = False

    async def scan(self, request: Navigation | None = None) -> Scan:
        """Exercise identity checks and the production selection policy."""
        if request:
            if request.target != self.target:
                return Scan(failure="TARGET_CHANGED")

            self.dispatched = False

            return Scan(outcome=navigate(self, request.name))

        window = Window(
            identity=self.target,
            active_tab=self.current,
            blocked=False,
            foreground=True,
            evidence=Evidence(),
        )

        return Scan(windows=[window])

    def observe(self) -> Observation:
        """Report open tabs separately from available entries."""
        return Observation(
            entries=[Entry(name=n, display=n) for n in self.names],
            tabs=[Tab(display=n, selected=n == self.current) for n in self.tabs],
            expected_count=len(self.names),
            tabs_complete=True,
            selection=[self.current],
        )

    def activate(self, name: str, before: Observation) -> None:
        """Open a tab only when necessary."""
        self.dispatched = True

        if name not in self.tabs:
            self.tabs.append(name)

        self.current = name

    def readback(self, before: Observation) -> Observation:
        """Read independent state after selection."""
        return self.observe()

    def restore(self) -> Dropdown:
        """No popup is needed for synthetic data."""
        return "unchanged"


if __name__ == "__main__":
    asyncio.run(serve(load_catalog(), Sessions(Designer())))
