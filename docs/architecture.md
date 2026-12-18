# Architecture

The server answers two questions about its packaged catalog. Search identifies an action. Description shows the variants and parameter conditions that match a partial request. Both operations run locally without inspecting a desktop session.

## Follow a request

Consider a client looking for the native signature `Text.Replace.ReplaceTextWithRegex`.

1. **Startup.** The `power-automate-mcp` entry point calls `main()` in `__main__.py`. It loads the catalog once and starts the asynchronous stdio server.
2. **Loading.** `load_catalog()` reads installed package resources. The loader checks for duplicate JSON keys. Typed records check references, conditions, argument membership, duplicates and output references. The record supplies the native argument order, which tests verify against the example. The catalog builds lookup terms from separate language packs.
3. **Discovery.** `server.serve()` advertises six tools using input and output schemas from their models.
4. **Search.** The adapter validates a `Search` request. `Catalog.search()` recognizes the exact signature, returns `text.replace` and identifies its `regex` variant. Ranking and the result limit apply to distinct actions.
5. **Description.** The client calls `desktop_action_describe` with `{"action":"text.replace","inputs":{"use_regex":true}}`. Search did not set any session state. The request supplies the selector explicitly.
6. **Response.** The catalog reports the regex signature, its active fields, ordered arguments and output metadata. The adapter emits equivalent structured and JSON text results. Closing stdin ends the process.

## Designer sessions

The stdio entry point creates one `Sessions` instance per connection. A successful discovery replaces candidate tokens and expires bindings whose identity disappeared. Binding and internal revalidation rescan the desktop. Session IDs are random, memory-only and independent even across repeated binds. Closing the connection discards all tokens. Refresh discovery after `INVALID_CANDIDATE`, `STALE_CANDIDATE` or `TARGET_CHANGED`. If a target changes during a scan and its identity cannot be recovered, all tokens on that connection expire. Never choose a replacement automatically.

- `sessions.py` owns selection, tokens and the async lock. The ten-second deadline includes queue time. Requests that time out return `AUTOMATION_TIMEOUT`. The caller stops waiting, and the worker requests termination of its own helper. A timeout cannot prove that a native call stopped. Late results have no path to session state.
- `worker.py` launches one isolated Python process per scan. Its private pipe carries a validated snapshot. `windows.py` initializes COM on the helper's non-window-owning MTA thread and releases it on normal exit. Forced termination relies on process cleanup. This trades startup time for isolation from hung providers. Catalog requests never start a helper.
- Win32 checks the input desktop, session, window class, executable path, process ID and creation time. UI Automation verifies the Designer root and process, then inspects selected tab evidence under `SubflowTabControl`. Disabled windows, owned popups and child dialogs can conservatively block binding. A unique selected tab or confirmed empty selection permits binding. Missing, contradictory or inaccessible selection evidence blocks a new binding. Session metadata retains the accessible tab label, including any decorations. No action rows or variable values are read.
- Flow evidence comes from the verified window's title. The binding also checks the handle and UIA runtime ID. This identifies a window instance, without proving a persistent flow GUID. An indistinguishable same-name replacement within the same window could escape detection. Window-class and title conventions may vary across builds.
- `environment.py` retains file version text and compares four numeric components independently of padding. Locale priority is explicit preference, valid `POWER_AUTOMATE_MCP_LOCALE`, two or more English category labels, then unknown. Conflicting labels remain visible as anchor IDs. Only `en-US` resources are supported. Preferences never change Desktop.
- The target for future authoring is English classic Sequence with Power Fx disabled. Passive shell evidence cannot yet prove mode. Mode evidence grants no authoring permissions. Subflow navigation changes only the view. No build is certified for authoring.

Operational outcomes use structured status codes with matching JSON text. `UNSUPPORTED_PLATFORM`, `DESKTOP_UNAVAILABLE`, `ACCESS_DENIED` and `AUTOMATION_UNAVAILABLE` distinguish platform, desktop, access and initialization failures where detectable. Unexpected worker failures return `AUTOMATION_FAILED`. Invalid argument shapes are tool errors. Native exceptions, paths, process IDs and handles stay private.

## Subflow navigation

[ADR 0005](decisions/0005-native-designer-interaction.md) defines the automatic interaction strategy. The server chooses the route internally. The worker keeps controls local to one operation.

A session identifies a Designer window across tab changes. The binding response describes the metadata read at bind time. Separate calls to `desktop_subflow_list` and `desktop_subflow_select` require its opaque session token. The worker receives the private target over stdin and checks the process lifetime, window, flow and UIA root in the same operation that accesses the controls. Catalog calls remain independent.

### Reading a view

`navigation.py` looks for a materialized list first. If necessary it expands the subflow dropdown, checks its count against the observed entries and restores a dropdown it opened. A pre-existing popup is left alone. The adapter keeps offscreen items, attempts bounded scrolling with overlapping pages for virtualized rows and reports incomplete observations if it cannot establish coverage. The current count check recognizes the English `Subflows (N)` label.

Passive discovery, binding and confirmation can run while minimized. Before switching tabs or expanding a hidden inventory, the worker restores an iconic Designer once and checks the live root. Before a switch it compares two new tab observations. The tested provider reverted a selection made while minimized on restoration. The server leaves the window restored and the requested selection active on success.

Expansion and direct selection can activate a covered Designer. The verified Designer must own the popup and both popup and list must belong to its process. A passive read can survive a foreground change. For focus-sensitive input, the worker can request foreground once through Windows, recheck identity and resolve controls again. It abandons unsafe input on denial, continued interference or a changed view. The transition check polls immediately and then at 40 ms intervals for up to 700 ms within the worker budget. Dropdown cleanup only attempts to close the popup opened by the operation. It does not undo selection, minimize the window or reactivate a previous application.

`subflows.py` reconciles three sources independently.

- **Available** comes from the dropdown's ordered list and its logical `NameText` labels. A closed subflow can still be available. Its `inventory_index` counts from zero across the complete inventory before pagination. Incomplete inventories and unmatched tabs have null inventory positions.
- **Open** comes from the tab strip. `tab_index` preserves its independent zero-based order. A tab without an inventory match retains its observed label. A missing tab under incomplete coverage has unknown open state.
- **Active** comes from selection evidence, including per-tab selection and the strip's selection pattern when available. Zero active tabs is valid. Unknown values are null. Multiple active entries or a selection outside a complete strip produce `MULTIPLE_ACTIVE_SUBFLOWS` or `ACTIVE_SUBFLOW_CLOSED`. The server retries transient observations and blocks selection on unresolved conflicts.

Users can reorder the dropdown inventory and drag open tabs independently. The tab strip may contain only part of the inventory. Moving an entry in either collection changes the observed view and invalidates its cursors. A position change alone gives no evidence of a rename or replacement. Never use `tab_index` as a permanent identifier or as a dropdown position.

Use exact, case-sensitive logical names within the current session. No permanent native subflow ID is assumed. Commas, Unicode and whitespace are significant. A decorated tab maps to a logical name only through an unambiguous match with its list entry. Re-list after renaming or interference.

### View revisions and pages

`view_revision` identifies a complete, consistent navigation state within one binding. The keyed fingerprint covers the session, logical names, membership and order of both collections, and the active selection, including a confirmed empty selection. A change anywhere in either collection affects every page. A dropdown cleanup warning alone does not change this state.

Partial or conflicting observations, a detected view change during dispatch and uncertain selection return a null revision. Two nulls establish no equivalence. A successful selection uses the inventory verified during that operation and fresh tab readback. No previous request supplies missing evidence. Returning to the same observed state can reproduce a revision. A revision cannot prove continuous stability or detect edits to actions.

Pages contain up to 25 entries by default and 100 on request. Coverage flags describe the collection before pagination. A null `next_cursor` ends the observed pages even when coverage is partial. Each continuation reobserves the view and authenticates its offset against the binding and fingerprint.

For partial pages the worker preserves the count reported by the dropdown button, even if expansion fails. The private cursor check includes this count alongside the reconciled entries, coverage and diagnostics. A different count, loss of a known count or discovery of a previously unknown count invalidates the cursor even if the same rows remain visible. Restart listing on `STALE_CURSOR`.

### Switching tabs

An exact active tab with an undecorated name can be confirmed passively. This returns `already_selected`, `changed: false`, `inventory_complete: false` and a null revision. Skipping the inventory produces no warning. An attempted read with missing or partial inventory evidence retains `INCOMPLETE_INVENTORY`. If the operation fails before a view can be returned, inspect the status first.

A different open tab can use the same inventory-free response scope with `selected` and `changed: true`. The adapter requires unique plain labels, explicit size evidence, agreement between selection flags and the selection pattern, and no existing popup. It checks the scoped strip children again before dispatch. It then reacquires the strip from the root and verifies the ordered labels, runtime identities and active selection. Commas can be part of a name or a status decoration, so they require full reconciliation for a switch. An interrupted dispatch leads to readback without replay.

Otherwise the server checks inventory and selection, rejects ambiguous names and reports `SUBFLOW_NOT_FOUND` only with sufficient coverage. A pre-existing open popup blocks a switch. An open tab uses UI Automation selection. For a closed entry the adapter prefers invocation. On the tested Designer, list items lacked invocation. Selecting a row through UI Automation or sending one click only changed the highlight. Two targeted press/release pairs opened the tab without an explicit double-click message. Each click requires foreground ownership, visibility, enabled controls, valid geometry and a matching hit test. The adapter never moves the pointer or sends global keystrokes.

A failure before the first selection call returns `BLOCKED` when readback is available. The result preserves `previous` and `current`. If an external change selects a different tab, even the requested one, `VIEW_CHANGED` accompanies the failure and `changed` is null. An unchanged, confirmed selection gives `changed: false`.

Once the worker begins `Select`, `Invoke` or the first press on a subflow row, the provider may have accepted the request even if it raises. The server checks the resulting active tab without replaying the interaction. A successful switch leaves the tab active. `SELECTION_UNCERTAIN`, an interrupted worker or a timeout may leave a changed selection or an open dropdown. Check `previous`, `current`, `dropdown` and diagnostics, then inspect again. Never assume cancellation restored the view. Provider behavior, virtualized lists and direct window messages require verification on the target installation.

## Code map

Paths below are relative to `src/power_automate_mcp/` unless marked as tests.

The session and subflow models use portable Python dependencies. The composition root supplies the worker from the internal `automation/` package. Only the isolated worker initializes UI Automation. The MCP SDK uses pywin32 independently for Windows stdio. The generated UI Automation library supplies property, control, pattern, tree scope and scroll identifiers at runtime.

| Location                         | Responsibility                                                | Boundary to preserve                                                 |
| -------------------------------- | ------------------------------------------------------------- | -------------------------------------------------------------------- |
| `__main__.py`                    | Compose the process                                           | Keep installation and startup separate from query rules              |
| `sessions.py`, `subflows.py`     | Own bindings, reconcile observations and verify outcomes      | Keep native objects out of domain models                             |
| `designer.py`, `environment.py`  | Map native IDs to English evidence and interpret observations | Keep platform imports out of portable definitions                    |
| `data/designer/en-US.json`       | English Designer labels and count pattern                     | Keep UI evidence separate from action search resources               |
| `automation/worker.py`           | Launch `power_automate_mcp.automation.windows` in isolation   | Exchange validated data over private pipes                           |
| `automation/windows.py`          | Initialize COM and verify the Designer                        | Revalidate identity before interacting                               |
| `automation/uia.py`              | Share UIA queries and provider error codes                    | Keep COM objects on the worker thread                                |
| `automation/interaction.py`      | Bound native restoration and foreground requests              | Revalidate the live window and respect Windows refusal               |
| `automation/navigation.py`       | Read the subflow controls and dispatch verified navigation    | Preserve focus, popup ownership and hit testing safeguards           |
| `server.py`                      | Register tools, validate requests and translate results       | Keep transport objects and SDK details out of the catalog            |
| `models.py`                      | Typed requests, results and catalog definitions               | Reject invalid structure and broken internal references              |
| `catalog.py`                     | Load records, index terms, rank matches and resolve variants  | Query behavior stays testable without an MCP session                 |
| `data/actions/text/replace.json` | Reviewed action records                                       | Preserve canonical IDs, native signatures and ordered argument lists |
| `data/locales/en-US/text.json`   | Display labels, aliases, keywords and option names            | Translating a label must preserve the technical ID                   |
| `tests/test_catalog.py`          | Catalog behavior and request rejection                        | Include ownership, alias, condition and invalid-record cases         |
| `tests/test_stdio.py`            | Process-level client behavior                                 | Check tool discovery, calls, errors, schemas and EOF                 |
| `tests/check_archives.py`        | Distribution contents                                         | Review the wheel and source archive independently                    |
| `tests/check_install.py`         | Clean wheel installation                                      | Run the protocol tests against the installed executable              |
| `tests/test_docs.py`             | Public documentation links                                    | Check local targets and heading fragments offline                    |

The entry point connects the adapter and catalog. Both use shared contracts. A change to framing or SDK registration belongs in the adapter. A change to which variants remain possible belongs in catalog logic. Neither query requires a Windows import.

## One action, several identities

| Identity              | Example                             | Interpretation                               |
| --------------------- | ----------------------------------- | -------------------------------------------- |
| Canonical action      | `text.replace`                      | Input to the description tool                |
| Native tree ID        | `Text.Replace`                      | Identifier associated with the Designer tree |
| English display label | Replace text                        | User-facing name                             |
| Search alias          | substitute                          | Alternative discovery term                   |
| Literal signature     | `Text.Replace.ReplaceText`          | Native action with a comparison argument     |
| Regex signature       | `Text.Replace.ReplaceTextWithRegex` | Native action without a comparison argument  |

`use_regex` controls which signature applies. It is absent from the native argument order. Both variants describe the `Result` binding and its suggested variable name, `Replaced`. A description reports metadata only. It never runs the action.

## Failure boundaries

A request with an invalid shape fails before a catalog operation runs. A request with a valid shape can still refer to an unknown action or an inactive parameter. The catalog returns fixed diagnostics through the adapter. Unexpected input names and values remain outside those messages.

A malformed packaged definition is a data integrity problem. Diagnose it at load time. Avoid silently dropping a broken record and presenting an incomplete index as complete.

## Reviewing catalog evidence

The [offline catalog builder](catalog.md) lives under `tools/catalog/` in the source distribution. It imports shared contracts and validation from the application. Runtime modules never import the builder. Compilation and comparison produce local review artifacts. Promoting a reviewed record into packaged data is a separate change.

The distributed example is synthetic. Use the following criteria when evaluating additions. These are review criteria, not fields guaranteed in the current tool output.

| Claim              | Evidence needed                                                                        |
| ------------------ | -------------------------------------------------------------------------------------- |
| Discovered         | Native identity and source context, including build, mode and language when applicable |
| Form inspected     | Observed inputs, outputs, availability and relevant selector choices                   |
| Signature observed | Sanitized native copy linked to one configuration                                      |
| Text generated     | Structured test case and an independently checked expected representation              |
| Paste verified     | Identification and readback of the inserted range, including diagnostic changes        |
| Execution verified | Controlled input, expected result and a measured outcome on the stated environment     |

An external name match is a candidate association. Preserve uncertainty, unavailable controls and multiple possible signatures. Record what was verified per capability and variant. Give percentages a denominator. Keep redistribution approval independent of technical confidence.

Live access covers Designer metadata and subflow navigation. The runtime has no live action discovery, flow editing, rendering or execution path. Those capabilities require separate evidence before appearing in user-facing support claims.

## Where to change things

- **New search term** — update the appropriate language pack and demonstrate that the canonical ID and display language stay stable.
- **Incorrect condition** — inspect the action record and variant resolution together. Test omitted, explicit and contradictory inputs.
- **Changed result field** — update the model, inspect the client-visible schema and exercise an installed server.
- **New packaged file** — verify provenance and inclusion in each intended artifact. Review the distribution test.

See the [engineering guidelines](engineering.md) for code and review conventions and the [decision index](decisions/README.md) for the design rationale.
