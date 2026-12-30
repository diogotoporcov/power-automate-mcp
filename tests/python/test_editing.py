"""Exercise authoring with synthetic Designer evidence."""

import weakref
from collections.abc import Callable
from contextlib import nullcontext
from contextvars import ContextVar
from unittest.mock import Mock, patch

import pytest
from pydantic import ValidationError

from power_automate_mcp import deadlines
from power_automate_mcp import editing as ed
from power_automate_mcp import explore as e
from power_automate_mcp.automation import authoring
from power_automate_mcp.automation.authoring import Editor, compare
from power_automate_mcp.automation.clipboard import Clipboard
from power_automate_mcp.automation.panels import Panels, Refused
from power_automate_mcp.automation.reading import Row
from power_automate_mcp.automation.selection import Selection
from power_automate_mcp.canvas import Action, Block
from power_automate_mcp.designer import CanvasControl, Control
from power_automate_mcp.robin import actions, balanced

BLOCK = (
    "**REGION Outer\nIF 1 = 1 THEN\n# Inner\nELSE IF 1 = 2 THEN\n# B\nELSE\n# C\nEND\n**ENDREGION"
)


@pytest.mark.parametrize(
    "text",
    [
        BLOCK,
        "LOOP Index FROM 1 TO 2 STEP 1\nEND",
        "LOOP FOREACH Item IN [1, 2]\nEND",
        "BLOCK B\nON BLOCK ERROR\n THROW ERROR\n END\n# X\nEND",
        "**REGION Test\n**REGION Deep\n**ENDREGION\n**ENDREGION",
        "@@EnableLogging: 'False'\nDISABLE SET Value TO 2 + 3",
        "/# One\nEND\nTwo #/",
        "SET V TO $'''caf?\n   END\n?'''",
        "Some.Module.Action Value: Item",
    ],
)
def test_units(text: str) -> None:
    """Count real margins without trimming literal interiors."""
    rows = actions(text)
    assert balanced(rows) == len(rows)
    assert actions("\r\n   " + text + "\r\n") == rows

    if "THROW" in text:
        assert len(rows) == 3

    if "?" in text:
        assert len(rows) == 1 and "   END" in rows[0]


@pytest.mark.parametrize(
    "text",
    [
        "END",
        "ELSE",
        "IF A THEN\n# swallowed",
        "**REGION X\nEND",
        "FUNCTION Main",
        "@@X: 1",
        "/# missing",
        "BLOCK Bad\nON BLOCK ERROR\nTHROW",
        "IF A THEN\nELSE\nELSE\nEND",
        "SWITCH X",
        "**ENDREGION",
    ],
)
def test_incomplete(text: str) -> None:
    """Reject partial boundaries before destructive commands."""
    with pytest.raises(ValueError):
        balanced(actions(text))


@pytest.mark.parametrize(
    ("model", "values"),
    [
        (ed.Copy, {}),
        (ed.Copy, {"positions": [2, 2]}),
        (ed.Copy, {"all": True, "position": 1}),
        (ed.Delete, {"start": 2, "end": 1}),
        (ed.Delete, {"ref": "s", "position": 1}),
        (ed.Delete, {"start": 1, "end": 2, "target": "block"}),
        (ed.Move, {"position": 1, "direction": "top"}),
        (ed.Duplicate, {"position": 1, "placement": "end", "destination": 3}),
        (ed.Insert, {"placement": "before", "robin": "# X"}),
        (ed.Insert, {"placement": "end", "position": 1, "robin": "# X"}),
        (ed.Insert, {"placement": "end", "robin": "# X\x00Y"}),
        (ed.Insert, {"placement": "end", "robin": " "}),
        (ed.Replace, {"position": True, "robin": "# X"}),
    ],
)
def test_bad_request(model: type[ed.Action], values: dict[str, object]) -> None:
    """Reject contradictory operands and coercion."""
    with pytest.raises(ValidationError):
        model.model_validate(dict(session_id="s", subflow="Main", **values))


class Desk:
    """Model native state without Windows imports, including post-acceptance errors."""

    def __init__(self, rows: list[str]) -> None:
        """Prepare synthetic actions and a preexisting multiple selection."""
        self.rows = rows
        self.selected = [1, 2]
        self.ui = Mock()
        self.clip = Mock()
        self.ui.window.con.VK_DELETE = 127
        self.ui.idle.return_value = Control.FLOW_STATUS_READY
        self.ui.by_id.return_value = []
        self.ui.total.side_effect = lambda: len(self.rows)
        self.ui.selected.side_effect = lambda: self.selected
        self.ui.fingerprint.side_effect = lambda: str(self.selected)
        self.ui.observe.return_value.rows = {}
        self.ui.choose.side_effect = lambda r, **kw: self.choose(r)
        self.ui.select_tail.return_value = False
        self.ui._reveal.side_effect = lambda n: self.ui.observe.return_value.rows.get(n, Mock())
        self.ui._row.side_effect = lambda item: item
        self.ui._anchor.side_effect = lambda n: setattr(self, "selected", [n])
        self.ui.modified.side_effect = lambda key, fn, **kw: fn()
        self.ui.key_message.side_effect = self.key
        self.ui.prepare_key.side_effect = lambda key: lambda: self.key(key)
        self.ui.gui.GetForegroundWindow.return_value = self.ui.hwnd
        self.clip.capture.side_effect = self.capture
        self.clip.put.side_effect = self.put
        self.clip.transaction.return_value = nullcontext()
        self.clip.outcome = "published"
        self.clip.before = (1, 9)
        self.clip.generation.return_value = (1, 9)
        self.clip.text.side_effect = lambda: self.text
        self.text: str = ""
        self.events: list[int] = []
        self.interrupt = ""
        self.ui.invoke.return_value = self.move

    def put(
        self,
        text: str,
        *,
        before_write: Callable[[], object] | None = None,
        begin_write: Callable[[], float] | None = None,
    ) -> None:
        """Simulate preparation followed by drift."""
        if before_write:
            before_write()

        if begin_write:
            begin_write()

        self.text = text

        if self.interrupt == "focus":
            self.ui._focus_selection.side_effect = Refused("FOCUS_CHANGED")

        elif self.interrupt == "selection":
            self.selected = [3]

        elif self.interrupt == "clipboard":
            self.clip.unchanged.side_effect = Refused("CLIPBOARD_CHANGED")

        elif self.interrupt == "external":
            self.rows.insert(0, "# X")

        elif self.interrupt == "tab":
            self.ui._locate.side_effect = Refused("VIEW_CHANGED")

    def choose(self, r: e.Select) -> list[int]:
        """Project the selection requested by the worker."""
        self.ui.selection_ids = {i: (i,) for i in range(1, len(self.rows) + 1)}
        self.selected = sorted(r.positions or range(r.start or 1, (r.end or 0) + 1))
        return self.selected

    def move(self) -> None:
        """Move one range upward and raise after acceptance."""
        first, last = self.selected[0] - 1, self.selected[-1]
        self.rows[first - 1 : last] = self.rows[first:last] + [self.rows[first - 1]]
        raise RuntimeError

    def capture(self, fn: Callable[[], None]) -> str:
        """Return the exact selected source."""
        fn()
        return "\r\n".join(self.rows[i - 1] for i in self.selected)

    def key(self, key: int) -> None:
        """Apply each dispatched mutation at most once."""
        if key == ord("C"):
            if self.interrupt == "replace" and self.events and self.selected == [3]:
                self.rows[2] = "# changed"

            return

        if key == 93:
            return

        self.events.append(key)

        if key == ord("V"):
            i = self.selected[0] - 1 if self.selected else len(self.rows)
            self.rows[i:i] = actions(self.text)

            if self.interrupt == "neighbor":
                self.rows[-1] = "# changed"

        elif key == 127:
            del self.rows[self.selected[0] - 1 : self.selected[-1]]

        raise RuntimeError("provider after acceptance")

    def run(self, r: ed.Request, receipt: ed.Receipt | None = None) -> ed.Report:
        """Use the actual private wire and check the correlated response."""
        if r.ref:
            refs = e.References()
            select = e.Select(session_id=r.session_id, subflow=r.subflow, mode="single", position=2)
            observed = e.Observation(
                result=e.Result(status="selected", selected=[2], subflow=r.subflow),
                revision=self.ui.fingerprint(),
            )
            token = refs.publish(e.Job(request=select), 0, "", observed).selection_ref
            assert token
            r = r.model_copy(update={"ref": token})

            if isinstance(r, ed.Paste):
                source = ed.Copy(session_id=r.session_id, subflow=r.subflow, position=1)
                report = ed.Report(
                    status="copied",
                    subflow=r.subflow,
                    dispatched=True,
                    changed=False,
                    start=1,
                    count=1,
                    removed=0,
                    previous_total=3,
                    current_total=3,
                    clipboard="published",
                )
                copy = refs.publish(
                    e.Job(request=source),
                    0,
                    "",
                    e.Observation(
                        result=e.Edited(status="copied", report=report), action_copy=receipt
                    ),
                )
                assert isinstance(copy, e.Edited) and copy.report.copy_ref
                r = r.model_copy(update={"copy_ref": copy.report.copy_ref})

            job = refs.resolve(r)[0]

        else:
            job = e.Job(request=r, action_copy=receipt)

        wire = e.Job.model_validate_json(job.model_dump_json())

        with patch("power_automate_mcp.automation.authoring.Clipboard", return_value=self.clip):
            outcome = Editor(self.ui, wire, r).run()

        result = e.Observation.model_validate_json(outcome.model_dump_json())
        assert result.compatible(wire), result
        assert not result.compatible(wire.model_copy(update={"offset": 1}))
        assert isinstance(result.result, e.Edited)

        return result.result.report


@pytest.mark.parametrize(
    ("where", "position", "index"),
    [("start", None, 0), ("end", None, 3), ("before", 2, 1), ("after", 2, 2), ("after", 3, 3)],
)
def test_insert(where: ed.Placement, position: int | None, index: int) -> None:
    """Preserve both neighbors after a provider error."""
    original = ["# A", "# B", "# C"]
    desk = Desk(original.copy())
    result = desk.run(
        ed.Insert(session_id="s", subflow="Main", placement=where, position=position, robin=BLOCK)
    )
    assert result.status == "inserted" and result.start == index + 1
    assert desk.rows == original[:index] + actions(BLOCK) + original[index:]
    assert desk.events == [ord("V")]


@pytest.mark.parametrize(
    "fault", ["focus", "selection", "external", "clipboard", "tab", "neighbor"]
)
def test_drift(fault: str) -> None:
    """Never attribute an equivalent external edit or repeat an uncertain one."""
    desk = Desk(["# A"])
    desk.interrupt = fault
    result = desk.run(ed.Insert(session_id="s", subflow="Main", placement="start", robin="# X"))

    if fault == "neighbor":
        assert result.dispatched and result.changed is None and desk.events == [ord("V")]

    else:
        assert not result.dispatched and result.changed is False and not desk.events


@pytest.mark.parametrize("position", [1, 2, 4, 6, 8, 9])
def test_delimiters(position: int) -> None:
    """Keep a partial selection from orphaning a delimiter."""
    desk = Desk(actions(BLOCK))
    result = desk.run(ed.Delete(session_id="s", subflow="Main", position=position))
    assert result.status == "INCOMPLETE_STRUCTURE" and not desk.events


def test_composite() -> None:
    """Remap a nested span and keep insert and delete independently observable."""
    desk = Desk(actions(BLOCK) + ["# X"])
    assert (
        desk.run(ed.Duplicate(session_id="s", subflow="Main", position=1, target="block")).start
        == 10
    )
    assert desk.rows == actions(BLOCK) * 2 + ["# X"]
    assert (
        desk.run(ed.Delete(session_id="s", subflow="Main", position=1, target="block")).removed == 9
    )
    assert desk.rows == actions(BLOCK) + ["# X"]

    desk = AdvancedDesk(["# A", "# B", "# C"])
    result = desk.run(ed.Replace(session_id="s", subflow="Main", position=2, robin="# B"))
    assert result.status == "replaced" and desk.rows == ["# A", "# B", "# C"]
    assert desk.events == [ord("V"), 127]

    desk.events.clear()
    desk.interrupt = "replace"
    result = desk.run(ed.Replace(session_id="s", subflow="Main", position=2, robin="# X"))
    assert result.status == "partial" and result.reason == "SOURCE_CHANGED"
    assert desk.events == [ord("V")]


def test_move() -> None:
    """Verify a range permutation after an Invoke error."""
    desk = Desk(["# A", "# B", "# C"])
    desk.ui.window.con.VK_APPS = 93
    result = desk.run(ed.Move(session_id="s", subflow="Main", start=2, end=3, direction="up"))
    assert result.status == "moved" and desk.rows == ["# B", "# C", "# A"]
    desk.ui.invoke.assert_called_once()


def test_copy() -> None:
    """Scope a receipt to source type, generation and owner."""
    desk = Desk(["# A", "# B", "# C"])
    desk.clip.outcome = "published"
    result = desk.run(ed.Copy(session_id="s", subflow="Main", positions=[3, 1]))
    assert result.count == 2 and desk.text == "# A\r\n# C"
    paste = ed.Paste(session_id="s", subflow="Other", placement="end", copy_ref="key")
    desk.clip.outcome = "published"

    for mark in [(1, 8), (2, 9)]:
        assert not desk.run(paste, ed.Receipt.observe(mark, desk.text, 2)).dispatched

    assert desk.run(paste, ed.Receipt.observe((1, 9), desk.text, 2)).status == "pasted"


@pytest.mark.parametrize(
    "marker",
    [
        "Flow_status_ready",
        "Flow_status_errors",
        "Flow_status_running",
        "Flow_status_debug",
        "unknown",
        "",
    ],
)
def test_idle(marker: str) -> None:
    """Admit only a single positive idle observation."""
    ui = Mock()
    ui.find.return_value = [Mock(CurrentAutomationId=marker, CurrentIsOffscreen=False)]

    if marker in {Control.FLOW_STATUS_READY, Control.FLOW_STATUS_ERRORS}:
        assert Panels.idle(ui, Mock()) == marker

    else:
        with pytest.raises(Refused):
            Panels.idle(ui, Mock())


def test_diagnostics() -> None:
    """Compare duplicate warnings by location after displacements."""
    hit = e.Hit(
        order=1, source="diagnostic", subflow="Main", position=3, label="text", severity="warning"
    )
    shifted = hit.model_copy(update={"position": 5})
    assert compare([hit, hit], [shifted], 2, 0, 2) == ([], [hit])
    assert compare([shifted], [hit], 2, 2, 0) == ([], [])
    assert compare([hit], [shifted], 3, 1, 0) == ([shifted], [hit])


@pytest.mark.parametrize(
    "formats",
    [(), ("Unicode",), ("DIB",), ("Ole Private Data",), ("Unknown",), ("Unicode", "DIB", "OLE")],
)
def test_initial_formats(formats: tuple[str, ...]) -> None:
    """Ignore initial formats, even when their data cannot be read."""
    clip = fake_clipboard()
    clip.cb.CountClipboardFormats.return_value = len(formats)
    clip.cb.EnumClipboardFormats.side_effect = [*formats, 0]
    clip.cb.GetGlobalMemory.side_effect = AssertionError

    with clip.transaction():
        clip.cb.GetClipboardData.assert_not_called()
        clip.put("# X")

    assert clip.outcome == "published"
    clip.cb.EnumClipboardFormats.assert_not_called()
    clip.cb.EmptyClipboard.assert_called_once()
    clip.cb.GetClipboardData.assert_called_once_with(clip.cb.CF_UNICODETEXT)


def fake_clipboard() -> Clipboard:
    """Expose a controlled generation and an independent owner window."""
    clip = Clipboard.__new__(Clipboard)
    clip.cb = Mock()
    clip.gui = Mock()
    clip.gui.CreateWindow.return_value = 8
    clip.owner = Mock(return_value=8)
    clip.opener = Mock(return_value=0)
    clip.cb.GetClipboardSequenceNumber.return_value = 1
    clip.cb.GetClipboardData.return_value = "# X"
    clip.cb.EnumClipboardFormats.return_value = 0
    clip.cb.CountClipboardFormats.return_value = 0
    clip.cb.error = OSError
    return clip


def test_closed_generation() -> None:
    """Attribute the extra Windows generation created by closing a Unicode writer."""
    clip = fake_clipboard()
    clip.cb.GetClipboardSequenceNumber.side_effect = [1, 1, 1, 2, 2, 2, 2]

    with clip.transaction():
        clip.put("# X")
        assert clip.before == (2, 8)

    assert clip.outcome == "published"
    clip.cb.EmptyClipboard.assert_called_once()
    clip.gui.DestroyWindow.assert_called_once_with(8)


@pytest.mark.parametrize("error", [OSError, KeyboardInterrupt])
def test_write_failure(error: type[BaseException]) -> None:
    """Release the lock and join the owner without another write."""
    clip = fake_clipboard()
    clip.cb.SetClipboardText.side_effect = error

    with pytest.raises(Refused if error is OSError else error), clip.transaction():
        clip.put("# X")

    assert clip.outcome == "failed"
    clip.cb.EmptyClipboard.assert_called_once()
    clip.gui.DestroyWindow.assert_called_once()


def test_clipboard_interference() -> None:
    """Do not overwrite a concurrent generation between steps."""
    clip = fake_clipboard()

    with pytest.raises(Refused, match="CLIPBOARD_CHANGED"), clip.transaction():
        clip.put("# X")
        clip.cb.GetClipboardSequenceNumber.return_value = 3
        clip.put("# next")

    assert clip.outcome == "external"
    clip.cb.EmptyClipboard.assert_called_once()


@pytest.mark.parametrize("stage", ["stable", "lock", "render", "close", "owner"])
def test_subflow_copy_generation(stage: str) -> None:
    """Keep the first observed generation through locking, rendering and release."""
    clip = fake_clipboard()
    clip.pid = 42
    clip.proc = Mock()
    clip.proc.GetWindowThreadProcessId.return_value = (1, clip.pid)
    clip.cb.GetClipboardData.return_value = "FUNCTION Review GLOBAL\r\nEND FUNCTION"
    clip.cb.GetClipboardSequenceNumber.return_value = 2

    def interfere(*args: object) -> str:
        clip.cb.GetClipboardSequenceNumber.return_value = 3
        return "FUNCTION Review GLOBAL\r\nEND FUNCTION"

    if stage == "lock":
        clip.cb.OpenClipboard.side_effect = interfere

    elif stage == "render":
        clip.cb.GetClipboardData.side_effect = interfere

    elif stage == "close":
        clip.cb.CloseClipboard.side_effect = interfere

    elif stage == "owner":
        clip.owner.side_effect = [8, 9, 9, 9]

    if stage == "stable":
        assert clip.copied((1, 8), "Review") == (2, 8)

    else:
        with pytest.raises(Refused, match="CLIPBOARD_CHANGED"):
            clip.copied((1, 8), "Review")

    if stage in {"lock", "owner"}:
        clip.cb.GetClipboardData.assert_not_called()

    clip.cb.CloseClipboard.assert_called_once()
    clip.cb.EmptyClipboard.assert_not_called()


@pytest.mark.parametrize("stage", ["release", "replaced", "timeout"])
def test_designer_publication(stage: str) -> None:
    """Wait only while the same Designer still holds its own publication open."""
    clip = fake_clipboard()
    clip.pid = 42
    clip.proc = Mock()
    clip.proc.GetWindowThreadProcessId.return_value = (1, clip.pid)
    clip.handle = 10
    clip.before = clip.generation()

    def publish() -> None:
        clip.cb.GetClipboardSequenceNumber.return_value = 2
        clip.opener.return_value = 8

    def release(*args: object) -> None:
        clip.cb.GetClipboardSequenceNumber.return_value = 4
        clip.opener.return_value = 0

        if stage == "replaced":
            clip.owner.return_value = 9

    action = Mock(side_effect=publish)
    limit = 0 if stage == "timeout" else 1

    with (
        patch("power_automate_mcp.automation.clipboard.sleep", side_effect=release),
        patch("power_automate_mcp.automation.clipboard._TIMEOUT_S", limit),
    ):
        if stage == "release":
            assert clip.capture(action) == "# X"
            assert clip.before == (4, 8)

        else:
            reason = "CLIPBOARD_CHANGED" if stage == "replaced" else "COPY_TIMEOUT"

            with pytest.raises(Refused, match=reason):
                clip.capture(action)

            clip.cb.GetClipboardData.assert_not_called()

    action.assert_called_once()
    clip.cb.EmptyClipboard.assert_not_called()


@pytest.mark.parametrize("operation", ["capture", "subflow", "copy"])
@pytest.mark.parametrize(
    "stage",
    [
        "immediate",
        "next",
        "before",
        "exact",
        "after",
        "late",
        "global",
        "cancel",
        "opener",
        "owner",
        "pid",
        "sequence",
        "never",
        "lock",
        "format",
        "data",
        "release",
        "changed_lock",
        "changed_data",
        "changed_release",
    ],
)
def test_copy_deadline(operation: str, stage: str) -> None:
    """Keep a single budget across publication, validation and the locked read."""
    clip = fake_clipboard()
    clip.pid = 42
    clip.proc = Mock()
    clip.handle = 10
    clip.before = clip.generation()
    value = "FUNCTION Review GLOBAL\r\nEND FUNCTION"
    now = 0.0
    generation = 1
    opened = False

    def advance(point: str) -> None:
        nonlocal now, generation

        if opened and stage == point:
            now = 1.501

        if opened and stage == "changed_" + point:
            generation = 7

    def delay(_: float) -> None:
        nonlocal now, generation
        now = {"before": 1.499999, "exact": 1.5, "after": 1.500001}.get(stage, now + 0.0201)
        generation = 3

    def publish() -> None:
        nonlocal opened, generation
        opened = True
        generation = 2

    def opener() -> int:
        advance("opener")
        pending = stage == "never" or (stage == "late" and now < 1.5)
        return (
            8
            if pending
            or (stage in ("next", "before", "exact", "after", "global", "cancel") and not now)
            else 0
        )

    def data(fmt: int) -> str:
        advance("data")
        return value

    def sequence() -> int:
        advance("sequence")
        return generation

    def owner_handle() -> int:
        advance("owner")
        return 8

    def process(hwnd: int) -> tuple[int, int]:
        advance("pid")
        return 1, 42

    def available(fmt: int) -> bool:
        advance("format")
        return True

    clip.opener.side_effect = opener
    clip.owner.side_effect = owner_handle
    clip.proc.GetWindowThreadProcessId.side_effect = process
    clip.cb.GetClipboardSequenceNumber.side_effect = sequence
    clip.cb.OpenClipboard.side_effect = lambda hwnd: advance("lock")
    clip.cb.IsClipboardFormatAvailable.side_effect = available
    clip.cb.GetClipboardData.side_effect = data
    clip.cb.CloseClipboard.side_effect = lambda: advance("release")
    action = Mock(side_effect=publish)
    owner = Mock()
    owner.cancelling.side_effect = lambda: stage == "cancel" and now > 0
    deadline = deadlines.Deadline(0.01 if stage == "global" else 5, owner)

    def run() -> str:
        if operation == "capture":
            return clip.capture(action)

        if operation == "subflow":
            action()
            mark = clip.copied((1, 8), "Review")
            assert mark == (generation, 8)
            return value

        result = clip.copy(lambda: action, Mock())

        if result.status != "copied":
            raise Refused(result.status)

        assert result.robin == value
        return value

    valid = stage in ("immediate", "next", "before")
    reason = "CLIPBOARD_CHANGED" if stage.startswith("changed_") else "COPY_TIMEOUT"

    with (
        patch("power_automate_mcp.automation.clipboard.monotonic", side_effect=lambda: now),
        patch("power_automate_mcp.automation.clipboard.sleep", side_effect=delay),
        patch("power_automate_mcp.deadlines.monotonic", side_effect=lambda: now),
        patch("power_automate_mcp.deadlines.current", Mock(get=Mock(return_value=deadline))),
    ):
        if valid:
            assert run() == value

        else:
            with pytest.raises(Refused, match=reason):
                run()

    if not valid and stage not in ("data", "release", "changed_data", "changed_release"):
        clip.cb.GetClipboardData.assert_not_called()

    assert clip.cb.OpenClipboard.call_count == clip.cb.CloseClipboard.call_count
    action.assert_called_once_with()
    clip.cb.EmptyClipboard.assert_not_called()


def test_busy_publication_edge() -> None:
    """Preserve busy attribution as the lock wait exhausts the copy budget."""
    clip = fake_clipboard()
    clip.handle = 0
    clip.cb.OpenClipboard.side_effect = OSError
    ticks = iter([0.0, 0.0, 0.0, 1.499999])

    with (
        patch("power_automate_mcp.automation.clipboard.sleep"),
        patch(
            "power_automate_mcp.automation.clipboard.monotonic",
            side_effect=lambda: next(ticks, 1.5),
        ),
        pytest.raises(Refused, match="CLIPBOARD_BUSY"),
        clip._lock(1.5),
    ):
        pytest.fail("A busy clipboard must never authorize a read")

    clip.cb.GetClipboardData.assert_not_called()
    clip.cb.CloseClipboard.assert_not_called()


def test_busy_and_timeout() -> None:
    """Fail before modification when busy and avoid replay on a missed copy."""
    clip = fake_clipboard()
    clip.cb.OpenClipboard.side_effect = OSError

    with patch("power_automate_mcp.automation.clipboard._TIMEOUT_S", 0):
        with pytest.raises(Refused, match="CLIPBOARD_BUSY"), clip.transaction():
            pytest.fail("Unexpected clipboard access")

        clip.cb.OpenClipboard.side_effect = None
        command = Mock()
        result = clip.copy(lambda: command, Mock())
        assert result.status == "COPY_TIMEOUT" and result.clipboard == "unknown"
        command.assert_called_once()

    clip.cb.EmptyClipboard.assert_not_called()


def test_transient_busy() -> None:
    """Wait for a lock without retrying the write."""
    clip = fake_clipboard()
    clip.cb.OpenClipboard.side_effect = [OSError, None, None, None]

    with clip.transaction():
        clip.put("# X")

    clip.cb.EmptyClipboard.assert_called_once()
    clip.cb.SetClipboardText.assert_called_once()


def test_reference_scope() -> None:
    """Require a single current selection and the correct session and subflow."""
    refs = e.References()
    job = e.Job(request=e.Select(session_id="s", subflow="Main", position=1, mode="single"))
    result = e.Result(status="selected", selected=[1], subflow="Main")
    ref = refs.publish(job, 0, "", e.Observation(result=result, revision="original")).selection_ref
    assert ref
    request = ed.Delete(session_id="s", subflow="Main", ref=ref)
    resolved = refs.resolve(request)[0]
    assert resolved.selection == [1] and resolved.revision == "original"

    for change in ({"session_id": "x"}, {"subflow": "Other"}):
        with pytest.raises(e.Stale):
            refs.resolve(request.model_copy(update=change))

    with pytest.raises(e.Stale):
        refs.resolve(ed.Paste(session_id="s", subflow="Main", placement="end", copy_ref=ref))

    desk = Desk(["# A"])
    desk.selected = [1]

    with patch("power_automate_mcp.automation.authoring.Clipboard", return_value=desk.clip):
        outcome = Editor(desk.ui, resolved, request).run()

    assert outcome.result.status == "STALE_REFERENCE" and not desk.events
    refs.retain(set())

    with pytest.raises(e.Stale):
        refs.resolve(request)


def test_status_transition() -> None:
    """A ready-to-errors transition keeps the inspection route available."""
    ui = Mock()
    ui.window.minimized.return_value = False
    ui.gui.GetForegroundWindow.return_value = ui.hwnd
    ui.idle.side_effect = lambda root: Panels.idle(ui, root)
    ui.find.side_effect = [
        [Mock(CurrentAutomationId=marker, CurrentIsOffscreen=False)]
        for marker in (Control.FLOW_STATUS_READY, Control.FLOW_STATUS_ERRORS)
    ]
    assert Panels.front(ui) == ui.root.return_value
    assert Panels.search_root(ui) == ui._root.return_value


@pytest.mark.parametrize("filtered", [False, True])
def test_virtual_diagnostics(filtered: bool) -> None:
    """Open an idle error panel and materialize missing rows without assuming filter state."""
    ui = Mock()
    ui.pid = 5
    ui.idle.return_value = Control.FLOW_STATUS_ERRORS
    ui.lib.ToggleState_Off = 0
    panel = Mock(CurrentName="Errors list", CurrentIsOffscreen=False)
    grid = Mock(CurrentAutomationId=Control.ERRORS_GRID, CurrentIsOffscreen=False)
    pattern = Mock(CurrentRowCount=2, CurrentToggleState=0)
    ui._pattern.return_value = pattern
    rows = [Mock(CurrentClassName="DataGridRow", CurrentProcessId=5) for _ in range(2)]
    ui.uia.ControlViewWalker.GetParentElement.side_effect = rows
    ui.by_id.side_effect = [[Mock(CurrentIsEnabled=True)], [Mock(CurrentIsEnabled=filtered)]]

    def find(parent: Mock, prop: str, key: str) -> list[Mock]:
        if key == "SidePanel":
            return [panel] if pattern.Toggle.called else []

        if key == "DataGrid":
            return [grid]

        if key == "DataGridColumnHeader":
            return [Mock(CurrentName=x) for x in ("Type", "Description", "Subflow", "Line")]

        if key == "DataGridCell":
            return [Mock(CurrentName=x) for x in ("Error", "", "Main", str(rows.index(parent) + 1))]

        return []

    ui.find.side_effect = find
    response = Panels.diagnostics(ui, e.Errors(session_id="s", subflow="Main"))
    assert [hit.position for hit in response.items if isinstance(hit, e.Hit)] == [1, 2]
    assert response.complete is not filtered
    pattern.Toggle.assert_called_once()
    assert pattern.GetItem.call_count == 2


def test_closed_block() -> None:
    """Reveal the collapsed boundary before accepting exact membership."""
    desk = Desk(actions(BLOCK))
    desk.ui.observe.return_value.rows = {1: Mock()}
    desk.ui.observe.return_value.rows[1].action.block.expanded = False
    result = desk.run(
        ed.Insert(session_id="s", subflow="Main", placement="before", position=1, robin="# X")
    )
    assert result.status == "inserted"
    desk.ui.expand.assert_called_once()


@pytest.mark.parametrize("line", [2, 3, 4])
def test_reject_block_anchor(line: int) -> None:
    """Never silently select the containing block for an ordinary row, branch or closer."""
    desk = Desk(["IF 1 = 1 THEN", "# inside", "ELSE", "END"])
    result = desk.run(ed.Delete(session_id="s", subflow="Main", position=line, target="block"))
    assert result.status == "UNRESOLVED_BLOCK" and not result.dispatched


class NativeDesk(Desk):
    """Count individual provider calls below the real foreground check."""

    def __init__(self, selected: int = 2) -> None:
        """Expose independent tab, selection and provider evidence."""
        super().__init__(["# A", "# B", "# C"])
        self.selected = [selected]
        self.down: list[int] = []
        self.up: list[int] = []
        self.identity = 20
        self.title = "Comment"
        self.block: Block | None = None
        self.ui.key = "tab"
        self.ui.hwnd = 8
        self.ui.window.con.WM_KEYDOWN = 1
        self.ui.window.con.WM_KEYUP = 2
        self.ui.window.con.VK_APPS = 93
        self.ui.gui.GetForegroundWindow.return_value = 8
        self.ui.gui.SendMessageTimeout.side_effect = self.send
        self.ui.prepare_key.side_effect = lambda key: Panels.prepare_key(self.ui, key)
        self.ui.key_message.side_effect = lambda key: Panels.key_message(self.ui, key)
        self.ui.selected_nodes.side_effect = lambda: [self.node(n) for n in self.selected]
        self.ui.node.side_effect = self.node
        self.ui._reveal.side_effect = self.node
        self.ui._row.side_effect = lambda item, *args: item.row
        self.ui._parts.return_value = ({}, None)
        self.ui._pattern.side_effect = lambda item, name: (
            None if name == "VirtualizedItem" else Mock(CurrentIsSelected=True)
        )
        self.ui.selected.side_effect = lambda: Selection.selected(self.ui)
        self.ui.fingerprint.side_effect = lambda: Selection.fingerprint(self.ui)
        self.ui.selected()

    def node(self, n: int) -> Mock:
        """Recreate a UIA element for the current logical occurrence."""
        item = Mock()
        is_source = (
            self.rows[n - 1] in ("# B", "# D") and n == self.rows.index(self.rows[n - 1]) + 1
        )
        item.GetRuntimeId.return_value = (self.identity if is_source else n,)
        item.row = Row(
            Action(
                position=n,
                name=self.title if is_source else None,
                block=self.block if is_source else None,
            ),
            n,
            True,
        )
        return item

    def choose(self, r: e.Select) -> list[int]:
        """Collect the same final snapshot as the native selection planner."""
        super().choose(r)
        return Selection.selected(self.ui)

    def send(self, hwnd: int, message: int, key: int, *args: object) -> None:
        """Record key attempts even if a provider raises after acceptance."""
        if message == 1:
            self.down.append(key)
            self.key(key)

        else:
            self.up.append(key)


def operation(kind: str, desk: NativeDesk, *, ref: bool = False) -> ed.Report:
    """Prepare an action request and a valid action receipt where needed."""
    kwargs: dict[str, object] = dict(session_id="s", subflow="Main")
    kwargs.update({"ref": "selection"} if ref else {"position": 2})
    receipt = None
    models: dict[str, type[ed.Request]] = {
        "insert": ed.Insert,
        "replace": ed.Replace,
        "delete": ed.Delete,
        "paste": ed.Paste,
        "duplicate": ed.Duplicate,
        "move": ed.Move,
        "copy": ed.Copy,
    }
    model = models[kind]

    if kind in ("insert", "paste"):
        kwargs["placement"] = "before"

    if kind in ("insert", "replace"):
        kwargs["robin"] = "# X"

    if kind == "paste":
        desk.text = "# X"
        receipt = ed.Receipt.observe((1, 9), desk.text, 1)
        kwargs["copy_ref"] = "copy"

    if kind == "move":
        kwargs["direction"] = "up"

    if kind == "copy":
        desk.clip.outcome = "published"

    return desk.run(model.model_validate(kwargs), receipt)


@pytest.mark.parametrize("kind", ["insert", "paste", "replace", "duplicate", "delete"])
def test_last_foreground(kind: str) -> None:
    """An external equivalent effect never licenses the next command."""
    desk = NativeDesk()
    fired = False

    def foreground() -> int:
        nonlocal fired

        if not fired and (desk.ui.unmodified.called if kind == "delete" else desk.clip.put.called):
            fired = True

            if kind == "delete":
                del desk.rows[1]

            elif kind == "duplicate":
                desk.rows.insert(2, "# B")

            else:
                desk.rows.insert(1, "# X")

            return 0

        return 8

    desk.ui.gui.GetForegroundWindow.side_effect = foreground
    result = operation(kind, desk)
    assert fired
    assert (result.status, result.dispatched, result.changed, desk.events) == (
        "FOCUS_CHANGED",
        False,
        False,
        [],
    ), (result.status, desk.down, desk.rows)


def test_selection_during_environment() -> None:
    """Recheck actual positions after the binding check."""
    desk = NativeDesk()

    def shift() -> None:
        if desk.ui.unmodified.called:
            desk.selected = [1]

    desk.ui.verify_environment.side_effect = shift
    result = operation("delete", desk)
    assert not result.dispatched and not desk.events, (result.status, desk.down, desk.rows)
    assert desk.rows == ["# A", "# B", "# C"]


def test_diagnostics_replacement() -> None:
    """Keep the original occurrence across diagnostics."""
    desk = NativeDesk()

    def replace(*args: object) -> list[object]:
        if desk.identity == 30:
            return []

        desk.identity = 30
        desk.title = "Display message"
        desk.rows[1] = "# D"
        return []

    desk.ui.by_id.side_effect = replace
    result = operation("delete", desk, ref=True)
    assert desk.identity == 30
    assert result.status == "STALE_REFERENCE" and not result.dispatched, (
        result.status,
        desk.down,
        desk.rows,
    )


def test_external_copy_before_send() -> None:
    """A new generation from the same PID does not prove that Copy ran."""
    clip = fake_clipboard()
    clip.pid = 9
    clip.proc = Mock()
    clip.proc.GetWindowThreadProcessId.return_value = (1, 9)
    clip.cb.GetClipboardOwner.return_value = 8
    clip.handle = 8
    clip.before = clip.generation()

    def fail() -> None:
        clip.cb.GetClipboardSequenceNumber.return_value = 2
        raise RuntimeError

    with pytest.raises(RuntimeError):
        clip.capture(fail)


KINDS = ("insert", "paste", "delete", "replace", "duplicate", "copy", "move")


@pytest.mark.parametrize("kind", KINDS)
def test_authorized_occurrence(kind: str) -> None:
    """Preserve authorization across internal reads and a confirmed shift."""
    desk = NativeDesk()
    result = operation(kind, desk, ref=True)
    assert result.status.islower() and result.status != "partial", result
    assert result.dispatched and result.changed is (kind != "copy")
    assert desk.down == desk.up
    assert desk.down.count(127) == int(kind in ("delete", "replace"))
    assert desk.down.count(ord("V")) == int(kind in ("insert", "paste", "duplicate", "replace"))
    assert desk.down.count(93) == int(kind == "move")


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("fault", ["id", "name", "block", "tab"])
def test_occurrence_during_preparation(kind: str, fault: str) -> None:
    """Refuse replacement at an unchanged logical position and count."""
    desk = NativeDesk()

    def drift() -> None:
        if fault == "id":
            desk.identity += 1

        elif fault == "name":
            desk.title = "Display message"

        elif fault == "tab":
            desk.ui.key = "other"

        else:
            desk.block = Block(expanded=True, action_count=1, end_position=None)

    desk.ui.verify_environment.side_effect = drift
    result = operation(kind, desk, ref=True)
    assert result.status == "STALE_REFERENCE" and not result.dispatched, result
    assert not desk.events and desk.rows == ["# A", "# B", "# C"]

    if kind == "copy":
        assert not desk.down


@pytest.mark.parametrize("kind", KINDS)
def test_selection_during_effect_preparation(kind: str) -> None:
    """Detect a one-for-one selection change, including inside a Move popup."""
    desk = NativeDesk()
    desk.ui.verify_environment.side_effect = lambda: setattr(desk, "selected", [1])
    result = operation(kind, desk)
    assert not result.dispatched and result.changed is False
    assert not desk.events and desk.rows == ["# A", "# B", "# C"]

    if kind == "copy":
        assert not desk.down


@pytest.mark.parametrize("phase", ["prepare", "tab", "clipboard", "focus", "environment"])
def test_same_size_selection(phase: str) -> None:
    """Keep an unrelated same-sized range intact during final checks."""
    desk = NativeDesk()
    changed = False

    def drift() -> None:
        nonlocal changed

        if desk.ui.unmodified.called:
            changed = True
            desk.selected = [1, 2]

    checks = {
        "prepare": desk.ui.unmodified,
        "tab": desk.ui._selected,
        "environment": desk.ui.verify_environment,
        "clipboard": desk.clip.unchanged,
        "focus": desk.ui._focus_selection,
    }
    checks[phase].side_effect = drift
    result = desk.run(ed.Delete(session_id="s", subflow="Main", start=2, end=3))
    assert changed and not result.dispatched and not desk.events
    assert desk.rows == ["# A", "# B", "# C"]


@pytest.mark.parametrize(
    "phase", ["method", "args", "focus", "unrelated", "timeout", "accepted", "keyup"]
)
def test_provider_boundary(phase: str) -> None:
    """Only an attempted keydown permits reconciliation after an error."""
    desk = NativeDesk()

    def prepare() -> None:
        if phase == "method":
            del desk.ui.gui.SendMessageTimeout

        elif phase == "args":
            del desk.ui.window.con.SMTO_ABORTIFHUNG

        elif phase in ("focus", "unrelated"):
            desk.ui.gui.GetForegroundWindow.return_value = 0

            if phase == "unrelated":
                desk.rows[2] = "# D"

    def send(hwnd: int, message: int, key: int, *args: object) -> None:
        if key == 127 and phase == "timeout" and message == 1:
            desk.down.append(key)
            raise TimeoutError

        if key == 127 and phase == "keyup":
            if message == 1:
                desk.down.append(key)
                del desk.rows[1]
                return

            desk.up.append(key)
            raise OSError

        desk.send(hwnd, message, key, *args)

    desk.ui.gui.SendMessageTimeout.side_effect = send
    desk.ui.unmodified.side_effect = prepare

    with (
        patch("power_automate_mcp.automation.panels._WAIT_S", 0.01),
        patch("power_automate_mcp.automation.panels.sleep"),
    ):
        result = operation("delete", desk)

    attempted = phase in ("timeout", "accepted", "keyup")
    assert desk.down.count(127) == desk.up.count(127) == int(attempted)
    assert result.dispatched is attempted

    if phase == "timeout":
        assert result.status == "EFFECT_UNKNOWN" and result.changed is None

    elif attempted:
        assert result.status == "deleted" and result.changed

    else:
        assert result.changed is False and desk.rows[1] == "# B"


@pytest.mark.parametrize("phase", ["focus", "selection", "id", "unknown"])
def test_replace_second_step(phase: str) -> None:
    """Keep confirmed insertion evidence when deletion cannot be established."""
    desk = NativeDesk()

    def interfere() -> None:
        if phase == "focus":
            desk.ui.gui.GetForegroundWindow.return_value = 0

        elif phase == "selection":
            desk.selected = [1]

        elif phase == "id":
            desk.identity += 1

    def send(hwnd: int, message: int, key: int, *args: object) -> None:
        if phase == "unknown" and key == 127 and message == 1:
            desk.ui._locate.side_effect = Refused("VIEW_CHANGED")

        desk.send(hwnd, message, key, *args)

    desk.ui.unmodified.side_effect = interfere
    desk.ui.gui.SendMessageTimeout.side_effect = send
    result = operation("replace", desk, ref=True)
    assert result.status == "partial" and result.dispatched and result.changed, result
    assert result.removed is None and result.count == 1
    assert desk.down.count(ord("V")) == 1 and desk.down.count(127) == int(phase == "unknown")
    assert desk.rows == (
        ["# A", "# X", "# C"] if phase == "unknown" else ["# A", "# X", "# B", "# C"]
    )


@pytest.mark.parametrize("fault", ["before", "after", "changed"])
def test_explicit_copy_attribution(fault: str) -> None:
    """Separate preflight, native Copy and evidence after dispatch."""
    desk = NativeDesk()

    def send(hwnd: int, message: int, key: int, *args: object) -> None:
        desk.send(hwnd, message, key, *args)

        if message == 1:
            if fault == "changed":
                desk.selected = [1]

            raise TimeoutError

    desk.ui.gui.SendMessageTimeout.side_effect = send

    if fault == "before":
        desk.ui.gui.GetForegroundWindow.return_value = 0

    result = operation("copy", desk)
    assert desk.down == desk.up == ([] if fault == "before" else [ord("C")])

    if fault == "before":
        assert (
            result.status == "FOCUS_CHANGED" and not result.dispatched and result.changed is False
        )

    elif fault == "changed":
        assert result.status == "EFFECT_UNKNOWN" and result.dispatched and result.changed is None

    else:
        assert result.status == "copied" and result.dispatched and result.changed is False


@pytest.mark.parametrize("fault", ["disabled", "drift", "accepted"])
def test_move_invocation(fault: str) -> None:
    """Count actual Invoke calls separately from opening the popup."""
    desk = NativeDesk()
    invoke = Mock(side_effect=desk.move)
    item = Mock(CurrentIsEnabled=True)
    desk.ui.one.return_value = item
    desk.ui.invoke.return_value = invoke

    def interfere() -> None:
        if fault == "disabled":
            item.CurrentIsEnabled = False

        elif fault == "drift":
            desk.selected = [1]

    desk.ui.verify_environment.side_effect = interfere
    result = operation("move", desk)
    assert desk.down.count(93) == 1
    assert invoke.call_count == int(fault == "accepted")
    assert result.dispatched is (fault == "accepted")
    assert desk.rows == (["# B", "# A", "# C"] if fault == "accepted" else ["# A", "# B", "# C"])


def test_modifier_release() -> None:
    """Release an acquired modifier even when preflight fails."""
    desk = NativeDesk()
    api = Mock()
    action = Mock(side_effect=Refused("FOCUS_CHANGED"))
    con = desk.ui.window.con

    with (
        patch("power_automate_mcp.automation.selection.import_module", return_value=api),
        patch("power_automate_mcp.automation.selection.sleep"),
        pytest.raises(Refused),
    ):
        Selection.modified(desk.ui, con.VK_CONTROL, action)

    assert api.keybd_event.call_count == 2
    api.keybd_event.assert_called_with(con.VK_CONTROL, 0, con.KEYEVENTF_KEYUP, 0)
    assert not desk.down


def test_virtualized_range_identity() -> None:
    """A temporarily hidden toggle must not invalidate a multi-row observation."""
    desk = NativeDesk()
    desk.title = "Region"
    desk.selected = [2, 3]
    desk.block = Block(expanded=True, action_count=1, end_position=None)
    desk.ui.selected()
    revision = desk.ui.fingerprint()
    desk.block = None
    desk.ui.selected()
    assert desk.ui.fingerprint() == revision
    desk.identity += 1
    desk.ui.selected()
    assert desk.ui.fingerprint() != revision


def test_interruption_between_replace_reads() -> None:
    """Do not silently reacquire a lost selection between two verified phases."""
    desk = NativeDesk()
    interrupted = False

    def drift() -> None:
        nonlocal interrupted

        if desk.events == [ord("V")] and desk.down[-1] == ord("C") and len(desk.selected) == 4:
            interrupted = True
            desk.selected = [1]

    desk.ui._focus_selection.side_effect = drift
    result = operation("replace", desk)
    assert interrupted
    assert result.status == "partial" and desk.events == [ord("V")], (desk.down, desk.rows)


def test_unavailable_invoke_method() -> None:
    """Do not attribute a menu effect if the provider has no callable method."""
    desk = NativeDesk()
    desk.ui.invoke.return_value = None
    result = operation("move", desk)
    assert desk.down.count(93) == 1 and not result.dispatched
    assert result.status == "COMMAND_UNAVAILABLE" and desk.rows == ["# A", "# B", "# C"]


@pytest.mark.parametrize("mark", [(2, 9), (1, 8)])
def test_final_clipboard_mark(mark: tuple[int, int]) -> None:
    """Abort on a changed generation or owner during final membership checks."""
    desk = NativeDesk()
    desk.ui.verify_environment.side_effect = lambda: setattr(
        desk.clip.generation, "return_value", mark
    )
    result = operation("insert", desk)
    assert result.status == "CLIPBOARD_CHANGED" and result.changed is False
    assert not result.dispatched and not desk.events


class BlockDesk(NativeDesk):
    """Change the body only after the first bounded block observation."""

    def __init__(self, fault: str, *, folded: bool = False) -> None:
        """Start with an adjacent action on each side of the requested region."""
        super().__init__()
        inside = ["# Inside", "# X"]

        if fault in ("nested", "inner", "wide", "wide_ok"):
            inside = ["**REGION Inner", *[f"# Row{i}" for i in range(9)], "**ENDREGION"]

        self.rows = ["# A", "**REGION Area", *inside, "**ENDREGION", "# Outside"]
        self.original = self.rows.copy()
        self.fault = fault
        self.invocations = 0
        self.ui._reveal.side_effect = self.reveal
        self.ui.selected()

        if folded:
            self.ui.observe.return_value.rows = {len(self.rows): Mock()}
            self.ui.observe.return_value.rows[len(self.rows)].action.block.expanded = False

    def node(self, n: int) -> Mock:
        """Follow each original occurrence across an accepted replacement insertion."""
        item = super().node(n)

        if (
            hasattr(self, "original")
            and len(self.rows) == len(self.original) + 1
            and self.rows[1] == "# Y"
        ):
            rid = 1000 if n == 2 else n - 1 if n > 2 else n

            if self.fault == "displaced" and n == 4:
                rid = 2000

            item.GetRuntimeId.return_value = (rid,)

        return item

    def move(self) -> None:
        """Count actual command invocations separately from opening the menu."""
        self.invocations += 1
        super().move()

    def reveal(self, n: int) -> Mock:
        """Apply a single test transition before resolving the requested address."""
        self.interfere(n)
        node = self.node(n)

        if n in self.ui.observe.return_value.rows:
            node.row = self.ui.observe.return_value.rows[n]

        return node

    def interfere(self, n: int) -> None:
        """Keep all RuntimeIds tied to their margins even as Robin changes."""
        if self.ui._reveal.call_count != (3 if len(self.original) > 8 else 2):
            return

        if self.fault == "shrink":
            self.rows.append(self.rows.pop(3))

        elif self.fault == "grow":
            self.rows[-2:] = self.rows[-2:][::-1]

        elif self.fault == "missing":
            self.rows[-2] = "# Missing"

        elif self.fault == "wrong":
            self.rows[-2] = "END"

        elif self.fault == "opener":
            self.rows[1] = "**REGION New"

        elif self.fault == "nested":
            self.rows[2] = "IF 1 = 1 THEN"
            self.rows[-3] = "END"

        elif self.fault == "inner":
            self.rows[2] = "**REGION Different"

        elif self.fault == "wide":
            self.rows[4] = "# Changed"


def edit_block(desk: BlockDesk, kind: str, placement: str = "after") -> ed.Report:
    """Exercise the seven public block operands through the wire."""
    model = ed.TOOLS["desktop_action_" + kind]
    args: dict[str, object] = dict(session_id="s", subflow="Main", position=2, target="block")
    receipt = None

    if kind in ("insert", "paste"):
        args["placement"] = placement

    if kind in ("insert", "replace"):
        args["robin"] = "# Y"

    if kind == "paste":
        desk.text = "# Y"
        receipt = ed.Receipt.observe((1, 9), desk.text, 1)
        args["copy_ref"] = "receipt"

    if kind == "copy":
        desk.clip.outcome = "published"

    if kind == "move":
        args["direction"] = "up"

    request = model.model_validate(args)
    assert isinstance(request, ed.Request)
    return desk.run(request, receipt)


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize(
    "fault", ["shrink", "grow", "missing", "wrong", "opener", "nested", "inner", "wide"]
)
def test_exact_block(kind: str, fault: str) -> None:
    """A balanced prefix or a substituted nested block cannot authorize an effect."""
    desk = BlockDesk(fault)
    result = edit_block(desk, kind)
    assert result.status == "SOURCE_CHANGED" and result.changed is False
    assert not result.dispatched and not desk.events and not desk.invocations
    assert not desk.clip.put.called and desk.rows != desk.original
    assert "# Outside" in desk.rows


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("variant", ["expanded", "folded", "wide_ok"])
def test_stable_block(kind: str, variant: str) -> None:
    """Revalidate one complete block across expansion and multiple windows."""
    desk = BlockDesk(variant, folded=variant == "folded")
    result = edit_block(desk, kind)
    assert result.dispatched and result.status.islower() and result.status != "partial", result
    assert desk.rows.count("# Outside") == 1

    if kind == "copy":
        assert desk.text.splitlines() == desk.original[1:-1]

    if variant == "folded":
        desk.ui.expand.assert_called()


@pytest.mark.parametrize("kind", ["insert", "paste"])
def test_before_block_shift(kind: str) -> None:
    """Before also requires the originally authorized structure."""
    desk = BlockDesk("shrink")
    assert not edit_block(desk, kind, "before").dispatched
    assert not desk.events


def test_balanced_arbitrary_range() -> None:
    """Allow multiple complete structures and an ordinary neighbor in a range."""
    desk = Desk(["# First", *actions(BLOCK), "**REGION Two", "**ENDREGION", "# Last"])
    result = desk.run(ed.Delete(session_id="s", subflow="Main", start=2, end=len(desk.rows)))
    assert result.status == "deleted" and desk.rows == ["# First"]


def tail_surface(first: int, total: int) -> Mock:
    """Expose a projected list, independent native membership and a logical endpoint."""
    ui = Mock()
    nodes = [Mock() for _ in range(total)]

    for n, item in enumerate(nodes, 1):
        item.GetRuntimeId.return_value = (10 * n,)
        item.row = Row(Action(position=n, name="Comment", block=None), n, True)

    ui.items = nodes
    ui.total.return_value = total
    ui._reveal.return_value = nodes[first - 1]
    ui._row.side_effect = lambda node: node.row
    ui._property.return_value = total
    ui.container.FindItemByProperty.side_effect = [*nodes[first:], None]
    ui._pattern.side_effect = lambda node, name: ui.container if name == "ItemContainer" else None
    ui.selection_ids = {first: (10 * first,)}
    ui.selected_nodes.return_value = [nodes[first - 1]]
    ui.modified.side_effect = lambda modifier, fn: fn()
    ui.key_message.side_effect = lambda key: setattr(
        ui.selected_nodes, "return_value", nodes[first - 1 :]
    )
    ui.check_tail.side_effect = lambda n: Selection.check_tail(ui, n)
    return ui


@pytest.mark.parametrize("first", [1, 3])
def test_projected_readback(first: int) -> None:
    """Use one directed selection command and verify the provider chain."""
    ui = tail_surface(first, 10)
    assert Selection.select_tail(ui, first, 10)
    ui.key_message.assert_called_once_with(ord("A") if first == 1 else ui.window.con.VK_END)
    assert ui.container.FindItemByProperty.call_count == 11 - first
    assert ui.selection_peers == ui.items[first - 1 :]
    assert ui._row.call_count == 2
    assert sorted(ui.selection_ids) == list(range(first, 11))


@pytest.mark.parametrize(
    "fault", ["sparse", "duplicate", "anchor", "last", "size", "extra", "missing"]
)
def test_tail_membership(fault: str) -> None:
    """Reject holes, conflicting ordinals and equal-sized external selections."""
    ui = tail_surface(3, 7)
    nodes = ui.items

    if fault == "sparse":
        ui.key_message.side_effect = lambda key: setattr(
            ui.selected_nodes, "return_value", [nodes[0], *nodes[3:]]
        )

    elif fault == "duplicate":
        nodes[3].GetRuntimeId.return_value = (30,)

    elif fault == "anchor":
        ui.selected_nodes.return_value = [nodes[0]]

    elif fault == "last":
        nodes[6].row = Row(Action(position=8, name="Comment", block=None), 7, True)

    elif fault == "size":
        ui._property.side_effect = [7, 8]

    elif fault == "extra":
        ui.container.FindItemByProperty.side_effect = [*nodes[3:], Mock()]

    else:
        ui.container.FindItemByProperty.side_effect = [None]

    with pytest.raises(Refused):
        Selection.select_tail(ui, 3, 7)

    assert ui.key_message.call_count <= 1


@pytest.mark.parametrize("fault", ["folded", "ordinal", "provider"])
def test_tail_fallback(fault: str) -> None:
    """Fall back before selection when projection cannot prove a flat range."""
    ui = tail_surface(3, 7)

    if fault == "folded":
        ui._property.return_value = 6

    elif fault == "ordinal":
        ui.items[2].row = Row(Action(position=3, name="Comment", block=None), 2, True)

    else:
        ui._pattern.side_effect = None
        ui._pattern.return_value = None

    assert not Selection.select_tail(ui, 3, 7)
    ui.key_message.assert_not_called()


def test_tail_change_after_selection() -> None:
    """Recheck membership even after a valid range has been observed."""
    ui = tail_surface(3, 7)
    assert Selection.select_tail(ui, 3, 7)
    ui.selected_nodes.return_value = [ui.items[0], *ui.items[3:]]

    with pytest.raises(Refused, match="SELECTION_CHANGED"):
        Selection.check_tail(ui, 7)


@pytest.mark.parametrize("unexpected", ["# Different", "**ENDREGION", "# Same "])
def test_batch_content(unexpected: str) -> None:
    """Exact local comparison protects literals and order even for equal counts."""
    desk = NativeDesk()
    original = desk.capture

    def substitute(fn: Callable[[], None]) -> str:
        text = original(fn)

        if desk.events:
            return text.replace("# Expected", unexpected)

        return text

    desk.clip.capture.side_effect = substitute
    result = desk.run(
        ed.Insert(session_id="s", subflow="Main", placement="end", robin="# Same\n# Expected")
    )
    assert result.status == "EFFECT_UNKNOWN" and result.reason == "CONTENT_UNCONFIRMED"
    assert desk.events == [ord("V")]


def test_displaced_block_identity() -> None:
    """An identical replacement occurrence cannot inherit permission to delete."""
    desk = BlockDesk("displaced")
    result = edit_block(desk, "replace")
    assert result.status == "partial" and result.reason == "SOURCE_CHANGED"
    assert desk.events == [ord("V")] and desk.rows[2:] == desk.original[1:]


def test_block_publication_boundary() -> None:
    """Losing foreground before publication cannot leave a block receipt."""
    desk = BlockDesk("expanded")

    def change_focus(
        text: str, *, before_write: Callable[[], object], begin_write: Callable[[], float]
    ) -> None:
        desk.ui.gui.GetForegroundWindow.return_value = 0
        before_write()
        begin_write()

    desk.clip.put.side_effect = change_focus
    result = edit_block(desk, "copy")
    assert result.status == "FOCUS_CHANGED" and not result.dispatched
    assert not desk.events and not desk.text


@pytest.mark.parametrize("first", [1, 3])
def test_terminal_copy_comparison(first: int) -> None:
    """Verify the whole fragment and neighbor under one post-Paste capture."""
    desk = NativeDesk()
    desk.rows = desk.rows[:first] if first > 1 else []
    desk.selected = []
    source = "@@EnableLogging: 'False'\nDISABLE SET Demo TO 1 + 2\n# ação\n# ação\n/# one\n  two #/"

    def tail(start: int, total: int) -> bool:
        desk.selected = list(range(start, total + 1))
        desk.ui.selected()
        return True

    desk.ui.select_tail.side_effect = tail
    desk.ui.check_tail.side_effect = lambda n: Selection.check_tail(desk.ui, n)
    desk.ui._property.side_effect = lambda *args: len(desk.rows)
    report = desk.run(ed.Insert(session_id="s", subflow="Main", placement="end", robin=source))
    assert report.status == "inserted"
    assert desk.ui.check_tail.call_count == 2
    assert desk.down == ([ord("C")] if first > 1 else []) + [ord("V"), ord("C")]
    assert desk.rows[-4:] == actions(source)


def test_projection_is_only_a_hint() -> None:
    """A projected ordinal cannot override a contradictory logical margin."""
    ui = Mock()
    node = Mock(CachedIsOffscreen=False, CachedProcessId=ui.pid, CurrentIsOffscreen=False)
    node.GetCachedPropertyValue.return_value = 3
    found = ui.canvas.FindAllBuildCache.return_value
    found.Length = 1
    found.GetElement.return_value = node
    ui._row.return_value = Row(Action(position=7, name="Comment", block=None), 3, True)
    ui._parts.return_value = ({CanvasControl.MARGIN: Mock(CurrentName="7")}, None)

    with pytest.raises(Refused, match="POSITION_UNAVAILABLE"):
        Selection.node(ui, 3)

    assert Selection.node(ui, 7) is node


@pytest.mark.parametrize(
    ("model", "args"),
    [
        (ed.Properties, {}),
        (ed.Properties, {"position": 1, "ref": "t"}),
        (ed.SetName, {"position": 1}),
        (ed.SetName, {"position": 1, "name": ""}),
        (ed.SetName, {"position": 1, "name": "a\nb"}),
        (ed.SetNote, {"position": 1}),
        (ed.SetNote, {"position": 1, "note": ""}),
        (ed.SetNote, {"position": 1, "target": "block", "note": None}),
        (ed.SetEnabled, {"enabled": 1, "position": 1}),
        (ed.SetEnabled, {"enabled": True, "positions": [1, 1]}),
        (ed.SetLogging, {"enabled": False, "start": 2}),
        (ed.SetLogging, {"enabled": False, "positions": [1, 2], "position": 1}),
        (ed.Cut, {"start": 3, "end": 2}),
        (ed.Relocate, {"position": 1, "placement": "after"}),
        (ed.Relocate, {"position": 1, "placement": "end", "destination": 2}),
        (ed.Undo, {"position": 1}),
        (ed.Redo, {"steps": 2}),
    ],
)
def test_advanced_invalid(model: type[ed.Request], args: dict[str, object]) -> None:
    """Reject missing intent and conflicting operands before automation."""
    with pytest.raises(ValidationError):
        model.model_validate(dict(session_id="s", subflow="Main", **args))


class AdvancedDesk(Desk):
    """Preserve identities through paste and expose native menu and clipboard evidence."""

    def __init__(self, rows: list[str]) -> None:
        """Start with stable IDs and an enabled context command."""
        super().__init__(rows)
        self.ui.window.con.VK_APPS = 93
        self.ui.selection_rows = {
            n: Mock(action=Action(position=n, name=None, block=None))
            for n in range(1, len(rows) + 1)
        }
        self.item = Mock(
            CurrentClassName="MenuItem",
            CurrentName="Disable action",
            CurrentIsEnabled=True,
            CurrentIsOffscreen=False,
        )
        self.ui.by_id.side_effect = lambda key, *args: (
            [self.item] if key == Control.ENABLE_ACTIONS else []
        )
        self.ui.selected_nodes.return_value = [Mock()]
        self.ui.invoke.return_value = self.toggle
        self.ui.menu.return_value = self.item
        self.ids = list(range(1, len(rows) + 1))
        self.cut_text = ""
        self.ui.node.side_effect = self.node

    def node(self, n: int) -> Mock:
        """Resolve one passive margin without affecting the selection."""
        node = Mock()
        node.action.position = n
        node.GetRuntimeId.return_value = (self.ids[n - 1],)

        return node

    def choose(self, r: e.Select) -> list[int]:
        """Return stable row identifiers even when a neighboring paste shifts margins."""
        result = super().choose(r)
        self.ui.selection_ids = {n: (identifier,) for n, identifier in enumerate(self.ids, 1)}

        return result

    def key(self, key: int) -> None:
        """Simulate a Cut or insertion accepted before a provider error."""
        if key == ord("X"):
            self.events.append(key)
            begin, end = self.selected[0] - 1, self.selected[-1]
            self.cut_text = "\n".join(self.rows[begin:end])
            del self.rows[begin:end]
            del self.ids[begin:end]
            raise RuntimeError

        if key == ord("V"):
            index = self.selected[0] - 1 if self.selected else len(self.ids)
            self.ids[index:index] = list(
                range(min(self.ids) - len(actions(self.text)), min(self.ids))
            )

            if self.interrupt == "identity":
                self.ids[-1] = 100

        elif key == 127:
            del self.ids[self.selected[0] - 1 : self.selected[-1]]

        super().key(key)

    def capture(self, fn: Callable[[], None]) -> str:
        """Simulate lost clipboard confirmation independently of the canvas."""
        if self.interrupt == "replace":
            return super().capture(fn)

        fn()

        if self.cut_text:
            text = self.cut_text
            self.cut_text = ""

            if self.interrupt == "lost":
                raise Refused("CLIPBOARD_CHANGED")

            return text

        return "\n".join(self.rows[i - 1] for i in self.selected)

    def toggle(self) -> None:
        """Modify one batch then fail at the provider boundary."""
        self.events.append(1)

        for i in self.selected:
            self.rows[i - 1] = "DISABLE " + self.rows[i - 1]

        raise RuntimeError


@pytest.mark.parametrize("fault", ["hidden", "disabled", "absent", "unknown", "available"])
def test_evidence(fault: str) -> None:
    """Distinguish missing commands, contradictory state and current availability."""
    desk = AdvancedDesk(
        ["@@CustomName: 'Name'\n@@CustomNote: 'First\\\\r\\\\nSecond'\nSET Private TO 1"]
    )
    desk.item.CurrentIsOffscreen = fault == "hidden"
    desk.item.CurrentIsEnabled = fault != "disabled"

    if fault == "absent":
        desk.ui.by_id.side_effect = None
        desk.ui.by_id.return_value = []

    elif fault == "unknown":
        desk.item.CurrentName = "Other"

    report = desk.run(ed.Properties(session_id="s", subflow="Main", position=1))
    assert isinstance(report, ed.PropertyReport) and report.properties
    item = report.properties
    assert item.enabled is (True if fault == "available" else None)
    assert item.available.set_enabled is (fault in ("available", "unknown"))
    assert item.capabilities.set_logging is None and item.logging_enabled is None
    assert item.signature == "SET" and item.custom_name == "Name" and item.note == "First\nSecond"
    assert "Private" not in report.model_dump_json() and not desk.events


@pytest.mark.parametrize("positions", [[1, 2], [1, 3], [3, 1]])
def test_batch_state(positions: list[int]) -> None:
    """One invocation can establish multiple states without replacing metadata."""
    desk = AdvancedDesk(["SET X TO 1"] * 3)
    request = ed.SetEnabled(session_id="s", subflow="Main", positions=positions, enabled=False)
    report = desk.run(request)
    assert isinstance(report, ed.PropertyReport) and report.modified == sorted(positions)
    desk.item.CurrentName = "Enable action"
    assert desk.run(request).changed is False
    assert desk.events == [1]


@pytest.mark.parametrize(
    "rows",
    [
        ["SET A TO 1", "DISABLE SET B TO 1"],
        ["# text", "SET A TO 1"],
        ["IF 1 = 1 THEN", "SET A TO 1"],
    ],
)
def test_incompatible_state(rows: list[str]) -> None:
    """Refuse mixed and incomplete states without toggling a subset."""
    desk = AdvancedDesk(rows)
    result = desk.run(ed.SetEnabled(session_id="s", subflow="Main", start=1, end=2, enabled=False))
    assert not result.dispatched and not desk.events


@pytest.mark.parametrize("lost", [True, False])
def test_native_cut(lost: bool) -> None:
    """Attribute deletion separately from receipt publication."""
    desk = AdvancedDesk(["# A", "DISABLE SET B TO 2", "# C"])
    desk.clip.outcome = "published" if not lost else "external"
    desk.interrupt = "lost" if lost else ""
    result = desk.run(ed.Cut(session_id="s", subflow="Main", position=2))
    assert result.status == ("partial" if lost else "cut")
    assert result.changed and result.removed == 1 and desk.events == [ord("X")]
    assert desk.rows == ["# A", "# C"]


@pytest.mark.parametrize(
    ("first", "last", "placement", "destination", "expected"),
    [
        (2, 3, "after", 5, "ADEBCF"),
        (5, 6, "before", 2, "AEFBCD"),
        (3, 4, "start", None, "CDABEF"),
        (1, 2, "end", None, "CDEFAB"),
        (2, 3, "before", 4, "ABCDEF"),
        (2, 3, "after", 1, "ABCDEF"),
    ],
)
def test_original_margins(
    first: int, last: int, placement: ed.Placement, destination: int | None, expected: str
) -> None:
    """Verify the permutation against original positions in both directions."""
    desk = AdvancedDesk(["# " + c for c in "ABCDEF"])
    report = desk.run(
        ed.Relocate(
            session_id="s",
            subflow="Main",
            start=first,
            end=last,
            placement=placement,
            destination=destination,
        )
    )
    assert desk.rows == ["# " + c for c in expected]
    assert report.status == ("unchanged" if expected == "ABCDEF" else "relocated")
    assert desk.events == ([] if expected == "ABCDEF" else [ord("V"), 127])


def test_relocation_stop() -> None:
    """An identical displaced row cannot substitute for the original."""
    desk = AdvancedDesk(["# A", "# B", "# B"])
    desk.interrupt = "identity"
    result = desk.run(ed.Relocate(session_id="s", subflow="Main", position=3, placement="start"))
    assert result.status == "partial" and desk.events == [ord("V")]
    assert len(desk.rows) == 4


@pytest.mark.parametrize("undo", [True, False])
@pytest.mark.parametrize("fault", ["offscreen", "focus", "unavailable", "accepted"])
def test_history_step(undo: bool, fault: str) -> None:
    """Guard the current native entry without assuming its author."""
    desk = AdvancedDesk(["SET A TO 1"])
    desk.item.CurrentIsOffscreen = fault == "offscreen"

    if fault == "focus":
        desk.ui.verify_environment.side_effect = Refused("FOCUS_CHANGED")

    elif fault == "unavailable":
        desk.ui.menu.side_effect = Refused("COMMAND_DISABLED")

    request = (ed.Undo if undo else ed.Redo)(session_id="s", subflow="Main")
    report = desk.run(request)
    assert report.changed is (fault == "accepted")
    assert desk.events == ([1] if fault == "accepted" else [])


@pytest.mark.parametrize("margins", [[1, 2], [1, 3]])
def test_state_selection_token(margins: list[int]) -> None:
    """Round-trip a verified group through the reference store and reject drift."""
    desk = AdvancedDesk(["SET A TO 1"] * 3)
    desk.selected = margins
    refs = e.References()
    select = e.Select(session_id="s", subflow="Main", mode="positions", positions=margins)
    evidence = e.Observation(
        result=e.Result(status="selected", selected=margins, subflow="Main"),
        revision=desk.ui.fingerprint(),
    )
    token = refs.publish(e.Job(request=select), 0, "", evidence).selection_ref
    assert token
    request = ed.SetEnabled(session_id="s", subflow="Main", ref=token, enabled=False)
    job = refs.resolve(request)[0]
    job = e.Job.model_validate_json(job.model_dump_json())

    with patch("power_automate_mcp.automation.authoring.Clipboard", return_value=desk.clip):
        result = Editor(desk.ui, job, request).run()
        assert result.compatible(job) and result.result.status == "updated"
        desk.selected = [2, 3]
        assert Editor(desk.ui, job, request).run().result.status == "STALE_REFERENCE"

    assert desk.events == [1]

    with pytest.raises(e.Stale):
        refs.resolve(ed.Cut(session_id="s", subflow="Main", ref=token))


@pytest.mark.parametrize("already", [True, False])
def test_logging_preserves_disabled_metadata(already: bool) -> None:
    """A disabled action can still carry an independent logging setting."""
    source = "@@CustomNote: 'Keep'\nDISABLE SET A TO 1"
    prefix = "@@EnableLogging: 'False'\n"
    desk = AdvancedDesk([(prefix if already else "") + source])
    desk.item.CurrentName = "Enable logging" if already else "Disable logging"
    desk.ui.by_id.side_effect = lambda key, *args: (
        [desk.item] if key == Control.ENABLE_LOGGING else []
    )

    def change() -> None:
        desk.events.append(1)
        desk.rows[0] = prefix + source

    desk.ui.invoke.return_value = change
    result = desk.run(ed.SetLogging(session_id="s", subflow="Main", position=1, enabled=False))
    assert result.changed is not already and desk.rows == [prefix + source]
    assert len(desk.events) == int(not already)


@pytest.mark.parametrize("fault", ["inline", "drift", "accepted", "reset", "expiry"])
def test_rename_confirmation(fault: str) -> None:
    """Only Enter or the explicit Reset command authorizes a name change."""
    source = "SET A TO 1"
    renamed = "@@CustomName: 'A name'\n" + source
    desk = AdvancedDesk([renamed if fault == "reset" else source])
    field = Mock(CurrentIsReadOnly=False, CurrentValue="Set variable")
    box = Mock(CurrentHasKeyboardFocus=True)
    desk.ui.window.con.VK_RETURN = 13
    desk.ui._pattern.return_value = field
    desk.ui.by_id.side_effect = lambda key, *args: [box if key == Control.RENAME_BOX else desk.item]

    def write(text: str) -> None:
        field.CurrentValue = text

        if fault == "drift":
            box.CurrentHasKeyboardFocus = False

    def enter() -> None:
        desk.events.append(13)
        desk.rows[0] = source if fault == "reset" else renamed
        raise RuntimeError

    def open_editor() -> None:
        if fault == "inline":
            box.CurrentHasKeyboardFocus = False

    desk.ui.invoke.return_value = enter if fault == "reset" else open_editor
    field.SetValue.side_effect = write
    desk.ui.prepare_key.side_effect = lambda k: enter if k == 13 else lambda: desk.key(k)

    def expired(reserve_s: float = 0.0) -> bool:
        return bool(fault == "expiry" and desk.ui._pattern.called)

    with patch.object(deadlines, "expired", expired):
        result = desk.run(
            ed.SetName(
                session_id="s",
                subflow="Main",
                position=1,
                name=None if fault == "reset" else "A name",
            )
        )

    assert result.changed is (fault in ("accepted", "reset"))

    if fault == "expiry":
        assert result.status == "BUDGET_EXHAUSTED"
        field.SetValue.assert_not_called()
        assert desk.events == [desk.ui.window.con.VK_ESCAPE]

    else:
        assert len(desk.events) == int(bool(result.changed))


@pytest.mark.parametrize("fault", ["owner", "environment", "focus", "save", "clear", "expiry"])
def test_note_dialog(fault: str) -> None:
    """Verify form ownership, note readback and the final Save boundary."""
    source = "SET X TO 1"
    desk = AdvancedDesk(["@@CustomNote: 'Old'\n" + source])
    ui = desk.ui
    ui.hwnd = 11
    ui.gui.GetForegroundWindow.return_value = 11
    ui.gui.GetWindow.return_value = 12 if fault == "owner" else 11
    ui.window.con.VK_RETURN = 13
    ui.environment = "E"
    form = Mock(CurrentProcessId=ui.pid, CurrentAutomationId=Control.DIALOG_WINDOW)
    ui.uia.ElementFromHandle.return_value = form
    ui.uia.CompareElements.return_value = True
    box = Mock(CurrentHasKeyboardFocus=True)
    field = Mock(CurrentValue="Old", CurrentIsReadOnly=False)
    ui._pattern.return_value = field
    save = Mock(CurrentIsEnabled=True)
    cancel = Mock()
    ui.one.side_effect = lambda key, *args: {
        Control.NOTE_BOX: box,
        Control.ACTION_CANCEL: cancel,
        Control.ACTION_SAVE: save,
    }[key]

    def write(value: str) -> None:
        field.CurrentValue = value

        if fault == "focus":
            box.CurrentHasKeyboardFocus = False

    def submit() -> None:
        ui.gui.GetForegroundWindow.return_value = 11
        desk.events.append(1)
        desk.rows[0] = source if fault == "clear" else "@@CustomNote: 'A\\\\r\\\\nB'\n" + source
        raise RuntimeError

    field.SetValue.side_effect = write
    ui.invoke.side_effect = lambda item: submit if item is save else cancel
    ui.prepare_key.side_effect = lambda k: (
        (lambda: setattr(ui.gui.GetForegroundWindow, "return_value", 20))
        if k == 13
        else lambda: desk.key(k)
    )
    request = ed.SetNote(
        session_id="s", subflow="Main", position=1, note=None if fault == "clear" else "A\nB"
    )

    def expired(reserve_s: float = 0.0) -> bool:
        return bool(fault == "expiry" and box.SetFocus.called)

    with (
        patch.object(deadlines, "expired", expired),
        patch(
            "power_automate_mcp.automation.windows._environment_name",
            return_value="X" if fault == "environment" else "E",
        ),
    ):
        report = desk.run(request)

    if fault == "expiry":
        assert report.status == "BUDGET_EXHAUSTED"
        field.SetValue.assert_not_called()

    assert report.changed is (fault in ("save", "clear"))
    assert len(desk.events) == int(bool(report.changed))
    assert cancel.call_count == int(fault in ("environment", "focus", "expiry"))


def test_partial_native_batch() -> None:
    """Separate confirmed changed rows from those the provider skipped."""
    desk = AdvancedDesk(["SET A TO 1", "SET B TO 1"])

    def first_only() -> None:
        desk.events.append(1)
        desk.rows[0] = "DISABLE " + desk.rows[0]

    desk.ui.invoke.return_value = first_only
    result = desk.run(ed.SetEnabled(session_id="s", subflow="Main", enabled=False, start=1, end=2))
    assert isinstance(result, ed.PropertyReport) and result.status == "partial"
    assert result.modified == [1] and result.inconclusive == [2] and desk.events == [1]


@pytest.mark.parametrize("operation", ["cut", "relocate", "state"])
@pytest.mark.parametrize("fault", ["growth", "shrink", "identity"])
def test_scope_changes(operation: str, fault: str) -> None:
    """Require the original closing delimiter despite unchanged canvas totals."""
    desk = AdvancedDesk(["# A", "IF 1 = 1 THEN", "WAIT 1", "END", "# B", "# C"])
    capture = desk.capture

    def mutate(fn: Callable[[], None]) -> str:
        text = capture(fn)

        if fault == "identity":
            desk.ids[2] = 42

        elif fault == "growth":
            desk.rows[3:5] = ["WAIT 1", "END"]

        else:
            desk.rows[2:4] = ["END", "WAIT 1"]

        return text

    desk.clip.capture.side_effect = mutate
    source = dict(session_id="s", subflow="Main", position=2, target="block")
    request: ed.Request

    if operation == "cut":
        request = ed.Cut.model_validate(source)

    elif operation == "relocate":
        request = ed.Relocate.model_validate(dict(source, placement="end"))

    else:
        request = ed.SetEnabled.model_validate(dict(source, enabled=False))

    result = desk.run(request)
    assert result.status == "SOURCE_CHANGED" and not desk.events


@pytest.mark.parametrize("destination", [2, 3, 4])
def test_overlapping_relocation(destination: int) -> None:
    """Even an interior anchor in a block cannot double as a destination."""
    desk = AdvancedDesk(["# A", "IF 1 = 1 THEN", "WAIT 1", "END", "# B"])
    result = desk.run(
        ed.Relocate(
            session_id="s",
            subflow="Main",
            position=2,
            target="block",
            placement="after",
            destination=destination,
        )
    )
    assert result.status == "AMBIGUOUS_TARGET" and not desk.events


def test_relocate_after_block() -> None:
    """Resolve the destination closer before calculating the original gap."""
    desk = AdvancedDesk(["# A", "IF 1 = 1 THEN", "WAIT 1", "END", "# B"])
    result = desk.run(
        ed.Relocate(
            session_id="s",
            subflow="Main",
            position=1,
            placement="after",
            destination=2,
            destination_target="block",
        )
    )
    assert result.start == 4 and desk.rows[3] == "# A" and desk.events == [ord("V"), 127]


@pytest.mark.parametrize("operation", ["cut", "relocate"])
def test_no_dispatch_despite_external_delta(operation: str) -> None:
    """An intervening equivalent change cannot authorize a second destructive step."""
    desk = AdvancedDesk(["# A", "# B", "# C"])

    def skip(key: int, fn: Callable[[], None], **kwargs: object) -> None:
        if desk.ui.prepare_key.call_args.args[0] == ord("C"):
            fn()

        elif operation == "cut":
            desk.rows.pop(1)

        else:
            desk.rows.append("# B")

    desk.ui.modified.side_effect = skip
    request = (
        ed.Cut(session_id="s", subflow="Main", position=2)
        if operation == "cut"
        else ed.Relocate(session_id="s", subflow="Main", position=2, placement="end")
    )
    result = desk.run(request)
    assert not result.dispatched and result.changed is False and not desk.events


class TransferDesk(NativeDesk):
    """Drive real command preparation, selection and clipboard transactions."""

    def __init__(self, rows: list[str], fault: str = "") -> None:
        """Keep identities independent of position and model the Windows clipboard."""
        self.ids = list(range(1, len(rows) + 1))
        super().__init__(selected=min(2, len(rows)))
        self.rows = rows
        self.fault = fault
        self.generation = 1
        self.owner = 8
        self.text = "prior"
        self.inserted = -1
        self.cut = False
        self.external = False
        self.ui.prepare_key.side_effect = self.prepare
        self.ui.selection_ids = {}
        self.ui.selected()

        clip = fake_clipboard()
        self.native = clip
        clip.pid = 42
        clip.proc = Mock()
        clip.proc.GetWindowThreadProcessId.side_effect = lambda h: (1, 42 if h == 9 else 99)
        clip.owner = self.get_owner
        clip.cb.GetClipboardSequenceNumber.side_effect = lambda: self.generation
        clip.cb.GetClipboardData.side_effect = self.get_data
        clip.cb.EmptyClipboard.side_effect = lambda: self.write("", 8)
        clip.cb.SetClipboardText.side_effect = self.publish
        self.published_reads = 0
        clip.cb.CloseClipboard.side_effect = self.closed
        clip.gui.DestroyWindow.side_effect = self.destroyed

    def transfer(self, job: e.Job) -> e.Observation:
        """Cross both private serialization boundaries and check the response."""
        job = e.Job.model_validate_json(job.model_dump_json())
        assert isinstance(job.request, ed.Request)

        with (
            patch("power_automate_mcp.automation.authoring.Clipboard", return_value=self.native),
            patch("power_automate_mcp.automation.clipboard.sleep"),
        ):
            result = Editor(self.ui, job, job.request).run()

        observed = e.Observation.model_validate_json(result.model_dump_json())
        assert observed.compatible(job), observed

        return observed

    def closed(self) -> None:
        """A delayed external owner can arrive on close or after readback."""
        if self.cut and not self.external and self.owner == 8:
            if self.fault == "close" or (self.fault == "after_read" and self.published_reads == 1):
                self.write("external", 10)

    def destroyed(self, handle: int) -> None:
        """Simulate an external generation while releasing the hidden owner."""
        if self.fault == "destroy":
            self.write("external", 10)

    def choose(self, r: e.Select) -> list[int]:
        """Recreate the all-selection case for nested ranges."""
        if r.mode == "all":
            self.selected = list(range(1, len(self.rows) + 1))
            return Selection.selected(self.ui)

        return super().choose(r)

    def node(self, n: int) -> Mock:
        """Materialize the current margin with its persistent test identity."""
        item = super().node(n)
        item.GetRuntimeId.return_value = (self.ids[n - 1],)
        return item

    def write(self, text: str, owner: int) -> None:
        """Track independent changes and fail on writes over an external generation."""
        assert not self.external
        self.text = text
        self.generation += 1
        self.owner = owner
        self.external = owner == 10

    def get_owner(self) -> int:
        """Interrupt the publication check on transaction exit."""
        if (
            self.fault == "exit"
            and self.cut
            and self.owner == 8
            and self.published_reads == 1
            and not self.external
        ):
            self.write("external", 10)

        return self.owner

    def change_generation(self, key: int) -> str:
        """Simulate a same-owner write while capture is being verified."""
        self.generation += 1
        self.external = True
        self.text = "external"

        return self.text

    def get_data(self, key: int) -> str:
        """Read the current synthetic Unicode data."""
        if self.cut and self.owner == 8:
            self.published_reads += 1

            if self.published_reads == 2:
                if self.fault == "receipt":
                    self.write("external", 10)

                elif self.fault == "receipt_failure":
                    raise OSError

        return self.text

    def publish(self, text: str, key: int) -> None:
        """Install text under the hidden owner."""
        if self.fault == "write_failure":
            raise OSError

        self.write(text, 8)

        if self.fault == "unicode":
            self.write("external", 10)

    def prepare(self, key: int) -> Callable[[], None]:
        """Interleave external changes at the destructive command boundary."""
        if key == 127 and self.fault == "prepare":
            self.rows[self.inserted] = "# Y"

        if key == ord("X") and self.fault == "before":
            self.write("external", 10)

        return Panels.prepare_key(self.ui, key)

    def key(self, key: int) -> None:
        """Apply a single native key, optionally racing an independent edit."""
        start = self.selected[0] - 1 if self.selected else len(self.rows)
        end = self.selected[-1] if self.selected else start

        if key == ord("C"):
            if self.cut and self.fault == "neighbors":
                self.write("external", 10)
                return

            if self.inserted >= 0 and self.ids[start] == 2 and 100 not in self.ids[start:end]:
                if self.fault in ("content", "both"):
                    self.rows[self.inserted] = "# Y"

                if self.fault in ("identity", "both"):
                    self.ids[self.inserted] = 900

                if self.fault == "remove":
                    del self.rows[self.inserted]
                    del self.ids[self.inserted]

                elif self.fault == "source":
                    self.rows[start] = "# Y"

                elif self.fault == "boundary":
                    self.rows[self.inserted + 1], self.rows[self.inserted + 2] = (
                        self.rows[self.inserted + 2],
                        self.rows[self.inserted + 1],
                    )

            self.write("\n".join(self.rows[i - 1] for i in self.selected), 9)
            return

        self.events.append(key)

        if key == ord("V"):
            self.inserted = start
            rows = actions(self.text)
            self.rows[start:start] = rows
            self.ids[start:start] = list(range(100, 100 + len(rows)))

        elif key == 127:
            del self.rows[start:end]
            del self.ids[start:end]

        elif key == ord("X"):
            self.cut = True
            text = "\n".join(self.rows[start:end])

            if self.fault.startswith("wrong"):
                start += 1
                end += 1

            if self.fault == "partial":
                end -= 1

            if self.fault != "noop":
                del self.rows[start:end]
                del self.ids[start:end]

            if self.fault == "moved":
                # The expected gap is intact, but B still exists in place of D.
                self.rows[-1] = "# B"
                self.ids[-1] = 2

            if self.fault == "clone":
                self.rows[start] = "# B"
                self.ids[start] = 1000

            if self.fault == "focus":
                self.ui.gui.GetForegroundWindow.return_value = 0

            if self.fault in ("lost", "wrong", "noop", "partial", "clone", "focus", "moved"):
                self.write("external", 10)

            else:
                self.write("# incompatible" if self.fault == "wrong_text" else text, 9)

                if self.fault == "format":
                    self.native.cb.IsClipboardFormatAvailable.return_value = False

                elif self.fault == "busy":
                    self.native.cb.OpenClipboard.side_effect = OSError

                elif self.fault == "generation":
                    self.native.cb.GetClipboardData.side_effect = self.change_generation

        raise RuntimeError("provider after acceptance")


@pytest.mark.parametrize(
    ("fault", "status", "outcome", "reason"),
    [
        ("", "cut", "published", None),
        ("before", "CLIPBOARD_CHANGED", "external", "CLIPBOARD_CHANGED"),
        ("wrong", "EFFECT_UNKNOWN", "external", "CLIPBOARD_CHANGED"),
        ("wrong_text", "EFFECT_UNKNOWN", "published", "COPY_UNCONFIRMED"),
        ("moved", "EFFECT_UNKNOWN", "external", "CLIPBOARD_CHANGED"),
        ("clone", "EFFECT_UNKNOWN", "external", "CLIPBOARD_CHANGED"),
        ("noop", "EFFECT_UNKNOWN", "external", "CLIPBOARD_CHANGED"),
        ("partial", "EFFECT_UNKNOWN", "external", "CLIPBOARD_CHANGED"),
        ("focus", "EFFECT_UNKNOWN", "external", "CLIPBOARD_CHANGED"),
        ("format", "partial", "unknown", "FORMAT_UNAVAILABLE"),
        ("busy", "partial", "unknown", "CLIPBOARD_BUSY"),
        ("generation", "partial", "external", "CLIPBOARD_CHANGED"),
        ("write_failure", "partial", "failed", "CLIPBOARD_WRITE_FAILED"),
        ("receipt_failure", "partial", "unknown", "COPY_UNCONFIRMED"),
        *[
            (stage, "partial", "external", "CLIPBOARD_CHANGED")
            for stage in (
                "lost",
                "neighbors",
                "unicode",
                "close",
                "after_read",
                "exit",
                "destroy",
                "receipt",
            )
        ],
    ],
)
def test_cut_reconciliation(fault: str, status: str, outcome: str, reason: str | None) -> None:
    """A count delta or lost publication must never invent a receipt or an effect."""
    desk = TransferDesk(["# A", "# B", "# C", "# D"], fault)
    count = 2 if fault == "partial" else 1
    request = ed.Cut(session_id="s", subflow="Main", start=2, end=1 + count)
    job = e.Job(request=request)
    result = desk.transfer(job)
    assert isinstance(result.result, e.Edited)
    report = result.result.report
    assert (report.status, report.clipboard, report.reason) == (status, outcome, reason)
    assert report.dispatched is (fault != "before")
    assert desk.down.count(ord("X")) == int(report.dispatched)
    assert desk.down == desk.up and not desk.down.count(127)
    assert bool(result.action_copy) == (status == "cut")

    if status == "EFFECT_UNKNOWN":
        assert report.changed is None and report.removed is None

    elif status == "partial" or status == "cut":
        assert report.changed and report.removed == 1 and report.current_total == 3

    else:
        assert report.changed is False and report.removed is None

    if fault.startswith("wrong"):
        assert desk.rows == ["# A", "# B", "# D"]

    if desk.external:
        assert desk.text == "external" and desk.native.cb.SetClipboardData.call_count == 0

    refs = e.References()
    public = refs.publish(job, 0, "", result)
    assert isinstance(public, e.Edited)
    assert bool(public.report.copy_ref) == (status == "cut")

    if public.report.copy_ref:
        paste = ed.Paste(
            session_id="s", subflow="Main", placement="end", copy_ref=public.report.copy_ref
        )
        resolved = refs.resolve(paste)[0]
        assert resolved.action_copy == result.action_copy
        desk.write("external", 10)
        stale = desk.transfer(resolved)
        assert stale.result.status == "CLIPBOARD_CHANGED" and ord("V") not in desk.down


@pytest.mark.parametrize("fault", ["", "lost", "wrong"])
def test_cut_block_survivors(fault: str) -> None:
    """Require the right original closer's successor after a complete block Cut."""
    desk = TransferDesk(["# A", "IF 1 = 1 THEN", "# B", "END", "# D"], fault)
    request = ed.Cut(session_id="s", subflow="Main", position=2, target="block")
    outcome = desk.transfer(e.Job(request=request))
    assert isinstance(outcome.result, e.Edited)
    report = outcome.result.report
    assert desk.down.count(ord("X")) == 1
    assert report.status == {"": "cut", "lost": "partial", "wrong": "EFFECT_UNKNOWN"}[fault]
    assert report.removed == (None if fault == "wrong" else 3)


@pytest.mark.parametrize("change", ["initial", "paste", "renew", "none"])
def test_paste_generation(change: str) -> None:
    """Protect concurrent data and renew only the original receipt payload."""
    desk = TransferDesk(["# A", "# B"])
    desk.text = "# P"
    receipt = ed.Receipt.observe((desk.generation, desk.owner), desk.text, 1)
    request = ed.Paste(session_id="s", subflow="Main", placement="end", copy_ref="key")
    prepare = desk.prepare
    put = desk.native.put

    def guard(key: int) -> Callable[[], None]:
        if key == ord("V") and change == "paste":
            desk.write("external", 10)

        return prepare(key)

    def renew(text: str, *, before_write: Callable[[], object] | None = None) -> None:
        if change == "renew" and desk.inserted >= 0:
            desk.write("external", 10)

        put(text, before_write=before_write)

    if change == "initial":
        desk.native.initial = (desk.generation, desk.owner)
        desk.write("external", 10)

    desk.ui.prepare_key.side_effect = guard

    with patch.object(desk.native, "put", side_effect=renew):
        observed = desk.transfer(e.Job(request=request, action_copy=receipt))

    sent = change in ("renew", "none")
    assert desk.down.count(ord("V")) == int(sent)
    assert desk.rows == ["# A", "# B"] + (["# P"] if sent else [])
    assert observed.result.status == ("pasted" if sent else "CLIPBOARD_CHANGED")

    if change == "none":
        assert desk.text == "# P"
        assert observed.action_copy == ed.Receipt.observe((desk.generation, desk.owner), "# P", 1)

    else:
        assert desk.text == "external" and observed.action_copy is None


@pytest.mark.parametrize("elapsed", [40.0, 200.0])
def test_compound_dispatch_budget(elapsed: float) -> None:
    """Allow a verified late Delete while keeping a finite deadline."""
    desk = TransferDesk(["# A", "# B"])
    request = ed.Replace(session_id="s", subflow="Main", position=2, robin="# C")

    def clock() -> float:
        return elapsed if desk.inserted >= 0 else 1.0

    with patch("power_automate_mcp.automation.authoring.perf_counter", side_effect=clock):
        result = desk.transfer(e.Job(request=request))

    assert desk.down.count(ord("V")) == 1
    assert desk.down.count(127) == int(elapsed == 40.0)
    assert result.result.status == ("replaced" if elapsed == 40.0 else "partial")


@pytest.mark.parametrize("kind", ["delete", "move", "cut"])
def test_same_text_new_source(kind: str) -> None:
    """Changing identity between the neighborhood and source reads revokes permission."""
    desk = TransferDesk(["# A", "# B", "# C"])
    choose = desk.choose

    def narrow(request: e.Select) -> list[int]:
        if request.start == request.end == 2:
            desk.ids[1] = 42

        return choose(request)

    desk.ui.choose.side_effect = lambda r, **kw: narrow(r)
    options = {"direction": "up"} if kind == "move" else {}
    models: dict[str, type[ed.Request]] = {"delete": ed.Delete, "move": ed.Move, "cut": ed.Cut}
    request = models[kind].model_validate(
        dict(session_id="s", subflow="Main", position=2, **options)
    )
    result = desk.transfer(e.Job(request=request))

    assert result.result.status == "SOURCE_CHANGED"
    assert desk.down.count(127) == desk.down.count(ord("X")) == desk.down.count(93) == 0
    assert desk.rows == ["# A", "# B", "# C"]


@pytest.mark.parametrize(
    ("old", "new"),
    [
        (1, 1),
        (1, 5),
        (5, 1),
        (5, 5),
        (10, 25),
        (25, 10),
        (27, 14),
        (14, 27),
        (25, 25),
        (50, 50),
        (100, 10),
        (10, 100),
    ],
)
def test_replace_full_range(old: int, new: int) -> None:
    """Verify the complete permutation even when identical actions span the viewport."""
    desk = TransferDesk(["# Same"] * old)
    desk.ids = list(range(1000, 1000 + old))
    rows = [f"SET Value TO {i}" for i in range(new)]
    request = ed.Replace(session_id="s", subflow="Main", start=1, end=old, robin="\n".join(rows))
    result = desk.transfer(e.Job(request=request))

    assert result.result.status == "replaced"
    assert desk.down.count(ord("V")) == desk.down.count(127) == 1
    assert desk.rows == rows and desk.ids == list(range(100, 100 + new))


@pytest.mark.parametrize("op", ["replace", "relocate"])
@pytest.mark.parametrize(
    "fault",
    [
        "insert",
        "delete",
        "reorder",
        "designer",
        "tab",
        "selection",
        "focus",
        "clipboard",
        "identity",
        "missing",
        "content",
        "duplicate",
    ],
)
def test_compound_delete_guard(op: str, fault: str) -> None:
    """A prepared key must not authorize deletion after an observable change."""
    desk = TransferDesk(["# Same"] * 4 + ["# End"])

    def prepare(key: int) -> Callable[[], None]:
        if key != 127:
            return desk.prepare(key)

        index = desk.ids.index(2)

        match fault:
            case "insert":
                desk.rows.insert(0, "# Same")
                desk.ids.insert(0, 800)

            case "delete":
                desk.rows.pop()
                desk.ids.pop()

            case "reorder":
                desk.ids[index : index + 2] = [3, 2]

            case "designer":
                desk.ui.verify_environment.side_effect = Refused("VIEW_CHANGED")

            case "tab":
                desk.ui.key = "different tab"

            case "selection":
                desk.selected = [1]

            case "focus":
                desk.ui.gui.GetForegroundWindow.return_value = 0

            case "clipboard":
                desk.write("external", 10)

            case "identity":
                desk.ids[index] = 900

            case "missing":
                desk.ui.selected_nodes.side_effect = Refused("SELECTION_UNCONFIRMED")

            case "content":
                desk.rows[index] = "# Changed"

            case "duplicate":
                desk.ids[index + 1] = 2

        return desk.prepare(key)

    desk.ui.prepare_key.side_effect = prepare
    request = (
        ed.Replace(session_id="s", subflow="Main", start=2, end=3, robin="# Same")
        if op == "replace"
        else ed.Relocate(session_id="s", subflow="Main", start=2, end=3, placement="end")
    )
    result = desk.transfer(e.Job(request=request))

    assert result.result.status == "partial"
    assert desk.down.count(ord("V")) == 1 and desk.down.count(127) == 0


@pytest.mark.parametrize("relocate", [False, True])
@pytest.mark.parametrize("drift", [False, True])
def test_virtual_source_lifetime(relocate: bool, drift: bool) -> None:
    """A virtual peer can be recycled when anchoring Paste clears the source selection."""
    desk = TransferDesk(["# A", "# B", "# B", "# D"])
    select = desk.ui.selected.side_effect
    send = desk.send
    source: weakref.ReferenceType[Mock] | None = None

    def selected() -> list[int]:
        nonlocal source
        positions: list[int] = select()

        if positions == [1, 2, 3, 4] and desk.inserted < 0:
            peer = Mock()
            desk.ui.selection_peers = [peer]
            source = weakref.ref(peer)

        return positions

    def dispatch(hwnd: int, message: int, key: int, *args: object) -> None:
        if message == 1 and key == ord("V"):
            assert source is not None

            if drift or source() is None:
                desk.ids[1] = 900

        send(hwnd, message, key, *args)

    desk.ui.selected.side_effect = selected
    desk.ui.gui.SendMessageTimeout.side_effect = dispatch
    request = (
        ed.Relocate(session_id="s", subflow="Main", start=2, end=3, placement="end")
        if relocate
        else ed.Replace(session_id="s", subflow="Main", start=2, end=3, robin="# X")
    )
    result = desk.transfer(e.Job(request=request))

    assert desk.down.count(ord("V")) == 1 and desk.down.count(127) == int(not drift)
    expected = "relocated" if relocate else "replaced"
    assert result.result.status == ("partial" if drift else expected)


@pytest.mark.parametrize("relocate", [False, True])
@pytest.mark.parametrize("remaining", [44.999, 45.0])
def test_early_compound_reserve(relocate: bool, remaining: float) -> None:
    """Decline before publishing the payload or preparing a Paste key."""
    desk = TransferDesk(["# A", "# B", "# C"])
    request = (
        ed.Relocate(session_id="s", subflow="Main", position=2, placement="start")
        if relocate
        else ed.Replace(session_id="s", subflow="Main", position=2, robin="# X")
    )
    deadline = deadlines.Deadline(remaining)

    with (
        patch.object(deadlines, "monotonic", return_value=0.0),
        patch.object(deadlines, "current", ContextVar("test", default=deadline)),
    ):
        result = desk.transfer(e.Job(request=request)).result

    assert isinstance(result, e.Edited)
    assert result.status == "BUDGET_EXHAUSTED"
    assert not result.report.dispatched and result.report.changed is False
    assert desk.down == [ord("C")]
    desk.native.cb.EmptyClipboard.assert_not_called()


@pytest.mark.parametrize("relocate", [False, True])
@pytest.mark.parametrize("local", [False, True])
@pytest.mark.parametrize("remaining", [0.0, 0.05, 44.999, 45.0, 45.001, 50.0])
def test_compound_paste_budget(relocate: bool, local: bool, remaining: float) -> None:
    """Consume only one clock's reserve during the final foreground check."""
    desk = TransferDesk(["# A", "# B", "# C"])
    request = (
        ed.Relocate(session_id="s", subflow="Main", position=2, placement="start")
        if relocate
        else ed.Replace(session_id="s", subflow="Main", position=2, robin="# X")
    )
    clock = Mock(return_value=100.0)
    deadline = deadlines.Deadline(1050.0)

    def focus() -> int:
        if desk.native.cb.SetClipboardText.called:
            if local:
                clock.return_value = 295.0 - remaining

            else:
                deadline.expires_at = 1000.0 + remaining

        return 8

    desk.ui.gui.GetForegroundWindow.side_effect = focus

    with (
        patch.object(authoring, "perf_counter", clock),
        patch.object(deadlines, "monotonic", return_value=1000.0),
        patch.object(deadlines, "current", ContextVar("test", default=deadline)),
    ):
        result = desk.transfer(e.Job(request=request)).result

    assert isinstance(result, e.Edited)
    report = result.report
    accepted = remaining > 45.0
    assert report.dispatched is accepted and report.changed is accepted
    assert desk.down.count(ord("V")) == desk.down.count(127) == int(accepted)
    assert desk.down == desk.up
    desk.native.cb.SetClipboardText.assert_called_once()

    if accepted:
        assert report.status == ("relocated" if relocate else "replaced")

    else:
        assert report.status == "BUDGET_EXHAUSTED"
        assert desk.rows == ["# A", "# B", "# C"]


@pytest.mark.parametrize("relocate", [False, True])
@pytest.mark.parametrize("remaining", [0.0, 1.0])
def test_compound_delete_budget(relocate: bool, remaining: float) -> None:
    """The second step needs a live budget, without reserving another 45 seconds."""
    desk = TransferDesk(["# A", "# B", "# C"])
    request = (
        ed.Relocate(session_id="s", subflow="Main", position=2, placement="start")
        if relocate
        else ed.Replace(session_id="s", subflow="Main", position=2, robin="# X")
    )
    deadline = deadlines.Deadline(60.0)

    def focus() -> int:
        if desk.ui.unmodified.called:
            deadline.expires_at = remaining

        return 8

    desk.ui.gui.GetForegroundWindow.side_effect = focus

    with (
        patch.object(deadlines, "monotonic", return_value=0.0),
        patch.object(deadlines, "current", ContextVar("test", default=deadline)),
    ):
        result = desk.transfer(e.Job(request=request)).result

    assert isinstance(result, e.Edited)
    assert result.report.changed and result.report.dispatched
    assert desk.down.count(ord("V")) == 1 and desk.down.count(127) == int(remaining)

    if remaining:
        assert result.status == ("relocated" if relocate else "replaced")

    else:
        assert result.status == "partial" and result.report.reason == "BUDGET_EXHAUSTED"
        assert desk.rows == (
            ["# B", "# A", "# B", "# C"] if relocate else ["# A", "# X", "# B", "# C"]
        )


@pytest.mark.parametrize(
    "stage", ["verify_canvas", "selected", "fingerprint", "generation", "focus"]
)
@pytest.mark.parametrize("local", [False, True])
def test_auxiliary_copy_budget(stage: str, local: bool) -> None:
    """Expire inside capture, after the clipboard preflight and before the key pair."""
    desk = TransferDesk(["# A", "# B", "# C"])
    request = ed.Delete(session_id="s", subflow="Main", position=2)
    clock = Mock(return_value=100.0)
    deadline = deadlines.Deadline(50.0)

    if stage == "focus":
        owner, method = desk.ui.gui, "GetForegroundWindow"

    elif stage == "generation":
        owner, method = desk.native, "generation"

    else:
        owner, method = desk.ui, stage

    original = getattr(owner, method)

    def probe() -> object:
        if desk.ui.modified.called:
            if local:
                clock.return_value = 134.0

            else:
                deadline.expires_at = 0.0

        return original()

    with (
        patch.object(owner, method, probe),
        patch.object(authoring, "perf_counter", clock),
        patch.object(deadlines, "monotonic", return_value=0.0),
        patch.object(deadlines, "current", ContextVar("test", default=deadline)),
    ):
        result = desk.transfer(e.Job(request=request)).result

    assert isinstance(result, e.Edited)
    assert result.status == "BUDGET_EXHAUSTED"
    assert not result.report.dispatched and result.report.changed is False
    assert not desk.down and not desk.up and desk.generation == 1
    desk.native.gui.DestroyWindow.assert_called_once()


@pytest.mark.parametrize("fault", ["focus", "deadline", "attempt"])
def test_clipboard_dispatch_boundary(fault: str) -> None:
    """No dispatch can be recorded until all publication checks pass."""
    desk = TransferDesk(["# A", "# B"])
    request = ed.Copy(session_id="s", subflow="Main", position=2)
    clock = Mock(return_value=0.0)
    deadline = deadlines.Deadline(10.0)

    def verify() -> None:
        if fault == "focus":
            clock.return_value = 10.0

        elif fault == "deadline":
            clock.side_effect = [0.0, 10.0]

    with (
        patch.object(authoring, "Clipboard", return_value=desk.native),
        patch.object(deadlines, "monotonic", clock),
        patch.object(deadlines, "current", ContextVar("test", default=deadline)),
        desk.native.transaction(),
    ):
        editor = Editor(desk.ui, e.Job(request=request), request)

        if fault == "attempt":
            desk.native.cb.EmptyClipboard.side_effect = OSError

        with pytest.raises(Refused):
            desk.native.put("synthetic", before_write=verify, begin_write=editor.begin_effect)

    assert editor.sent is (fault == "attempt")
    assert desk.native.cb.EmptyClipboard.call_count == int(editor.sent)
    desk.native.cb.SetClipboardText.assert_not_called()


@pytest.mark.parametrize("replace", [True, False])
@pytest.mark.parametrize(
    "fault", ["", "both", "identity", "content", "source", "prepare", "remove"]
)
def test_transfer_evidence(replace: bool, fault: str) -> None:
    """Interleave changes during the displaced source copy or Delete preparation."""
    desk = TransferDesk(["# A", "# B", "# C", "# D"], fault)
    request = (
        ed.Replace(session_id="s", subflow="Main", position=2, robin="# X")
        if replace
        else ed.Relocate(session_id="s", subflow="Main", position=2, placement="end")
    )
    outcome = desk.transfer(e.Job(request=request))
    assert isinstance(outcome.result, e.Edited)
    report = outcome.result.report
    assert report.changed and report.dispatched
    assert desk.down.count(ord("V")) == 1 and desk.down.count(127) == int(not fault)
    assert desk.down == desk.up

    if fault:
        assert report.status == "partial" and report.removed is None
        assert 2 in desk.ids

        if fault == "both":
            assert desk.rows == (
                ["# A", "# Y", "# B", "# C", "# D"]
                if replace
                else ["# A", "# B", "# C", "# D", "# Y"]
            )

    else:
        assert report.status == ("replaced" if replace else "relocated")
        assert desk.rows == (
            ["# A", "# X", "# C", "# D"] if replace else ["# A", "# C", "# D", "# B"]
        )


@pytest.mark.parametrize(
    ("size", "first", "last", "placement", "anchor"),
    [
        (size, first, last, placement, anchor)
        for size in range(1, 7)
        for first in range(1, size + 1)
        for last in range(first, size + 1)
        for placement in ("start", "end", "before", "after")
        for anchor in (
            [None]
            if placement in ("start", "end")
            else [n for n in range(1, size + 1) if not first <= n <= last]
        )
    ],
)
def test_relocation_matrix(
    size: int, first: int, last: int, placement: ed.Placement, anchor: int | None
) -> None:
    """Compare every small interval against an independent remove-then-insert oracle."""
    original = [f"# {n}" for n in range(1, size + 1)]
    desk = AdvancedDesk(original.copy())
    expected = original.copy()
    del expected[first - 1 : last]

    if anchor:
        index = expected.index(original[anchor - 1]) + int(placement == "after")
    else:
        index = 0 if placement == "start" else len(expected)

    expected[index:index] = original[first - 1 : last]
    result = desk.run(
        ed.Relocate(
            session_id="s",
            subflow="Main",
            start=first,
            end=last,
            placement=placement,
            destination=anchor,
        )
    )
    assert desk.rows == expected
    assert result.status == ("unchanged" if original == expected else "relocated")
    assert desk.events == ([] if original == expected else [ord("V"), 127])


@pytest.mark.parametrize("fault", ["", "identity", "content", "prepare", "source"])
@pytest.mark.parametrize(("length", "replacement"), [(1, "# X\n# Y"), (2, "# B"), (2, "# B\n# B")])
def test_replace_inserted_interval(length: int, replacement: str, fault: str) -> None:
    """An identical copy with another identity cannot authorize Delete."""
    desk = TransferDesk(["# A", "# B", "# B", "# D"], fault)
    job = e.Job(
        request=ed.Replace(
            session_id="s", subflow="Main", start=2, end=1 + length, robin=replacement
        )
    )
    result = desk.transfer(job)
    assert desk.down.count(ord("V")) == 1 and desk.down.count(127) == int(not fault)

    if fault:
        assert result.result.status == "partial" and set(range(2, 2 + length)) <= set(desk.ids)

    else:
        assert result.result.status == "replaced"
        assert desk.rows == ["# A", *actions(replacement), *(["# B"] if length == 1 else []), "# D"]


@pytest.mark.parametrize("op", ["replace", "relocate"])
@pytest.mark.parametrize("fault", ["", "identity", "boundary", "prepare"])
def test_transfer_nested_boundaries(op: str, fault: str) -> None:
    """Keep an entire nested source if the new structure drifts."""
    block = ["**REGION Outer", "IF 1 = 1 THEN", "# B", "END", "**ENDREGION"]
    desk = TransferDesk(["# A", *block, "# D"], fault)
    request = (
        ed.Replace(
            session_id="s", subflow="Main", position=2, target="block", robin="\n".join(block)
        )
        if op == "replace"
        else ed.Relocate(
            session_id="s", subflow="Main", position=2, target="block", placement="start"
        )
    )
    result = desk.transfer(e.Job(request=request))
    assert desk.down.count(ord("V")) == 1 and desk.down.count(127) == int(not fault)

    if fault:
        assert result.result.status == "partial" and set(range(2, 7)) <= set(desk.ids)

    else:
        assert result.result.status in ("relocated", "replaced")


@pytest.mark.parametrize("placement", ["before", "after"])
@pytest.mark.parametrize("fault", ["", "identity", "content"])
def test_relocate_to_verified_block(placement: ed.Placement, fault: str) -> None:
    """Use the anchor's full original span on either side of a destination block."""
    desk = TransferDesk(["# A", "# B", "# C", "IF 1 = 1 THEN", "# B", "END", "# D"], fault)
    request = ed.Relocate(
        session_id="s",
        subflow="Main",
        position=2,
        placement=placement,
        destination=4,
        destination_target="block",
    )
    outcome = desk.transfer(e.Job(request=request))
    assert desk.down.count(ord("V")) == 1 and desk.down.count(127) == int(not fault)
    assert outcome.result.status == ("partial" if fault else "relocated")


@pytest.mark.parametrize("op", ["replace", "relocate"])
@pytest.mark.parametrize("phase", ["inserted", "delete", "selection"])
def test_transfer_interruption(op: str, phase: str) -> None:
    """Stop before dispatch on drift and never replay after accepted Delete."""
    desk = TransferDesk(["# A", "# B", "# C", "# D"])
    prepare = desk.prepare

    def intercept(key: int) -> Callable[[], None]:
        if (
            key == ord("C")
            and phase == "inserted"
            and desk.inserted >= 0
            and desk.selected == [desk.ids.index(2) + 1]
        ):
            desk.ids[desk.inserted] = 200

        elif key == 127 and phase == "selection":
            desk.selected = [1]

        return prepare(key)

    def send(hwnd: int, message: int, key: int, *args: object) -> None:
        if key == 127 and phase == "delete" and message == 1:
            desk.ui._locate.side_effect = Refused("VIEW_CHANGED")

        desk.send(hwnd, message, key, *args)

    desk.ui.prepare_key.side_effect = intercept
    desk.ui.gui.SendMessageTimeout.side_effect = send
    request = (
        ed.Replace(session_id="s", subflow="Main", position=2, robin="# X")
        if op == "replace"
        else ed.Relocate(session_id="s", subflow="Main", position=2, placement="end")
    )
    result = desk.transfer(e.Job(request=request))
    assert result.result.status == "partial"
    assert desk.down.count(ord("V")) == 1 and desk.down.count(127) == int(phase == "delete")


@pytest.mark.parametrize("case", ["complete", "short", "duplicate", "moved", "wrong_margin"])
def test_cut_virtual_survivors(case: str) -> None:
    """An incomplete or contradictory item container cannot prove a Cut."""
    desk = TransferDesk([f"# {n}" for n in range(11)], "lost")
    pattern = desk.ui._pattern.side_effect
    container = Mock()
    desk.ui._pattern.side_effect = lambda item, name: (
        container if name == "ItemContainer" else pattern(item, name)
    )
    counter = 0

    def next_item(previous: object, prop: int, value: object) -> Mock | None:
        nonlocal counter
        counter += 1

        if counter > len(desk.rows) or (case == "short" and counter == 5):
            return None

        item = desk.node(counter)

        if counter == 6 and case in ("duplicate", "moved"):
            item.GetRuntimeId.return_value = (2 if case == "moved" else 1,)

        return item

    container.FindItemByProperty.side_effect = next_item

    if case == "wrong_margin":
        desk.ui.node.side_effect = lambda n: desk.node(n + 1)

    result = desk.transfer(e.Job(request=ed.Cut(session_id="s", subflow="Main", position=2)))
    assert result.result.status == ("partial" if case == "complete" else "EFFECT_UNKNOWN")
    assert desk.down.count(ord("X")) == 1 and desk.down[-1] == ord("X")
    assert desk.text == "external" and counter > 0


@pytest.mark.parametrize("names,ids", [("AA", (1, 2)), ("BB", (1, 2)), ("AB", (1, 1)), ("A", (1,))])
def test_distinct_control_bindings(names: str, ids: tuple[int, ...]) -> None:
    """Never let a duplicated path or peer hide another required binding."""
    desk = Desk(["# Previous"])
    rows = []
    for name, identity in zip(names, ids, strict=True):
        entry = Mock(kind="element", path=["Local", "Page"])
        entry.name = name
        peer = Mock()
        peer.GetRuntimeId.return_value = [identity]
        rows.append((entry, peer))

    desk.ui._walk.return_value = rows
    body = "\n".join(
        f"WebAutomation.GetWebControl Control: appmask['Page']['{key}'] WebControl=> Target"
        for key in "ABA"
    )
    request = ed.Insert(session_id="s", subflow="Main", placement="end", robin=body)
    result = desk.run(request)
    assert result.status in {"STALE_REFERENCE", "AMBIGUOUS_TARGET"}
    assert not result.dispatched and not desk.events and desk.rows == ["# Previous"]
