"""Exercise passive Designer selection with synthetic window observations."""

import asyncio
import sys
from unittest.mock import AsyncMock, MagicMock, Mock, patch

import pytest
from mcp import types

from power_automate_mcp.automation import windows as native_windows
from power_automate_mcp.automation.worker import Worker
from power_automate_mcp.environment import Environment, Evidence, Language, identify
from power_automate_mcp.server import BIND, DISCOVER, session_call
from power_automate_mcp.sessions import Bind, Discover, Identity, Navigation, Scan, Sessions, Window


def _window(hwnd: int = 10, flow: str = "Example") -> Window:
    identity = Identity(
        pid=8,
        hwnd=hwnd,
        desktop_session=2,
        created="start",
        executable="private-marker",
        flow=flow,
        runtime_id=[42, hwnd],
    )

    return Window(
        identity=identity, active_tab="Main", blocked=False, foreground=False, evidence=Evidence()
    )


class Fake:
    """Return a replaceable set of windows without touching a real desktop."""

    def __init__(self, *windows: Window) -> None:
        """Start with the specified synthetic windows."""
        self.result = Scan(windows=list(windows))

    async def scan(self, request: Navigation | None = None) -> Scan:
        """Return this synthetic observation."""
        return self.result


def test_selection() -> None:
    """Identical names require separate choices. Multiple binds have independent tokens."""

    async def run() -> None:
        fake = Fake(_window(), _window(11), _window(12, "Other"))
        service = Sessions(fake)
        result = await service.discover(Discover(flow_hint="AMPLE"))

        assert result.status == "MULTIPLE_DESIGNERS"
        assert "private-marker" not in result.model_dump_json()
        first, second = result.candidates
        assert first.candidate_id != second.candidate_id
        assert (await service.bind(Bind(candidate_id="10"))).status == "INVALID_CANDIDATE"
        request = Bind(candidate_id=second.candidate_id, locale="en-US")
        assert (await Sessions(fake).bind(request)).status == "INVALID_CANDIDATE"

        bound = await service.bind(request)
        assert bound.status == "BOUND" and bound.designer and bound.session_id
        assert bound.designer.environment.locale_source == "explicit"
        assert bound.capabilities == ["session_metadata"]
        assert (await service.bind(request)).session_id != bound.session_id

        fake.result = Scan(windows=[_window(11)])
        assert (await service.revalidate(bound.session_id)).status == "BOUND"
        assert (await service.discover(Discover())).status == "FOUND"
        assert (await service.bind(request)).status == "INVALID_CANDIDATE"

        await service.close()
        assert (await service.revalidate(bound.session_id)).status == "INVALID_SESSION"

    asyncio.run(run())


@pytest.mark.parametrize(
    "field", ["pid", "created", "hwnd", "flow", "desktop_session", "executable", "runtime_id"]
)
def test_replacement(field: str) -> None:
    """Reject recycled handles and restarted processes, even with an identical title."""

    async def run() -> None:
        original = _window()
        fake = Fake(original)
        service = Sessions(fake)
        (choice,) = (await service.discover(Discover())).candidates
        request = Bind(candidate_id=choice.candidate_id)
        token = (await service.bind(request)).session_id
        assert token

        identity = original.identity.model_dump()
        identity[field] = {"pid": 5, "hwnd": 4, "desktop_session": 3, "runtime_id": [1]}.get(
            field, "new"
        )
        fake.result = Scan(
            windows=[original.model_copy(update={"identity": Identity.model_validate(identity)})]
        )

        assert (await service.revalidate(token)).status == "TARGET_CHANGED"

        fake.result = Scan(windows=[original])
        assert (await service.revalidate(token)).status == "INVALID_SESSION"
        assert (await service.bind(request)).status == "INVALID_CANDIDATE"

    asyncio.run(run())


def test_availability() -> None:
    """Do not bind closed, ambiguous, blocked or uninspectable windows."""

    async def run() -> None:
        fake = Fake()
        sessions = Sessions(fake)
        assert (await sessions.discover(Discover())).status == "DESIGNER_NOT_FOUND"

        for windows, expected in [
            ([], "STALE_CANDIDATE"),
            ([_window(), _window()], "AMBIGUOUS_TARGET"),
            ([_window().model_copy(update={"blocked": True})], "DESIGNER_BLOCKED"),
            ([_window().model_copy(update={"active_tab": None})], "ACTIVE_TAB_UNKNOWN"),
        ]:
            fake.result = Scan(windows=[_window()])
            (choice,) = (await sessions.discover(Discover())).candidates
            fake.result = Scan(windows=windows)

            assert (await sessions.bind(Bind(candidate_id=choice.candidate_id))).status == expected

    asyncio.run(run())


def test_environment() -> None:
    """Preserve raw builds, distinguish unknown modes and resolve conflicting preferences."""

    def detect(build: str) -> Environment:
        return identify(Evidence(build=build), None, None)

    padded = detect("2.74.00215.26322")
    assert padded.version == detect("2.74.215.26322").version == [2, 74, 215, 26322]
    assert padded.build == "2.74.00215.26322"
    assert detect("unavailable").version is None
    assert "UNKNOWN_MODE" in padded.diagnostics and padded.locale is None

    evidence = Evidence(anchors={"Variables": "Variables", "LanguageConstructs.Loops": "Loops"})
    assert identify(evidence, None, None).locale_source == "detected"
    assert identify(evidence, "en-US", None).locale_source == "configured"
    assert "LOCALE_CONFLICT" in identify(evidence, "en-US", "pt-BR").diagnostics
    conflict = identify(evidence, "en-US", "pt-PT")
    assert conflict.locale == "pt-PT"
    assert {"LOCALE_CONFLICT", "UNSUPPORTED_LOCALE"} <= set(conflict.diagnostics)

    evidence.anchors["UIAutomation"] = "unexpected"
    assert "LOCALE_CONFLICT" in identify(evidence, None, None).diagnostics

    for mode in ("power_fx", "flowchart"):
        result = identify(Evidence.model_validate({"mode": mode}), None, None)
        assert "UNSUPPORTED_MODE" in result.diagnostics


def test_worker_failures() -> None:
    """Keep native errors and malformed child output out of diagnostics."""
    with (
        patch.object(native_windows, "import_module", side_effect=ImportError("private")),
        patch.dict(vars(sys)),
    ):
        assert native_windows._run().failure == "AUTOMATION_UNAVAILABLE"

    with patch.object(sys, "platform", "linux"):
        assert asyncio.run(Worker().scan()).failure == "UNSUPPORTED_PLATFORM"

    fake = AsyncMock()
    fake.scan.side_effect = RuntimeError("private")
    failure = asyncio.run(Sessions(fake).discover(Discover()))

    assert failure.status == "AUTOMATION_FAILED"
    assert "private" not in failure.model_dump_json()


def test_timeout_and_cancellation() -> None:
    """A late response cannot clear choices or allocate a session after a deadline."""

    async def run() -> None:
        fake = AsyncMock()
        fake.scan.return_value = Scan(windows=[_window()])
        service = Sessions(fake, timeout_s=0.1)
        (candidate,) = (await service.discover(Discover())).candidates
        started = asyncio.Event()
        release = asyncio.Event()

        async def late() -> Scan:
            started.set()

            try:
                await release.wait()

            except asyncio.CancelledError:
                await release.wait()

            return Scan()

        fake.scan.side_effect = late
        assert (await service.discover(Discover())).status == "AUTOMATION_TIMEOUT"
        release.set()
        await asyncio.sleep(0)
        started.clear()
        release.clear()
        pending = asyncio.create_task(service.discover(Discover()))
        await started.wait()
        pending.cancel()

        with pytest.raises(asyncio.CancelledError):
            await pending

        release.set()
        fake.scan.side_effect = None
        bound = await service.bind(Bind(candidate_id=candidate.candidate_id))
        assert bound.status == "BOUND"
        await service.close()

    asyncio.run(run())


def test_child_shutdown() -> None:
    """A cancelled scan terminates only its owned child and awaits exit."""

    async def run() -> None:
        child = Mock(returncode=None)
        started = asyncio.Event()

        async def stalled() -> None:
            started.set()
            await asyncio.Event().wait()

        child.stdin.drain = stalled
        child.stdout.readexactly = AsyncMock(side_effect=asyncio.IncompleteReadError(b"", 4))
        child.wait = AsyncMock()

        with (
            patch.object(sys, "platform", "win32"),
            patch("subprocess.CREATE_NO_WINDOW", create=True),
            patch("asyncio.create_subprocess_exec", return_value=child),
        ):
            service = Sessions(Worker())
            task = asyncio.create_task(service.discover(Discover()))
            await started.wait()
            await service.close()

            assert (await task).status == "AUTOMATION_UNAVAILABLE"
            child.kill.assert_called_once()
            child.wait.assert_awaited_once()

    asyncio.run(run())


def test_passive_scan() -> None:
    """Only inspect UIA for matching executables and verify the root before the tab."""
    modules = {
        name: Mock() for name in ("win32api", "win32service", "win32process", "win32gui", "win32ts")
    }
    api, desktop, proc, gui, terminal = modules.values()
    modules["win32con"] = MagicMock()
    library = Mock()
    api.error = OSError
    terminal.ProcessIdToSessionId.return_value = 1
    gui.EnumWindows.side_effect = lambda visit, arg: [visit(i, arg) for i in (1, 2, 3)]
    gui.GetClassName.return_value = "HwndWrapper[PAD.Designer;;synthetic]"
    gui.GetWindow.return_value = 0
    proc.GetWindowThreadProcessId.return_value = (2, 3)
    proc.GetModuleFileNameEx.side_effect = ["other.exe", "PAD.Designer.exe", "PAD.Designer.exe"]
    proc.GetProcessTimes.return_value = {"CreationTime": Mock(isoformat=lambda: "start")}
    proc.GetExitCodeProcess.return_value = modules["win32con"].STILL_ACTIVE
    api.GetFileVersionInfo.side_effect = [[(1033, 1200)], "2.74.00215.26322"]
    gui.GetWindowText.return_value = "Power Automate | Example"
    gui.GetForegroundWindow.return_value = 3

    uia = Mock()
    root = Mock(CurrentAutomationId="DesignerMainWindow", CurrentProcessId=3)
    root.GetRuntimeId.return_value = [1, 2]
    root.FindFirst.return_value = None
    uia.ElementFromHandle.side_effect = [Mock(CurrentAutomationId="Other"), root, root]
    tab = Mock(CurrentName="Main, selected", CurrentProcessId=3)
    tab.GetCurrentPropertyValue.return_value = True
    label = Mock(
        CurrentAutomationId="",
        CurrentName="Main, selected",
        CurrentProcessId=3,
        CurrentClassName="TextBlock",
    )
    tab.FindAll.return_value = Mock(Length=1, GetElement=lambda i: label)
    strip = Mock()
    strip.FindAll.return_value = Mock(Length=1, GetElement=lambda i: tab)
    root.FindAll.side_effect = [
        Mock(Length=0),
        Mock(Length=1, GetElement=lambda i: strip),
        Mock(Length=0),
    ]

    with patch.object(native_windows, "import_module", side_effect=modules.__getitem__):
        (window,) = native_windows._inspect(uia, library).windows
        assert window.identity.hwnd == 3 and window.active_tab == "Main, selected"
        assert window.evidence.build == "2.74.00215.26322"
        assert window.foreground and not window.blocked
        assert gui.GetWindowText.call_count == 3

        desktop.OpenInputDesktop.return_value.CloseDesktop.assert_called_once()
        desktop.OpenInputDesktop.side_effect = OSError()
        assert native_windows._inspect(uia, library).failure == "DESKTOP_UNAVAILABLE"


def test_structured_session_calls() -> None:
    """Keep private identity fields out of both successful MCP response forms."""

    async def run() -> None:
        service = Sessions(Fake(_window()))
        result = await session_call(service, types.CallToolRequestParams(name=DISCOVER))
        assert result.structured_content
        candidate = result.structured_content["candidates"][0]["candidate_id"]

        bound = await session_call(
            service, types.CallToolRequestParams(name=BIND, arguments={"candidate_id": candidate})
        )
        assert bound.structured_content and bound.structured_content["status"] == "BOUND"
        assert "private-marker" not in bound.model_dump_json()
        assert "private-marker" not in result.model_dump_json()
        await service.close()

    asyncio.run(run())


def test_serialization() -> None:
    """Concurrent client requests cannot overlap native scans."""

    async def run() -> None:
        active = 0
        maximum = 0

        async def read() -> Scan:
            nonlocal active, maximum
            active += 1
            maximum = max(maximum, active)
            await asyncio.sleep(0)
            active -= 1

            return Scan()

        scanner = AsyncMock()
        scanner.scan.side_effect = read
        service = Sessions(scanner)
        results = await asyncio.gather(*(service.discover(Discover()) for _ in range(3)))

        assert maximum == 1 and scanner.scan.await_count == 3
        assert all(r.status == "DESIGNER_NOT_FOUND" for r in results)

    asyncio.run(run())


def test_mid_scan_replacement() -> None:
    """A failed identity check expires prior choices even if the title reappears."""

    async def run() -> None:
        fake = Fake(_window())
        service = Sessions(fake)
        (choice,) = (await service.discover(Discover())).candidates
        request = Bind(candidate_id=choice.candidate_id)
        token = (await service.bind(request)).session_id
        assert token

        fake.result = Scan(failure="TARGET_CHANGED")
        assert (await service.revalidate(token)).status == "TARGET_CHANGED"

        fake.result = Scan(windows=[_window()])
        assert (await service.bind(request)).status == "INVALID_CANDIDATE"
        assert (await service.revalidate(token)).status == "INVALID_SESSION"

    asyncio.run(run())


def test_persistent_worker() -> None:
    """Serialize startup and exchanges, retire broken generations and reap on EOF."""
    from power_automate_mcp.automation.worker import Request, Response, frame

    async def run() -> None:
        scanner = Worker()
        children: list[Mock] = []
        requests: list[tuple[int, int]] = []
        gate = asyncio.Event()
        entered = asyncio.Event()

        async def start(*args: object, **kwargs: object) -> Mock:
            await asyncio.sleep(0)
            child = Mock(returncode=None, stdout=asyncio.StreamReader())
            children.append(child)

            def reply(data: bytes) -> None:
                message = Request.model_validate_json(data[4:])
                requests.append((message.generation, message.sequence))
                answer = Response(
                    generation=message.generation, sequence=message.sequence, scan=Scan()
                )
                child.stdout.feed_data(frame(answer))
                entered.set()

            child.stdin.write.side_effect = reply
            child.stdin.drain = AsyncMock(side_effect=gate.wait)

            async def finish() -> int:
                child.returncode = 0
                return 0

            child.wait = AsyncMock(side_effect=finish)
            return child

        with (
            patch.object(sys, "platform", "win32"),
            patch("subprocess.CREATE_NO_WINDOW", 0, create=True),
            patch("asyncio.create_subprocess_exec", side_effect=start),
        ):
            assert not children and not scanner.generation
            first = asyncio.create_task(scanner.scan())
            await entered.wait()
            queue = [asyncio.create_task(scanner.scan()) for _ in range(4)]
            await asyncio.sleep(0)
            queue[-1].cancel()
            with pytest.raises(asyncio.CancelledError):
                await queue.pop()

            gate.set()
            assert await asyncio.gather(first, *queue) == [Scan()] * 4
            assert requests == [(1, i) for i in range(1, 5)]
            assert len(children) == 1
            children[0].returncode = 1
            assert await scanner.scan() == Scan()
            assert requests[-1] == (2, 1)
            late = Response(generation=1, sequence=2, scan=Scan())
            children[1].stdout.feed_data(frame(late))
            assert (await scanner.scan()).failure == "AUTOMATION_FAILED"
            children[1].kill.assert_called_once()
            assert await scanner.scan() == Scan()
            assert requests[-1] == (3, 1)

            await scanner.close()
            children[2].stdin.close.assert_called_once()
            children[2].wait.assert_awaited_once()
            children[2].kill.assert_not_called()
            assert (await scanner.scan()).failure == "AUTOMATION_UNAVAILABLE"
            assert len(children) == 3

    asyncio.run(run())


@pytest.mark.parametrize("sequence,generation", [(2, 1), (4, 1), (3, 2)])
def test_correlation(sequence: int, generation: int) -> None:
    """Never accept a delayed, out-of-order or unrelated response."""
    from power_automate_mcp.automation.worker import Request, Response

    request = Request(generation=1, sequence=3, command=None)
    with pytest.raises(ValueError):
        Response(generation=generation, sequence=sequence, scan=Scan()).checked(request)


@pytest.mark.parametrize("data", [b"\0", b"\0" * 4, b"\xff" * 4, b"\0\0\0\x05{}"])
def test_broken_frame(data: bytes) -> None:
    """Reject incomplete and oversized messages before interpreting their content."""
    from power_automate_mcp.automation.worker import _read

    async def run() -> None:
        stream = asyncio.StreamReader()
        stream.feed_data(data)
        stream.feed_eof()
        with pytest.raises((EOFError, ValueError)):
            await _read(stream)

    asyncio.run(run())


def test_no_replay() -> None:
    """A lost reply after a Console command never reissues the command."""
    from power_automate_mcp.console import Job, Operation

    async def run() -> None:
        for operation in (
            Operation.CREATE,
            Operation.RENAME,
            Operation.COPY,
            Operation.RUN,
            Operation.STOP,
            Operation.TEMPLATE,
        ):
            scanner = Worker()
            child = Mock(returncode=None)
            child.wait = AsyncMock()
            child.stdout = asyncio.StreamReader()
            child.stdout.feed_eof()
            child.stdin.drain = AsyncMock()
            with (
                patch.object(sys, "platform", "win32"),
                patch("subprocess.CREATE_NO_WINDOW", 0, create=True),
                patch("asyncio.create_subprocess_exec", return_value=child),
            ):
                assert (await scanner.scan(Job(operation=operation))).failure == "AUTOMATION_FAILED"
                child.stdin.write.assert_called_once()
                child.kill.assert_called_once()
                child.wait.assert_awaited_once()

    asyncio.run(run())


def test_control_lifetime() -> None:
    """Recover only a stale control or replaced process without disturbing other windows."""
    from power_automate_mcp.automation.runtime import Runtime
    from power_automate_mcp.designer import Control

    raw = Mock()
    runtime = Runtime(raw, Mock())
    roots = [Mock(CurrentNativeWindowHandle=h, CurrentProcessId=8) for h in (10, 11, 10)]
    raw.ElementFromHandle.side_effect = roots
    a = runtime.root(10, 8, "created")
    b = runtime.root(11, 8, "created")
    key = Control.SEARCH_TOOLBAR_TEXT_BOX
    raw.RawViewWalker.GetParentElement.return_value = a
    raw.CompareElements.side_effect = lambda x, y: x is y
    old, new = [Mock(CurrentProcessId=8, CurrentAutomationId=key) for _ in range(2)]
    locate = Mock(side_effect=[old, new])
    assert runtime.control(a, key, locate) is old
    assert runtime.control(a, key, locate) is old
    old.CurrentProcessId = 9
    assert runtime.control(a, key, locate) is new
    assert runtime.root(10, 8, "replaced") is roots[-1]
    assert runtime.root(11, 8, "created") is b
    assert not runtime.controls
    runtime.close()
    assert not runtime.roots


def test_mismatched_operation() -> None:
    """No copied data can cross either public projection of an unrelated result."""
    from power_automate_mcp import explore as e
    from power_automate_mcp.server import _success

    async def run() -> None:
        fake = Fake(_window())
        sessions = Sessions(fake)
        candidate = (await sessions.discover(Discover())).candidates[0]
        token = (await sessions.bind(Bind(candidate_id=candidate.candidate_id))).session_id
        assert token
        leak = e.Result(status="copied", robin="EXAMPLE_OTHER_OPERATION")
        fake.result = Scan.model_validate_json(
            Scan(exploration=e.Observation(result=leak)).model_dump_json()
        )

        for request in (
            e.Search(session_id=token, query="A"),
            e.Variables(session_id=token),
            e.Errors(session_id=token),
            e.Select(session_id=token, subflow="Main", mode="all"),
        ):
            result = await sessions.explore(request)
            assert result.status == "AUTOMATION_FAILED"
            reply = _success(result)
            assert "EXAMPLE_OTHER_OPERATION" not in str(reply.structured_content)
            assert "EXAMPLE_OTHER_OPERATION" not in str(reply.content)

    asyncio.run(run())


def test_worker_apartment() -> None:
    """Two requests share one COM lifetime, with clean EOF and no cross-generation dispatch."""
    from io import BytesIO

    from power_automate_mcp.automation.worker import Request, Response, frame

    native = Mock()
    messages = b"".join(
        frame(Request(generation=g, sequence=n, command=None)) for g, n in [(1, 1), (1, 2), (2, 3)]
    )
    output = BytesIO()
    native.GetSystemDirectory.return_value = "."

    with (
        patch.object(sys, "coinit_flags", 0, create=True),
        patch.object(sys, "stdin", Mock(buffer=BytesIO(messages))),
        patch.object(sys, "stdout", Mock(buffer=output)),
        patch.object(native_windows, "import_module", return_value=native),
        patch.object(native_windows, "_operate", return_value=Scan()) as operate,
    ):
        assert native_windows._run() == Scan()

    native.CoInitializeEx.assert_called_once()
    native.GetModule.assert_called_once()
    native.CreateObject.assert_called_once()
    native.CoUninitialize.assert_called_once()
    assert operate.call_count == 2
    output.seek(0)

    for sequence in (1, 2):
        size = int.from_bytes(output.read(4), "big")
        result = Response.model_validate_json(output.read(size))
        assert (result.generation, result.sequence) == (1, sequence)

    assert not output.read()


def test_independent_bindings() -> None:
    """One lost window invalidates only its own sessions and retained references."""
    from power_automate_mcp import explore as e

    async def run() -> None:
        a, b = _window(), _window(20, "Other")
        fake = Fake(a, b)
        manager = Sessions(fake)
        left, right = (await manager.discover(Discover())).candidates
        x = (await manager.bind(Bind(candidate_id=left.candidate_id))).session_id
        y = (await manager.bind(Bind(candidate_id=right.candidate_id))).session_id
        assert x and y

        selection = e.Observation(
            result=e.Result(status="selected", subflow="Global", selected=[1]), revision="v1"
        )
        fake.result = Scan(exploration=selection)

        for token in (x, y):
            query = e.Select(session_id=token, subflow="Global", mode="single", position=1)
            assert (await manager.explore(query)).selection_ref

        assert len(manager._explore.records) == 2
        fake.result = Scan(failure="TARGET_CHANGED")
        assert (await manager.revalidate(x)).status == "TARGET_CHANGED"
        assert (await manager.revalidate(x)).status == "INVALID_SESSION"
        assert len(manager._explore.records) == 1

        fake.result = Scan(windows=[b.model_copy(update={"active_tab": "Local"})])
        assert (await manager.revalidate(y)).status == "BOUND"
        fake.result = Scan()
        await manager.discover(Discover())
        assert not manager._explore.records
        await manager.close()

    asyncio.run(run())


def test_language_lifetime() -> None:
    """Keep observation separate from preference across scans and window replacement."""
    from power_automate_mcp import explore as e

    async def run() -> None:
        a, b = _window(), _window(20, "Other")
        left = Evidence(anchors={"Variables": "Variáveis", "LanguageConstructs.Loops": "Loops"})
        right = Evidence(anchors={"Variables": "Variables", "LanguageConstructs.Loops": "Loops"})
        fake = Fake(
            a.model_copy(update={"evidence": left}), b.model_copy(update={"evidence": right})
        )
        manager = Sessions(fake, configured="en-US")
        first, second = (await manager.discover(Discover())).candidates
        fake.result = Scan(windows=[a, b])
        x = await manager.bind(Bind(candidate_id=first.candidate_id, locale="pt-BR"))
        y = await manager.bind(Bind(candidate_id=second.candidate_id))
        assert x.session_id and x.designer and x.designer.environment.locale_source == "explicit"
        assert y.session_id and y.designer and y.designer.environment.locale_source == "configured"
        assert (await manager.revalidate(x.session_id)).status == "BOUND"
        assert manager._bindings[x.session_id].language.observed == "pt-BR"
        assert manager._bindings[y.session_id].language.observed == "en-US"
        selection = e.Observation(
            result=e.Result(status="selected", subflow="Global", selected=[1]), revision="v1"
        )
        fake.result = Scan(exploration=selection, language=Language(observed="en-US"))
        query = e.Select(session_id=x.session_id, subflow="Global", mode="single", position=1)

        with patch.object(fake, "scan", wraps=fake.scan) as scan:
            await manager.explore(query)
            command = scan.call_args.args[0]
            assert command.language.observed == command.preference == "pt-BR"

        assert manager._bindings[x.session_id].language.conflict
        assert not manager._bindings[y.session_id].language.conflict
        partial = Evidence(anchors={"Variables": "Variáveis"})
        fake.result = Scan(windows=[b.model_copy(update={"evidence": partial})])
        assert (await manager.revalidate(y.session_id)).status == "BOUND"
        assert manager._bindings[y.session_id].language.conflict
        fake.result = Scan(windows=[_window(flow="Replacement"), b])
        assert (await manager.revalidate(x.session_id)).status == "TARGET_CHANGED"
        assert x.session_id not in manager._bindings
        await manager.close()
        assert not manager._bindings

    asyncio.run(run())


def _observed(anchors: dict[str, str]) -> Window:
    return _window().model_copy(update={"evidence": Evidence(anchors=anchors)})


@pytest.mark.parametrize(
    ("label", "locale", "other", "replacement"),
    [("Variáveis", "pt-BR", "Variables", "en-US"), ("Variables", "en-US", "Variáveis", "pt-BR")],
)
@pytest.mark.parametrize("during_bind", [True, False])
@pytest.mark.parametrize("complete", [True, False])
def test_anchor_transition(
    label: str, locale: str, other: str, replacement: str, during_bind: bool, complete: bool
) -> None:
    """Neither binding phase may borrow a shared anchor across a disagreement."""
    shared = {"LanguageConstructs.Loops": "Loops"}

    async def run() -> None:
        fake = Fake(_observed({**shared, "Variables": label}))
        service = Sessions(fake)
        (candidate,) = (await service.discover(Discover())).candidates
        assert candidate.environment.locale == locale
        request = Bind(candidate_id=candidate.candidate_id)

        initial = None if during_bind else await service.bind(request)
        changed = {"Variables": other}

        if complete:
            changed.update(shared)

        fake.result = Scan(windows=[_observed(changed)])

        if initial is None:
            bound = await service.bind(request)

        else:
            assert initial.session_id
            bound = await service.revalidate(initial.session_id)

        assert bound.designer and bound.session_id
        token = bound.session_id
        env = bound.designer.environment
        assert env.locale is None and env.locale_source == "unknown"
        assert "LOCALE_CONFLICT" in env.diagnostics
        assert ("LanguageConstructs.Loops" in env.english_anchors) == complete

        for missing in ({}, shared, {"Variables": other}):
            fake.result = Scan(windows=[_observed(missing)])
            checked = await service.revalidate(token)
            assert checked.designer and checked.session_id == token
            assert "LOCALE_CONFLICT" in checked.designer.environment.diagnostics
            assert service._bindings[token].language == Language(conflict=True)

        fake.result = Scan(windows=[_observed({**shared, "Variables": other})])
        restored = await service.revalidate(token)
        assert restored.designer and restored.designer.environment.locale == replacement
        assert "LOCALE_CONFLICT" not in restored.designer.environment.diagnostics
        assert service._bindings[token].language == Language(observed=replacement)
        await service.close()

    asyncio.run(run())


@pytest.mark.parametrize("label,locale", [("Variables", "en-US"), ("Variáveis", "pt-BR")])
@pytest.mark.parametrize("split", [True, False])
def test_preserved_language(label: str, locale: str, split: bool) -> None:
    """Only the current scan contributes public anchor IDs."""

    async def run() -> None:
        prior = {"LanguageConstructs.Loops": "Loops"}
        if not split:
            prior["Variables"] = label

        fake = Fake(_observed(prior))
        service = Sessions(fake)
        (candidate,) = (await service.discover(Discover())).candidates
        assert candidate.environment.locale == (None if split else locale)
        fake.result = Scan(windows=[_observed({"Variables": label} if split else {})])
        bound = await service.bind(Bind(candidate_id=candidate.candidate_id))
        assert bound.designer and bound.session_id
        assert bound.designer.environment.locale == locale
        assert "LanguageConstructs.Loops" not in bound.designer.environment.english_anchors

        fake.result = Scan(windows=[_observed({"Variables": " "})])
        checked = await service.revalidate(bound.session_id)
        assert checked.designer
        env = checked.designer.environment
        assert env.locale == locale and env.locale_source == "detected"
        assert not env.english_anchors and not env.conflicting_anchors
        assert "UNKNOWN_LOCALE" not in env.diagnostics
        assert service._bindings[bound.session_id].language == Language(observed=locale)
        await service.close()

    asyncio.run(run())


@pytest.mark.parametrize("explicit", [True, False])
def test_preference_during_conflict(explicit: bool) -> None:
    """Technical selection remains available while localized commands are refused."""
    from power_automate_mcp import explore as e
    from power_automate_mcp.automation.panels import Panels, Refused
    from power_automate_mcp.view import DesignerStatusRequest

    async def run() -> None:
        fake = Fake(_observed({"Variables": "Variáveis", "LanguageConstructs.Loops": "Loops"}))
        service = Sessions(fake, configured=None if explicit else "en-US")
        (candidate,) = (await service.discover(Discover())).candidates
        assert "LOCALE_CONFLICT" in candidate.environment.diagnostics or explicit
        fake.result = Scan(windows=[_observed({"Variables": "Variables"})])
        bound = await service.bind(
            Bind(candidate_id=candidate.candidate_id, locale="en-US" if explicit else None)
        )
        assert bound.session_id and bound.designer
        token = bound.session_id
        env = bound.designer.environment
        assert env.locale == "en-US" and env.locale_source == (
            "explicit" if explicit else "configured"
        )
        assert "LOCALE_CONFLICT" in env.diagnostics

        observation = e.Observation(
            result=e.Result(status="selected", subflow="Global", selected=[1]), revision="v1"
        )
        fake.result = Scan(exploration=observation)
        query = e.Select(session_id=token, subflow="Global", mode="single", position=1)

        with patch.object(fake, "scan", wraps=fake.scan) as scan:
            assert (await service.explore(query)).status == "selected"
            command = Navigation.model_validate_json(scan.call_args.args[0].model_dump_json())
            assert command.language == Language(conflict=True)
            assert command.preference == "en-US"

        desk = object.__new__(Panels)
        desk.language = command.language
        desk.preference = command.preference

        with pytest.raises(Refused, match="POSITION_UNAVAILABLE"):
            desk._localized("goto")

        _, counters = native_windows._read_counts(["2 Ações"])
        fake.result = Scan(windows=[_window().model_copy(update={"language": counters})])
        assert (await service.status(DesignerStatusRequest(session_id=token))).status == "observed"
        assert service._bindings[token].language == Language(observed="pt-BR")
        fake.result = Scan(windows=[_window()])
        restored = await service.revalidate(token)
        assert restored.designer and "LOCALE_CONFLICT" in restored.designer.environment.diagnostics
        await service.close()

    asyncio.run(run())


def test_contradictory_scan_and_counter_recovery() -> None:
    """A mixed scan blocks translation until an independent observation resolves it."""
    from power_automate_mcp.automation.panels import Panels

    async def run() -> None:
        fake = Fake(_window())
        service = Sessions(fake)
        (candidate,) = (await service.discover(Discover())).candidates
        assert candidate.environment.locale is None

        mixed = {"Variables": "Variáveis", "UIAutomation": "UI automation"}
        fake.result = Scan(windows=[_observed(mixed)])
        bound = await service.bind(Bind(candidate_id=candidate.candidate_id))
        assert bound.session_id and bound.designer
        assert "LOCALE_CONFLICT" in bound.designer.environment.diagnostics
        assert service._bindings[bound.session_id].language == Language(conflict=True)

        panels = object.__new__(Panels)
        panels.language = Language(observed="en-US")
        panels.lib = Mock()
        panels.uia = Mock()
        row = Mock(CurrentName="2 Ações", CurrentIsOffscreen=False)

        with (
            patch.object(Panels, "one"),
            patch("power_automate_mcp.automation.panels.elements", return_value=[row]),
        ):
            for _ in range(2):
                assert panels._action_total(Mock()) == 2
                assert panels.language == Language(conflict=True)

        fake.result = Scan(
            windows=[_observed({"Variables": "Variáveis", "LanguageConstructs.Loops": "Loops"})]
        )
        checked = await service.revalidate(bound.session_id)
        assert checked.designer and checked.designer.environment.locale == "pt-BR"
        await service.close()

    asyncio.run(run())


def test_runtime_limits() -> None:
    """Bound structural references and avoid caching arbitrary property values."""
    from power_automate_mcp.automation.runtime import Runtime

    library = Mock(
        UIA_AutomationIdPropertyId=1, UIA_ClassNamePropertyId=2, UIA_ControlTypePropertyId=3
    )
    raw = Mock()
    runtime = Runtime(raw, library)
    raw.ElementFromHandle.side_effect = lambda hwnd: Mock(
        CurrentProcessId=2, CurrentNativeWindowHandle=hwnd
    )

    for i in range(1, 14):
        runtime.root(i, 2, "start")

    assert len(runtime.roots) == 8
    assert runtime.properties("Name") is runtime.properties("Name")
    raw.CreateCacheRequest.assert_called_once()

    for i in range(140):
        runtime.CreatePropertyCondition(1, str(i))

    runtime.CreatePropertyCondition(1, "139")
    runtime.CreatePropertyCondition(4, "value")
    assert len(runtime.conditions) == 128
    assert raw.CreatePropertyCondition.call_count == 141

    with pytest.raises(ValueError):
        runtime.root(42, 9, "replacement")

    runtime.close()
    assert not runtime.conditions and not runtime.cache_requests


@pytest.mark.parametrize(
    "code,positions,count",
    [
        ("WAIT 1\r\nWAIT 2\r\n", [1, 9], 2),
        ("FUNCTION\tMain GLOBAL", [1], 1),
        ("END \tFUNCTION", [1], 1),
    ],
)
def test_rejected_body_projections(code: str, positions: list[int], count: int) -> None:
    """Reject impossible coverage and structural markers on both private paths."""
    from power_automate_mcp import explore as e
    from power_automate_mcp.automation.worker import Request, Response, frame
    from power_automate_mcp.server import _success

    async def run() -> None:
        fake = Fake(_window())
        sessions = Sessions(fake)
        candidate = (await sessions.discover(Discover())).candidates[0]
        token = (await sessions.bind(Bind(candidate_id=candidate.candidate_id))).session_id
        assert token
        request = e.Robin(session_id=token, subflow="Main", scope="all")
        command = Navigation(
            target=_window().identity, name=None, exploration=e.Job(request=request)
        )
        message = Request(generation=1, sequence=1, command=command)
        copied = e.Result(
            status="copied", selected=positions, subflow="Main", robin=code, clipboard="published"
        )
        scan = Scan(exploration=e.Observation(result=copied, logical_count=count))
        response = Response(generation=1, sequence=1, scan=scan)
        received = Response.model_validate_json(frame(response)[4:])

        with pytest.raises(ValueError):
            received.checked(Request.model_validate_json(frame(message)[4:]))

        fake.result = received.scan
        result = await sessions.explore(request)
        assert result.status == "AUTOMATION_FAILED" and result.robin is None
        reply = _success(result, include_nulls=True)
        assert reply.structured_content and reply.structured_content["robin"] is None
        assert all(word not in str(reply.content) for word in ("FUNCTION", "WAIT"))
        await sessions.close()

    asyncio.run(run())


def test_localized_anchors() -> None:
    """Shared spellings alone cannot identify a language or contradict a verified pack."""
    evidence = Evidence(anchors={"LanguageConstructs.Loops": "Loops"})
    assert identify(evidence, None, None).locale is None

    evidence.anchors["Variables"] = "Variáveis"
    observed = identify(evidence, None, None)
    assert observed.locale == "pt-BR" and observed.locale_source == "detected"
    assert observed.english_anchors == ["LanguageConstructs.Loops"]
    assert observed.conflicting_anchors == []
    assert "LOCALE_CONFLICT" in identify(evidence, "en-US", None).diagnostics

    evidence.anchors["UIAutomation"] = "UI automation"
    mixed = identify(evidence, None, None)
    assert mixed.locale is None and "LOCALE_CONFLICT" in mixed.diagnostics
