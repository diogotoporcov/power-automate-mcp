"""Observe and confirm draft transitions without replaying a native effect."""

from collections.abc import Callable
from time import monotonic
from typing import Any, Final, Literal

from .. import deadlines
from ..console import Blocked, Job, Operation
from ..designer import Control, designers
from ..lifecycle import Command, Persistence, Result
from ..sessions import Navigation, Scan
from . import commands, execution
from .console import Desktop, invoke
from .library import Library, resolve, visible
from .uia import UiaError
from .windows import _inspect, _tab, _view_evidence

_OPERATION_S: Final[float] = 30.0
_HISTORY_S: Final[float] = 4.0
_CLOSE_S: Final[float] = 8.0


class _Lifecycle:
    """Keep one command, its verified owner and any completed step together."""

    def __init__(self, d: Desktop, request: Navigation, guard: Callable[[], Any]) -> None:
        assert request.lifecycle
        self.d = d
        self.job: Command = request.lifecycle
        self.target = request.target
        self.guard = guard
        self.completed: Literal["saved", "discarded"] | None = None
        self.language = request.language.observed
        self.labels = (
            None if request.language.conflict else designers().get(request.language.observed or "")
        )
        self.copy = commands.FlowSave()

    def label(self, key: str) -> str:
        if not self.labels or not (text := self.labels.workspace.get(key)):
            raise Blocked("UNAVAILABLE")

        return text

    def state(self) -> Persistence:
        d = self.d
        root = self.guard()
        states: list[Persistence] = []
        view = _view_evidence(d.uia, d.lib, root, persistence=states)

        if not states:
            return Persistence()

        if view.execution_status != "ready" and (
            states[0].save_state != "saved" or not visible(d.find(root, Control.SAVED))
        ):
            return Persistence()

        return states[0]

    def history(self) -> Persistence:
        d = self.d
        root = self.guard()
        item = d.required(d.required(root, Control.RIGHT_PANEL), Control.HISTORY)
        pattern = d.pattern(item, "ExpandCollapse")

        if not pattern or not visible(item) or not item.CurrentIsEnabled:
            raise Blocked("UNAVAILABLE")

        if pattern.CurrentExpandCollapseState == d.lib.ExpandCollapseState_Collapsed:
            self.guard()
            pattern.Expand()

        def observed() -> Persistence | None:
            state = self.state()
            return state if state.has_unsaved_changes is not None else None

        return d.wait(observed, "UNAVAILABLE", _HISTORY_S)

    def publish(self) -> Result:
        """Submit once, independently of draft history or the last published version."""
        d = self.d
        title = self.label("flow_title").format(flow=self.target.flow)
        root = self.guard()

        if root.CurrentName != title:
            raise Blocked("UNAVAILABLE")

        button = execution.toolbar_button(d.uia, d.lib, root, Control.PUBLISH)

        if button.CurrentName != self.label("publish"):
            raise Blocked("UNAVAILABLE")

        progress = Control.SAVING, self.label("publishing")
        receipt = Control.SAVED, self.label("published")
        before = execution.document_status(d.uia, d.lib, root)

        if not before or before[0] not in (
            Control.FLOW_STATUS_READY,
            Control.SAVED,
            Control.FLOW_STATUS_ERRORS,
            Control.RUNTIME_ERROR,
        ):
            raise Blocked("BLOCKED")

        current = self.guard()

        if current.CurrentName != title or not d.uia.CompareElements(
            button, execution.toolbar_button(d.uia, d.lib, current, Control.PUBLISH)
        ):
            raise Blocked("CONTEXT_CHANGED")

        d.dispatch(button, effect=True)
        accepted = False

        def published() -> bool | None:
            nonlocal accepted
            owner = self.guard()

            if owner.CurrentName != title:
                raise Blocked("CONTEXT_CHANGED")

            status = execution.document_status(d.uia, d.lib, owner)
            accepted |= status == progress

            if status == receipt and (before != receipt or accepted):
                return True

            if (
                status
                and status[0] in (Control.SAVING, Control.SAVED)
                and status not in (progress, before)
            ):
                raise Blocked("EFFECT_UNKNOWN")

            return None

        d.wait(published, "EFFECT_UNKNOWN")
        return Result(status="published", dispatched=True)

    def change(self, save: bool) -> None:
        d = self.d
        root = self.guard()

        if save:
            button = d.required(d.required(root, Control.DRAFT), Control.BUTTON)

            if button.CurrentName != self.label("save_draft") or visible(
                d.find(root, Control.SAVED)
            ):
                raise Blocked("UNAVAILABLE")

        else:
            panel = d.required(root, Control.RIGHT_PANEL)
            versions = d.required(panel, Control.VERSIONS)
            button = d.required(versions, Control.DISCARD)

        if (
            button.CurrentControlType != d.lib.UIA_ButtonControlTypeId
            or not visible(button)
            or button.CurrentProcessId != self.target.pid
            or self.state().has_unsaved_changes is not True
        ):
            raise Blocked("UNAVAILABLE")

        self.guard()
        d.dispatch(button, effect=True)

        def confirmed() -> bool | None:
            try:
                current = self.guard()

                if save and execution.document_status(d.uia, d.lib, current) != (
                    Control.SAVED,
                    self.label("draft_saved"),
                ):
                    return None

                if self.state().has_unsaved_changes is not False:
                    return None

                if not _tab(d.uia, d.lib, self.guard())[0]:
                    return None

                return True

            except Exception:
                # Discard reloads the document and can briefly remove the toolbar.
                return None

        d.wait(confirmed, "EFFECT_UNKNOWN")
        self.completed = "saved" if save else "discarded"

    def close(self) -> Result:
        d = self.d
        target = self.target
        hwnd = target.hwnd
        pattern = d.pattern(self.guard(), "Window")

        if not pattern:
            raise Blocked("UNAVAILABLE")

        close = pattern.Close

        if not callable(close):
            raise Blocked("UNAVAILABLE")

        self.guard()

        if self.state().has_unsaved_changes is not False:
            raise Blocked("UNAVAILABLE")

        self.guard()

        if not d.gui.IsWindow(hwnd):
            raise Blocked("CONTEXT_CHANGED")

        invoke(d, close, effect=True)
        until = monotonic() + _CLOSE_S
        destroyed = False

        def check_budget() -> None:
            if d.check_cancelled:
                d.check_cancelled()

            if monotonic() >= min(until, d.deadline) or deadlines.expired():
                raise Blocked("EFFECT_UNKNOWN")

        def outcome() -> Result | None:
            nonlocal destroyed
            check_budget()

            if not d.gui.IsWindow(hwnd):
                destroyed = True

                try:
                    scan = _inspect(d.uia, d.lib, metadata=False)

                except Exception as error:
                    if getattr(error, "hresult", None) == UiaError.ELEMENT_NOT_AVAILABLE:
                        return None

                    raise

                if (
                    scan.failure
                    or d.gui.IsWindow(hwnd)
                    or any(
                        w.identity.flow == target.flow
                        and w.identity.compatible(target.environment_name)
                        for w in scan.windows
                    )
                ):
                    raise Blocked("EFFECT_UNKNOWN")

                check_budget()
                return Result(
                    status="closed", dispatched=True, completed_before_close=self.completed
                )

            if destroyed:
                # A reused handle cannot authorize a dialog on the replacement.
                raise Blocked("EFFECT_UNKNOWN")

            if not d.gui.IsWindowEnabled(hwnd):
                dialog = commands._owned(d, hwnd, target.pid, False)

                if (
                    dialog
                    and dialog.CurrentAutomationId == Control.DIALOG_WINDOW
                    and d.required(dialog, commands.Control.HEADING).CurrentName
                    == self.label("unsaved_title")
                ):
                    buttons = [
                        b
                        for b in d.nodes(dialog, "Button")
                        if b.CurrentName == self.label("cancel_close") and visible(b)
                    ]

                    if len(buttons) != 1 or not d.uia.CompareElements(
                        commands._owned(d, hwnd, target.pid, False), dialog
                    ):
                        raise Blocked("EFFECT_UNKNOWN")

                    d.dispatch(buttons[0])
                    d.wait(lambda: True if d.gui.IsWindowEnabled(hwnd) else None, "EFFECT_UNKNOWN")
                    self.guard()
                    return Result(
                        status="CLOSE_CANCELLED",
                        dispatched=True,
                        completed_before_close=self.completed,
                    )

            return None

        return d.wait(outcome, "EFFECT_UNKNOWN", _CLOSE_S)

    def save_as(self) -> Result:
        d = self.d
        target = self.target
        name = self.job.name

        if (
            not name
            or not d.context
            or d.context.environment != target.environment_name
            or d.discover() != d.context.hwnd
        ):
            return Result(status="INVALID_CONSOLE", dispatched=False)

        d.page = d.wait(lambda: d.ready(self.job.context.hwnd) if self.job.context else None)
        library = Library(d)
        before = library.read(False, "mine")
        commands._available(before, name)
        source = resolve(before, target.flow)

        if source.state != "editing":
            raise Blocked("CONTEXT_CHANGED")

        windows = commands._designer_scan(d, all_environments=True)
        self.copy.observe(windows, target, name)
        compatible = [w for w in windows if w.identity.compatible(target.environment_name)]
        window = commands.designer([], compatible, target.flow, False)

        if not window or window.identity != target:
            raise Blocked("BIND_FAILED")

        root = self.guard()
        draft = d.required(d.required(root, Control.DRAFT), Control.BUTTON)

        if (
            not visible(draft)
            or draft.CurrentName != self.label("save_draft")
            or _view_evidence(d.uia, d.lib, root).execution_status != "ready"
        ):
            raise Blocked("BLOCKED")

        # The Designer owns the menu, type picker and receipt. Restore Console
        # language evidence before checking the destination in My flows.
        console_language = d.language
        d.language = self.language
        dialog = commands._save_as_dialog(d, window)

        def flow(option: Any) -> bool:
            texts = d.nodes(option, "Text")
            return len(texts) == 1 and texts[0].CurrentName == self.label("flow_type")

        def verify(form: Any) -> None:
            if (
                form.CurrentAutomationId != Control.DIALOG_WINDOW
                or not d.find(form, commands.Control.TEMPLATE_TYPE)
                or not commands._type_selected(d, form, flow)
            ):
                raise Blocked("UNAVAILABLE")

        try:
            commands._submit(
                d,
                dialog,
                name,
                Operation.COPY,
                save_as=window,
                verify_flow=verify,
                evidence=self.copy,
            )

        finally:
            d.language = console_language

        if not self.copy.saved:
            raise Blocked("EFFECT_UNKNOWN")

        def listed() -> bool | None:
            view = library.read(False, "mine", name)

            if not view.complete or not any(row.name == name for row in view.rows):
                return None

            resolve(view, name)
            return True

        d.wait(listed, "EFFECT_UNKNOWN")
        resolve(library.read(False, "mine", target.flow), target.flow)
        return Result(status="created", dispatched=True)

    def run(self) -> Result:
        d = self.d
        target = self.target
        op = self.job.operation

        if not target.environment_name or d.gui.IsIconic(target.hwnd):
            raise Blocked("BLOCKED")

        scan = _inspect(d.uia, d.lib, metadata=False)
        matches = [
            w.identity
            for w in scan.windows
            if w.identity.flow == target.flow and w.identity.compatible(target.environment_name)
        ]

        if scan.failure or matches != [target] or not _tab(d.uia, d.lib, self.guard())[0]:
            raise Blocked("BIND_FAILED")

        if op == "publish":
            return self.publish()

        if op == "save_as":
            assert self.job.name
            self.copy.observe(scan.windows, target, self.job.name)
            return self.save_as()

        state = self.history()

        if state.has_unsaved_changes is True:
            if op == "close" and self.job.on_unsaved == "refuse":
                return Result(status="UNSAVED_CHANGES", dispatched=False)

            self.change(op == "save" or self.job.on_unsaved == "save")

        elif state.has_unsaved_changes is not False:
            raise Blocked("UNAVAILABLE")

        if op == "close":
            return self.close()

        if self.completed:
            return Result(status=self.completed, dispatched=True)

        return Result(status="already_saved" if op == "save" else "no_changes", dispatched=False)

    def failure(self, error: Exception) -> Result:
        if self.copy.saved:
            return Result(status="SAVED_UNLISTED", dispatched=True)

        if self.d.sent:
            return Result(
                status="EFFECT_UNKNOWN", dispatched=True, completed_before_close=self.completed
            )

        if isinstance(error, Blocked):
            if error.status == "NAME_CONFLICT":
                return Result(status="NAME_CONFLICT", dispatched=False)

            if error.status == "COMMAND_DISABLED":
                return Result(status="COMMAND_DISABLED", dispatched=False)

            if error.status == "BLOCKED":
                return Result(status="DESIGNER_BLOCKED", dispatched=False)

            if error.status == "UNAVAILABLE":
                return Result(status="STATE_UNKNOWN", dispatched=False)

        return Result(status="UNAVAILABLE", dispatched=False)


def execute(
    uia: Any,
    lib: Any,
    request: Navigation,
    guard: Callable[[], Any],
    check_cancelled: Callable[[], None],
) -> Scan:
    """Use the existing UIA and Console command boundary on the worker thread."""
    assert request.lifecycle
    d = Desktop(uia, lib, Job(operation=Operation.COPY, context=request.lifecycle.context))
    d.check_cancelled = check_cancelled
    d.deadline = monotonic() + _OPERATION_S
    operation = _Lifecycle(d, request, guard)

    try:
        result = operation.run()

    except Exception as error:
        result = operation.failure(error)

    before = operation.copy.before if result.status == "created" else None
    return Scan(lifecycle=result, save_as_before=before)
