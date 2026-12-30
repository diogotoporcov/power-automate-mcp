# Debug a desktop flow

[Bind the Designer](automation.md#from-the-console-to-an-active-subflow) and confirm permission to run the current draft. Use [execution controls](#run-an-open-designer), [step through a small example](#debug-an-open-draft) or [inspect a value](#inspect-one-variable).

See [variable management](variables.md) for configuration, pins and clearing residual values.

Flow defaults help debug a partial run. Initialize ordinary state in actions. Run from here with default values can skip earlier actions that built collections or established other state. Clear values removes current values while preserving defaults. Reset to default value remained disabled in observed Ready and paused cases even with different current and default values. The server reports a disabled command in Ready and requires an idle Designer for management.

## Run an open Designer

Use full mode and review all reachable subflows first. `desktop_flow_run` and `desktop_flow_stop` use the [published flow in the Console](automation.md#run-a-published-flow). The following calls operate on the open Designer, including unsaved changes. They never save, publish or retry a command.

| Tool                      | Example arguments                                                 | Meaning                                                                   |
| ------------------------- | ----------------------------------------------------------------- | ------------------------------------------------------------------------- |
| `desktop_designer_run`    | `{"session_id":"S","wait_ms":30000}`                              | Start once and watch for idle.                                            |
| `desktop_designer_run`    | `{"session_id":"S","start_from":{"subflow":"Main","position":3}}` | Select a current one-based margin and run from here with native defaults. |
| `desktop_designer_pause`  | `{"session_id":"S","target":"current"}`                           | Request pause. Check for `paused`.                                        |
| `desktop_designer_resume` | `{"session_id":"S","target":"current","wait_ms":0}`               | Continue an observed pause.                                               |
| `desktop_designer_stop`   | `{"session_id":"S","target":"current"}`                           | Request interruption. Partial effects can remain.                         |
| `desktop_designer_wait`   | `{"session_id":"S","until":"paused","timeout_ms":10000}`          | Observe without controlling execution.                                    |

**Current means whichever execution is active at dispatch**, including a manual run. The server cannot identify a run by a persistent ID. Do not send controls if authorization applies only to an earlier run. Avoid competing input. Recheck positions after edits. Positional starts require foreground and active Main. The Designer can scroll and select an action outside the original viewport. The server checks the logical margin, projected index, total count, visible flat rows and enabled context command. It can refuse collapsed projections, blocks or ambiguous margins. These checks do not inspect the structure of every unseen row. Position 1 still uses the positional command. Skipped producers can leave variables uninitialized or using defaults. A failed check never falls back to ordinary Run.

Check `commands` on `desktop_designer_status` for `run`, `pause`, `resume`, `stop` and `run_from_here`. An `available` result means the passive checks passed at that instant. `unavailable` indicates a known impediment. `unknown` means more evidence is needed. A missing assessment gives no assurance. A Ready Designer may have a disabled Run button. The positional command remains unknown until an actual target is checked. Status never selects a target or opens its menu. Access mode still governs which tools you can call.

Read `before` and `state` separately from `dispatched` (invocation attempted, false or unknown) and `activity_observed` (activity seen after Run or Resume). A pause or stop can remain pending after `requested`. Fast executions can escape observation. Reconcile `EFFECT_UNKNOWN` independently before any new attempt.

When present, `phase` and `reason` identify where a check failed. With `dispatched=false`, a positional request may still have changed selection or focus.

- For `STATE_CHANGED` or `START_ROLE_CONFLICT`, confirm the current execution and its state before choosing a command.
- For `POSITION_UNAVAILABLE`, check the current Main action count. For `POSITION_UNCONFIRMED` or `SELECTION_UNCONFIRMED`, inspect the intended margin and any collapsed blocks. Starting from the beginning would change the request.
- For `CONTROL_OFFSCREEN`, `CONTROL_NOT_FOUND` or `COMMAND_DISABLED`, check the relevant Designer control. A repeated request with unchanged evidence may fail again.
- `PREPARATION_EXPIRED` means the command exceeded its preparation budget before invocation. `RECEIPT_LOST`, `ACTIVITY_UNCONFIRMED` and `TRANSITION_UNCONFIRMED` require reconciliation. A status read is safe to repeat. Never repeat an uncertain execution automatically.

Run and Resume accept `wait_ms` from 0 to 60000. Zero skips the extra wait after initial confirmation. Wait accepts `until` equal to `running`, `paused` or `idle` (default) and `timeout_ms` from 1 to 60000 (default 10000). The `wait` field reports `met`, `timeout` or `unavailable`. Cancellation and timeout leave the flow alone. If no reliable sample arrives before the deadline, Wait returns `UNAVAILABLE` with `wait="timeout"`. Otherwise a timeout preserves the last reliable state. You can sample again while an outstanding read finishes under its own deadline. A wait can span different runs.

Read-only clients can use `desktop_designer_status` and its existing `view.execution_status`. Idle includes `ready`, `errors` and `runtime_error`. Ready proves neither success nor interruption. Errors may predate the command. A handled error can allow further actions. Check independent outcomes before proceeding. Selection and active tab do not identify the executing action.

## Debug an open draft

Use full mode. Replace `S` with a current binding and check the entire draft before starting. Keep the Designer in the foreground. Open Variables and select Global. For this example, Main contains five Set variable actions that assign Counter to 1, Result to A, Result to B, Counter to 2 and Result to C, in that order.

| Tool                            | Arguments                                                                                                 | What to check                                                            |
| ------------------------------- | --------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------ |
| `desktop_breakpoint_list`       | `{"session_id":"S","subflow":"Main"}`                                                                     | Check for existing breakpoints. Only continue if line 3 is free.         |
| `desktop_breakpoint_set`        | `{"session_id":"S","subflow":"Main","position":3,"enabled":true}`                                         | Confirm `changed`. An existing breakpoint gives `unchanged`.             |
| `desktop_designer_run`          | `{"session_id":"S"}`                                                                                      | Confirm dispatch and activity.                                           |
| `desktop_designer_wait`         | `{"session_id":"S","until":"paused","timeout_ms":10000}`                                                  | Require `met`.                                                           |
| `desktop_designer_debug_status` | `{"session_id":"S"}`                                                                                      | Check Paused, Main, position 3 and its breakpoint.                       |
| `desktop_variable_read`         | `{"session_id":"S","variables":[{"name":"Counter","scope":"global"},{"name":"Result","scope":"global"}]}` | Look for previews `1` and `A`.                                           |
| `desktop_designer_step`         | `{"session_id":"S","target":"current","mode":"next"}`                                                     | Recheck debug status for position 4.                                     |
| `desktop_variable_read`         | `{"session_id":"S","variables":[{"name":"Result","scope":"global"}]}`                                     | Check for `B`.                                                           |
| `desktop_designer_resume`       | `{"session_id":"S","target":"current","wait_ms":10000}`                                                   | Check the wait result and execution state.                               |
| `desktop_variable_read`         | `{"session_id":"S","variables":[{"name":"Result","scope":"global"}]}`                                     | A residual `C` alone cannot prove success.                               |
| `desktop_breakpoint_set`        | `{"session_id":"S","subflow":"Main","position":3,"enabled":false}`                                        | In Ready, recheck the position and remove only the breakpoint you added. |

### Step through a subflow

**Steps can change external systems.** Even Next can delete a file or call a service. To start from Ready, use `desktop_designer_step` with `{"session_id":"S","target":"new","mode":"next"}`. The first pause can precede the first action. Use `current` only to advance a pause with one verifiable Running marker on the active canvas. With Stepping Mode already enabled in the Designer, `{"session_id":"S","target":"current","mode":"over"}` can execute an entire marked Run subflow call. In a marked child, `{"session_id":"S","target":"current","mode":"out"}` can execute the remainder up to the caller. Out is refused in Main. The server leaves Stepping Mode unchanged. Button availability alone does not authorize dispatch.

In `desktop_designer_debug_status`, `next_enabled`, `over_enabled` and `out_enabled` describe native buttons. Use `commands.next`, `commands.over` and `commands.out` for the corresponding step checks. Next refers to a new execution in Ready and the current execution in Paused. A paused Designer can report `next_enabled=true` with `commands.next="unavailable"` and `reason="LOCATION_UNCONFIRMED"`. Check the active tab and Running marker before advancing. Resume and Stop do not require a location.

The location is a native Running marker on the active tab. Manual selection, call stack, last completed action and execution identity are separate questions. The marker can precede execution and repeat in a loop. Missing evidence yields null. The worker checks the expected execution state again immediately before invocation. The external UI can still change between this check and the native call.

The passive status can identify a Running position while leaving its breakpoint flag null. If the Designer is paused, pass `"resolve_breakpoint":true` to authorize temporary scrolling to that occurrence. The worker verifies the same marker and tries to restore the viewport. The flag stays null when the evidence is inconclusive. This option leaves execution, selection and breakpoints untouched. The tool remains full-mode only and its MCP annotation permits the optional visual interaction.

### Breakpoints on long subflows

Use the active tab in Ready. By default, `desktop_breakpoint_list` is passive. It needs complete, visible evidence and can return `INVENTORY_INCOMPLETE` on a virtualized canvas. To allow scrolling, call it with `{"session_id":"S","subflow":"Main","scan_from":1}`. The worker leaves selection alone and attempts to restore the vertical scroll position. The tool remains available only in full mode. Its MCP annotation allows for this optional UI change.

- A non-null `breakpoints` array covers the entire subflow. Only an empty complete array confirms absence throughout.
- For `partial`, keep `breakpoint_page.items` for the inclusive interval `first` through `last`. While `last < total`, continue at `scan_from = last + 1`. A page starting after 1 stays partial even at the end. Use contiguous pages on the same unchanged tab. Restart after any edit, unexpected total or conflicting observation. These are separate observations without a snapshot guarantee.
- On refusal, a missing inventory says nothing about other positions. Check the active view, expansion state and location. The scan does not expand blocks. A missing margin or an unrecognized indicator can prevent verification.

Use `desktop_breakpoint_set` with the desired boolean state and one logical position. It can navigate directly, change selection and open the Debug menu. Check `breakpoint_target` for the verified occurrence. On a virtualized view the complete inventory can be null even after a confirmed change. An unchanged result can still involve navigation. Breakpoint changes on comments and region delimiters are unsupported. The native command can appear enabled without a verifiable change. If a toggle has an uncertain effect, inspect the affected position before deciding whether to act again. Never replay the toggle automatically.

After `EFFECT_UNKNOWN`, timeout or cancellation, sample debug status, inspect breakpoints and check independent outputs before considering another command. A long action may still be running. There is no `run_ref`. A later run can occupy the same document. UI Automation checks are sequential. A manual change between the final check and a command or response can still race with the client. Leave the active tab, selection and variable controls undisturbed during a call. Wait for actual Paused before advancing or resuming.

On `runtime_error`, use `desktop_error_list` with `{"session_id":"S","subflow":"Main"}`. Check completeness, severity, position and the current source before editing. A filtered or unavailable panel cannot establish zero errors.

### Read previews

**Previews can contain private data.** Request only authorized names. The Variables panel must show the selected scope and expanded flow-variable group. Request up to 25 selectors in one scope. For a local variable, select Calculate and its Local tab and send `{"session_id":"S","variables":[{"name":"Result","scope":"local","subflow":"Calculate"}]}`. For a flow variable previously listed in this session, replace V in `{"session_id":"S","variables":[{"variable_ref":"V"}]}`. References resolve to names and owners. Renaming or recreating a variable can invalidate assumptions about its identity.

Reads can focus and scroll to requested rows. The server can reopen an expanded panel if the tab content is missing. It stops starting new items after seven seconds and marks the remainder unavailable. In Ready, Paused or runtime error, a preview may reflect a default, an earlier assignment or a residual value from another execution. Each item reports `complete:false`. Text is localized, possibly shortened by the Designer and bounded to 2,048 characters. For a list, `{"session_id":"S","variables":[{"name":"Products","scope":"global"}]}` requests only the displayed summary. There is no typed conversion, element indexing, property evaluation or file access. Unavailable includes missing or empty previews. Reads are sequential and cannot guarantee an atomic snapshot.

The reader skips protected rows and requires positive evidence that sensitivity is off. Ordinary variables may contain secrets, including copies of sensitive values. Protect both MCP result projections and client logs. `desktop_variable_list` continues to return metadata only.

## Inspect one variable

[Local policy](access-policies.md) can disable both value readers. A change to an earlier displayed preview or its sensitivity during batch confirmation can invalidate the entire result. Protected and unavailable entries carry no preview.

Use `desktop_variable_inspect` in full mode for one authorized variable or argument. Bring the Designer to the foreground, select the intended subflow and Variables scope and leave them undisturbed. The tool focuses the row, opens Edit and View, closes the viewer and cancels the editor. It can change scroll position and keyboard focus. Paused dialogs may offer editing. The tool never sets values or confirms edits. The reader can verify a paused Boolean selection without changing it. No clipboard value extraction, evaluation or file access is involved.

| Request                     | Arguments                                                                      |
| --------------------------- | ------------------------------------------------------------------------------ |
| Global                      | `{"session_id":"S","name":"Result","scope":"global"}`                          |
| Local                       | `{"session_id":"S","name":"Result","scope":"local","subflow":"Calculate"}`     |
| Reference from this session | `{"session_id":"S","variable_ref":"V"}`                                        |
| Third text list item        | `{"session_id":"S","name":"Products","scope":"global","path":[2]}`             |
| Next text list page         | `{"session_id":"S","name":"Products","scope":"global","offset":25,"limit":25}` |

Expand the appropriate group in Variables. For an argument, specify `"group":"input"` or `"group":"output"` with the name and scope. The default group is `flow`. A reference from `desktop_variable_list` already identifies the group, scope and owner. Use it alone in the same session. The viewer shows the current field. A value that matches a default does not prove an assignment.

Use up to eight literal path segments. A string selects an exact property and an integer selects a zero-based item. The key `"0"` differs from index `0`. Dots and brackets inside strings are literal. For files and folders, copy the leading dot from the returned keys. The reader never opens the file or enumerates the folder.

| Request             | Arguments                                                                        |
| ------------------- | -------------------------------------------------------------------------------- |
| Input               | `{"session_id":"S","name":"Orders","scope":"global","group":"input"}`            |
| Output by reference | `{"session_id":"S","variable_ref":"V","operation":"info"}`                       |
| Nested property     | `{"session_id":"S","name":"Customer","scope":"global","path":["Orders",0,"Id"]}` |
| File name           | `{"session_id":"S","name":"Document","scope":"global","path":[".Name"]}`         |

### Page through items and keys

Use `head`, `tail` or `page` to request five items by default or up to 25 per call. For a custom object, file or folder, the page contains keys only. Use a returned key as a literal path segment to request its value.

| Request                         | Arguments                                                                                            |
| ------------------------------- | ---------------------------------------------------------------------------------------------------- |
| First five list items           | `{"session_id":"S","variable_ref":"V","operation":"head"}`                                           |
| Ten keys starting at index 25   | `{"session_id":"S","name":"Customer","scope":"global","operation":"page","offset":25,"limit":10}`    |
| Last two items in a nested list | `{"session_id":"S","name":"Customer","scope":"global","path":["Tags"],"operation":"tail","limit":2}` |

When `has_more` is true, use `next_offset` with `page` to continue. An item longer than 2,048 characters retains its first 2,048 characters. The server sets `truncated` and lists the original zero-based indexes in `clipped`. Other items keep their positions. A normal page boundary alone does not indicate truncation.

### Inspect a table

Start with metadata. For a table with 10,000 records, the default tail starts at 9995 and ends at 9999. Each request below uses a reference to the table, except the last one.

| Request                    | Arguments                                                                                          |
| -------------------------- | -------------------------------------------------------------------------------------------------- |
| Counts and ordered headers | `{"session_id":"S","variable_ref":"V","operation":"info"}`                                         |
| First five rows            | `{"session_id":"S","variable_ref":"V","operation":"head","columns":["Id","Price"]}`                |
| Last five rows             | `{"session_id":"S","variable_ref":"V","operation":"tail","columns":[0,2]}`                         |
| Ten rows starting at 500   | `{"session_id":"S","variable_ref":"V","operation":"page","offset":500,"limit":10}`                 |
| One row                    | `{"session_id":"S","variable_ref":"V","operation":"row","row":8542,"columns":["Product","Price"]}` |
| One cell                   | `{"session_id":"S","variable_ref":"V","operation":"cell","row":8542,"column":"Price"}`             |
| Standalone DataRow field   | `{"session_id":"S","name":"CurrentRow","scope":"global","operation":"cell","column":2}`            |

Tables and standalone rows default to metadata. The first 128 headers are available, each up to 256 characters. Select up to 16 columns in the required order. Specify a subset for wider tables. Use positions for duplicate headers and for tables with incomplete metadata. A positional request can reach beyond the first 128 headers if the viewer exposes the requested header and cell. Names are exact and must be unique. A numeric string selects a header. Repeated selections, including a name and index for the same field, are refused.

`rows` contains arrays of display strings in `columns` order. A cell returns a single one-element row. Empty display text can represent an empty value or a database null. The viewer can shorten multiline values. No internal type, precision or source table identity is implied. A standalone DataRow has one logical row at offset zero.

Head, tail and page return up to five rows by default and at most 25. Add the row's position in the response to `offset` to recover its index. For pages with `has_more:true`, pass `next_offset` as the next page's offset. A page ending before the last record can still have `truncated:false`. The server marks shortened results and lists clipped cells as [row index, column index] pairs in `clipped`. Each preview is limited to 2,048 characters. Byte limits can shorten a page at a row boundary. Reduce the projection on `width` or `budget`. Separate requests can observe changes.

### Inspection receipt

This paused viewer exposes two lines.

```json
{
  "status": "observed",
  "variable": { "name": "Result", "scope": "global", "subflow": null },
  "execution_status": "paused",
  "active_subflow": "Main",
  "content": { "type": "text", "value": "first\nsecond", "complete": true }
}
```

- `text` preserves the viewer's nonempty text verbatim up to 65,536 Unicode code points. Both native readings must agree. `boolean` returns a JSON Boolean. Completeness applies to the viewer representation. Execution success, initial assignment and freshness remain unknown.
- `number` and `datetime` retain native display strings up to 256 characters with `complete:false`. The format can depend on culture. Internal precision and time zone remain unknown.
- `list` returns `total`, zero-based `offset` and ordered display strings for text, numeric and Boolean lists. Request one index or use head, tail or page. Use `next_offset` to continue. The `clipped` array identifies shortened items.
- Custom objects, files and folders expose up to 25 keys per page. Lookup searches at most 128 keys per level. Use an index to navigate a list of custom objects, mixed values or nested lists. For example, `{"session_id":"S","name":"Matrix","scope":"global","path":[1,0]}` selects the first item of the second list. Use `"path":[1],"operation":"head"` to page through that inner list. Mixed and compound lists expose counts and targeted paths. Their summaries do not establish the original data types. The server follows **More** only for a requested path. Unsupported representations and missing evidence return `UNAVAILABLE`. Binary results contain metadata only.
- `protected` and all refusals have null content. An [empty string](compatibility.md#blank-and-empty-values) can look identical to a variable before assignment. Values in Ready or after Stop can be residual.

Inspection has a 35-second native reading budget. The compact UTF-8 result is bounded to 512 KiB and the two MCP projections together to 2 MiB. The server checks the selected variable and sensitivity repeatedly. Ordinary variables can still hold secrets. After `UI_UNCONFIRMED`, cancellation or a lost connection, check for an open menu or dialog before continuing. A terminated worker cannot finish cleanup. Never retry blindly.

## When evidence is missing

`COMMAND_DISABLED` alone cannot establish a clean draft. Recheck the active subflow and Errors panel. Inspect the [diagnostic list](tools.md#desktop_error_list) with the same filters across pages. Resolve missing coverage before drawing conclusions.

A shortened preview (`complete=false`) may still carry useful text. Empty text has zero characters. Blank is a separate PAD value. An empty display alone cannot distinguish them or prove assignment. See [tested comparisons](compatibility.md#blank-and-empty-values). Respect `protected` even when another view could expose the value.

Breakpoint inventory and variable inspection can be unavailable intermittently. Verify Ready for breakpoints, the visible rows, the variable scope and any open dialogs. Check the actual state in the Designer if evidence remains incomplete.
