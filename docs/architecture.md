# Architecture

The server answers two questions about its packaged catalog. Search identifies an action. Description shows the variants and parameter conditions that match a partial request. Both operations run locally without inspecting a desktop session.

## Follow a request

Consider a client looking for the native signature `Text.Replace.ReplaceTextWithRegex`.

1. **Startup.** The `power-automate-mcp` entry point calls `main()` in `__main__.py`. It loads the catalog once and starts the asynchronous stdio server.
2. **Loading.** `load_catalog()` reads installed package resources. The loader checks for duplicate JSON keys. Typed records check references, conditions, argument membership, duplicates and output references. The record supplies the native argument order, which tests verify against the example. The catalog builds lookup terms from separate language packs.
3. **Discovery.** `server.serve()` advertises 48 tools using input and output schemas from their models.
4. **Search.** The adapter validates a `Search` request. `Catalog.search()` recognizes the exact signature, returns `text.replace` and identifies its `regex` variant. Ranking and the result limit apply to distinct actions.
5. **Description.** The client calls `desktop_action_describe` with `{"action":"text.replace","inputs":{"use_regex":true}}`. Search did not set any session state. The request supplies the selector explicitly.
6. **Response.** The catalog reports the regex signature, its active fields, ordered arguments and output metadata. The adapter emits equivalent structured and JSON text results. Closing stdin ends the process.

## Console lifecycle

The Console and a Designer can exist independently. `desktop_console_open` looks for a visible PAD Console root in the interactive Windows session. The worker checks the process, creation time, UIA runtime identity, account label digest and environment label. It can restore a minimized window. If no window is visible, a young host process gets time to finish starting. Otherwise the worker attempts one activation through the registered Store family or the machine installation. Activation can also bring back a tray instance. `opened` reports activation and `reused` reports an existing or pending window. The shell can appear before the account and environment. During initial discovery the worker waits for a ready page within the same host lifetime. A bound Console still rejects context drift.

Open, Edit, flow creation, Rename and template creation have a 35-second outer deadline including queueing and binding. Open, Rename and template creation allow 30 native seconds. Edit and flow creation begin with 8.5 seconds and extend the native budget to 30 seconds from the original start after dispatching a Designer launch. Opening a closed Designer and confirming a draft rename each exceeded ten seconds on the Store installation. Template creation may need two library checks, a Designer and a save receipt. Other requests retain the ten-second outer deadline.

The connection holds a random `console_id` and bounded tables of up to 1,024 item references and 64 listing cursors. A context mismatch invalidates the Console and its observations. Display labels cannot distinguish accounts or environments with identical visible evidence. Only an explicit `desktop_environment_select` can change environments. Accounts remain unchanged. Authentication, ambiguous windows and pending loading require separate handling. Refresh invalidates library observations. A disabled or temporarily missing refresh control or a loading shell followed by readiness of the same page can establish completion even when every name stays the same. A missed transition returns `REFRESH_UNCONFIRMED`.

The Console worker navigates by selection and content anchors. A library read checks group and search text, samples the filtered results after changes and combines virtualized items by position and reported set size. Gaps, contradictory pages and limited scrolling can prevent full coverage. Each continuation repeats the read and compares the observations. A flow command requires complete coverage and an exact unique match in the requested group. References add a check against observed row metadata. Neither row metadata nor a Designer title supplies a persistent remote ID. Indistinguishable replacements, provider filtering and changes between native calls remain possible.

Edit compares the Console row and its editing state with verified Designer identities before and after the command. An existing matching window requires corroboration before reuse. Creation checks the requested toggles in the form. Edit and creation both require a fresh independent Designer scan and reuse the binding checks under the same operation lock. Transition scans skip language and version probes. The independent scan still gathers that evidence. Edit can return an existing default-locale token for the same verified identity on this connection. Only the Designer token can address subflows. No recursive lock acquisition or last-window heuristic is needed.

### Environment selection

`ActiveEnvironmentText` supplies the selected display name. On the English Store Console, the environment button exposed Toggle. Changing that flag alone did not open the side panel. The worker verifies foreground ownership and UIA focus, sends Space directly to the Console window and checks for `EnvironmentsList` under the side panel. An existing panel keeps its search text across a successful read. The worker avoids closing an unrelated panel or clearing a concurrent edit. Focus may remain in the Console.

`EnvironmentSearchBox` supports Value. The worker checks the search readback and repeated membership in `EnvironmentsListBox`. The observed three ListItems exposed names, enabled state, position and set size. The list offered Scroll but needed no scrolling. Larger collections use bounded scrolling and ordinal reconciliation. Missing coverage prevents selection. An empty filtered result requires the visible `NoEnvironmentsText` marker. The active label is compared with the inventory because UIA Selection can be empty or merely highlight a pending row. No native environment identifier or type was exposed. Duplicate names cannot be selected by position. A replacement with identical observable evidence could escape detection.

Before changing environments, the worker requires a complete unfiltered inventory, a unique active name and a unique enabled destination. An open Designer can stay in its original environment. A pending library refresh, disabled selector or blocking dialog prevents dispatch. If opening the panel briefly hides the account or environment, the worker retries the observation without repeating Space. SelectionItem highlights the exact row. A directed Enter commits the selection. The worker checks the same Console lifetime and account, destination label, enabled selector, closed panel and independently rechecked page content. The label can appear before loading finishes. A successful change rotates `console_id` and retires flow, template and environment references, continuation pages, Designer candidates and unlabelled bindings. Labelled sessions keep their original identities and require revalidation before use. Selecting the active environment preserves them. External drift returns `CONTEXT_CHANGED`. A lost switch result expires the scope conservatively. No flow or template command initiates a switch.

A visible `GoPremiumListView` with the expected heading and `FlowsListGoPremiumButton` establishes `PREMIUM_REQUIRED`. The observed headings were `SharedFlowsPremiumFeatureLabel` for sharing and `FlowsListPremiumFeatureLabel` for My flows in restricted environments. An offscreen or zero-sized label alone provides no evidence. Native access errors remain `ACCESS_DENIED`. Feature absence, disabled commands and controls still materializing have distinct outcomes. No subscription or administrative action follows these diagnostics.

### Command outcomes

- Navigation and selection can change the visible view. Dialogs, filters and selected rows can remain after a refusal or timeout. Never run two agents on the same desktop.
- `dispatched` reports an attempted submission, with null for lost evidence. A provider error can follow acceptance. The worker observes effects without automatically repeating a submission. Reconcile `EFFECT_UNKNOWN`, `BIND_FAILED` and timeouts before requesting another effect.
- Rename supports an owned dialog or an inline editor. The observed grid replaced its row when editing began. The worker checks the selected row position, original value, editor ownership and keyboard focus. It treats setting the value as a possible effect and verifies the requested value before directing Enter to the Console. The observed draft confirmation requires the owned Confirm update dialog, the exact draft version message, the original selected row and the Update button. Other prompts are left for inspection. Rename requires the new name and the expected delta in the same unfiltered group. Copy requires preservation of the source and one distinct addition matching an independently established name. A generated name can come from the owned copy dialog. Without that dialog the requested name must match and the selection must move to the new row. An unattributed addition returns `EFFECT_UNKNOWN` without a copy reference. Concurrent edits can make confirmation impossible.
- The worker considers row and toolbar controls for Edit, Run and Stop. The Store client exposed both enabled and disabled Run buttons on different flows in editing mode. Run accepts an idle or editing row with an enabled command. An active, paused or stopping row cannot establish a fresh start. A short run can finish between samples. Stop requires the same execution marker. During a controlled Designer run, the Designer displayed Running, Stopping and Ready while the Console still reported Currently editing. Its Run and Stop controls remained disabled. The Console worker never dispatches Designer execution commands. The adapter looks for a nonempty `RunIdText` on the row. This identifier remains unverified on a running flow. Without it a running row yields `UNKNOWN_STATE`. A row position, name or unchanged running label cannot distinguish successive executions. `already_stopped` and `ended` avoid attributing a natural end to Stop. `stop_requested` reflects a stopping transition. `stopped` requires a subsequent idle observation.
- Template creation uses the dedicated new-template command, a verified flow menu command or Designer File > Save as for an existing source. For a Console flow, the Designer must identify the same source environment. Before submission the worker rechecks the modal owner, unique Designer identity, Template type and new name. For WPF options named after the internal view model, the worker expands the combo and reads the selected item's child label. No overwrite prompt is accepted. For a blank template, a new matching Designer must expose the same environment. The worker invokes Save draft once and requires `Flow_status_saved` to change from absent or hidden to visible with positive bounds. Save as requires a visible Saved receipt with an enabled Close button. A disappearing dialog or a library entry alone leaves the effect unknown. A confirmed save also requires a matching entry in My templates.
- On the tested Store build, Designer Save as offered Flow and Template for both source types. With the Console and Designer in the same environment, all four combinations produced a Saved receipt and a separate library entry without publication. Both template destinations and the flow copied from a flow reopened with the source action. The flow copied from a template remained marked as editing after the window closed, preventing immediate reopening. The same window adopted the destination name. In one Flow to Template test, the Console switched to another environment while the original Designer stayed open. Save as showed no destination environment. The template was saved and reopened in the Designer's original environment. Routing for other combinations across environments remains unverified. These observations do not establish eligibility for the creation picker or Console Create a copy.
- Creation from a template requires the selected ownership tab or its group-specific card collection. The worker rechecks the same selected card on the creation form and immediately before submission. For the Store dropdown it reopens the owned popup, verifies the selected tab and unique enabled item in the complete unfiltered list, cancels the inspection and checks the retained name. A form that hides this evidence blocks creation.

The Windows preview exercised Store cold activation, pending startup, tray and minimized reuse, Home, Flows, Refresh, Templates, search, environment switching and virtual scrolling. The installed server opened a closed flow, bound the intended Designer with multiple windows present and navigated between subflows. Controlled tests confirmed flow creation in Sequence and Flowchart with both Power Fx settings, draft Rename, blank template saving and Save as from a flow. The tested drafts did not enable Console Run or Create a copy. MSI, authentication recovery, Copy, creation from an eligible published template, Console execution and its input prompts still require validation on authorized Windows fixtures. PAD builds, English labels, access rights and available controls can differ. See Microsoft's [Console guide](https://learn.microsoft.com/en-us/power-automate/desktop-flows/console), [flow creation guide](https://learn.microsoft.com/en-us/power-automate/desktop-flows/create-flow) and [template guide](https://learn.microsoft.com/en-us/power-automate/desktop-flows/create-desktop-flow-templates).

## Designer sessions

Discovery and binding expose `environment_name` separately from build and locale evidence. In the observed Store Designer, ControlView places the unnamed TextBlock between `CoPresenceControl` and `PART_MinButton`. Its Name carries the environment display label, even when minimized. The window title lacks this label. Missing or inconsistent structure leaves the environment unknown. A known label participates in window identity checks. Edit excludes known environment mismatches and counts unknown labels when detecting ambiguity. Display names cannot disambiguate identical environments. Candidate IDs let the caller select a specific observed window. All operations still share one serial queue.

The stdio entry point creates one `Sessions` instance per connection. A successful discovery replaces candidate tokens and expires bindings whose identity disappeared. Binding and internal revalidation rescan the desktop. Session IDs are random, memory-only and fresh on each explicit session bind. Closing the connection discards all tokens. Refresh discovery after `INVALID_CANDIDATE`, `STALE_CANDIDATE` or `TARGET_CHANGED`. If a target changes during a scan and its identity cannot be recovered, all tokens on that connection expire. Never choose a replacement automatically.

- `sessions.py` owns selection, tokens and the async lock. The default ten-second deadline includes queue time. Compound Designer exploration requests have a 45-second default deadline. Requests that time out return `AUTOMATION_TIMEOUT`. The caller stops waiting, and the worker requests termination of its own helper. A timeout cannot prove that a native call stopped. Late results have no path to session state.
- `worker.py` starts [one isolated helper](decisions/0006-persistent-windows-worker.md) on demand. Catalog calls start none. The child reads a sequence of strictly typed UTF-8 JSON messages. A four-byte big-endian length precedes each payload of up to 16 MiB. A generation identifies the channel and a sequence number identifies the request. An unexpected route, broken pipe, invalid frame or correlation error retires the generation. The parent never retries an uncertain dispatch.
- On Windows the launcher uses the base interpreter and the virtual environment launcher path so that the process handle, cancellation event and COM host refer to the same PID. EOF releases the cache and COM apartment on normal shutdown. Cancellation signals the helper and allows up to 2.5 seconds for cleanup. A hung child is terminated. The next call can establish a new generation.
- `automation/runtime.py` retains up to eight process-lifetime roots, a fixed set of structural controls per root, up to 128 structural conditions and reusable cache request definitions. An unavailable control or changed ancestry triggers a new lookup. Bind and status target one window. Discovery still inspects candidates. Each request verifies process lifetime, HWND, executable, flow, UIA identity and environment. During exploration the guard checks the live process, title, root and modal windows. It checks the environment again on exit. Dynamic rows, dialogs and selection stay operation-local.
- Win32 checks the input desktop, session, window class, executable path, process ID and creation time. UI Automation verifies the Designer root and process, then inspects selected tab evidence under `SubflowTabControl`. Disabled windows, owned popups and child dialogs can conservatively block binding. A unique selected tab or confirmed empty selection permits binding. Missing, contradictory or inaccessible selection evidence blocks a new binding. Session metadata reports the unique logical tab name established by the shared tab identification, independently of accessible-label decorations and scope indicators. Discovery and binding read no action rows or variable values.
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

## Canvas reading

`desktop_action_read` reads the active subflow on a bound Designer. The worker requires one selected tab, matching selection flags and selection pattern, and a unique exact, case-sensitive logical name. Status and the reader obtain that name from the unique direct, unlabelled `TextBlock` owned by the Designer process. Named scope indicators such as `FunctionLocalIndicator` are not names. The accessible tab label and scope are separate evidence; the adapter does not split on punctuation. Missing or ambiguous logical labels remain unknown. On `SELECT_SUBFLOW_FIRST`, inspect the inventory and select the intended subflow explicitly. The reader never opens a tab.

### Ranges and results

Use positive integer Designer margins, starting at one. Omitted or null bounds default to positions 1 through 25. With only `start`, the default end is 24 positions later. Supply a start with every non-null end. Equal bounds select one occurrence. Reversed bounds, an end alone, numeric strings, Boolean positions, extra fields and bounds supplied alongside a cursor are invalid.

- `requested` preserves the full inclusive interval. `processed` covers up to 25 positions on this page, clipped at a verified endpoint. It is null if the range lies beyond a known end or the canvas is confirmed empty. In both cases expect empty items, `complete: true` and `END_OF_SUBFLOW`. An unavailable canvas has no confirmed range.
- `items` contains one `position`, `ref`, nullable `name` and nullable `block` per located occurrence. Duplicate labels remain distinct. Only matching title and friendly controls from a small English vocabulary supply labels. A null name still counts as a located position. Labels prove neither the canonical action ID nor a Robin signature. Reading is independent of the catalog. No logging, enabled state, breakpoint or command capabilities are inferred.
- `complete` describes location coverage of this page. A `partial` page lists unresolved positions in `gaps`. Check those independently of `next_cursor`, which advances past the processed positions including reported gaps. Request a gap directly to revisit it. A null cursor ends this query and says nothing about unrequested actions.
- `logical_total` is nullable. The adapter checks the highest materialized margin, terminal group position, a visible viewport and no item-container successor. The last row itself may be materialized just outside the viewport. This assumes continuous margin numbering. An empty list requires no materialized rows, a non-scrollable control and a confirmed empty provider traversal on repeated observations. An inaccessible provider or zero default property alone cannot establish emptiness.
- `diagnostics` explains limitations. On `VIEW_CHANGED` discard the observation. On `CANVAS_UNAVAILABLE` inspect the active tab and window readiness before retrying.

### Structural evidence and visual changes

The native adapter scopes the action list to the confirmed tab and reads the raw `LineNumberText` gutter. Projection ordinals guide materialization only. A cached raw template exposes a localized count between the margin and the menu button. A counter can remain present on an open block. The visible toggle supplies independent state evidence.

For Region, If and On block error, `block.expanded` describes the first observation of that opener before the reader expands it. `action_count` is the observed number of interior positions, including nested delimiters in the tested Designer. A folded block gets an `end_position` only when the numbered matching closer is adjacent in the projection and its margin equals the opening margin plus the count plus one. Contradiction suppresses the evidence. A known span does not establish that its contents were read. No hierarchy is guessed for other templates.

The reader inspects the current viewport first. A fully visible range needs no scrolling. The worker can request foreground and rechecks the view before dispatch. Visual navigation requires canvas focus, no selected rows and no horizontal scroll. The worker may expand up to two verified blocks per page. It can seek earlier margins or advance in bounded steps, guided by the projected position and visible row count. Missing controls or unsupported templates can limit coverage. The reader never selects actions or uses the clipboard.

The ten-second deadline includes queuing and worker startup. The adapter resolves patterns and binds native calls before dispatch. A provider error after dispatch leads to an effect check without retrying. The worker rechecks the tab, selection, focus, visible projection and scroll. It leaves verified expansions and scrolling in place. For canvas changes, `restoration` reports `unnecessary` for a passive read, `not_restored` for navigation left in place and `unknown` when the result is uncertain. Foreground activation is separate. Inspect again after an interruption.

### Page identity and continuation

The opaque `revision` covers the binding, exact subflow, page bounds, numbered observations and scoped presentation evidence. This differs from navigation `view_revision`. An occurrence reference belongs to that page revision on this connection. It cannot authorize edits. A change to an unobserved parameter, an edit outside the observed scope or a replacement with identical evidence may escape detection.

Pass only `session_id`, `subflow` and `cursor` to continue. The connection keeps up to 64 recent opaque action cursors. Each retains the original interval and preceding page, including partial coverage. Before moving, the worker checks the last confirmed viewport, including visible margins, projection, scroll position and tab identity. It reobserves the preceding page and checks its contents, accounting for the blocks it opened. Verifying earlier positions may require scrolling backward. Newly observed positions can invalidate earlier gaps. It reuses requested margins and a logical endpoint confirmed during that same verification. A stored total alone cannot establish the endpoint. Conflicting observations invalidate the read. Older pages are not a whole-flow snapshot. On `STALE_CURSOR`, restart the range. A changed binding, expired cursor, inconsistent projection or insufficient evidence can prevent continuation.

## Designer exploration

`explore.py` owns the nine [request contracts](../README.md#find-navigate-and-copy) and a connection-local table of up to 1,024 references. Each typed worker request specifies its operation explicitly because an object definition and a diagnostic filter can have identical JSON fields. The session lock covers the compound operation once. The worker validates the bound window before invoking `automation/workspace.py`. Native objects stay inside that worker.

### Inventories and identity

`automation/panels.py` distinguishes toolbar search from the Actions library. A directed Value pattern replaces changed text. An identical visible query reads the current rows. For an identical dismissed query the adapter clears the field and allows the provider to process the change before replacing the text. The native heading, keyword, grid identity and count must agree around a single traversal. Cached text properties are read together for each result. Grid access can materialize missing rows. Coverage refers to the observed collection and its filters. It cannot establish which parameters the Designer indexes.

Variable discovery reads scoped name controls and group counters. The pin state can be unavailable until a row receives focus. Find usages rechecks the group and owner and invokes the variable context command. Diagnostic navigation requires named columns and a confirmed location. The [Errors pane](https://learn.microsoft.com/en-us/power-automate/desktop-flows/errors) is separate from Flow checker. A disabled command, an inaccessible grid and a verified empty collection have distinct outcomes. Populated diagnostic columns still require verification on Windows.

The first page observes the inventory before paging. A continuation can use the last complete search or usage snapshot for that window (up to 1 MiB of serialized data). The worker checks the query including session and filters, grid identity, count and every row of the requested page. Other pages still describe the earlier observation. A replacement or eviction can invalidate continuation. Without a snapshot, the adapter can reobserve the inventory. The connection compares the complete digest before returning a page.

A hit retains the query, native order and observed row. Navigation verifies the addressed row, reissuing the scoped native command for variable usages. It selects an already visible canvas margin directly or uses Go to line to reveal a hidden margin. The selected positions and logical tab must agree. Two indistinguishable observations cannot prove persistent identity across edits. Discard references after external edits. References expire on eviction, invalidation or disconnect.

### Selection and source text

`automation/selection.py` uses the numeric margin as the address. Projected ordinals guide realization. Selection membership is checked after dispatch, including virtualized rows. An owned Go to line dialog is recognized by process, owner, window type and title. A block toggle can be verified without a counter. Inferring a hidden span requires additional evidence. The structural reader retains its original selection guards.

The Robin reader checks focus, tab, selection, count and collapsed boundaries. A complete collapsed block can contribute hidden actions. Selecting an isolated collapsed opening can produce excess code, so an explicit range can expand it first. Ambiguous selections can return `RECURSIVE_COPY_UNCONFIRMED`. An existing selection must already be on the requested active tab. The limited lexical check in `robin.py` groups quoted strings, multiline comments and directives before comparing logical action counts. Unrecognized syntax can prevent confirmation. A matching count cannot prove operand equality. Object copy uses the subflow menu and requires one matching function envelope and rejects extra source before or after it. The verified Main command emitted `FUNCTION Main_copy GLOBAL`. The server preserves the native suffix and returns only declarations actually present in the copy. The empty Power Fx test flow also produced a Main definition. Non-Main definitions remain experimental.

`automation/clipboard.py` snapshots supported global-memory formats, checks the generation and owner, and reads stable Unicode text from the Designer process. A concurrent change prevents restoration over the newer generation. Inspect `clipboard` separately for `unused`, `restored`, `partial`, `external`, `failed` or `unknown`. Restoration covers supported data only. On cancellation, the parent signals the exploration worker to stop at a guard and allows bounded cleanup before terminating a blocked process. An interrupted worker may leave the clipboard or interface changed. Same-process interference that leaves identical evidence can go undetected.

The transport measures the UTF-8 tool result including structured and escaped text copies. Its 4 MiB application budget excludes the outer JSON-RPC framing. On `RESPONSE_TOO_LARGE`, request a smaller range or page. Full reads have no action-count page cap. A timeout or unconfirmed operation requires fresh observation before retrying.

## Panel and subflow management

`management.py` defines fifteen typed requests and contextual records. The connection resolves opaque references in `explore.py` under the existing session lifecycle. Private requests carry explicit operation names. A response digest binds the management observation to the serialized operands. The worker and parent check the result before publishing references. The first 33 tool schemas are unchanged. The extended response carries the original result fields plus panel entries and change evidence. An explicit Copy returns only a receipt. The inherited clipboard restoration field applies to temporary Robin reads.

### Trees and usages

`automation/trees.py` opens the appropriate panel through ExpandCollapse. A SelectionItem chooses All or Favorites. A Value edit replaces the existing Actions query. The provider can briefly expose an empty or incomplete tree, so the reader checks repeated root observations over a bounded settling interval and verifies the query and tab after traversal. Empty and one-character input browse the top level. Longer searches expand returned categories without filtering their descendants. A category reference restricts the read to direct children. UI element searches match names within the observed repository, separate from selector internals. Recognized English ancestor templates supply provisional Desktop and Web classifications. Custom names, empty groups and unrecognized templates can limit that evidence.

Each level uses cached properties, set sizes and ordinals. ItemContainer and VirtualizedItem can materialize omitted siblings. Missing evidence can produce partial results. A continuation checks the inventory digest without resubmitting unchanged Actions text. A changed query or view invalidates the continuation. Offscreen rows can still be enabled. Enabled state alone says nothing about licensing. The All view can leave favorite state unknown. Focus on one action exposes its Toggle control. Direct readback verifies the requested state. Removal in Favorites can detach the control, in which case the adapter requires a complete nonempty sibling set without that identity. It never toggles twice to resolve uncertainty.

Both Find usages commands reuse the native results grid, page evidence and navigation of Designer exploration. UI element writes require a scoped leaf and consistent siblings. Deletion checks for zero usages and the single-target prompt. Screen, application and dependent deletions are outside the automatic confirmation path. The empty repository was validated live. Populated tree traversal, inline rename, usage headings and deletion still need an authorized populated fixture. Identical observable replacements and edits between checks can escape detection.

### Subflows, order and tabs

`automation/functions.py` uses the navigation adapter's inventory and tab controls. The dropdown row must be selected and focused before invoking its More actions command. Creation can select a scope. Edit exposes fixed scope text on the English build. A form submission requires a matching owned dialog. The adapter verifies the resulting inventory. Delete requires zero native usages, an exact target in the confirmation and absence after submission. Main cannot be deleted or renamed.

Explicit Copy leaves a stable PAD-owned Unicode definition in the system clipboard. Paste requires its connection receipt, original Designer and matching generation and owner. A native generated name and a single addition must be observable. Clipboard history and synchronization remain unchanged. Parameter preservation and collision handling beyond the observed copy suffix need independent validation. The two existing Robin readers retain their temporary clipboard transactions.

Sort reads two pairs of Toggle states and invokes only necessary choices. A manual move can clear both pairs. Unchecked pairs leave the sort setting unknown. Selecting Original order can change the displayed order again. Do not rely on it to restore the last manual permutation. Move uses a complete dropdown inventory, checks the native command and verifies the exact permutation. It refuses known name or descending presentation without changing the user's sort settings.

The tab strip supplies visual order and active selection independently. The English context menu exposes Close other, Close all and Close all to the right. The adapter closes a single tab through its own close button. Left uses these buttons in sequence and rechecks the remaining order each time. A failure can leave a partially closed set. Closing all can leave no active tab. Use subflow selection to reopen one. The worker does not close the Designer. Large clipped tab strips, external reordering during dispatch and persistence across a restart need further native validation.

## Code map

Paths below are relative to `src/power_automate_mcp/` unless marked as tests.

The session and subflow models use portable Python dependencies. The composition root supplies the worker from the internal `automation/` package. Only the isolated worker initializes UI Automation. The MCP SDK uses pywin32 independently for Windows stdio. The generated UI Automation library supplies property, control, pattern, tree scope and scroll identifiers at runtime.

| Location                         | Responsibility                                                   | Boundary to preserve                                                 |
| -------------------------------- | ---------------------------------------------------------------- | -------------------------------------------------------------------- |
| `__main__.py`                    | Compose the process                                              | Keep installation and startup separate from query rules              |
| `console.py`                     | Define typed tools and connection-local library references       | Exclude native evidence from public results                          |
| `automation/console.py`          | Discover, activate and navigate the Windows Console              | Check context and page after transitions                             |
| `automation/environments.py`     | Read the environment panel and verify explicit switches          | Preserve the current account and guard pending work                  |
| `automation/library.py`          | Read virtualized groups and resolve targets                      | Require exact unambiguous evidence                                   |
| `automation/commands.py`         | Prepare, dispatch and reconcile effects                          | Never replay uncertain submissions                                   |
| `data/console/en-US.json`        | Match Console and dialog labels                                  | Keep localization separate from technical IDs                        |
| `tests/test_console.py`          | Simulate startup, selection, binding and command outcomes        | Never touch a real desktop                                           |
| `sessions.py`, `subflows.py`     | Own bindings, reconcile observations and verify outcomes         | Keep native objects out of domain models                             |
| `designer.py`, `environment.py`  | Map native IDs to English evidence and interpret observations    | Keep platform imports out of portable definitions                    |
| `data/designer/en-US.json`       | English Designer labels and count pattern                        | Keep UI evidence separate from action search resources               |
| `canvas.py`                      | Define structural observations and request bounds                | Keep occurrence evidence separate from action definitions            |
| `automation/reading.py`          | Plan selective reads and verify the final viewport before replay | Keep native objects out of the read policy                           |
| `automation/canvas.py`           | Scope WPF controls to the verified active tab                    | Return only numbered and filtered observations                       |
| `automation/worker.py`           | Launch `power_automate_mcp.automation.windows` in isolation      | Exchange validated data over private pipes                           |
| `automation/windows.py`          | Initialize COM and verify the Designer                           | Revalidate identity before interacting                               |
| `automation/uia.py`              | Share UIA queries and provider error codes                       | Keep COM objects on the worker thread                                |
| `automation/interaction.py`      | Bound native restoration and foreground requests                 | Revalidate the live window and respect Windows refusal               |
| `automation/navigation.py`       | Read the subflow controls and dispatch verified navigation       | Preserve focus, popup ownership and hit testing safeguards           |
| `server.py`                      | Register tools, validate requests and translate results          | Keep transport objects and SDK details out of the catalog            |
| `models.py`                      | Typed requests, results and catalog definitions                  | Reject invalid structure and broken internal references              |
| `catalog.py`                     | Load records, index terms, rank matches and resolve variants     | Query behavior stays testable without an MCP session                 |
| `data/actions/text/replace.json` | Reviewed action records                                          | Preserve canonical IDs, native signatures and ordered argument lists |
| `data/locales/en-US/text.json`   | Display labels, aliases, keywords and option names               | Translating a label must preserve the technical ID                   |
| `tests/test_catalog.py`          | Catalog behavior and request rejection                           | Include ownership, alias, condition and invalid-record cases         |
| `tests/test_stdio.py`            | Process-level client behavior                                    | Check tool discovery, calls, errors, schemas and EOF                 |
| `tests/check_archives.py`        | Distribution contents                                            | Review the wheel and source archive independently                    |
| `tests/check_install.py`         | Clean wheel installation                                         | Run the protocol tests against the installed executable              |
| `tests/test_docs.py`             | Public documentation links                                       | Check local targets and heading fragments offline                    |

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

The native Actions panel shows installed names and categories. It does not extend the reviewed catalog or authorize creation of action bodies. Designer management can edit the open draft. Console operations have separate execution and persistence effects.

## Where to change things

- **New search term** — update the appropriate language pack and demonstrate that the canonical ID and display language stay stable.
- **Incorrect condition** — inspect the action record and variant resolution together. Test omitted, explicit and contradictory inputs.
- **Changed result field** — update the model, inspect the client-visible schema and exercise an installed server.
- **New packaged file** — verify provenance and inclusion in each intended artifact. Review the distribution test.

See the [engineering guidelines](engineering.md) for code and review conventions and the [decision index](decisions/README.md) for the design rationale.
