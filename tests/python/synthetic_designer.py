"""Run the real stdio transport over a synthetic Designer for process-level tests."""

import asyncio
import os
import sys
from collections.abc import Callable
from functools import partial

from power_automate_mcp import editing, explore, management
from power_automate_mcp.access import load_policy
from power_automate_mcp.automation.library import View, resolve
from power_automate_mcp.automation.reading import Frame, read
from power_automate_mcp.automation.reading import Row as CanvasRow
from power_automate_mcp.canvas import Action, CanvasOutcome, CanvasPage
from power_automate_mcp.catalog import load_catalog
from power_automate_mcp.console import (
    Context,
    EnvironmentItem,
    Job,
    Operation,
    Page,
    Result,
    Row,
    Status,
)
from power_automate_mcp.console import Observation as LibraryObservation
from power_automate_mcp.environment import Evidence
from power_automate_mcp.modes import Mode
from power_automate_mcp.server import serve
from power_automate_mcp.sessions import Identity, Navigation, Scan, Sessions, Window
from power_automate_mcp.subflows import Dropdown, Entry, Observation, Tab, navigate
from power_automate_mcp.view import Panels, ViewUpdateResult


class FlatCanvas:
    """Expose only the visible rows of a long subflow to the production reader."""

    def __init__(self) -> None:
        """Keep scroll position across separate MCP requests."""
        self.total = 321
        self.window = 10
        self.offset = 6

    def observe(self) -> Frame:
        """Expose the total only upon reaching the end."""
        end = min(self.offset + self.window, self.total)
        rows = {
            i: CanvasRow(Action(position=i, name="Comment", block=None), i, True)
            for i in range(self.offset + 1, end + 1)
        }
        return Frame(
            rows=rows,
            size=self.total,
            total=self.total if end == self.total else None,
            scroll=100 * self.offset / (self.total - self.window),
            foreground=True,
            focus=0,
            unselected=True,
            tab=(3,),
            canvas=(4,),
        )

    def prepare_travel(self, ordinal: int | None) -> Callable[[], None]:
        """Materialize a requested row at the bottom of the viewport."""
        return partial(setattr, self, "offset", max(0, (ordinal or self.total) - self.window))

    def prepare_top(self) -> Callable[[], None]:
        """Allow the reader to return to the first visible row."""
        return partial(setattr, self, "offset", 0)

    def activate(self) -> None:
        """The window is already active."""
        raise AssertionError

    def prepare_toggle(self, position: int) -> Callable[[], None]:
        """A flat list has no blocks."""
        raise AssertionError

    def prepare_focus_canvas(self) -> Callable[[], None]:
        """Focus never leaves the canvas."""
        raise AssertionError


class Designer:
    """Model a fifth subflow that is initially closed."""

    def __init__(self) -> None:
        """Initialize deterministic synthetic evidence."""
        self.console_context = Context(
            hwnd=2,
            pid=3,
            created="start",
            runtime=[4],
            environment="Lab",
            account="synthetic_canary_987",
        )
        self.page: Page | None = None
        self.flows = [
            Row(name="Example", group="mine", state="stopped"),
            Row(name="Sample", group="mine", state="stopped"),
        ]
        self.templates = [Row(name="Published", group="mine", selectable=True)]
        self.target = Identity(
            pid=1,
            created="start",
            executable="synthetic_canary_987",
            desktop_session=1,
            hwnd=1,
            flow="Example",
            environment_name="Lab",
            runtime_id=[1],
        )
        self.names = ["Main", "Review", "Validate Customer", "Check", "End"]
        self.tabs = ["Main", "Check", "Review", "End"]
        self.current = "Main"
        self.review_canvas = FlatCanvas()
        self.actions_open = True
        self.favorite = False
        self.dispatched = False

    async def console(self, job: Job) -> Scan:
        """Supply deterministic library transitions to the installed MCP transport."""
        op = job.operation
        rows: list[Row] = []
        windows: list[Window] = []
        status: Status
        changed: bool | None = None
        complete = None
        choices: list[EnvironmentItem] = []

        if op == Operation.OPEN:
            changed = self.page is None
            status = "opened" if changed else "reused"
            self.page = self.page or "home"

        elif job.context != self.console_context:
            status = "CONTEXT_CHANGED"

        elif op == Operation.CURRENT:
            status = "current"

        elif op == Operation.ENVIRONMENTS:
            choices = [
                EnvironmentItem(
                    name=name, active=name == self.console_context.environment, enabled=True
                )
                for name in ("Lab", "Second")
                if job.query.casefold() in name.casefold()
            ]
            complete = True
            status = "listed"

        elif op == Operation.SWITCH:
            assert job.name
            changed = job.name != self.console_context.environment
            self.console_context = self.console_context.model_copy(update={"environment": job.name})
            status = "selected"

        elif op == Operation.NAVIGATE:
            status = "navigated"
            changed = self.page != job.page
            self.page = job.page

        elif op == Operation.REFRESH:
            status = "refreshed"

        elif op in (Operation.FLOWS, Operation.TEMPLATES):
            self.page = "flows" if op == Operation.FLOWS else "templates"
            population = self.flows if op == Operation.FLOWS else self.templates
            rows = [
                r
                for r in population
                if job.query.casefold() in r.name.casefold() and job.group == r.group
            ]
            complete = True
            status = "listed"

        elif op == Operation.TEMPLATE:
            assert job.destination
            self.page = "templates"
            rows = [Row(name=job.destination, group="mine")]
            self.templates.extend(rows)
            status = "template_created"

        elif op == Operation.CREATE:
            self.page = "templates" if job.template else "flows"
            assert job.destination

            if job.template and job.template.selectable is not True:
                status = "TEMPLATE_UNAVAILABLE"

            else:
                self.target = self.target.model_copy(
                    update={
                        "flow": job.destination,
                        "hwnd": self.target.hwnd + 1,
                        "environment_name": self.console_context.environment,
                    }
                )
                windows = (await self.scan()).windows
                status = "created"

        else:
            assert job.name
            self.page = "flows"
            target = resolve(View(self.flows, True), job.name, job.expected)

            if op == Operation.EDIT:
                status = "editing"
                self.target = self.target.model_copy(
                    update={
                        "flow": target.name,
                        "environment_name": self.console_context.environment,
                    }
                )
                windows = (await self.scan()).windows

            elif op == Operation.COPY:
                rows = [target.model_copy(update={"name": job.destination or "Copy"})]
                self.flows.extend(rows)
                status = "copied"

            else:
                if op == Operation.RENAME:
                    updated = target.model_copy(update={"name": job.destination})
                    status = "renamed"

                elif op == Operation.RUN:
                    updated = target.model_copy(update={"state": "running"})
                    status = "started"

                else:
                    updated = target.model_copy(update={"state": "stopped", "run": None})
                    status = "stopped" if target.state == "running" else "already_stopped"

                self.flows[self.flows.index(target)] = updated
                rows = [updated]

                if op == Operation.RUN and target.name != "Sample":
                    rows = [updated.model_copy(update={"run": "private", "flow_key": "flow"})]

        if status in (
            "created",
            "editing",
            "started",
            "stopped",
            "copied",
            "renamed",
            "template_created",
        ):
            changed = True

        elif status == "already_stopped":
            changed = False

        result = Result(
            status=status,
            page=self.page,
            complete=complete,
            changed=changed,
            environments=choices,
            dispatched=status == "refreshed" or (bool(changed) and op != Operation.NAVIGATE),
            saved=True if status == "template_created" else None,
            listed=True if status in ("template_created", "renamed", "copied") else None,
            requested_name_matched=True
            if status in ("renamed", "copied") and job.destination
            else None,
        )
        return Scan(
            console=LibraryObservation(context=self.console_context, result=result, rows=rows),
            windows=windows,
        )

    async def scan(self, request: Navigation | None = None) -> Scan:
        """Exercise identity checks and the production selection policy."""
        if request and not request.inspect:
            if request.target != self.target:
                return Scan(failure="TARGET_CHANGED")

            if request.exploration:
                job = Navigation.model_validate_json(request.model_dump_json()).exploration
                assert job
                operation = job.request

                if isinstance(operation, editing.Cut):
                    # Exercise session projection for a verified gap with and without publication.
                    published = operation.position == 1
                    status = "cut" if published else "partial"
                    report = editing.Report(
                        status=status,
                        subflow=operation.subflow,
                        dispatched=True,
                        changed=True,
                        previous_total=2,
                        current_total=1,
                        start=operation.position,
                        count=1,
                        removed=1,
                        clipboard="published" if published else "external",
                        reason=None if published else "CLIPBOARD_CHANGED",
                    )
                    observed = explore.Observation(
                        result=explore.Edited(status=status, report=report),
                        action_copy=editing.Receipt.observe((1, 0), "# Private", 1)
                        if published
                        else None,
                        command_digest=job.digest(),
                    )

                    return Scan(
                        exploration=explore.Observation.model_validate_json(
                            observed.model_dump_json()
                        )
                    )

                if isinstance(operation, editing.Copy | editing.Paste):
                    copying = isinstance(operation, editing.Copy)
                    receipt = editing.Receipt.observe((1, 0), "# Private", 1)
                    assert copying or job.action_copy == receipt

                    report = editing.Report(
                        status="copied" if copying else "pasted",
                        subflow=operation.subflow,
                        dispatched=True,
                        changed=not copying,
                        previous_total=1,
                        current_total=1 if copying else 2,
                        start=1,
                        count=1,
                        removed=0,
                        clipboard="published",
                    )
                    observed = explore.Observation(
                        result=explore.Edited(status=report.status, report=report),
                        action_copy=receipt
                        if copying
                        else receipt.model_copy(update={"generation": 2}),
                        command_digest=job.digest(),
                    )

                    return Scan(
                        exploration=explore.Observation.model_validate_json(
                            observed.model_dump_json()
                        )
                    )

                if isinstance(operation, management.Panel | management.Favorite):
                    if isinstance(operation, management.Panel):
                        entries = [
                            management.Entry(kind="category", path=[], name="Text"),
                            management.Entry(
                                kind="action",
                                path=["Text"],
                                name="Replace text",
                                automation_id="Text.Replace",
                                favorite=self.favorite,
                            ),
                        ]
                        managed = explore.Managed(
                            status="listed", entries=entries, returned=2, total=2, complete=True
                        )

                    else:
                        assert job.entry and job.entry.automation_id == "Text.Replace"
                        changed = self.favorite != operation.favorite
                        self.favorite = operation.favorite
                        managed = explore.Managed(
                            status="confirmed",
                            favorite=self.favorite,
                            changed=changed,
                            dispatched=changed,
                        )

                    return Scan(
                        exploration=explore.Observation(result=managed, command_digest=job.digest())
                    )

                assert isinstance(operation, explore.Definition)
                text = "FUNCTION Review\r\nEND FUNCTION\r\n"

                if isinstance(operation, explore.Robin):
                    repeats = 100000 if operation.subflow == "Large" else 321
                    text = '/# Unicode 客戶\r\n"example" #/\r\n' * repeats

                copied = explore.Result(
                    status="copied",
                    robin=text,
                    clipboard="published",
                    subflow=operation.subflow,
                    selected=list(range(1, repeats + 1))
                    if isinstance(operation, explore.Robin)
                    else None,
                )
                return Scan(
                    exploration=explore.Observation(
                        result=copied,
                        logical_count=repeats if isinstance(operation, explore.Robin) else None,
                    )
                )

            if request.update:
                command = Navigation.model_validate_json(
                    request.model_dump_json(exclude_unset=True)
                )
                assert command.update and command.update.panels
                panels = command.update.panels
                assert panels.model_fields_set == {"actions"} and panels.actions is not None
                changed = self.actions_open != panels.actions
                self.actions_open = panels.actions
                return Scan(
                    update=ViewUpdateResult(
                        status="updated" if changed else "unchanged",
                        changed=changed,
                        applied=["panels.actions"] if changed else [],
                        active_subflow=self.current,
                        panels=Panels(actions=self.actions_open),
                    )
                )

            if request.canvas:
                if request.name != self.current:
                    return Scan(canvas=CanvasOutcome(diagnostics=["SELECT_SUBFLOW_FIRST"]))

                if self.current == "Review":
                    command = Navigation.model_validate_json(request.model_dump_json())
                    assert command.canvas
                    result = Scan(canvas=read(self.review_canvas, command.canvas))
                    return Scan.model_validate_json(result.model_dump_json())

                page = request.canvas.interval
                rows = [
                    Action(position=i, name="Comment", block=None)
                    for i in range(page.start, min(page.end, 31) + 1)
                ]
                return Scan(
                    canvas=CanvasOutcome(
                        page=CanvasPage(
                            interval=page,
                            items=rows,
                            total=31,
                            tab=[1],
                            canvas=[2],
                            visible=[],
                            projected_size=31,
                        )
                    )
                )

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
    if sys.argv[1:2] == ["--disabled-desktop"]:
        from power_automate_mcp.__main__ import _serve
        from power_automate_mcp.modes import Settings

        _serve(Settings(Mode(sys.argv[2]), False, None))
        sys.exit(0)

    designer = Designer()
    mode = Mode(sys.argv[1]) if len(sys.argv) > 1 else Mode.FULL
    policy = load_policy(os.environ.get("POWER_AUTOMATE_MCP_POLICY"))
    sessions = Sessions(designer, policy=policy, console_scan=designer.console)
    asyncio.run(serve(load_catalog(), sessions, mode))
