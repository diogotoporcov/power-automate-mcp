"""Exercise queue expiry, transport loss and receipt preservation without a live desktop."""

import asyncio
import subprocess
import sys
from io import BytesIO
from types import SimpleNamespace
from typing import Literal
from unittest.mock import AsyncMock, Mock, patch

import pytest
from test_console import CONTEXT, FLOW, WINDOW
from test_explore import Clip

from power_automate_mcp import deadlines, debugging, execution, regex_tools
from power_automate_mcp.automation import console, windows, worker
from power_automate_mcp.automation.panels import Refused
from power_automate_mcp.console import Blocked, Observation, Open, Operation, Result, Target
from power_automate_mcp.sessions import Navigation, Scan, Session, Sessions


class _Gate(asyncio.Lock):
    def __init__(self) -> None:
        super().__init__()
        self.queued = asyncio.Event()

    async def acquire(self) -> Literal[True]:
        if self.locked():
            self.queued.set()

        return await super().acquire()


@pytest.mark.parametrize("stage", ["session", "worker", "startup", "frame", "cancel"])
def test_unsent(stage: str) -> None:
    """Release a queue or finish preparation at expiry and reuse the same sequence."""

    async def run() -> None:
        backend = worker.Worker()
        backend.generation = 1
        sessions = Sessions(backend)
        sessions._bindings["s"] = Session(WINDOW.identity, None)
        request = execution.Current(session_id="s", target="current")
        clock = Mock(return_value=0.0)
        pipe = asyncio.StreamReader()
        child = Mock(stdout=pipe)
        child.stdin.drain = AsyncMock()
        encode = worker.frame
        lock = _Gate()

        if stage == "session":
            sessions._lock = lock

        else:
            backend._lock = lock

        async def launch() -> Mock:
            if stage == "startup":
                clock.return_value = 10.0

            return child

        def serialize(message: worker.Request) -> bytes:
            data = encode(message)

            if stage == "frame":
                clock.return_value = 10.0

            elif stage == "cancel":
                job.cancel()

            return data

        with (
            patch.object(worker, "sys", SimpleNamespace(platform="win32")),
            patch.object(backend, "_start", launch),
            patch.object(deadlines, "monotonic", clock),
            patch("power_automate_mcp.sessions.monotonic", clock),
        ):
            with patch.object(worker, "frame", serialize):
                async with lock:
                    job = asyncio.create_task(sessions.execution_request("stop", request))
                    await lock.queued.wait()

                    if stage in ("session", "worker"):
                        clock.return_value = 10.0

                if stage == "cancel":
                    with pytest.raises(asyncio.CancelledError):
                        await job

                else:
                    result = await job
                    assert (result.status, result.dispatched) == ("UNAVAILABLE", False)

            child.stdin.write.assert_not_called()
            pipe.feed_data(encode(worker.Response(generation=1, sequence=1, scan=Scan())))
            assert await backend.scan() == Scan()
            child.stdin.write.assert_called_once()
            sent = worker.Request.model_validate_json(child.stdin.write.call_args.args[0][4:])
            assert (sent.generation, sent.sequence) == (1, 1)
            await sessions.close()

    asyncio.run(run())


@pytest.mark.parametrize(
    "fault", ["eof", "short", "large", "invalid", "generation", "sequence", "write"]
)
def test_transport_recovery(fault: str) -> None:
    """Retire an ambiguous exchange once and accept only a fresh generation."""

    async def run() -> None:
        backend = worker.Worker()
        first = asyncio.StreamReader()
        second = asyncio.StreamReader()
        broken = Mock(stdout=first, returncode=1)
        healthy = Mock(stdout=second, returncode=0)
        broken.stdin.drain = healthy.stdin.drain = AsyncMock()
        broken.stdin.close.side_effect = BrokenPipeError

        if fault == "write":
            broken.stdin.write.side_effect = BrokenPipeError

        elif fault in ("generation", "sequence"):
            reply = worker.Response(
                generation=1 + int(fault == "generation"),
                sequence=1 + int(fault == "sequence"),
                scan=Scan(),
            )
            first.feed_data(worker.frame(reply))

        else:
            first.feed_data(
                {
                    "eof": b"",
                    "short": b"\x00\x00\x00\x0a{}",
                    "large": b"\xff" * 4,
                    "invalid": b"\x00\x00\x00\x01!",
                }[fault]
            )

        first.feed_eof()
        second.feed_data(worker.frame(worker.Response(generation=2, sequence=1, scan=Scan())))

        with (
            patch.object(sys, "platform", "win32"),
            patch.object(subprocess, "CREATE_NO_WINDOW", 0, create=True),
            patch("asyncio.create_subprocess_exec", side_effect=[broken, healthy]),
        ):
            service = Sessions(backend)
            service._bindings["s"] = Session(WINDOW.identity, None)
            request = execution.Current(session_id="s", target="current")
            result = await service.execution_request("stop", request)
            assert result.status == "EFFECT_UNKNOWN" and result.dispatched is None
            broken.stdin.write.assert_called_once()
            assert await backend.scan() == Scan()
            healthy.stdin.write.assert_called_once()
            assert backend.generation == 2
            await service.close()

    asyncio.run(run())


def test_child_deadline() -> None:
    """Consume an expired frame without native entry and reset context for its successor."""
    messages = [
        worker.Request(generation=1, sequence=i, command=None, expires_at=float(i)) for i in (1, 2)
    ]
    stream = BytesIO(b"".join(map(worker.frame, messages)))
    output = BytesIO()

    with (
        patch.object(sys, "stdin", Mock(buffer=stream)),
        patch.object(sys, "stdout", Mock(buffer=output)),
        patch.object(deadlines, "monotonic", return_value=1.0),
        patch.object(windows, "_operate", return_value=Scan()) as operate,
    ):
        windows._serve(Mock(), Mock())

    operate.assert_called_once()
    assert deadlines.current.get() is None
    output.seek(0)

    for message, expected in zip(messages, ("AUTOMATION_TIMEOUT", None), strict=True):
        length = int.from_bytes(output.read(4), "big")
        assert (
            worker.Response.model_validate_json(output.read(length)).checked(message).failure
            == expected
        )


def test_native_boundary() -> None:
    """Recheck the parent deadline after local preparation."""
    action = Mock()
    desk = Mock(sent=False, deadline=float("inf"))
    token = deadlines.current.set(deadlines.Deadline(0))

    try:
        with pytest.raises(Blocked):
            console.invoke(desk, action, effect=True)

    finally:
        deadlines.current.reset(token)

    assert not desk.sent
    action.assert_not_called()


@pytest.mark.parametrize("fault", ["exception", "timeout"])
def test_console_receipt(fault: str) -> None:
    """A failed discovery must not erase a confirmed edit."""

    async def run() -> None:
        opened = Observation(
            context=CONTEXT,
            result=Result(status="opened", page="home", changed=True, dispatched=True),
        )
        edited = Observation(
            context=CONTEXT,
            result=Result(status="editing", page="flows", changed=True, dispatched=True),
        )
        native = AsyncMock(
            side_effect=[Scan(console=opened), Scan(console=edited, windows=[WINDOW])]
        )
        backend = Mock(scan=AsyncMock(side_effect=OSError))
        service = Sessions(backend, console_scan=native)
        token = (await service.console(Operation.OPEN, Open())).console_id
        assert token

        target = Target(console_id=token, name=FLOW.name)

        if fault == "timeout":
            started = asyncio.Event()

            async def observe() -> Scan:
                started.set()
                await asyncio.Event().wait()
                raise AssertionError

            async def expire(*args: object, **kwargs: object) -> tuple[set[object], set[object]]:
                await started.wait()
                return set(), set()

            backend.scan.side_effect = observe

            with patch("asyncio.wait", expire):
                result = await service.console(Operation.EDIT, target)

        else:
            result = await service.console(Operation.EDIT, target)

        assert result.status == "BIND_FAILED" and result.changed and result.dispatched
        assert native.await_count == 2
        await service.close()

    asyncio.run(run())


def test_clipboard_expiry() -> None:
    """Leave the current generation intact when preparation exhausts the budget."""
    clip = Clip()
    assert isinstance(clip.cb, Mock)
    clip.cb.error = OSError
    action = Mock()
    token = deadlines.current.set(deadlines.Deadline(0))

    try:
        with clip.transaction():
            with pytest.raises(Refused, match="BUDGET_EXHAUSTED"):
                clip.put("synthetic")

            with pytest.raises(Refused, match="COPY_TIMEOUT"):
                clip.capture(action)

    finally:
        deadlines.current.reset(token)

    clip.cb.EmptyClipboard.assert_not_called()
    clip.cb.SetClipboardText.assert_not_called()
    clip.gui.DestroyWindow.assert_called_once()
    action.assert_not_called()


def test_regex_expiry() -> None:
    """A synchronous encoder can exhaust the budget before the timer is scheduled."""

    async def run() -> None:
        runtime = regex_tools.Runtime()
        child = Mock(returncode=0, wait=AsyncMock())
        runtime._process = child
        query = regex_tools.Validate(pattern="a")
        loop = asyncio.get_running_loop()
        clock = Mock(return_value=loop.time())

        def encode() -> str:
            clock.return_value += regex_tools._DEADLINE_S
            return "{}"

        with (
            patch.object(loop, "time", clock),
            patch.object(regex_tools.Validate, "model_dump_json", side_effect=encode),
        ):
            result = await runtime.run("desktop_regex_validate", query)

        assert result.status == "TIMEOUT"
        child.stdin.write.assert_not_called()
        child.wait.assert_awaited_once()

    asyncio.run(run())


@pytest.mark.parametrize(
    "first,second",
    [
        ("wait", "wait"),
        ("wait", "pause"),
        ("pause", "wait"),
        ("pause", "resume"),
        ("wait", "debug"),
        ("wait", "inspect"),
    ],
)
def test_desktop_queue(first: str, second: str) -> None:
    """Serialize pending reads and mutations without sharing replies or replaying effects."""

    async def run() -> None:
        entered = asyncio.Event()
        release = asyncio.Event()
        calls: list[str] = []

        async def scan(command: Navigation) -> Scan:
            op = command.execution
            calls.append(
                op or ("inspect" if isinstance(command.debug, debugging.Inspection) else "debug")
            )

            if len(calls) == 1:
                entered.set()
                await release.wait()

            if isinstance(command.debug, debugging.Inspection):
                return Scan(
                    debug=debugging.Detail(
                        status="protected",
                        variable=command.debug.variable,
                        active_subflow="Main",
                        execution_status="paused",
                    )
                )

            if command.debug:
                return Scan(
                    debug=debugging.Result(
                        status="observed",
                        execution_status="paused",
                        active_subflow="Main",
                        dispatched=False,
                    )
                )

            if op == "wait":
                return Scan(
                    execution=execution.Result(
                        operation=op, status="observed", state="paused", dispatched=False
                    )
                )

            assert op in ("pause", "resume")
            resume = op == "resume"

            return Scan(
                execution=execution.Result(
                    operation=op,
                    status="requested",
                    before="paused" if resume else "running",
                    state="running" if resume else "paused",
                    activity_observed=resume,
                    dispatched=True,
                )
            )

        service = Sessions(Mock(scan=scan))
        gate = _Gate()
        service._lock = gate
        service._bindings["s"] = Session(WINDOW.identity, None)

        async def issue(op: str) -> str:
            if op == "inspect":
                return (
                    await service.debug_request(
                        debugging.Inspect(session_id="s", scope="global", name="X")
                    )
                ).status

            if op == "debug":
                return (await service.debug_request(debugging.Context(session_id="s"))).status

            if op == "wait":
                query = execution.Wait(session_id="s", until="paused")
                return (await service.execution_request("wait", query)).status

            operation: execution.Operation = "pause" if op == "pause" else "resume"
            current = execution.Current(session_id="s", target="current")

            return (await service.execution_request(operation, current)).status

        a = asyncio.create_task(issue(first))
        await entered.wait()
        b = asyncio.create_task(issue(second))
        await gate.queued.wait()
        assert calls == [first]

        release.set()
        results = await asyncio.gather(a, b)
        expected = {
            "pause": "requested",
            "resume": "requested",
            "debug": "observed",
            "wait": "observed",
            "inspect": "protected",
        }
        assert list(results) == [expected[first], expected[second]]
        assert calls == [first, second]
        await service.close()
        assert not service._pending

    asyncio.run(run())


def test_short_monitor() -> None:
    """A monitor can have less time left than the session watchdog."""

    async def run() -> None:
        clock = Mock(return_value=0.0)
        scanner = Mock(scan=AsyncMock(return_value=Scan(failure="AUTOMATION_FAILED")))
        service = Sessions(scanner)
        service._bindings["s"] = Session(WINDOW.identity, None)
        gate = _Gate()
        service._lock = gate
        request = execution.Wait(session_id="s", timeout_ms=300)

        with (
            patch.object(deadlines, "monotonic", clock),
            patch.object(execution, "monotonic", clock),
            patch("power_automate_mcp.sessions.monotonic", clock),
        ):
            async with gate:
                task = asyncio.create_task(service.execution_request("wait", request))
                await gate.queued.wait()
                clock.return_value = 0.31

            assert (await task).wait == "timeout"

        scanner.scan.assert_not_awaited()
        await service.close()

    asyncio.run(run())


@pytest.mark.parametrize("stage", ["startup", "drain", "reply"])
def test_cancel_transport(stage: str) -> None:
    """Cancel a real worker exchange at a barrier and verify the next generation."""

    async def run() -> None:
        entered = asyncio.Event()
        backend = worker.Worker()
        first = asyncio.StreamReader()
        second = asyncio.StreamReader()
        child = Mock(returncode=None, stdout=first, wait=AsyncMock())
        child.kill.side_effect = first.feed_eof
        replacement = Mock(returncode=0, stdout=second)
        replacement.stdin.drain = AsyncMock()
        second.feed_data(worker.frame(worker.Response(generation=2, sequence=1, scan=Scan())))

        async def launch(*args: object, **kwargs: object) -> Mock:
            if backend.generation == 2:
                return replacement

            if stage == "startup":
                entered.set()
                await asyncio.Event().wait()

            return child

        async def drain() -> None:
            entered.set()

            if stage == "drain":
                await asyncio.Event().wait()

        child.stdin.drain = drain

        with (
            patch.object(sys, "platform", "win32"),
            patch.object(subprocess, "CREATE_NO_WINDOW", 0, create=True),
            patch("asyncio.create_subprocess_exec", launch),
            patch.object(worker, "import_module", side_effect=ImportError),
        ):
            service = Sessions(backend)
            service._bindings["s"] = Session(WINDOW.identity, None)
            request = execution.Current(session_id="s", target="current")
            task = asyncio.create_task(service.execution_request("stop", request))
            await entered.wait()
            task.cancel()

            with pytest.raises(asyncio.CancelledError):
                await task

            assert await service._scan() == Scan()
            assert backend.generation == 2
            assert child.stdin.write.call_count == int(stage != "startup")
            assert child.kill.call_count == int(stage != "startup")
            replacement.stdin.write.assert_called_once()
            await service.close()
            assert not service._pending

    asyncio.run(run())
