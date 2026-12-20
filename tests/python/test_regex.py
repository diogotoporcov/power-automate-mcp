"""Compare .NET, the typed adapter and selected CPython re behavior."""

import asyncio
import ctypes
import json
import re
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from power_automate_mcp.regex_engine import Engine
from power_automate_mcp.regex_tools import Match, Replace, Runtime, Validate


@pytest.fixture(scope="module")
def engine() -> Engine:
    """Require the published library."""
    return Engine()


MATRIX = json.loads(
    (Path(__file__).resolve().parents[1] / "fixtures/regex.json").read_text(encoding="utf-8")
)


@pytest.mark.parametrize(
    ("pattern", "text", "flag", "replacement", "positions", "off", "on"), MATRIX["main"]
)
def test_precedence(
    engine: Engine,
    pattern: str,
    text: str,
    flag: bool,
    replacement: str,
    positions: list[int],
    off: str,
    on: str,
) -> None:
    """Check initial flags, inline scope, first/all and native substitution."""
    request = Match(pattern=pattern, text=text, ignore_case=flag, culture_invariant=pattern == "i")
    result = engine.run(request)
    assert result.matches is not None
    assert [m.index for m in result.matches] == positions
    assert result.matched == bool(positions)

    first = engine.run(request.model_copy(update={"limit": 1}))
    assert first.matches == result.matches[:1]

    preview = engine.run(Replace(**request.model_dump(), replacement=replacement))
    assert preview.result == off
    assert preview.replacement_count == len(positions)

    escaped = engine.run(
        Replace(**request.model_dump(), replacement=replacement, activate_escape_sequences=True)
    )
    assert escaped.result == on


@pytest.mark.parametrize(("pattern", "text", "template", "enabled", "expected"), MATRIX["extra"])
def test_pad_matrix(
    engine: Engine, pattern: str, text: str, template: str, enabled: bool, expected: str | None
) -> None:
    """Replay both switch positions and the four observed parse failures."""
    request = Replace(
        pattern=pattern, text=text, replacement=template, activate_escape_sequences=enabled
    )
    result = engine.run(request)

    assert result.status == ("INVALID_REPLACEMENT" if expected is None else "OK")
    assert result.result == expected


@pytest.mark.parametrize(
    ("pattern", "text", "expected", "python"),
    [
        (r"(?<id>a)\k<id>", "aa", True, None),
        (r"(?P<id>a)(?P=id)", "aa", None, True),
        (r"(a)\1", "aa", True, True),
        ("a(?=b)", "ab", True, True),
        ("a(?!b)", "ab", False, False),
        ("(?<=a)b", "ab", True, True),
        ("(?<!a)b", "ab", False, False),
        ("(?<=a+)b", "aaab", True, None),
        ("(?>a+)a", "aaa", False, False),
        ("(a)?(?(1)b|c)", "ab", True, True),
        ("^(?<s>a)+(?<-s>b)+(?(s)(?!))$", "aabb", True, None),
        (r"\p{L}+", "É", True, None),
        (r"\A\cA\z", "\x01", True, None),
        ("(", "", None, None),
        ("", "", True, True),
        ("x", "", False, False),
    ],
)
def test_languages(
    engine: Engine, pattern: str, text: str, expected: bool | None, python: bool | None
) -> None:
    """Keep interpreter results out of the adapter."""
    try:
        observed: bool | None = bool(re.search(pattern, text))

    except re.error:
        observed = None

    assert observed == python
    result = engine.run(Match(pattern=pattern, text=text))
    assert result.matched == expected

    if expected is None:
        assert result.status == "INVALID_PATTERN" and result.valid is False
        assert result.error and result.error.code and result.error.position is not None


def test_groups(engine: Engine) -> None:
    """Preserve sparse numbering, captures, empty matches and astral offsets."""
    pattern = "(?<4>a)+(?<opt>b)?"
    info = engine.run(Validate(pattern=pattern))
    assert info.groups and [g.number for g in info.groups] == [1, 4]
    result = engine.run(Match(pattern=pattern, text="a😀aaa", start_at=3))
    assert result.matches and result.match_count == 1
    optional, repeated = result.matches[0].groups
    assert not optional.success and not optional.captures
    assert [c.index for c in repeated.captures] == [3, 4, 5]
    assert repeated.value == "a" and repeated.index == 5

    empty = engine.run(Match(pattern="", text="😀"))
    assert empty.matches and [m.index for m in empty.matches] == [0, 1, 2]


@pytest.mark.parametrize(
    ("replacement", "expected"),
    [
        ("$2$1", "ba"),
        ("${one}", "b"),
        ("$&", "ab"),
        ("$$", "$"),
        ("", ""),
        ("$3${missing}", "$3${missing}"),
        (r"\n", r"\n"),
        ("$`$'", "--ab"),
        ("$_", "-ab-ab"),
    ],
)
def test_replace(engine: Engine, replacement: str, expected: str) -> None:
    """Use the native expansion context even with a bounded count."""
    result = engine.run(
        Replace(pattern="(a)(?<one>b)", text="-ab-ab", replacement=replacement, limit=1)
    )
    assert result.result == "-" + expected + "-ab"
    assert result.limit_reached and result.replacement_count == 1


def test_options(engine: Engine) -> None:
    """Apply all six native flags and compare Turkish and invariant folding."""
    result = engine.run(
        Match(
            pattern="^ (i) . x $",
            text="z\nI\nx",
            multiline=True,
            singleline=True,
            ignore_case=True,
            explicit_capture=True,
            ignore_pattern_whitespace=True,
            culture_invariant=True,
        )
    )
    assert result.matches and not result.matches[0].groups


def test_limits(engine: Engine) -> None:
    """Distinguish excessive captures, expansion and backtracking from misses."""
    assert engine.run(Match(pattern="(a)+", text="a" * 1025)).status == "LIMIT"
    assert engine.run(Validate(pattern="()" * 65)).status == "LIMIT"
    assert (
        engine.run(Replace(pattern="a", text="a" * 1024, replacement="$_" * 65)).status == "LIMIT"
    )

    for request in (
        Match(pattern="^(a+)+$", text="a" * 5000 + "!", timeout_ms=5),
        Replace(pattern="^(a+)+$", text="a" * 5000 + "!", timeout_ms=5, replacement=""),
        Replace(
            pattern="^(a+)+$",
            text="a" * 5000 + "!",
            timeout_ms=5,
            replacement=r"\n",
            activate_escape_sequences=True,
        ),
    ):
        result = engine.run(request)
        assert result.status == "TIMEOUT" and result.matched is None
        assert result.error and result.error.type == "RegexMatchTimeoutException"


@pytest.mark.parametrize(
    "extra",
    [
        {"limit": True},
        {"start_at": 3},
        {"timeout_ms": 0},
        {"session_id": "bad"},
        {"limit": 257},
        {"ignore_case": 1},
        {"timeout_ms": 1001},
    ],
)
def test_strict(extra: dict[str, object]) -> None:
    """Reject coercions and invalid bounds before launching the host."""
    with pytest.raises(ValidationError):
        Match.model_validate({"pattern": "", "text": "😀", **extra})


@pytest.mark.parametrize("enabled", [False, True])
def test_replacement_limits(engine: Engine, enabled: bool) -> None:
    """Bound whole-input, prefix, suffix and repeated group expansions."""
    for pattern, template in [
        ("a", "$_" * 3),
        ("a$", "$`" * 3),
        ("^a", "$'" * 3),
        ("(a+)", "$1" * 3),
    ]:
        request = Replace(
            pattern=pattern,
            text="a" * 32768,
            replacement=template,
            activate_escape_sequences=enabled,
        )
        assert engine.run(request).status == "LIMIT"

    request = Replace(
        pattern="a+", text="a" * 32768, replacement="$_$_", activate_escape_sequences=enabled
    )
    assert engine.run(request).status == "OK"

    with pytest.raises(ValidationError):
        Replace(pattern="", text="", replacement="a" * 513, activate_escape_sequences=enabled)


def test_escape_contract() -> None:
    """Keep the strict switch exclusive to replacement."""
    assert not Replace(pattern="", text="", replacement="").activate_escape_sequences

    for value in (1, 0, None, "true", "false"):
        with pytest.raises(ValidationError):
            Replace.model_validate(
                dict(pattern="", text="", replacement="", activate_escape_sequences=value)
            )

    with pytest.raises(ValidationError):
        Match.model_validate(dict(pattern="", text="", activate_escape_sequences=False))

    with pytest.raises(ValidationError):
        Validate.model_validate(dict(pattern="", activate_escape_sequences=True))


def test_unavailable(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Reject a missing library and an incompatible ABI before execution."""
    from power_automate_mcp import regex_engine

    monkeypatch.setattr(regex_engine, "_library_path", lambda: tmp_path / "missing.dll")

    with pytest.raises(OSError):
        Engine()

    class WrongLibrary:
        @staticmethod
        def pad_regex_abi() -> int:
            return 2

    monkeypatch.setattr(ctypes, "CDLL", lambda path: WrongLibrary())

    with pytest.raises(OSError, match="ABI"):
        Engine()


def test_transport(engine: Engine) -> None:
    """Reject invalid pointers, lengths, versions and undersized buffers."""
    written = ctypes.c_int32(-1)
    data = Validate(pattern="").model_dump_json().encode()
    payload = b'{"version":1,"operation":"validate",' + data[1:]
    call = engine._execute
    output = ctypes.create_string_buffer(1)

    assert call(None, 1, output, 1, ctypes.byref(written)) == 1
    assert call(payload, -1, output, 1, ctypes.byref(written)) == 1
    assert call(payload, len(payload), None, 1, ctypes.byref(written)) == 1
    assert call(payload, len(payload), output, 1, None) == 1
    assert call(payload, len(payload), output, 1, ctypes.byref(written)) == 2
    assert written.value == 0

    for invalid in [
        payload.replace(b":1", b":2"),
        payload.replace(b":1", b":true"),
        payload.replace(b":1", b":1.0"),
        payload.replace(b":1", b':1,"version":1'),
        payload.replace(b":1", b':1,"unexpected":true'),
        b"null",
        b"{}",
        b"{",
        b"[]",
        payload.replace(b'""', b"null"),
    ]:
        assert call(invalid, len(invalid), output, 1, ctypes.byref(written)) == 1
        assert written.value == 0


@pytest.mark.parametrize(
    ("pattern", "text", "start"),
    [("a", "b", 0), ("a", "a", 0), ("a", "", 0), ("", "", 0), ("a", "a", 1)],
)
@pytest.mark.parametrize("enabled", [False, True])
def test_invalid_replacement(
    engine: Engine, pattern: str, text: str, start: int, enabled: bool
) -> None:
    """Check native parsing even on misses or with a zero substitution count."""
    request = Replace(
        pattern=pattern,
        text=text,
        start_at=start,
        replacement="$" + "9" * 18,
        activate_escape_sequences=enabled,
    )
    result = engine.run(request)
    assert result.status == "INVALID_REPLACEMENT" and result.valid and result.error
    assert result.error.position == 11
    assert result.error.code == "QuantifierOrCaptureGroupOutOfRange"


@pytest.mark.parametrize(
    ("pattern", "text", "replacement", "start", "limit", "expected"),
    [
        (".", "😀", "$&", 0, 100, "😀"),
        ("(.)", "😀a", "$1", 0, 100, "😀a"),
        (".", "a😀", "$&", 0, 100, "a😀"),
        (".", "😀😀", "$&", 1, 2, "😀😀"),
        ("(.)", "a😀b", "$1", 0, 2, "a😀b"),
        (".", "😀", "", 0, 100, ""),
        (".", "😀", "X", 0, 100, "XX"),
        (".", "😀", "X", 1, 1, None),
        (".", "😀", "", 0, 1, None),
        (".", "😀", "$&", 0, 1, "😀"),
        ("", "😀", "", 0, 100, "😀"),
        ("", "😀", "-", 0, 100, None),
        ("", "😀", "-", 1, 1, None),
        ("", "😀", "-", 2, 1, "😀-"),
        ("a", "a", "$$$", 0, 100, "$$"),
        ("a", "a", "$3${missing}", 0, 100, "$3${missing}"),
        ("a", "b", "$3${missing}", 0, 100, "b"),
        ("a", "a", "", 0, 100, ""),
        ("a", "a", "$", 0, 100, "$"),
    ],
)
def test_native_replacement(
    engine: Engine,
    pattern: str,
    text: str,
    replacement: str,
    start: int,
    limit: int,
    expected: str | None,
) -> None:
    """Compare the final string even when individual matches split surrogate pairs."""
    request = Replace(
        pattern=pattern, text=text, replacement=replacement, start_at=start, limit=limit
    )
    result = engine.run(request)

    if expected is None:
        assert result.status == "INVALID_UNICODE" and result.result is None

    else:
        assert result.status == "OK" and result.result == expected


def test_boundary_results(engine: Engine) -> None:
    """Exercise native replacement errors and UTF-16 boundaries."""
    invalid = engine.run(Replace(pattern="a", text="a", replacement="$" + "9" * 18))
    assert invalid.status == "INVALID_REPLACEMENT" and invalid.valid
    assert engine.run(Match(pattern=".", text="😀")).status == "INVALID_UNICODE"

    empty = engine.run(Replace(pattern="", text="ab", replacement="-", start_at=1))
    assert empty.result == "a-b-"
    miss = engine.run(Replace(pattern="x", text="ab", replacement="-"))
    assert miss.result == "ab" and miss.replacement_count == 0 and not miss.matched


def test_runtime_lifetime(monkeypatch: pytest.MonkeyPatch) -> None:
    """Reuse the process and release it after a total deadline."""
    from power_automate_mcp import regex_tools

    async def exercise() -> None:
        runtime = Runtime()
        query = Validate(pattern="abc")

        try:
            assert runtime._process is None
            first = await runtime.run("desktop_regex_validate", query)
            process = runtime._process
            second = await runtime.run("desktop_regex_validate", query)
            assert first == second and process is not None and process is runtime._process

            deadline = regex_tools._DEADLINE_S
            monkeypatch.setattr(regex_tools, "_DEADLINE_S", 0)
            timed = await runtime.run("desktop_regex_validate", query)
            assert timed.status == "TIMEOUT" and runtime._process is None

            monkeypatch.setattr(regex_tools, "_DEADLINE_S", deadline)
            recovered = await runtime.run("desktop_regex_validate", query)
            assert recovered == first and runtime._process is not process

        finally:
            await runtime.close()

    asyncio.run(exercise())


@pytest.mark.parametrize(
    ("template", "expected"),
    [
        ("\\n", "\n"),
        ("\\r", "\r"),
        ("\\t", "\t"),
        ("\\r\\n", "\r\n"),
        ("\\\\", "\\\\"),
        ("\\0", "\\0"),
        ("\\a", "\x07"),
        ("\\b", "\x08"),
        ("\\f", "\x0c"),
        ("\\v", "\x0b"),
        ("\\e", "\\e"),
        ("\\'", "\\'"),
        ('\\"', '\\"'),
        ("\\x41", "A"),
        ("\\u0041", "A"),
        ("\\U00000041", "\x000041"),
        ("\\q", "\\q"),
        ("end\\", "end\\"),
        ("\\\\n", "\\\n"),
        ("\\\\\\n", "\\\\\n"),
        ("\\\\\\\\n", "\\\\\\\n"),
        ("\\\\t", "\\\t"),
        ("\\\\r", "\\\r"),
        ("\\n\\n", "\n\n"),
        ("\\r\\t\\n", "\r\t\n"),
        ("a\nb", "a\nb"),
        ("a\tb", "a\tb"),
        ("ação😀\\n", "ação😀\n"),
        ("C:\\temp\\new\\report.txt", "C:\temp\new\report.txt"),
        ("\\\\server\\new\\test", "\\\\server\new\test"),
        ("\\N\\R\\T", "\\N\\R\\T"),
        ("\\xZZ", "\\xZZ"),
        ("\\u12", "\\u12"),
        ("\\d", "\\d"),
        ("\\$", "\\$"),
        ("\\s", "\\s"),
        ("\\?", "\\?"),
        ("\\w", "\\w"),
        ("\\123", "\\123"),
    ],
)
def test_pad_controls(engine: Engine, template: str, expected: str) -> None:
    """Compare both switch states with Desktop 2.74.215.26322, including literal slashes."""
    request = Replace(pattern=",", text="João,Maria", replacement=template)
    assert engine.run(request).result == "João" + template + "Maria"
    assert (
        engine.run(request.model_copy(update={"activate_escape_sequences": True})).result
        == "João" + expected + "Maria"
    )


@pytest.mark.parametrize(
    ("template", "expected"),
    [
        ("\\x4", "\\x4"),
        ("\\x4g", "\\x4g"),
        ("\\x414", "A4"),
        ("\\x0041", "\x0041"),
        ("\\x0A", "\n"),
        ("\\x0a", "\n"),
        ("\\u00e9", "é"),
        ("\\u00E9", "é"),
        ("\\u00411", "A1"),
        ("\\uD83D\\uDE00", "😀"),
        ("\\U0001F600", "\x01F600"),
        ("\\uZZZZ", "\\uZZZZ"),
        ("\\X41", "A"),
        ("\\u00241", "a"),
        ("\\x241", "a"),
        ("\\x5cn", "\\n"),
        ("\\u005Cn", "\\n"),
        ("\\\\x41", "\\A"),
        ("\\\\u0041", "\\A"),
        ("\\x5C\\x6E", "\\n"),
        ("\\x00", "\x00"),
        ("\\00", "\\00"),
        ("\\01", "\\01"),
        ("\\07", "\\07"),
        ("\\101", "\\101"),
        ("\\cA", "\\cA"),
        ("\\z", "\\z"),
        ("\\B", "\\B"),
        ("\\\\a", "\\\x07"),
        ("\\\\b", "\\\x08"),
        ("\\\\f", "\\\x0c"),
        ("\\\\v", "\\\x0b"),
        ("\\\\0", "\\\\0"),
        ("\\\\u", "\\\\u"),
        ("\\\\\\\\", "\\\\\\\\"),
        ("\\\\\\t", "\\\\\t"),
        ("\\r\\\\n", "\r\\\n"),
        ("\\\\r\\\\n", "\\\r\\\n"),
        ("\\x244", "$4"),
        ("\\n$1\\n", "\na\n"),
        ("\\U0041", "A"),
        ("\\X0041", "\x0041"),
        ("\\X4A", "J"),
        ("\\x4A", "J"),
        ("\\x041", "\x041"),
        ("\\x000041", "\x000041"),
        ("\\u41", "\\u41"),
        ("\\xA", "\\xA"),
        ("\\u004G", "\\u004G"),
        ("\\x5Ct", "\\t"),
        ("\\x5Cu0041", "A"),
        ("\\u005Cx41", "\\x41"),
        ("\\x5Cx41", "\\x41"),
        ("\\u005Cu0041", "\\u0041"),
        ("\\u005C\\u006E", "\\n"),
        ("\\x5Cnliteral", "\\nliteral"),
        ("\\x5C0", "\\0"),
        ("\\x5C$1", "\\a"),
        ("\\0a", "\\0a"),
        ("\\e\\q", "\\e\\q"),
        ("\\a\\b\\f\\v", "\x07\x08\x0c\x0b"),
        ("\\xFF", "ÿ"),
        ("\\x80", "\x80"),
        ("\\u20ac", "€"),
    ],
)
def test_pad_hex(engine: Engine, template: str, expected: str) -> None:
    """Check fixed widths, pass order and dollar references produced by hex escapes."""
    request = Replace(
        pattern="(a)", text="ab", replacement=template, activate_escape_sequences=True
    )
    assert engine.run(request).result == expected + "b"


@pytest.mark.parametrize(
    ("pattern", "text", "template", "expected"),
    [
        ("(?<name>a)(?<two>b)", "ab ab", "$1", "a a"),
        ("(?<name>a)(?<two>b)", "ab ab", "$2", "b b"),
        ("(?<name>a)(?<two>b)", "ab ab", "${name}", "a a"),
        ("(?<name>a)(?<two>b)", "ab ab", "$&", "ab ab"),
        ("(?<name>a)(?<two>b)", "ab ab", "$$", "$ $"),
        ("(?<name>a)(?<two>b)", "ab ab", "$1\\n", "a\n a\n"),
        ("(?<name>a)(?<two>b)", "ab ab", "\\n$1", "\na \na"),
        ("(?<name>a)(?<two>b)", "ab ab", "$2$1\\n", "ba\n ba\n"),
        ("(?<name>a)(?<two>b)", "ab ab", "\\t$&", "\tab \tab"),
        ("(?<name>a)(?<two>b)", "ab ab", "$$\\n", "$\n $\n"),
        ("(?<name>a)(?<two>b)", "ab ab", "${name}\\r\\n", "a\r\n a\r\n"),
        ("(?<name>a)(?<two>b)", "ab ab", "$3", "$3 $3"),
        ("(?<name>a)(?<two>b)", "ab ab", "${missing}", "${missing} ${missing}"),
        ("(?<name>a)(?<two>b)", "ab ab", "$$$1\\n", "$a\n $a\n"),
        ("(?<name>a)(?<two>b)", "ab ab", "\\$1", "\\a \\a"),
        ("(\\\\n)", "\\n", "$1", "\\n"),
        ("(\\\\t)", "\\t", "$&", "\\t"),
        ("(n)", "n", "\\$1", "\\n"),
        ("(\\\\)", "\\", "${1}n", "\\n"),
        ("(a)?b", "b", "$1\\n", "\n"),
        ("()b", "b", "$1\\t", "\t"),
        ("a", "\\na\\n", "\\t", "\\n\t\\n"),
        ("x", "\\n", "\\t", "\\n"),
        ("(?<first>\\w+) (?<last>\\w+)", "João Silva", "${last}\\t${first}", "Silva\tJoão"),
    ],
)
def test_pad_groups(engine: Engine, pattern: str, text: str, template: str, expected: str) -> None:
    """Keep captures and surrounding text out of PAD template processing."""
    request = Replace(
        pattern=pattern, text=text, replacement=template, activate_escape_sequences=True
    )
    assert engine.run(request).result == expected


def test_cancel_and_recover() -> None:
    """Cancel an in-flight exchange, reap its host and accept a new request."""

    async def exercise() -> None:
        runtime = Runtime()
        name = "desktop_regex_match"
        query = Match(pattern="^(a+)+$", text="a" * 5000 + "!", timeout_ms=1000)

        try:
            assert (await runtime.run(name, Match(pattern="", text=""))).status == "OK"
            process = runtime._process
            task = asyncio.create_task(runtime.run(name, query))
            await asyncio.sleep(0.02)
            task.cancel()

            with pytest.raises(asyncio.CancelledError):
                await task

            assert process and process.returncode is not None and runtime._process is None
            assert (await runtime.run(name, Match(pattern="", text=""))).status == "OK"

        finally:
            await runtime.close()

    asyncio.run(exercise())


def test_response_budget() -> None:
    """Count normalized pipe bytes independently of native JSON escaping."""

    async def exercise() -> None:
        runtime = Runtime()

        try:
            query = Match(pattern="(?<" + "a" * 2000 + ">.)", text="x" * 256, limit=256)
            large = await runtime.run("desktop_regex_match", query)
            assert large.status == "LIMIT" and large.error and large.error.type == "ResponseLimit"

            smaller = query.model_copy(update={"limit": 200, "pattern": "(?<" + "é" * 900 + ">.)"})
            assert (await runtime.run("desktop_regex_match", smaller)).status == "OK"

        finally:
            await runtime.close()

    asyncio.run(exercise())


def test_corrupt_response(engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    """Reject a successful transport call without a valid byte count."""

    def bad_count(*args: object) -> int:
        return 0

    monkeypatch.setattr(engine, "_execute", bad_count)

    with pytest.raises(ValueError, match="transport"):
        engine.run(Validate(pattern="abc"))


@pytest.mark.parametrize(
    "reply",
    [
        b'{"version":true,"response":{"status":"OK","valid":true}}',
        b'{"version":1.0,"response":{"status":"OK","valid":true}}',
        b'{"version":2,"response":{"status":"OK","valid":true}}',
        b'{"version":"1","response":{"status":"OK","valid":true}}',
        b'{"version":1,"response":{"status":"OK"}}',
        b'{"version":1,"response":{"status":"OK","valid":false}}',
        b'{"version":1,"response":{"status":"TIMEOUT","valid":true}}',
    ],
)
def test_invalid_reply(engine: Engine, monkeypatch: pytest.MonkeyPatch, reply: bytes) -> None:
    """Reject incompatible versions and contradictory native diagnostics."""

    def bad_reply(*args: Any) -> int:
        engine._buffer.value = reply
        ctypes.cast(args[-1], ctypes.POINTER(ctypes.c_int32))[0] = len(reply)

        return 0

    monkeypatch.setattr(engine, "_execute", bad_reply)

    with pytest.raises(ValueError):
        engine.run(Validate(pattern="abc"))


def test_worker_crash() -> None:
    """Report a lost worker once and start a fresh process on the next request."""

    async def exercise() -> None:
        runtime = Runtime()
        name = "desktop_regex_validate"
        query = Validate(pattern="a")

        try:
            assert (await runtime.run(name, query)).status == "OK"
            process = runtime._process
            assert process is not None

            process.kill()
            await process.wait()

            assert (await runtime.run(name, query)).status == "ENGINE_ERROR"
            assert runtime._process is None
            assert (await runtime.run(name, query)).status == "OK"

        finally:
            await runtime.close()

    asyncio.run(exercise())
