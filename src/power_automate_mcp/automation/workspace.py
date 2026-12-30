"""Compose Designer observations and copy operations inside a single verified worker."""

from collections.abc import Callable
from contextlib import suppress

from .. import deadlines
from .. import editing as ed
from .. import management as m
from ..designer import WORKSPACE as LABEL
from ..designer import Control as C
from ..designer import SubflowControl
from ..explore import (
    Definition,
    Errors,
    Expand,
    Goto,
    Job,
    Managed,
    Observation,
    Result,
    Robin,
    Search,
    Select,
    Usages,
    Variables,
)
from ..robin import body_matches, definition_matches
from .clipboard import Clipboard
from .functions import Functions
from .panels import Refused, dispatch, require, wait
from .selection import verify_recursive


class Workspace(Functions):
    """Own native state only for one compound operation."""

    def run_job(self, job: Job) -> Observation:
        """Keep uncertain outcomes private and never replay an uncertain dispatch."""
        if isinstance(job.request, ed.Request):
            from .authoring import Editor

            return Editor(self, job, job.request).run()

        managed = isinstance(job.request, m.Request)
        digest = job.digest() if managed else None

        try:
            self.window.restore()

            if not isinstance(job.request, Search):
                self.activate()

            self._root()
            if job.entry and job.peer:
                self.verified_peer(job.entry, job.peer)

            result = self._execute(job)

            if managed:
                self.dismiss()
                self.front()

                peers = getattr(self, "peers", []) if isinstance(job.request, m.Elements) else []
                return Observation(
                    result=result, command_digest=digest, receipt=self.receipt, peers=peers
                )

            if isinstance(job.request, Search):
                self.search_root()

            else:
                self.front()

            revision = (
                self.fingerprint() if result.status == "selected" and result.selected else None
            )

            count = None

            if isinstance(job.request, Robin) and result.robin:
                count = self._logical_count(result.selected or [])

            elif isinstance(job.request, Select) and job.request.mode == "all" and result.selected:
                # all_positions already compared the last margin with the live subflow total.
                count = self._logical_count(result.selected)

            variable_peers = self.variable_peers if isinstance(job.request, Variables) else []
            return Observation(
                result=result, revision=revision, logical_count=count, peers=variable_peers
            )

        except Refused as problem:
            if isinstance(job.request, m.Browse | m.Mutation):
                return Observation(
                    result=Managed(
                        status=str(problem),
                        dispatched=self.sent,
                        changed=None if self.sent else False,
                    ),
                    command_digest=digest,
                )

            return Observation(result=Result(status=str(problem)), command_digest=digest)

        except Exception:
            if not isinstance(job.request, m.Browse | m.Mutation):
                raise

            return Observation(
                result=Managed(
                    status="EFFECT_UNKNOWN" if self.sent else "AUTOMATION_FAILED",
                    dispatched=self.sent,
                    changed=None if self.sent else False,
                ),
                command_digest=digest,
            )

        finally:
            if managed or isinstance(job.source, m.Usage):
                self.dismiss()

    def _inventory(self, job: Job) -> Result:
        r = job.source or job.request
        self.lookup = job.hit
        self.offset = job.offset

        if isinstance(r, Search | Usages | m.Usage):
            self.page = r.model_copy(update={"cursor": None}).model_dump_json()
            self.limit = r.limit

        if isinstance(r, Search):
            return self.search(r)

        if isinstance(r, Variables):
            return self.variables(r)

        if isinstance(r, Usages) and job.variable:
            return self.usages(job.variable)

        if isinstance(r, m.ElementUsages) and job.entry:
            return self.element_usages(job.entry)

        if isinstance(r, m.SubflowUsages):
            return self.function_usages(r.subflow)

        if isinstance(r, Errors):
            return self.diagnostics(r)

        raise Refused("INVALID_REQUEST")

    def _execute(self, job: Job) -> Result:
        r = job.request

        if isinstance(r, m.Browse | m.Mutation):
            return self.manage(r, job)

        if isinstance(r, Search | Variables | Usages | Errors | m.Usage):
            return self._inventory(job)

        if isinstance(r, Goto):
            name = r.subflow
            n = r.position

            if job.hit:
                result = self._inventory(job)
                require(result.items.count(job.hit) == 1, "STALE_REFERENCE")
                name = job.hit.subflow
                n = job.hit.position

            if not name or not n:
                raise Refused("UNKNOWN_LOCATION")

            self.switch(name)
            return self.goto(n)

        if isinstance(r, Robin) and r.scope == "selection":
            self.name = r.subflow
            self._locate()

        else:
            self.switch(r.subflow)

        if isinstance(r, Expand):
            return self.expand(r)

        if isinstance(r, Select):
            selected = self.choose(r)
            return Result(status="selected", subflow=self.name, selected=selected)

        if isinstance(r, Robin):
            return self._body(r, job)

        assert isinstance(r, Definition)
        return self._definition(r)

    def _logical_count(self, selected: list[int]) -> int:
        expected = len(selected)

        for n in selected:
            block = self.selection_rows[n].action.block

            if block and block.expanded is False and block.end_position:
                expected += block.end_position - n - 1

        return expected

    def _body(self, r: Robin, job: Job) -> Result:
        clipboard = Clipboard(self.pid)
        total = self.total()

        if r.scope == "selection":
            selected = self.selected()
            require(selected, "EMPTY_SELECTION")

            if job.selection:
                require(
                    job.selection == selected and self.fingerprint() == job.revision,
                    "STALE_REFERENCE",
                )

        else:
            if r.end and r.end <= total:
                self._reveal(r.end)
                row = self.observe().rows.get(r.end)

                if row and row.action.block and row.action.block.expanded is False:
                    self.expand(
                        Expand(
                            session_id=r.session_id,
                            subflow=r.subflow,
                            position=r.end,
                            expanded=True,
                        )
                    )

            selected = self.choose(
                Select(
                    session_id=r.session_id,
                    subflow=r.subflow,
                    mode=r.scope,
                    start=r.start,
                    end=r.end,
                ),
                recursive=True,
            )

        revision = self.fingerprint()

        def check() -> None:
            self._locate()
            require(
                total == self.total()
                and self.selected() == selected
                and revision == self.fingerprint(),
                "SELECTION_CHANGED",
            )
            frame = self.observe()
            verify_recursive(selected, self.selection_rows, sparse=r.scope == "selection")

            if frame.size != total and r.scope != "all":
                require(not self.uncertain_blocks, "RECURSIVE_COPY_UNCONFIRMED")

            self._focus_selection()

        def prepare() -> Callable[[], object]:
            check()

            return self.prepare_key(ord("C"))

        def perform(press: Callable[[], object]) -> None:
            def send() -> None:
                clipboard.unchanged()
                require(self.fingerprint() == revision, "SELECTION_CHANGED")
                clipboard.unchanged()
                require(self.gui.GetForegroundWindow() == self.hwnd, "FOCUS_CHANGED")
                require(not deadlines.expired(), "COPY_TIMEOUT")
                dispatch(press)

            self.modified(self.window.con.VK_CONTROL, send)

        def confirm(text: str) -> None:
            check()
            count = self._logical_count(selected)
            require(r.scope != "all" or count == total, "COPY_UNCONFIRMED")
            require(body_matches(text, count), "COPY_UNCONFIRMED")

        result = clipboard.copy(prepare, confirm, perform=perform)

        return result.model_copy(update={"selected": selected, "subflow": self.name})

    def _definition(self, r: Definition) -> Result:
        dropdown = self._pattern(self.one(SubflowControl.DROPDOWN_BUTTON), "ExpandCollapse")
        require(dropdown.CurrentExpandCollapseState == self.lib.ExpandCollapseState_Collapsed)
        expand = dropdown.Expand
        require(not deadlines.expired(), "COPY_TIMEOUT")
        dispatch(expand)

        def prepare() -> Callable[[], object]:
            lists = wait(lambda: self.by_id(SubflowControl.LIST_VIEW))
            require(len(lists) == 1)
            matches = [
                x
                for x in self.find(lists[0], "ClassName", "ListBoxItem", direct=True)
                if self.one(SubflowControl.NAME_TEXT, x).CurrentName == r.subflow
            ]
            require(len(matches) == 1, "SUBFLOW_UNCONFIRMED")
            item = matches[0]
            require(not item.CurrentIsOffscreen)
            item.SetFocus()
            wait(
                lambda: (
                    item.CurrentHasKeyboardFocus
                    and self.by_id(C.SUB_FLOW_ITEM_CONTEXT_BUTTON_MORE_ACTIONS, item)
                ),
                "SUBFLOW_COPY_UNAVAILABLE",
            )
            require(self.one(SubflowControl.NAME_TEXT, item).CurrentName == r.subflow)
            button = self.one(C.SUB_FLOW_ITEM_CONTEXT_BUTTON_MORE_ACTIONS, item)
            self.front()
            open_menu = self._pattern(button, "Invoke").Invoke
            require(not deadlines.expired(), "COPY_TIMEOUT")
            dispatch(open_menu)
            commands = wait(lambda: self.by_id(C.SUB_FLOW_ITEM_CONTEXT_MENU_COPY))
            require(
                len(commands) == 1
                and commands[0].CurrentIsEnabled
                and commands[0].CurrentName == LABEL["copy"],
                "COMMAND_DISABLED",
            )
            self.front()
            self._selected()

            invoke = self._pattern(commands[0], "Invoke").Invoke

            return lambda: invoke()

        def confirm(text: str) -> None:
            self.front()
            self._selected()
            require(definition_matches(text, r.subflow), "DEFINITION_UNCONFIRMED")

        try:
            result = Clipboard(self.pid).copy(prepare, confirm)
            return result.model_copy(update={"subflow": self.name})

        finally:
            with suppress(Exception):
                if self.by_id(SubflowControl.LIST_VIEW, self.front()):
                    self._pattern(
                        self.one(SubflowControl.DROPDOWN_BUTTON), "ExpandCollapse"
                    ).Collapse()
