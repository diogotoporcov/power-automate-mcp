# Engineering guidelines

Use this guide when writing and reviewing a change. The [architecture map](architecture.md) locates the code. The [contribution guide](../CONTRIBUTING.md) lists the commands to check it.

## Choose the smallest clear design

Use these principles to resolve a concrete design question. A short explanation of the trade-off is more useful in review than an acronym alone.

| Principle             | Decision in this project                                                                                                                                                                  |
| --------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| KISS                  | Start with the simplest correct control flow. A guard clause works well for an invalid action. An explicit branch can make two valid outcomes easier to compare.                          |
| YAGNI                 | Require a real caller or a documented contract before introducing an extension point. A second search language can begin as a test fixture.                                               |
| DRY                   | Give a shared rule one owner. Reuse the condition that governs a parameter wherever that same condition matters. Keep similar operations separate when they change for different reasons. |
| Single responsibility | Let the transport handle messages, the catalog resolve actions and the data describe variants. A change in protocol framing should stay out of catalog logic.                             |
| Composition           | Pass a dependency explicitly when its identity, lifetime or implementation matters. A small function or a concrete object is often enough.                                                |

Apply the other SOLID principles at boundaries where they solve a problem. Extend ordinary action coverage through data. For interchangeable implementations, test the same observable contract, including failures. Give each consumer only the operations it needs. Prefer a narrow `Protocol` when a second implementation or a useful test double demonstrates the need.

Before adding a dependency, identify the behavior it provides, the simpler alternatives and the cost to installation, maintenance and platform support. Keep development tools out of runtime requirements. Review lockfile changes and redistribution terms.

## Structure and readability

Organize code around responsibilities. Keep the successful path easy to follow. Extract a helper when it names a coherent operation or removes a shared source of error. Avoid pass-through wrappers, arbitrary function length limits and deep inheritance. Preserve ownership, evaluation order, cleanup and observable effects during a refactor.

### Logical grouping and vertical whitespace

Group statements by purpose as you write. Keep related assignments together. Use a single blank line between preparation and iteration, validation and mutation, independent control structures, or processing and a final return.

```python
def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)

    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON key")

    return result
```

Apply the same judgment inside nested blocks and tests. A loop can start directly with a guard. Give subsequent work room to stand apart.

```python
for action in actions:
    if action.id in self._actions:
        raise ValueError(f"Duplicate action {action.id}")

    self._actions[action.id] = action.model_copy(deep=True)
    self._terms[action.id] = {}
```

Avoid padding after block headers and extra space in trivial functions. Leave blank lines empty. Read the result before and after formatting.

#### Control flow and branch spacing

Use exactly one blank line between branches of a nontrivial `if`/`elif`/`else` chain. Apply the same spacing throughout the chain when any branch contains nested logic, guards or internal blank lines, or when the branches perform distinct operations. Even a single statement can represent a separate operation.

```python
if params.name == SEARCH:
    result = catalog.search(Search.model_validate(params.arguments))

elif params.name == DESCRIBE:
    result = catalog.describe(Describe.model_validate(params.arguments))

else:
    raise MCPError(-32602, "Unknown tool. Refresh tools/list.")
```

Always leave exactly one blank line before each `except`, `except*`, `else` and `finally` clause of a `try` statement, including in nested handlers.

```python
try:
    result = _operate(surface, name, wait_s)

finally:
    dropdown = surface.restore()
```

Use one blank line between nontrivial `case` branches, starting the first `case` directly below `match`. Leave one blank line before the `else` of a nontrivial `for`, `async for` or `while` loop.

Simple, closely related alternatives such as assigning a label or mapping cases to constants can stay compact. If a branch takes on several responsibilities, consider extracting a function based on what the work does, regardless of line count.

### Names and formatting

- Use English for code, diagnostics, documentation and public descriptions. Keep localized search labels separate from technical identities.
- Use `snake_case` for functions, modules, tool names and project-defined fields, `PascalCase` for classes and `UPPER_SNAKE_CASE` for constants and diagnostic codes.
- Preserve exact native spelling, case and argument order. A canonical ID such as `text.replace` can coexist with `Text.Replace` and several signatures.
- Name measured values with units, such as `timeout_ms`, `duration_seconds` and `size_bytes`. Match the underlying setting where practical. Document its bounds, unit and the meaning of zero.
- Use UTF-8, LF and a target width of 100 columns. Ruff formats Python with four spaces and double quotes. Prettier handles authored Markdown, JSON and YAML with two-space indentation. Preserve byte-sensitive inputs and generated output.

### Constants and native identifiers

Keep definitions with the code that owns their meaning. Share a definition only when callers depend on the same behavior. Avoid a general constants module and add compatibility rules only for observed differences.

- Use verified dependency symbols such as `win32con.GW_OWNER` and the generated UI Automation library's `UIA_SelectionItemPatternId`. Keep Windows imports and COM initialization inside the native boundary.
- Use `IntEnum` for related numeric identifiers the project must supply, such as the signed HRESULTs in `UiaError`. Reserve `IntFlag` for project-owned flags that callers combine bitwise. Combine existing access rights directly with `|`.
- Use Python `StrEnum` groups for Power Automate AutomationIds. Preserve spelling and case, such as `SubflowControl.DROPDOWN_BUTTON` with value `SubFlowDropDownButton`. Pass the string value to COM.
- Keep display labels and localized patterns such as the English subflow count in JSON. Keep canonical action IDs and Robin signatures in the action catalog. Neither localized text nor collection position establishes a control's identity.
- Use private `Final` constants for operational limits. Match the API units, such as `_POPUP_TIMEOUT_S` for monotonic deadlines and `_MESSAGE_TIMEOUT_MS` for Win32 messages. Convert explicitly at boundaries when units differ.
- Ordinary literals are appropriate for indexing, arithmetic and simple cardinality checks. Name a value when it encodes a platform rule or a deliberate operating limit.

## Model the contract

For [structured authoring](serialization.md), keep selectors, literal codecs and native output bindings separate. Test absent fields, explicit false, zero, empty text and null independently. Require exact text fixtures and structural readback for new encodings. Preserve directly authored Robin at the editing boundary.

| Need                                                   | Starting point                                                                 |
| ------------------------------------------------------ | ------------------------------------------------------------------------------ |
| Validate external data or produce a public JSON Schema | A strict Pydantic model with field descriptions, bounds and synthetic examples |
| Capture an internal observation with stable fields     | A frozen dataclass when a simple named value is sufficient                     |
| Describe an existing dictionary to the type checker    | A `TypedDict` with optional keys where appropriate                             |
| Express a finite set of outcomes                       | A `Literal`, `StrEnum` or small discriminated union                            |
| Isolate a replaceable dependency                       | A small `Protocol` that describes the caller's needs                           |

Run strict mypy checks. Annotate meaningful boundaries and let the checker infer obvious local types. Contain `Any` within a documented adapter for dynamic data. A static annotation alone cannot validate incoming JSON. A frozen outer object can still contain mutable dictionaries. Copy or otherwise isolate data where callers might mutate shared state.

### Preserve intent

Keep omitted, unknown, explicitly empty, redacted and unavailable states distinct whenever the distinction affects behavior. Use `model_fields_set` or `exclude_unset=True` when the caller's choice matters. Never infer a valid value from truthiness alone.

```python
def resolve_timeout(timeout_ms: int | None, default_ms: int) -> int:
    """Use the default only when this contract treats None as unspecified."""
    if timeout_ms is None:
        return default_ms

    return timeout_ms
```

This example assumes zero is valid. Validate each real setting against its own bounds. If omission and explicit null have different meanings, inspect field presence separately.

For `text.replace`, an omitted `use_regex` leaves the signature undecided. Explicit `false` selects literal matching. Explicit `true` excludes `comparison_type`. Treat a documented default as information unless the contract explicitly applies it.

### Conditions and results

Require at least one candidate to accommodate every explicitly supplied field together. The resolver uses the union of available fields only for exploration. An omitted selector stays undecided even when the caller supplies a field specific to one alternative.

Derive related flags from a single outcome where practical. Validate relationships across records as well as individual fields. For example, a listing that permits zero or one active item must report an inconsistent observation if it finds two. Choosing the first one would hide the conflict.

## Behavior, errors and privacy

- A search miss is an ordinary empty result. An unknown action in a description request needs a diagnostic that points the caller back to search.
- Validate request shape before dispatch. Keep action-specific constraints in the domain layer. Distinguish an invalid tool call from a transport failure.
- For a future operation that sets a desired state, returning an unchanged result is appropriate when the target already satisfies that state. An unverified target requires a separate outcome.
- Keep the event loop responsive. Put blocking work behind a clearly owned boundary when it becomes necessary. Define who handles cancellation, timeouts and cleanup. Avoid retrying an operation with uncertain effects until its state has been checked.
- Reserve stdout for MCP messages. Use sanitized diagnostics only. Rejected values, property names, nested validation paths and exception text can contain sensitive material.
- Use synthetic examples in tests and reports. The [security policy](../SECURITY.md) describes what to withhold.

## Documentation and review

Keep user tasks in [automation](automation.md) and [debugging](debugging.md). Follow the [reference update procedure](../CONTRIBUTING.md#check-your-change) after changing tool contracts.

Follow the [Microsoft Writing Style Guide](https://learn.microsoft.com/en-us/style-guide/welcome/) for user documentation. Start with the task. Show the required setup, inputs and expected results, then explain limits and recovery where relevant. Keep investigation notes in private reports. Put version-specific evidence in the compatibility register and link to it from the relevant task.

Use minimal, generic examples for individual features, such as `file.txt`, `data.csv`, `Item A` and `Result`. Keep meaningful names for distinct roles. Reserve business scenarios for complete workflows where the context explains a decision. Keep real API names, native identifiers and captured evidence intact. When editing synthetic examples, rerun the requests and verify related outputs, Unicode, UTF-16 offsets, captures and escaping. Preserve historical compatibility fixtures independently of editorial changes.

Use concise Google-style docstrings on public modules, classes and functions. Explain preconditions, outputs, exceptions, side effects and units that a caller needs. Keep the contract in Pydantic field metadata and action-specific explanations in catalog records. Check the schema a client actually receives.

Comments should explain a constraint, an unexpected behavior or the reason for preserving a detail. Skip narration of development steps and restatements of obvious operations. For example, a comment explaining why raw validation locations can disclose user-controlled keys adds useful context to a generic error.

### Evidence for changes

1. Reproduce the reported symptom with the smallest synthetic case. Separate the observation from the suspected cause. Identify evidence that would disprove the hypothesis.
2. For a fix, capture the failure before changing the implementation. Cover success, rejection and relevant edge cases. Prefer observable outcomes to timing guesses.
3. For MCP changes, compare the advertised schemas with actual calls. Check the structured result, text equivalent, error privacy and shutdown of an installed process.
4. Review the relevant diff, including new files. Explain changes to tests, snapshots, dependencies and lint exceptions. Preserve coverage of the underlying behavior.
5. Update the authoritative guide or decision record. Report untested environments explicitly.

### Compatibility

Use the [Desktop compatibility register](compatibility.md) for evidence requirements and warning review after a Desktop update.

Review changes to tool names, argument types, required fields, defaults, diagnostics, result meaning, ordering, limits, installation requirements and side effects. A change can require migration even if the JSON Schema stays identical. Give callers a before-and-after example when their usage needs to change.

Keep the public boundary explicit. The documented executable and MCP calls are user-facing. Internal Python modules can evolve with the implementation. See [Contributing](../CONTRIBUTING.md) for version and commit conventions.

## Distribution inventories

Put runtime modules and their JSON data under `src/power_automate_mcp/`. Add public `test_*.py` files directly under `tests/python/`, shared JSON fixtures under `tests/fixtures/` or `tests/fixtures/catalog/`, and Markdown under `docs/`, `docs/decisions/` or `docs/dotnet/`. For these files, add the exact reviewed path to the corresponding inventory in `tests/python/check_archives.py`. The runtime inventory covers both archives.

Edit the Hatchling configuration in `pyproject.toml` when a reviewed path falls outside the existing patterns or a checkout-only test would match them. List special files explicitly, including binary examples, preserving path case. Use a single exact `force-include` mapping when an approved file must bypass exclusion, as for the file organizer's `application.log`. Review every exception and add its path to the independent inventory.

Keep release tooling and private materials outside the public trees. An untracked file can match a build pattern, so run the [archive checks](../CONTRIBUTING.md#check-your-change) before sharing an artifact. The verifier compares each archive with reviewed paths and checkout bytes independently of Git tracking and Hatchling selection.

## Native interaction

Follow [ADR 0005](decisions/0005-native-designer-interaction.md) when adding Designer operations. Identify the narrowest programmatic interface that supplies the required evidence. Measure activation, keyboard focus, popup visibility and selection independently. A direct COM call can interrupt another application.

Keep a located parent only within an uninterrupted observation. After a transition, reacquire controls from a verified root. Validate identity and readiness before dispatch and verify the actual result afterward. Test focus drift, minimization, a delayed provider and exceptions after acceptance. If the result is uncertain, observe again without repeating the request. Introduce caching or event subscriptions only when comparable measurements justify their lifetime and cleanup costs.

## C# and native interop

Use stable C# 14 on .NET 10, file-scoped namespaces, nullable references, explicit bounds and named native options. Use PascalCase for types, members and constants, camelCase for arguments and locals and `_camelCase` for private instance fields. Include units such as `TimeoutMs` and `MaxOutputUtf16Units`. Preserve external snake_case JSON and uppercase diagnostic codes exactly.

Keep Python tests and their helper scripts in `tests/python/`. Put shared test data in `tests/fixtures/`. Place library projects under `src/dotnet/` and matching xUnit projects under `tests/dotnet/`. Share build settings in the root `Directory.Build.props`. Keep publication settings local to each library. Use the repository CSharpier tool for C# and project XML. Follow EditorConfig, UTF-8, LF, Allman braces, four spaces for C#, two for XML and a 100-column target. Apply [logical grouping](#logical-grouping-and-vertical-whitespace) inside branches and tests. Keep CSharpier spacing for else, catch and finally. Review the formatted result. Leave generated sources, dependency trees, locks and byte-sensitive fixtures to their owners.

Keep Release debug paths out of native artifacts. Use the deterministic MSVC linker flag and verify independent rebuilds. Keep Roslyn recommended analyzers, style checks, nullable diagnostics and AOT and trimming warnings fatal. Document exceptional suppressions individually. Use XML documentation for public APIs and ABI contracts, including memory ownership, units, preconditions, limits and failures. Catch expected exceptions where they can be translated. Contain unexpected managed exceptions at the export boundary without exposing input. Keep unsafe pointers local to exports and use source-generated serializers. Validate final Unicode before encoding. Validate the independent ABI and JSON versions before trusting a response.

Exercise managed semantics with xUnit, record Coverlet coverage excluding generated sources and test actual exports from Python. Share independent synthetic fixtures across languages. Exercise stdio from the installed wheel, validate archive inventories and test a disconnected consumer. Follow the [build checks](../CONTRIBUTING.md#check-your-change) and [native decision](decisions/0007-native-regex.md).

## Document lifecycle checks

Use one serialized worker request for an authorized document transition. Keep dispatch separate from bounded confirmation reads. Check the process lifetime, window, environment and modal owner again near submission. Distinguish an initially visible success marker from a new receipt. Never use a missing progress indicator, an empty virtualized list or a timeout to infer success.

For regression coverage, count native invocations after simulated provider failure. Check a saved marker followed by another local edit, a reused window with a different flow, a delayed reload and a confirmed save followed by a failed close. Verify independent markers after reopening. Keep private recordings outside source and distribution inventories.

## Designer execution checks

Count provider method entries, including refusal before resolution and exceptions after acceptance. Exercise the shared Start control in both roles and check disappearing controls, conflicting evidence and prolonged stopping. Confirm native results with independent synthetic output. Never instrument user documents. Keep polling intervals outside the session lock except for bounded initial confirmation. Distinguish a canceled observation from an interruption request. Review both MCP versions, restricted modes and simultaneous request IDs.
