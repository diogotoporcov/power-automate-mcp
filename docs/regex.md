# Test .NET regular expressions offline

A compatible wheel includes the .NET 10 Native AOT engine for testing patterns before editing a flow. Only `desktop_regex_replace` accepts `activate_escape_sequences`. Leave it off for literal paths. Turn it on to interpret PAD escapes such as `\n` before expanding group references.

## Installation

Install a compatible wheel with `pip install power-automate-mcp` or `uv pip install power-automate-mcp`. For an internal or unpublished build, supply its wheel path. Provision the wheel and its ordinary Python dependencies ahead of offline use. No setup, network, Microsoft sign-in, Desktop installation, clipboard, UI Automation or session ID is required at invocation.

The wheel bundles [System.Text.RegularExpressions](https://learn.microsoft.com/en-us/dotnet/api/system.text.regularexpressions.regex) compiled with .NET 10 Native AOT. No separate .NET installation or Python bridge is required by design. Windows x64 requires system APIs and Universal CRT. The Linux x86-64 build targets glibc 2.39 or newer with system ICU and the standard native dependencies of .NET 10. Linux is a secondary target for the catalog and regex tools. Install ICU with the distribution package manager, for example `apt install libicu74` on Ubuntu 24.04 or `apt install libicu76` on Debian 13. Do not enable invariant globalization to bypass missing ICU. The Linux consumer test is pending execution. Other platforms have no supported builds. For source builds see [contributing](../CONTRIBUTING.md#set-up-a-checkout).

Allow the installed interpreter to launch itself and load the native library from the package directory. Missing binaries, loader errors or an incompatible ABI produce `UNAVAILABLE`. Check architecture and application control, reinstall a compatible wheel and restart the connection. A fatal failure during native initialization can terminate the worker and produce `ENGINE_ERROR`. The next request starts a new worker. No fallback engine is used.

## Private interop

The bundled `PadRegex.dll` or `PadRegex.so` exports two cdecl functions. `int32_t pad_regex_abi(void)` returns 1. `int32_t pad_regex_run(const uint8_t *input, int32_t length, uint8_t *output, int32_t capacity, int32_t *written)` borrows disjoint, valid buffers for one call. Python owns the memory. Lengths are bytes without terminators. Invalid addresses cannot be made safe by checking for null. Retire the process instead of unloading the library.

The request is UTF-8 JSON containing `version` 1, `operation` (validate, match or replace) and the validated fields including defaults. The reply contains `version` 1 and `response` with the typed result. The Python model supplies the constant engine name. Source-generated JSON rejects unknown members. The ABI accepts up to 512 KiB of input. The worker allocates 2 MiB to accommodate JSON escaping and checks the normalized public result against the separate 512 KiB pipe limit. A single execution returns 0 for a reply, 1 for invalid arguments, 2 for insufficient capacity or 3 for internal failure. Capacity exhaustion becomes `LIMIT`. Other transport errors retire the worker. Functional diagnostics travel in successful replies.

## Examples

Pass the objects as MCP `arguments`. Structured content and JSON text carry the same result. Check `status` before reading counts. Omitted fields are inapplicable or unknown.

### desktop_regex_validate

```json
{"pattern":"(?<customer>\\d+)"}
```

```json
{"engine":"dotnet","status":"OK","valid":true,"groups":[{"number":1,"name":"customer"}]}
```

A single regex backslash needs two in JSON. Python `re` uses `(?P<customer>...)` and `(?P=customer)`. .NET accepts `(?<customer>...)` and `\k<customer>`, variable-length lookbehind, balancing groups and categories such as `\p{L}`. Use native group numbers. Unnamed groups normally precede named groups in numbering. The whole match represents group zero.

### desktop_regex_match

```json
{"pattern":"(?<customer>\\d+)","text":"😀42","limit":1}
```

```json
{"engine":"dotnet","status":"OK","valid":true,"matched":true,"match_count":1,"matches":[{"value":"42","index":2,"length":2,"groups":[{"number":1,"name":"customer","value":"42","success":true,"index":2,"length":2,"captures":[{"value":"42","index":2,"length":2}]}]}],"limit_reached":true}
```

Indices, lengths, diagnostic offsets and `start_at` (default zero) use UTF-16 code units. An emoji can occupy two units. .NET can match half a surrogate pair. JSON-incompatible values return `INVALID_UNICODE`. An absent group has `success: false` and no captures. A participating empty group succeeds with length zero. Repetition preserves each capture and the group's last value. Empty patterns advance through native boundaries. A miss returns `OK`, `matched: false` and an empty list.

### desktop_regex_replace

```json
{"pattern":"(?<day>\\d{2})/(?<month>\\d{2})/(?<year>\\d{4})","text":"Data: 20/12/2026","replacement":"${year}-${month}-${day}"}
```

```json
{"engine":"dotnet","status":"OK","valid":true,"matched":true,"replacement_count":1,"result":"Data: 2026-12-20","limit_reached":false}
```

Native `Match.Result` expands each substitution in the original input context. `$1`, `$2` and `${name}` reference groups, `$&` inserts the whole match and `$$` inserts a dollar. Missing references such as `$3` with only two groups stay literal. An empty replacement deletes the match. JSON `"\\n"` supplies a literal backslash and n. JSON `"\n"` supplies an LF. The preview uses [native substitutions](https://learn.microsoft.com/en-us/dotnet/standard/base-types/substitutions-in-regular-expressions). PAD can separately interpret escapes in replacement text.

### When to activate replacement escapes

Only `desktop_regex_replace` accepts `activate_escape_sequences`. Its strict boolean default is `false`. Select `true` when the PAD action has **Activate escape sequences** enabled and the template contains literal escape notation. Keep it off for literal Windows or UNC paths. For example, the JSON string `"C:\\temp\\new\\report.txt"` contains three backslashes. With processing on, they introduce a tab, LF and CR. Doubling a backslash in the actual template does not protect the next escape.

```json
{"pattern":",","text":"João,Maria","replacement":"\\n","activate_escape_sequences":false}
```

The JSON result string is `"João\\nMaria"` with a literal backslash and n. With `true` the JSON result is `"João\nMaria"` with a line break. JSON decoding happens before the tool receives the request. A real tab or LF already present in the template passes through unchanged.

```json
{"pattern":"(?<first>\\w+) (?<last>\\w+)","text":"João Silva","replacement":"${last}\\t${first}","activate_escape_sequences":true}
```

The result is `"Silva\tJoão"`. For a date reorder that only references groups, leave the option off.

#### Processing order

The following order reproduced the observed PAD results. It is applied only to the replacement template.

1. Interpret lowercase `\a`, `\b`, `\f`, `\n`, `\r`, `\t` and `\v` as BEL, backspace, form feed, LF, CR, tab and vertical tab.
2. Decode `\xHH` or `\XHH` with exactly two ASCII hexadecimal digits.
3. Decode `\uHHHH` or `\UHHHH` with exactly four hexadecimal digits per UTF-16 unit. `\U00000041` becomes U+0000 followed by the four characters `0041`. Use `\uD83D\uDE00` for 😀. An isolated escaped surrogate cannot cross the bridge as a valid template.
4. Validate and expand the resulting template using .NET. An invalid numeric reference such as `$999999999999999999` fails even on a miss. Parse offsets refer to the processed template. The [native Replace implementation](https://github.com/dotnet/runtime/blob/v10.0.0/src/libraries/System.Text.RegularExpressions/src/System/Text/RegularExpressions/Regex.Replace.cs) prepares the template before the [zero-count return](https://github.com/dotnet/runtime/blob/v10.0.0/src/libraries/System.Text.RegularExpressions/src/System/Text/RegularExpressions/RegexReplacement.cs).

The order matters. `\x5Cu0041` yielded A while `\u005Cx41` yielded literal `\x41`. A generated dollar in `\x241` introduced a group reference. A captured literal `\n` inserted by `$1` stayed literal. So did a backslash joined to a captured n. Neither captures nor surrounding text undergo a second escape pass.

Unknown and incomplete escapes such as `\q`, `\e`, `\0` and `\u12` stayed literal. Two literal backslashes stayed two. In a run of backslashes before n, only the last starts the escape. This behavior differs from [Regex.Unescape](https://learn.microsoft.com/en-us/dotnet/api/system.text.regularexpressions.regex.unescape).

A dot can match one UTF-16 unit of an emoji. Replacement validates Unicode after assembling the result. For `😀`, pattern `.` and replacement `$&` preserve the emoji across two matches. Deleting just the first half with `limit` set to 1 returns `INVALID_UNICODE`. No replacement character is inserted.

## Options and precedence

All six pattern options default to false. Use `ignore_case` for the initial setting across a pattern. With `ignore_case: true`, `order-(?-i:ID)` accepts `ORDER-ID` and rejects `ORDER-id`. To relax only the prefix, leave the flag off and use `(?i:order)-ID`. Use `(?i)` to turn on case folding for the rest of a scope, or `(?-i)` to turn it off. Use `(?i:...)` or `(?-i:...)` for a single group. An inner group can override it and the enclosing setting resumes on exit. The adapter passes the original pattern unchanged.

`multiline` (`m`) changes anchors. `$` can match before LF while a preceding CR remains part of the line. Use `(?m)^abc\r?$` when the CR should participate. `singleline` (`s`) lets dot consume LF. `ignore_pattern_whitespace` (`x`) enables free spacing and comments. `explicit_capture` (`n`) suppresses ordinary unnamed captures. `culture_invariant` selects invariant comparison. In a Turkish .NET culture, case-insensitive `i` missed `I` until invariant comparison was enabled. These are [.NET options](https://learn.microsoft.com/en-us/dotnet/standard/base-types/regular-expression-options). Only the initial Ignore case setting was tested as a PAD regex switch. The other inline modes were tested inside patterns. Execution direction, compilation and backtracking retain engine defaults.

## Limits and diagnostics

- Requests accept 2,048 pattern characters, 32,768 text characters and 512 replacement characters (Unicode code points). Strict validation rejects extra arguments, coercion and offsets beyond the end.
- `limit` ranges from 1 through 256 and defaults to 100. Use 1 for first occurrence. Counts reflect operations performed. `limit_reached` indicates the tool stopped at that count without probing further. Replacement preserves the untouched suffix.
- Native `timeout_ms` ranges from 1 through 1,000 per search and defaults to 250. A five-second overall deadline includes queueing, cold start, compilation, execution and private result transfer. `TIMEOUT` distinguishes `RegexMatchTimeoutException` from `Deadline`. A blocked host is retired.
- Up to 64 declared groups, 1,024 returned capture slots (each absent group consumes one), 65,536 UTF-16 units across reported match, group and capture values or the replacement output, and a private JSON reply below 512 KiB. `LIMIT` discards the partial answer. Each native expansion is materialized before the size check. Input and template bounds constrain that allocation. These limits do not cap all native memory.
- `INVALID_PATTERN` sets `valid` false. `INVALID_REPLACEMENT` preserves a valid pattern. Native parse diagnostics include type, localized message, code and offset. A diagnostic can quote the expression. `ENGINE_ERROR` indicates a failed host exchange. Inputs and results can contain sensitive data. The host does not log them. Use trusted patterns and synthetic text. See [Microsoft's regex guidance](https://learn.microsoft.com/en-us/dotnet/standard/base-types/best-practices-regex).

## Desktop execution matrix

The [PAD text reference](https://learn.microsoft.com/en-us/power-automate/desktop-flows/actions-reference/text) describes the text actions. The observations below apply to Desktop 2.74.215.26322, English Sequence mode with Power Fx off, Windows en-US, starting position zero and regex enabled. A disposable flow ran Parse text twice (First occurrence only on and off) and Replace text twice (Activate escape sequences off and on) per row. It recorded actual output variables. Nine line-break cases used verified LF and CRLF values after literal backslashes were detected in the first inputs.

Direct .NET used Windows PowerShell Regex. The historical Python.NET column records the pre-migration baseline. The shared regression fixture replays 70 cases and 258 additional combinations against the packaged engine. The refined adapter was verified on CoreCLR 8.0.34 and 10.0.16 with Python.NET 3.2.1 and CPython 3.12.10. The direct column shows `[positions, native replacement]`. The adapter column shows `[positions, off, on]`. Parse first shows `[position, value]` and Parse all shows positions. All returned match strings were also compared. Expected positions were specified independently. Other options are inline. Strings use JSON escaping. Agreement compares both Parse modes and both Replace modes against the engine. All 70 cases agreed in each mode, including rows 66–68 where PAD escapes change the output. [Automated tests](../tests/python/test_regex.py) replay the shared cases through the packaged engine. The managed suite checks direct .NET behavior. Neither suite opens Desktop.

Other builds, cultures, Power Fx, Split text, nonzero PAD start positions, malformed PAD patterns, PAD timeouts and untested escape combinations still require separate verification.

| #   | Pattern               | Text                | Ignore case | Replacement    | Expected positions | Direct .NET             | Python.NET                              | Parse first        | Parse all | Replace off       | Replace on        | Agreement | Notes           |
| --- | --------------------- | ------------------- | ----------- | -------------- | ------------------ | ----------------------- | --------------------------------------- | ------------------ | --------- | ----------------- | ----------------- | --------- | --------------- |
| 1   | `"abc"`               | `"ABC"`             | false       | `"X"`          | `[]`               | `[[],"ABC"]`            | `[[],"ABC","ABC"]`                      | `[-1,""]`          | `[]`      | `"ABC"`           | `"ABC"`           | Yes       | Both modes      |
| 2   | `"(?i)abc"`           | `"ABC"`             | false       | `"X"`          | `[0]`              | `[[0],"X"]`             | `[[0],"X","X"]`                         | `[0,"ABC"]`        | `[0]`     | `"X"`             | `"X"`             | Yes       | Both modes      |
| 3   | `"(?-i)abc"`          | `"ABC"`             | false       | `"X"`          | `[]`               | `[[],"ABC"]`            | `[[],"ABC","ABC"]`                      | `[-1,""]`          | `[]`      | `"ABC"`           | `"ABC"`           | Yes       | Both modes      |
| 4   | `"(?i:abc)"`          | `"ABC"`             | false       | `"X"`          | `[0]`              | `[[0],"X"]`             | `[[0],"X","X"]`                         | `[0,"ABC"]`        | `[0]`     | `"X"`             | `"X"`             | Yes       | Both modes      |
| 5   | `"(?-i:abc)"`         | `"ABC"`             | false       | `"X"`          | `[]`               | `[[],"ABC"]`            | `[[],"ABC","ABC"]`                      | `[-1,""]`          | `[]`      | `"ABC"`           | `"ABC"`           | Yes       | Both modes      |
| 6   | `"abc"`               | `"ABC"`             | true        | `"X"`          | `[0]`              | `[[0],"X"]`             | `[[0],"X","X"]`                         | `[0,"ABC"]`        | `[0]`     | `"X"`             | `"X"`             | Yes       | Both modes      |
| 7   | `"(?i)abc"`           | `"ABC"`             | true        | `"X"`          | `[0]`              | `[[0],"X"]`             | `[[0],"X","X"]`                         | `[0,"ABC"]`        | `[0]`     | `"X"`             | `"X"`             | Yes       | Both modes      |
| 8   | `"(?-i)abc"`          | `"ABC"`             | true        | `"X"`          | `[]`               | `[[],"ABC"]`            | `[[],"ABC","ABC"]`                      | `[-1,""]`          | `[]`      | `"ABC"`           | `"ABC"`           | Yes       | Both modes      |
| 9   | `"(?i:abc)"`          | `"ABC"`             | true        | `"X"`          | `[0]`              | `[[0],"X"]`             | `[[0],"X","X"]`                         | `[0,"ABC"]`        | `[0]`     | `"X"`             | `"X"`             | Yes       | Both modes      |
| 10  | `"(?-i:abc)"`         | `"ABC"`             | true        | `"X"`          | `[]`               | `[[],"ABC"]`            | `[[],"ABC","ABC"]`                      | `[-1,""]`          | `[]`      | `"ABC"`           | `"ABC"`           | Yes       | Both modes      |
| 11  | `"abc"`               | `"aBc"`             | false       | `"X"`          | `[]`               | `[[],"aBc"]`            | `[[],"aBc","aBc"]`                      | `[-1,""]`          | `[]`      | `"aBc"`           | `"aBc"`           | Yes       | Both modes      |
| 12  | `"(?i)abc"`           | `"aBc"`             | false       | `"X"`          | `[0]`              | `[[0],"X"]`             | `[[0],"X","X"]`                         | `[0,"aBc"]`        | `[0]`     | `"X"`             | `"X"`             | Yes       | Both modes      |
| 13  | `"(?-i)abc"`          | `"aBc"`             | false       | `"X"`          | `[]`               | `[[],"aBc"]`            | `[[],"aBc","aBc"]`                      | `[-1,""]`          | `[]`      | `"aBc"`           | `"aBc"`           | Yes       | Both modes      |
| 14  | `"(?i:abc)"`          | `"aBc"`             | false       | `"X"`          | `[0]`              | `[[0],"X"]`             | `[[0],"X","X"]`                         | `[0,"aBc"]`        | `[0]`     | `"X"`             | `"X"`             | Yes       | Both modes      |
| 15  | `"(?-i:abc)"`         | `"aBc"`             | false       | `"X"`          | `[]`               | `[[],"aBc"]`            | `[[],"aBc","aBc"]`                      | `[-1,""]`          | `[]`      | `"aBc"`           | `"aBc"`           | Yes       | Both modes      |
| 16  | `"abc"`               | `"aBc"`             | true        | `"X"`          | `[0]`              | `[[0],"X"]`             | `[[0],"X","X"]`                         | `[0,"aBc"]`        | `[0]`     | `"X"`             | `"X"`             | Yes       | Both modes      |
| 17  | `"(?i)abc"`           | `"aBc"`             | true        | `"X"`          | `[0]`              | `[[0],"X"]`             | `[[0],"X","X"]`                         | `[0,"aBc"]`        | `[0]`     | `"X"`             | `"X"`             | Yes       | Both modes      |
| 18  | `"(?-i)abc"`          | `"aBc"`             | true        | `"X"`          | `[]`               | `[[],"aBc"]`            | `[[],"aBc","aBc"]`                      | `[-1,""]`          | `[]`      | `"aBc"`           | `"aBc"`           | Yes       | Both modes      |
| 19  | `"(?i:abc)"`          | `"aBc"`             | true        | `"X"`          | `[0]`              | `[[0],"X"]`             | `[[0],"X","X"]`                         | `[0,"aBc"]`        | `[0]`     | `"X"`             | `"X"`             | Yes       | Both modes      |
| 20  | `"(?-i:abc)"`         | `"aBc"`             | true        | `"X"`          | `[]`               | `[[],"aBc"]`            | `[[],"aBc","aBc"]`                      | `[-1,""]`          | `[]`      | `"aBc"`           | `"aBc"`           | Yes       | Both modes      |
| 21  | `"abc"`               | `"abc"`             | false       | `"X"`          | `[0]`              | `[[0],"X"]`             | `[[0],"X","X"]`                         | `[0,"abc"]`        | `[0]`     | `"X"`             | `"X"`             | Yes       | Both modes      |
| 22  | `"(?i)abc"`           | `"abc"`             | false       | `"X"`          | `[0]`              | `[[0],"X"]`             | `[[0],"X","X"]`                         | `[0,"abc"]`        | `[0]`     | `"X"`             | `"X"`             | Yes       | Both modes      |
| 23  | `"(?-i)abc"`          | `"abc"`             | false       | `"X"`          | `[0]`              | `[[0],"X"]`             | `[[0],"X","X"]`                         | `[0,"abc"]`        | `[0]`     | `"X"`             | `"X"`             | Yes       | Both modes      |
| 24  | `"(?i:abc)"`          | `"abc"`             | false       | `"X"`          | `[0]`              | `[[0],"X"]`             | `[[0],"X","X"]`                         | `[0,"abc"]`        | `[0]`     | `"X"`             | `"X"`             | Yes       | Both modes      |
| 25  | `"(?-i:abc)"`         | `"abc"`             | false       | `"X"`          | `[0]`              | `[[0],"X"]`             | `[[0],"X","X"]`                         | `[0,"abc"]`        | `[0]`     | `"X"`             | `"X"`             | Yes       | Both modes      |
| 26  | `"abc"`               | `"abc"`             | true        | `"X"`          | `[0]`              | `[[0],"X"]`             | `[[0],"X","X"]`                         | `[0,"abc"]`        | `[0]`     | `"X"`             | `"X"`             | Yes       | Both modes      |
| 27  | `"(?i)abc"`           | `"abc"`             | true        | `"X"`          | `[0]`              | `[[0],"X"]`             | `[[0],"X","X"]`                         | `[0,"abc"]`        | `[0]`     | `"X"`             | `"X"`             | Yes       | Both modes      |
| 28  | `"(?-i)abc"`          | `"abc"`             | true        | `"X"`          | `[0]`              | `[[0],"X"]`             | `[[0],"X","X"]`                         | `[0,"abc"]`        | `[0]`     | `"X"`             | `"X"`             | Yes       | Both modes      |
| 29  | `"(?i:abc)"`          | `"abc"`             | true        | `"X"`          | `[0]`              | `[[0],"X"]`             | `[[0],"X","X"]`                         | `[0,"abc"]`        | `[0]`     | `"X"`             | `"X"`             | Yes       | Both modes      |
| 30  | `"(?-i:abc)"`         | `"abc"`             | true        | `"X"`          | `[0]`              | `[[0],"X"]`             | `[[0],"X","X"]`                         | `[0,"abc"]`        | `[0]`     | `"X"`             | `"X"`             | Yes       | Both modes      |
| 31  | `"abc"`               | `"ABC abc AbC"`     | false       | `"X"`          | `[4]`              | `[[4],"ABC X AbC"]`     | `[[4],"ABC X AbC","ABC X AbC"]`         | `[4,"abc"]`        | `[4]`     | `"ABC X AbC"`     | `"ABC X AbC"`     | Yes       | Both modes      |
| 32  | `"(?i)abc"`           | `"ABC abc AbC"`     | false       | `"X"`          | `[0,4,8]`          | `[[0,4,8],"X X X"]`     | `[[0,4,8],"X X X","X X X"]`             | `[0,"ABC"]`        | `[0,4,8]` | `"X X X"`         | `"X X X"`         | Yes       | Both modes      |
| 33  | `"(?-i)abc"`          | `"ABC abc AbC"`     | false       | `"X"`          | `[4]`              | `[[4],"ABC X AbC"]`     | `[[4],"ABC X AbC","ABC X AbC"]`         | `[4,"abc"]`        | `[4]`     | `"ABC X AbC"`     | `"ABC X AbC"`     | Yes       | Both modes      |
| 34  | `"(?i:abc)"`          | `"ABC abc AbC"`     | false       | `"X"`          | `[0,4,8]`          | `[[0,4,8],"X X X"]`     | `[[0,4,8],"X X X","X X X"]`             | `[0,"ABC"]`        | `[0,4,8]` | `"X X X"`         | `"X X X"`         | Yes       | Both modes      |
| 35  | `"(?-i:abc)"`         | `"ABC abc AbC"`     | false       | `"X"`          | `[4]`              | `[[4],"ABC X AbC"]`     | `[[4],"ABC X AbC","ABC X AbC"]`         | `[4,"abc"]`        | `[4]`     | `"ABC X AbC"`     | `"ABC X AbC"`     | Yes       | Both modes      |
| 36  | `"abc"`               | `"ABC abc AbC"`     | true        | `"X"`          | `[0,4,8]`          | `[[0,4,8],"X X X"]`     | `[[0,4,8],"X X X","X X X"]`             | `[0,"ABC"]`        | `[0,4,8]` | `"X X X"`         | `"X X X"`         | Yes       | Both modes      |
| 37  | `"(?i)abc"`           | `"ABC abc AbC"`     | true        | `"X"`          | `[0,4,8]`          | `[[0,4,8],"X X X"]`     | `[[0,4,8],"X X X","X X X"]`             | `[0,"ABC"]`        | `[0,4,8]` | `"X X X"`         | `"X X X"`         | Yes       | Both modes      |
| 38  | `"(?-i)abc"`          | `"ABC abc AbC"`     | true        | `"X"`          | `[4]`              | `[[4],"ABC X AbC"]`     | `[[4],"ABC X AbC","ABC X AbC"]`         | `[4,"abc"]`        | `[4]`     | `"ABC X AbC"`     | `"ABC X AbC"`     | Yes       | Both modes      |
| 39  | `"(?i:abc)"`          | `"ABC abc AbC"`     | true        | `"X"`          | `[0,4,8]`          | `[[0,4,8],"X X X"]`     | `[[0,4,8],"X X X","X X X"]`             | `[0,"ABC"]`        | `[0,4,8]` | `"X X X"`         | `"X X X"`         | Yes       | Both modes      |
| 40  | `"(?-i:abc)"`         | `"ABC abc AbC"`     | true        | `"X"`          | `[4]`              | `[[4],"ABC X AbC"]`     | `[[4],"ABC X AbC","ABC X AbC"]`         | `[4,"abc"]`        | `[4]`     | `"ABC X AbC"`     | `"ABC X AbC"`     | Yes       | Both modes      |
| 41  | `"(?i)abc(?-i)def"`   | `"ABCdef ABCDEF"`   | false       | `"X"`          | `[0]`              | `[[0],"X ABCDEF"]`      | `[[0],"X ABCDEF","X ABCDEF"]`           | `[0,"ABCdef"]`     | `[0]`     | `"X ABCDEF"`      | `"X ABCDEF"`      | Yes       | Both modes      |
| 42  | `"(?i)abc(?-i)def"`   | `"ABCdef ABCDEF"`   | true        | `"X"`          | `[0]`              | `[[0],"X ABCDEF"]`      | `[[0],"X ABCDEF","X ABCDEF"]`           | `[0,"ABCdef"]`     | `[0]`     | `"X ABCDEF"`      | `"X ABCDEF"`      | Yes       | Both modes      |
| 43  | `"(?-i)abc(?i)def"`   | `"abcDEF ABCDEF"`   | false       | `"X"`          | `[0]`              | `[[0],"X ABCDEF"]`      | `[[0],"X ABCDEF","X ABCDEF"]`           | `[0,"abcDEF"]`     | `[0]`     | `"X ABCDEF"`      | `"X ABCDEF"`      | Yes       | Both modes      |
| 44  | `"(?-i)abc(?i)def"`   | `"abcDEF ABCDEF"`   | true        | `"X"`          | `[0]`              | `[[0],"X ABCDEF"]`      | `[[0],"X ABCDEF","X ABCDEF"]`           | `[0,"abcDEF"]`     | `[0]`     | `"X ABCDEF"`      | `"X ABCDEF"`      | Yes       | Both modes      |
| 45  | `"(?i:abc)def"`       | `"ABCdef ABCDEF"`   | false       | `"X"`          | `[0]`              | `[[0],"X ABCDEF"]`      | `[[0],"X ABCDEF","X ABCDEF"]`           | `[0,"ABCdef"]`     | `[0]`     | `"X ABCDEF"`      | `"X ABCDEF"`      | Yes       | Both modes      |
| 46  | `"(?i:abc)def"`       | `"ABCdef ABCDEF"`   | true        | `"X"`          | `[0,7]`            | `[[0,7],"X X"]`         | `[[0,7],"X X","X X"]`                   | `[0,"ABCdef"]`     | `[0,7]`   | `"X X"`           | `"X X"`           | Yes       | Both modes      |
| 47  | `"abc(?i:def)"`       | `"abcDEF ABCDEF"`   | false       | `"X"`          | `[0]`              | `[[0],"X ABCDEF"]`      | `[[0],"X ABCDEF","X ABCDEF"]`           | `[0,"abcDEF"]`     | `[0]`     | `"X ABCDEF"`      | `"X ABCDEF"`      | Yes       | Both modes      |
| 48  | `"abc(?i:def)"`       | `"abcDEF ABCDEF"`   | true        | `"X"`          | `[0,7]`            | `[[0,7],"X X"]`         | `[[0,7],"X X","X X"]`                   | `[0,"abcDEF"]`     | `[0,7]`   | `"X X"`           | `"X X"`           | Yes       | Both modes      |
| 49  | `"(?i:abc(?-i:def))"` | `"ABCdef ABCDEF"`   | false       | `"X"`          | `[0]`              | `[[0],"X ABCDEF"]`      | `[[0],"X ABCDEF","X ABCDEF"]`           | `[0,"ABCdef"]`     | `[0]`     | `"X ABCDEF"`      | `"X ABCDEF"`      | Yes       | Both modes      |
| 50  | `"(?i:abc(?-i:def))"` | `"ABCdef ABCDEF"`   | true        | `"X"`          | `[0]`              | `[[0],"X ABCDEF"]`      | `[[0],"X ABCDEF","X ABCDEF"]`           | `[0,"ABCdef"]`     | `[0]`     | `"X ABCDEF"`      | `"X ABCDEF"`      | Yes       | Both modes      |
| 51  | `"(?i:a(?-i:b)c)d"`   | `"AbCd ABCd AbCD"`  | false       | `"X"`          | `[0]`              | `[[0],"X ABCd AbCD"]`   | `[[0],"X ABCd AbCD","X ABCd AbCD"]`     | `[0,"AbCd"]`       | `[0]`     | `"X ABCd AbCD"`   | `"X ABCd AbCD"`   | Yes       | Both modes      |
| 52  | `"(?i:a(?-i:b)c)d"`   | `"AbCd ABCd AbCD"`  | true        | `"X"`          | `[0,10]`           | `[[0,10],"X ABCd X"]`   | `[[0,10],"X ABCd X","X ABCd X"]`        | `[0,"AbCd"]`       | `[0,10]`  | `"X ABCd X"`      | `"X ABCd X"`      | Yes       | Both modes      |
| 53  | `"(?im)^abc$"`        | `"x\nABC\nabc\r\n"` | false       | `"X"`          | `[2]`              | `[[2],"x\nX\nabc\r\n"]` | `[[2],"x\nX\nabc\r\n","x\nX\nabc\r\n"]` | `[2,"ABC"]`        | `[2]`     | `"x\nX\nabc\r\n"` | `"x\nX\nabc\r\n"` | Yes       | Verified breaks |
| 54  | `"(?im)^abc$"`        | `"x\nABC\nabc\r\n"` | true        | `"X"`          | `[2]`              | `[[2],"x\nX\nabc\r\n"]` | `[[2],"x\nX\nabc\r\n","x\nX\nabc\r\n"]` | `[2,"ABC"]`        | `[2]`     | `"x\nX\nabc\r\n"` | `"x\nX\nabc\r\n"` | Yes       | Verified breaks |
| 55  | `"(?is)abc.*def"`     | `"ABC\r\nDEF"`      | false       | `"X"`          | `[0]`              | `[[0],"X"]`             | `[[0],"X","X"]`                         | `[0,"ABC\r\nDEF"]` | `[0]`     | `"X"`             | `"X"`             | Yes       | Verified breaks |
| 56  | `"(?is)abc.*def"`     | `"ABC\r\nDEF"`      | true        | `"X"`          | `[0]`              | `[[0],"X"]`             | `[[0],"X","X"]`                         | `[0,"ABC\r\nDEF"]` | `[0]`     | `"X"`             | `"X"`             | Yes       | Verified breaks |
| 57  | `"(?m)^abc$"`         | `"ABC\nabc\n"`      | false       | `"X"`          | `[4]`              | `[[4],"ABC\nX\n"]`      | `[[4],"ABC\nX\n","ABC\nX\n"]`           | `[4,"abc"]`        | `[4]`     | `"ABC\nX\n"`      | `"ABC\nX\n"`      | Yes       | Verified breaks |
| 58  | `"(?m)^abc$"`         | `"ABC\nabc\n"`      | true        | `"X"`          | `[0,4]`            | `[[0,4],"X\nX\n"]`      | `[[0,4],"X\nX\n","X\nX\n"]`             | `[0,"ABC"]`        | `[0,4]`   | `"X\nX\n"`        | `"X\nX\n"`        | Yes       | Verified breaks |
| 59  | `"(?s)a.b"`           | `"a\nb A\nB"`       | false       | `"X"`          | `[0]`              | `[[0],"X A\nB"]`        | `[[0],"X A\nB","X A\nB"]`               | `[0,"a\nb"]`       | `[0]`     | `"X A\nB"`        | `"X A\nB"`        | Yes       | Verified breaks |
| 60  | `"(?s)a.b"`           | `"a\nb A\nB"`       | true        | `"X"`          | `[0,4]`            | `[[0,4],"X X"]`         | `[[0,4],"X X","X X"]`                   | `[0,"a\nb"]`       | `[0,4]`   | `"X X"`           | `"X X"`           | Yes       | Verified breaks |
| 61  | `"(?x)a b c"`         | `"ABC abc"`         | false       | `"X"`          | `[4]`              | `[[4],"ABC X"]`         | `[[4],"ABC X","ABC X"]`                 | `[4,"abc"]`        | `[4]`     | `"ABC X"`         | `"ABC X"`         | Yes       | Both modes      |
| 62  | `"(?x)a b c"`         | `"ABC abc"`         | true        | `"X"`          | `[0,4]`            | `[[0,4],"X X"]`         | `[[0,4],"X X","X X"]`                   | `[0,"ABC"]`        | `[0,4]`   | `"X X"`           | `"X X"`           | Yes       | Both modes      |
| 63  | `"(?n)(a)(?<b>b)"`    | `"ab"`              | false       | `"$1-$2-${b}"` | `[0]`              | `[[0],"b-$2-b"]`        | `[[0],"b-$2-b","b-$2-b"]`               | `[0,"ab"]`         | `[0]`     | `"b-$2-b"`        | `"b-$2-b"`        | Yes       | Both modes      |
| 64  | `"(?<x>\\p{L}+)"`     | `"😀Été"`           | false       | `"${x}!"`      | `[2]`              | `[[2],"😀Été!"]`        | `[[2],"😀Été!","😀Été!"]`               | `[2,"Été"]`        | `[2]`     | `"😀Été!"`        | `"😀Été!"`        | Yes       | Both modes      |
| 65  | `"ação"`              | `"AÇÃO"`            | true        | `"ok"`         | `[0]`              | `[[0],"ok"]`            | `[[0],"ok","ok"]`                       | `[0,"AÇÃO"]`       | `[0]`     | `"ok"`            | `"ok"`            | Yes       | Both modes      |
| 66  | `"\\\\"`              | `"a\\b"`            | false       | `"\\n"`        | `[1]`              | `[[1],"a\\nb"]`         | `[[1],"a\\nb","a\nb"]`                  | `[1,"\\"]`         | `[1]`     | `"a\\nb"`         | `"a\nb"`          | Yes       | PAD escapes     |
| 67  | `"(a)(b)"`            | `"ab ab"`           | false       | `"$2$1\\n"`    | `[0,3]`            | `[[0,3],"ba\\n ba\\n"]` | `[[0,3],"ba\\n ba\\n","ba\n ba\n"]`     | `[0,"ab"]`         | `[0,3]`   | `"ba\\n ba\\n"`   | `"ba\n ba\n"`     | Yes       | PAD escapes     |
| 68  | `"abc"`               | `"ABC"`             | true        | `"\\t$&"`      | `[0]`              | `[[0],"\\tABC"]`        | `[[0],"\\tABC","\tABC"]`                | `[0,"ABC"]`        | `[0]`     | `"\\tABC"`        | `"\tABC"`         | Yes       | PAD escapes     |
| 69  | `"(?m)^abc\\r?$"`     | `"abc\r\nabc\n"`    | false       | `"X"`          | `[0,5]`            | `[[0,5],"X\nX\n"]`      | `[[0,5],"X\nX\n","X\nX\n"]`             | `[0,"abc\r"]`      | `[0,5]`   | `"X\nX\n"`        | `"X\nX\n"`        | Yes       | Verified breaks |
| 70  | `"i"`                 | `"I"`               | true        | `"X"`          | `[0]`              | `[[0],"X"]`             | `[[0],"X","X"]`                         | `[0,"I"]`          | `[0]`     | `"X"`             | `"X"`             | Yes       | Local culture   |

## Extended replacement matrix

Each pair of rows in the experiment used the same input, pattern and replacement. The form referenced a variable named `"Template"`. Every recorded runtime template equaled the original, including real tabs and newlines. Strings use JSON escaping. Each output column reports a string and its UTF-16 length. The native output also matched PAD and the adapter with escapes off. The last column reports the common PAD and adapter value with escapes on. All 129 templates were compared in both states on both CoreCLR versions. For cases 64 and 65 the Desktop action halted with a numeric group parse error in all four runs. The adapter returned `INVALID_REPLACEMENT`.

| #   | Pattern                          | Text           | Template                      | .NET / PAD / adapter off                    | PAD / adapter on                         |
| --- | -------------------------------- | -------------- | ----------------------------- | ------------------------------------------- | ---------------------------------------- |
| 1   | `","`                            | `"João,Maria"` | `"\\n"`                       | `"João\\nMaria"` (11)                       | `"João\nMaria"` (10)                     |
| 2   | `","`                            | `"João,Maria"` | `"\\r"`                       | `"João\\rMaria"` (11)                       | `"João\rMaria"` (10)                     |
| 3   | `","`                            | `"João,Maria"` | `"\\t"`                       | `"João\\tMaria"` (11)                       | `"João\tMaria"` (10)                     |
| 4   | `","`                            | `"João,Maria"` | `"\\r\\n"`                    | `"João\\r\\nMaria"` (13)                    | `"João\r\nMaria"` (11)                   |
| 5   | `","`                            | `"João,Maria"` | `"\\\\"`                      | `"João\\\\Maria"` (11)                      | `"João\\\\Maria"` (11)                   |
| 6   | `","`                            | `"João,Maria"` | `"\\0"`                       | `"João\\0Maria"` (11)                       | `"João\\0Maria"` (11)                    |
| 7   | `","`                            | `"João,Maria"` | `"\\a"`                       | `"João\\aMaria"` (11)                       | `"João\u0007Maria"` (10)                 |
| 8   | `","`                            | `"João,Maria"` | `"\\b"`                       | `"João\\bMaria"` (11)                       | `"João\bMaria"` (10)                     |
| 9   | `","`                            | `"João,Maria"` | `"\\f"`                       | `"João\\fMaria"` (11)                       | `"João\fMaria"` (10)                     |
| 10  | `","`                            | `"João,Maria"` | `"\\v"`                       | `"João\\vMaria"` (11)                       | `"João\u000bMaria"` (10)                 |
| 11  | `","`                            | `"João,Maria"` | `"\\e"`                       | `"João\\eMaria"` (11)                       | `"João\\eMaria"` (11)                    |
| 12  | `","`                            | `"João,Maria"` | `"\\'"`                       | `"João\\'Maria"` (11)                       | `"João\\'Maria"` (11)                    |
| 13  | `","`                            | `"João,Maria"` | `"\\\""`                      | `"João\\\"Maria"` (11)                      | `"João\\\"Maria"` (11)                   |
| 14  | `","`                            | `"João,Maria"` | `"\\x41"`                     | `"João\\x41Maria"` (13)                     | `"JoãoAMaria"` (10)                      |
| 15  | `","`                            | `"João,Maria"` | `"\\u0041"`                   | `"João\\u0041Maria"` (15)                   | `"JoãoAMaria"` (10)                      |
| 16  | `","`                            | `"João,Maria"` | `"\\U00000041"`               | `"João\\U00000041Maria"` (19)               | `"João\u00000041Maria"` (14)             |
| 17  | `","`                            | `"João,Maria"` | `"\\q"`                       | `"João\\qMaria"` (11)                       | `"João\\qMaria"` (11)                    |
| 18  | `","`                            | `"João,Maria"` | `"end\\"`                     | `"Joãoend\\Maria"` (13)                     | `"Joãoend\\Maria"` (13)                  |
| 19  | `","`                            | `"João,Maria"` | `"\\\\n"`                     | `"João\\\\nMaria"` (12)                     | `"João\\\nMaria"` (11)                   |
| 20  | `","`                            | `"João,Maria"` | `"\\\\\\n"`                   | `"João\\\\\\nMaria"` (13)                   | `"João\\\\\nMaria"` (12)                 |
| 21  | `","`                            | `"João,Maria"` | `"\\\\\\\\n"`                 | `"João\\\\\\\\nMaria"` (14)                 | `"João\\\\\\\nMaria"` (13)               |
| 22  | `","`                            | `"João,Maria"` | `"\\\\t"`                     | `"João\\\\tMaria"` (12)                     | `"João\\\tMaria"` (11)                   |
| 23  | `","`                            | `"João,Maria"` | `"\\\\r"`                     | `"João\\\\rMaria"` (12)                     | `"João\\\rMaria"` (11)                   |
| 24  | `","`                            | `"João,Maria"` | `"\\n\\n"`                    | `"João\\n\\nMaria"` (13)                    | `"João\n\nMaria"` (11)                   |
| 25  | `","`                            | `"João,Maria"` | `"\\r\\t\\n"`                 | `"João\\r\\t\\nMaria"` (15)                 | `"João\r\t\nMaria"` (12)                 |
| 26  | `","`                            | `"João,Maria"` | `"a\nb"`                      | `"Joãoa\nbMaria"` (12)                      | `"Joãoa\nbMaria"` (12)                   |
| 27  | `","`                            | `"João,Maria"` | `"a\tb"`                      | `"Joãoa\tbMaria"` (12)                      | `"Joãoa\tbMaria"` (12)                   |
| 28  | `","`                            | `"João,Maria"` | `"ação😀\\n"`                 | `"Joãoação😀\\nMaria"` (17)                 | `"Joãoação😀\nMaria"` (16)               |
| 29  | `","`                            | `"João,Maria"` | `"C:\\temp\\new\\report.txt"` | `"JoãoC:\\temp\\new\\report.txtMaria"` (31) | `"JoãoC:\temp\new\report.txtMaria"` (28) |
| 30  | `","`                            | `"João,Maria"` | `"\\\\server\\new\\test"`     | `"João\\\\server\\new\\testMaria"` (26)     | `"João\\\\server\new\testMaria"` (24)    |
| 31  | `","`                            | `"João,Maria"` | `"\\N\\R\\T"`                 | `"João\\N\\R\\TMaria"` (15)                 | `"João\\N\\R\\TMaria"` (15)              |
| 32  | `","`                            | `"João,Maria"` | `"\\xZZ"`                     | `"João\\xZZMaria"` (13)                     | `"João\\xZZMaria"` (13)                  |
| 33  | `","`                            | `"João,Maria"` | `"\\u12"`                     | `"João\\u12Maria"` (13)                     | `"João\\u12Maria"` (13)                  |
| 34  | `","`                            | `"João,Maria"` | `"\\d"`                       | `"João\\dMaria"` (11)                       | `"João\\dMaria"` (11)                    |
| 35  | `","`                            | `"João,Maria"` | `"\\$"`                       | `"João\\$Maria"` (11)                       | `"João\\$Maria"` (11)                    |
| 36  | `","`                            | `"João,Maria"` | `"\\s"`                       | `"João\\sMaria"` (11)                       | `"João\\sMaria"` (11)                    |
| 37  | `","`                            | `"João,Maria"` | `"\\?"`                       | `"João\\?Maria"` (11)                       | `"João\\?Maria"` (11)                    |
| 38  | `","`                            | `"João,Maria"` | `"\\w"`                       | `"João\\wMaria"` (11)                       | `"João\\wMaria"` (11)                    |
| 39  | `","`                            | `"João,Maria"` | `"\\123"`                     | `"João\\123Maria"` (13)                     | `"João\\123Maria"` (13)                  |
| 40  | `"(?<name>a)(?<two>b)"`          | `"ab ab"`      | `"$1"`                        | `"a a"` (3)                                 | `"a a"` (3)                              |
| 41  | `"(?<name>a)(?<two>b)"`          | `"ab ab"`      | `"$2"`                        | `"b b"` (3)                                 | `"b b"` (3)                              |
| 42  | `"(?<name>a)(?<two>b)"`          | `"ab ab"`      | `"${name}"`                   | `"a a"` (3)                                 | `"a a"` (3)                              |
| 43  | `"(?<name>a)(?<two>b)"`          | `"ab ab"`      | `"$&"`                        | `"ab ab"` (5)                               | `"ab ab"` (5)                            |
| 44  | `"(?<name>a)(?<two>b)"`          | `"ab ab"`      | `"$$"`                        | `"$ $"` (3)                                 | `"$ $"` (3)                              |
| 45  | `"(?<name>a)(?<two>b)"`          | `"ab ab"`      | `"$1\\n"`                     | `"a\\n a\\n"` (7)                           | `"a\n a\n"` (5)                          |
| 46  | `"(?<name>a)(?<two>b)"`          | `"ab ab"`      | `"\\n$1"`                     | `"\\na \\na"` (7)                           | `"\na \na"` (5)                          |
| 47  | `"(?<name>a)(?<two>b)"`          | `"ab ab"`      | `"$2$1\\n"`                   | `"ba\\n ba\\n"` (9)                         | `"ba\n ba\n"` (7)                        |
| 48  | `"(?<name>a)(?<two>b)"`          | `"ab ab"`      | `"\\t$&"`                     | `"\\tab \\tab"` (9)                         | `"\tab \tab"` (7)                        |
| 49  | `"(?<name>a)(?<two>b)"`          | `"ab ab"`      | `"$$\\n"`                     | `"$\\n $\\n"` (7)                           | `"$\n $\n"` (5)                          |
| 50  | `"(?<name>a)(?<two>b)"`          | `"ab ab"`      | `"${name}\\r\\n"`             | `"a\\r\\n a\\r\\n"` (11)                    | `"a\r\n a\r\n"` (7)                      |
| 51  | `"(?<name>a)(?<two>b)"`          | `"ab ab"`      | `"$3"`                        | `"$3 $3"` (5)                               | `"$3 $3"` (5)                            |
| 52  | `"(?<name>a)(?<two>b)"`          | `"ab ab"`      | `"${missing}"`                | `"${missing} ${missing}"` (21)              | `"${missing} ${missing}"` (21)           |
| 53  | `"(?<name>a)(?<two>b)"`          | `"ab ab"`      | `"$$$1\\n"`                   | `"$a\\n $a\\n"` (9)                         | `"$a\n $a\n"` (7)                        |
| 54  | `"(?<name>a)(?<two>b)"`          | `"ab ab"`      | `"\\$1"`                      | `"\\a \\a"` (5)                             | `"\\a \\a"` (5)                          |
| 55  | `"(\\\\n)"`                      | `"\\n"`        | `"$1"`                        | `"\\n"` (2)                                 | `"\\n"` (2)                              |
| 56  | `"(\\\\t)"`                      | `"\\t"`        | `"$&"`                        | `"\\t"` (2)                                 | `"\\t"` (2)                              |
| 57  | `"(n)"`                          | `"n"`          | `"\\$1"`                      | `"\\n"` (2)                                 | `"\\n"` (2)                              |
| 58  | `"(\\\\)"`                       | `"\\"`         | `"${1}n"`                     | `"\\n"` (2)                                 | `"\\n"` (2)                              |
| 59  | `"(a)?b"`                        | `"b"`          | `"$1\\n"`                     | `"\\n"` (2)                                 | `"\n"` (1)                               |
| 60  | `"()b"`                          | `"b"`          | `"$1\\t"`                     | `"\\t"` (2)                                 | `"\t"` (1)                               |
| 61  | `"a"`                            | `"\\na\\n"`    | `"\\t"`                       | `"\\n\\t\\n"` (6)                           | `"\\n\t\\n"` (5)                         |
| 62  | `"x"`                            | `"\\n"`        | `"\\t"`                       | `"\\n"` (2)                                 | `"\\n"` (2)                              |
| 63  | `"(?<first>\\w+) (?<last>\\w+)"` | `"João Silva"` | `"${last}\\t${first}"`        | `"Silva\\tJoão"` (11)                       | `"Silva\tJoão"` (10)                     |
| 64  | `"a"`                            | `"b"`          | `"$999999999999999999"`       | Parse error                                 | Parse error                              |
| 65  | `"a"`                            | `"a"`          | `"$999999999999999999"`       | Parse error                                 | Parse error                              |
| 66  | `"(a)"`                          | `"ab"`         | `"\\x4"`                      | `"\\x4b"` (4)                               | `"\\x4b"` (4)                            |
| 67  | `"(a)"`                          | `"ab"`         | `"\\x4g"`                     | `"\\x4gb"` (5)                              | `"\\x4gb"` (5)                           |
| 68  | `"(a)"`                          | `"ab"`         | `"\\x414"`                    | `"\\x414b"` (6)                             | `"A4b"` (3)                              |
| 69  | `"(a)"`                          | `"ab"`         | `"\\x0041"`                   | `"\\x0041b"` (7)                            | `"\u000041b"` (4)                        |
| 70  | `"(a)"`                          | `"ab"`         | `"\\x0A"`                     | `"\\x0Ab"` (5)                              | `"\nb"` (2)                              |
| 71  | `"(a)"`                          | `"ab"`         | `"\\x0a"`                     | `"\\x0ab"` (5)                              | `"\nb"` (2)                              |
| 72  | `"(a)"`                          | `"ab"`         | `"\\u00e9"`                   | `"\\u00e9b"` (7)                            | `"éb"` (2)                               |
| 73  | `"(a)"`                          | `"ab"`         | `"\\u00E9"`                   | `"\\u00E9b"` (7)                            | `"éb"` (2)                               |
| 74  | `"(a)"`                          | `"ab"`         | `"\\u00411"`                  | `"\\u00411b"` (8)                           | `"A1b"` (3)                              |
| 75  | `"(a)"`                          | `"ab"`         | `"\\uD83D\\uDE00"`            | `"\\uD83D\\uDE00b"` (13)                    | `"😀b"` (3)                              |
| 76  | `"(a)"`                          | `"ab"`         | `"\\U0001F600"`               | `"\\U0001F600b"` (11)                       | `"\u0001F600b"` (6)                      |
| 77  | `"(a)"`                          | `"ab"`         | `"\\uZZZZ"`                   | `"\\uZZZZb"` (7)                            | `"\\uZZZZb"` (7)                         |
| 78  | `"(a)"`                          | `"ab"`         | `"\\X41"`                     | `"\\X41b"` (5)                              | `"Ab"` (2)                               |
| 79  | `"(a)"`                          | `"ab"`         | `"\\u00241"`                  | `"\\u00241b"` (8)                           | `"ab"` (2)                               |
| 80  | `"(a)"`                          | `"ab"`         | `"\\x241"`                    | `"\\x241b"` (6)                             | `"ab"` (2)                               |
| 81  | `"(a)"`                          | `"ab"`         | `"\\x5cn"`                    | `"\\x5cnb"` (6)                             | `"\\nb"` (3)                             |
| 82  | `"(a)"`                          | `"ab"`         | `"\\u005Cn"`                  | `"\\u005Cnb"` (8)                           | `"\\nb"` (3)                             |
| 83  | `"(a)"`                          | `"ab"`         | `"\\\\x41"`                   | `"\\\\x41b"` (6)                            | `"\\Ab"` (3)                             |
| 84  | `"(a)"`                          | `"ab"`         | `"\\\\u0041"`                 | `"\\\\u0041b"` (8)                          | `"\\Ab"` (3)                             |
| 85  | `"(a)"`                          | `"ab"`         | `"\\x5C\\x6E"`                | `"\\x5C\\x6Eb"` (9)                         | `"\\nb"` (3)                             |
| 86  | `"(a)"`                          | `"ab"`         | `"\\x00"`                     | `"\\x00b"` (5)                              | `"\u0000b"` (2)                          |
| 87  | `"(a)"`                          | `"ab"`         | `"\\00"`                      | `"\\00b"` (4)                               | `"\\00b"` (4)                            |
| 88  | `"(a)"`                          | `"ab"`         | `"\\01"`                      | `"\\01b"` (4)                               | `"\\01b"` (4)                            |
| 89  | `"(a)"`                          | `"ab"`         | `"\\07"`                      | `"\\07b"` (4)                               | `"\\07b"` (4)                            |
| 90  | `"(a)"`                          | `"ab"`         | `"\\101"`                     | `"\\101b"` (5)                              | `"\\101b"` (5)                           |
| 91  | `"(a)"`                          | `"ab"`         | `"\\cA"`                      | `"\\cAb"` (4)                               | `"\\cAb"` (4)                            |
| 92  | `"(a)"`                          | `"ab"`         | `"\\z"`                       | `"\\zb"` (3)                                | `"\\zb"` (3)                             |
| 93  | `"(a)"`                          | `"ab"`         | `"\\B"`                       | `"\\Bb"` (3)                                | `"\\Bb"` (3)                             |
| 94  | `"(a)"`                          | `"ab"`         | `"\\\\a"`                     | `"\\\\ab"` (4)                              | `"\\\u0007b"` (3)                        |
| 95  | `"(a)"`                          | `"ab"`         | `"\\\\b"`                     | `"\\\\bb"` (4)                              | `"\\\bb"` (3)                            |
| 96  | `"(a)"`                          | `"ab"`         | `"\\\\f"`                     | `"\\\\fb"` (4)                              | `"\\\fb"` (3)                            |
| 97  | `"(a)"`                          | `"ab"`         | `"\\\\v"`                     | `"\\\\vb"` (4)                              | `"\\\u000bb"` (3)                        |
| 98  | `"(a)"`                          | `"ab"`         | `"\\\\0"`                     | `"\\\\0b"` (4)                              | `"\\\\0b"` (4)                           |
| 99  | `"(a)"`                          | `"ab"`         | `"\\\\u"`                     | `"\\\\ub"` (4)                              | `"\\\\ub"` (4)                           |
| 100 | `"(a)"`                          | `"ab"`         | `"\\\\\\\\"`                  | `"\\\\\\\\b"` (5)                           | `"\\\\\\\\b"` (5)                        |
| 101 | `"(a)"`                          | `"ab"`         | `"\\\\\\t"`                   | `"\\\\\\tb"` (5)                            | `"\\\\\tb"` (4)                          |
| 102 | `"(a)"`                          | `"ab"`         | `"\\r\\\\n"`                  | `"\\r\\\\nb"` (6)                           | `"\r\\\nb"` (4)                          |
| 103 | `"(a)"`                          | `"ab"`         | `"\\\\r\\\\n"`                | `"\\\\r\\\\nb"` (7)                         | `"\\\r\\\nb"` (5)                        |
| 104 | `"(a)"`                          | `"ab"`         | `"\\x244"`                    | `"\\x244b"` (6)                             | `"$4b"` (3)                              |
| 105 | `"(a)"`                          | `"ab"`         | `"\\n$1\\n"`                  | `"\\na\\nb"` (6)                            | `"\na\nb"` (4)                           |
| 106 | `"(a)"`                          | `"ab"`         | `"\\U0041"`                   | `"\\U0041b"` (7)                            | `"Ab"` (2)                               |
| 107 | `"(a)"`                          | `"ab"`         | `"\\X0041"`                   | `"\\X0041b"` (7)                            | `"\u000041b"` (4)                        |
| 108 | `"(a)"`                          | `"ab"`         | `"\\X4A"`                     | `"\\X4Ab"` (5)                              | `"Jb"` (2)                               |
| 109 | `"(a)"`                          | `"ab"`         | `"\\x4A"`                     | `"\\x4Ab"` (5)                              | `"Jb"` (2)                               |
| 110 | `"(a)"`                          | `"ab"`         | `"\\x041"`                    | `"\\x041b"` (6)                             | `"\u00041b"` (3)                         |
| 111 | `"(a)"`                          | `"ab"`         | `"\\x000041"`                 | `"\\x000041b"` (9)                          | `"\u00000041b"` (6)                      |
| 112 | `"(a)"`                          | `"ab"`         | `"\\u41"`                     | `"\\u41b"` (5)                              | `"\\u41b"` (5)                           |
| 113 | `"(a)"`                          | `"ab"`         | `"\\xA"`                      | `"\\xAb"` (4)                               | `"\\xAb"` (4)                            |
| 114 | `"(a)"`                          | `"ab"`         | `"\\u004G"`                   | `"\\u004Gb"` (7)                            | `"\\u004Gb"` (7)                         |
| 115 | `"(a)"`                          | `"ab"`         | `"\\x5Ct"`                    | `"\\x5Ctb"` (6)                             | `"\\tb"` (3)                             |
| 116 | `"(a)"`                          | `"ab"`         | `"\\x5Cu0041"`                | `"\\x5Cu0041b"` (10)                        | `"Ab"` (2)                               |
| 117 | `"(a)"`                          | `"ab"`         | `"\\u005Cx41"`                | `"\\u005Cx41b"` (10)                        | `"\\x41b"` (5)                           |
| 118 | `"(a)"`                          | `"ab"`         | `"\\x5Cx41"`                  | `"\\x5Cx41b"` (8)                           | `"\\x41b"` (5)                           |
| 119 | `"(a)"`                          | `"ab"`         | `"\\u005Cu0041"`              | `"\\u005Cu0041b"` (12)                      | `"\\u0041b"` (7)                         |
| 120 | `"(a)"`                          | `"ab"`         | `"\\u005C\\u006E"`            | `"\\u005C\\u006Eb"` (13)                    | `"\\nb"` (3)                             |
| 121 | `"(a)"`                          | `"ab"`         | `"\\x5Cnliteral"`             | `"\\x5Cnliteralb"` (13)                     | `"\\nliteralb"` (10)                     |
| 122 | `"(a)"`                          | `"ab"`         | `"\\x5C0"`                    | `"\\x5C0b"` (6)                             | `"\\0b"` (3)                             |
| 123 | `"(a)"`                          | `"ab"`         | `"\\x5C$1"`                   | `"\\x5Cab"` (6)                             | `"\\ab"` (3)                             |
| 124 | `"(a)"`                          | `"ab"`         | `"\\0a"`                      | `"\\0ab"` (4)                               | `"\\0ab"` (4)                            |
| 125 | `"(a)"`                          | `"ab"`         | `"\\e\\q"`                    | `"\\e\\qb"` (5)                             | `"\\e\\qb"` (5)                          |
| 126 | `"(a)"`                          | `"ab"`         | `"\\a\\b\\f\\v"`              | `"\\a\\b\\f\\vb"` (9)                       | `"\u0007\b\f\u000bb"` (5)                |
| 127 | `"(a)"`                          | `"ab"`         | `"\\xFF"`                     | `"\\xFFb"` (5)                              | `"ÿb"` (2)                               |
| 128 | `"(a)"`                          | `"ab"`         | `"\\x80"`                     | `"\\x80b"` (5)                              | `"\u0080b"` (2)                          |
| 129 | `"(a)"`                          | `"ab"`         | `"\\u20ac"`                   | `"\\u20acb"` (7)                            | `"€b"` (2)                               |
