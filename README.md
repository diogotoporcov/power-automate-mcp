# Power Automate MCP

[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB?style=flat&logo=python&logoColor=white)](#getting-started)
[![Platform Windows](https://img.shields.io/badge/Platform-Windows-0078D4?style=flat)](#compatibility)
[![MCP stdio](https://img.shields.io/badge/MCP-stdio-333333?style=flat&logo=modelcontextprotocol&logoColor=white)](#configure-your-mcp-client)
[![Development Preview](https://img.shields.io/badge/Status-Development_Preview-B45309?style=flat)](#compatibility)
[![Ruff](https://img.shields.io/badge/Lint-Ruff-5B21B6?style=flat&logo=ruff&logoColor=white)](CONTRIBUTING.md#check-your-change)
[![mypy strict](https://img.shields.io/badge/mypy-strict-166534?style=flat)](CONTRIBUTING.md#check-your-change)
[![GPLv3 only](https://img.shields.io/badge/License-GPLv3_only-245B91?style=flat)](LICENSE)

Connect an MCP-compatible AI assistant to Microsoft Power Automate through a local Model Context Protocol (MCP) server. The current focus is **Power Automate for desktop**.

Ask your assistant how to configure an action or which subflow is open in a Designer window you choose. You can switch subflows without changing flow content.

## Key features

- **Start in the Console.** Open the installed app, browse flows and templates, and open an exact flow for editing. No window handle is required.
- **Manage automations.** Create, rename or copy a flow, save a new template or request Run and Stop for an authorized target. These operations can change persistent data or trigger external effects.

- **Look up actions offline.** Search by name, alias or native identifier without opening Power Automate.
- **Generate Robin offline.** [Serialize structured actions](docs/serialization.md) and review missing dependencies before editing a draft.
- **Compare action variants.** See how a setting changes the available parameters and the native serialization signature.
- **Inspect a Designer.** Find open windows by flow name, check the active subflow and bind to a specific window. Review the detected build, interface language and any unresolved environment details.
- **Read numbered actions.** Inspect a range in the active subflow and see which positions could be verified, including block boundaries when available.
- **Edit draft actions.** [Insert Robin, copy, paste, delete, replace, duplicate or move actions](#edit-draft-actions) in an authorized Designer.
- **Navigate subflows.** Find subflows even when their tabs are closed. Switch to an open tab or open an existing subflow by name.

The offline catalog covers 106 actions across Text, Variables, System, File, Folder, Compression, HTTP, Message boxes, Clipboard, Date time, Windows services, XML and Flow control. Try the [tested programs](docs/serialization.md#cross-category-programs) for files, archives, multipart requests and XML. See [structured authoring](docs/serialization.md#additional-actions) for selectors, in-place edits and control structures. Replace text supports literal and regular expression variants.

## Getting started

Open PowerShell in a working directory with access to a compatible wheel on your package index. For an unpublished preview, substitute the local wheel path for the package name. Building from a [source checkout](CONTRIBUTING.md#set-up-a-checkout) requires the native toolchain. Use **Python 3.12 or later** and choose either pip or uv. The examples use Python 3.12 on Windows.

**Using pip**

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install power-automate-mcp
```

<details>
<summary>Using uv instead</summary>

```powershell
uv venv --python 3.12 .venv
uv pip install --python .\.venv\Scripts\python.exe power-automate-mcp
```

</details>

Both methods install `pywin32` and `comtypes` automatically on Windows. You can run the server without activating the virtual environment.

## Commands and operational modes

With the installation environment on your PATH, use the commands below. You can also replace `power-automate-mcp` with `python -m power_automate_mcp` from the same environment. Without arguments the process waits for MCP messages on stdin. Only protocol messages go to stdout.

```powershell
power-automate-mcp
power-automate-mcp --help
power-automate-mcp --version
power-automate-mcp doctor
power-automate-mcp doctor --json
power-automate-mcp --mode full
power-automate-mcp --mode read-only
power-automate-mcp --mode offline
power-automate-mcp --mode offline doctor --json
```

| Mode             | Tools advertised and accepted                                                                                                                                |
| ---------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `full` (default) | All 83 tools, including draft edits, persistent changes and flow execution.                                                                                  |
| `read-only`      | The six local tools plus `desktop_session_discover`, `desktop_session_bind` and `desktop_designer_status`.                                                   |
| `offline`        | `desktop_action_search`, `desktop_action_describe`, `desktop_action_serialize`, `desktop_regex_validate`, `desktop_regex_match` and `desktop_regex_replace`. |

Choose offline for local work without PAD. Read-only can observe open Designers, return sensitive names and maintain connection-local references. It excludes the entire Console and even readers that might expand a dropdown, restore a window, select actions, scroll, use Copy or change a filter. Open the intended Designer yourself before using discovery. A hidden or unknown tool returns the same invalid-parameters error.

Set `POWER_AUTOMATE_MCP_MODE` to the same lowercase values as `--mode`. Different values from multiple sources are an error. Restart after changing settings. The legacy `POWER_AUTOMATE_MCP_DESKTOP=disabled` keeps the selected tool list but prevents live access even with `--mode full`. Leaving that variable unset or using `enabled` respects the mode. `POWER_AUTOMATE_MCP_LOCALE` accepts a language such as `en` or a tag such as `pt-BR`. It selects preferred resources without changing or identifying the actual Designer language.

### Check an installation

Run `doctor` outside the MCP client. It reads local package and platform information and runs a small isolated regex match. The wheel includes the engine. Consumers need no .NET SDK or shared .NET runtime. On Windows the desktop checks read registration, process names, input desktop availability and the UI Automation type library. They never start PAD or inspect flows. A readable type library does not establish a live UIA session. The Store package version can differ from the Designer file version.

Example excerpt from a Windows installation

```text
[PASS] Action catalog             106 definitions
[PASS] Robin policies             216 signatures, 216 policies, 0 descriptive only
[PASS] Server startup             Imports and 83 tool schemas ready
[PASS] Native regex engine        Isolated match passed
[PASS] UI Automation              Type library readable, session untested
```

`doctor --json` emits one object with integer `format_version` (1), effective `mode`, overall `status` and a `checks` array. Each entry has string fields `name`, `status`, `detail` and a nullable string `remedy`. Use status values for automation. Details and order can change.

| Exit | Meaning and recovery                                                                                                                                                                                                 |
| ---- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 0    | `healthy` or `warning`. A closed installation is usable. Optional warnings and inconclusive checks merit review before live use.                                                                                     |
| 1    | `failed`. Correct a failed requirement and run doctor again. Missing metadata, dependencies, catalog data or functional regex support affect every mode. Reinstall the matching wheel and check system ICU on Linux. |
| 2    | Invalid arguments or configuration. Read stderr, remove conflicting options or correct the setting. No diagnostic document is produced.                                                                              |

Checks use `pass`, `info`, `disabled`, `not_applicable`, `warning`, `inconclusive` or `fail`. A failure takes precedence. When desktop access is enabled, use Windows x64 with an accessible interactive desktop and PAD installed. If PAD is not found, check Store registration or the machine installation. An inaccessible registration or a process without installation evidence is inconclusive. Offline and legacy-disabled configurations skip live prerequisites. On glibc Linux x64 select offline.

The installation check reads the direct requirements from installed metadata and applies their environment markers and version constraints. It also imports the server and builds the selected tool schemas without starting stdio or creating a desktop worker. If a module imports but the wrong SDK version or a missing API prevents startup, reinstall the wheel with its dependencies in a clean environment.

| Component                                                          | When required                                                                                                                                                     |
| ------------------------------------------------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Catalog, English action labels and canonical English Designer pack | All modes, including desktop-disabled installations. A descriptive variant can lack an emission policy. It remains searchable but cannot be serialized.           |
| Additional Designer languages                                      | Optional to install. A malformed installed pack breaks shared desktop discovery, so it fails checks with desktop access enabled and produces a warning otherwise. |
| English Console pack and validity of other installed Console packs | Full mode with desktop access enabled. Other modes report a warning for invalid Console data or a missing English Console pack.                                   |
| Windows automation libraries                                       | Only with matching platform markers and desktop access enabled.                                                                                                   |

A successful startup probe covers imports and schema construction. Check the individual results too. A server can start with missing native regex support or unusable desktop resources and still be unable to perform those operations.

## Configure your MCP client

Add a local **stdio** server in your client's settings. Run this PowerShell command to get the full executable path.

```powershell
(Resolve-Path .\.venv\Scripts\power-automate-mcp.exe).Path
```

For clients that use an `mcpServers` configuration, replace the example path below with your own. Double each backslash in JSON.

```jsonc
{
  "mcpServers": {
    "power-automate": {
      "command": "C:\\Projects\\power-automate-mcp\\.venv\\Scripts\\power-automate-mcp.exe",
      "args": []
    }
  }
}
```

If your client uses a form, paste the path as printed by PowerShell and leave arguments empty. The client starts the server and communicates over standard input and output.

To select a mode explicitly, choose one entry below and use your installed command path. Register only the entry you intend to authorize.

```jsonc
{
  "mcpServers": {
    "local": { "command": "power-automate-mcp", "args": ["--mode", "offline"] },
    "observe": { "command": "power-automate-mcp", "args": ["--mode", "read-only"] },
    "desktop": { "command": "power-automate-mcp", "args": ["--mode", "full"] }
  }
}
```

## Usage examples

Ask your assistant for help configuring **Replace text** using the offline catalog.

> My phone numbers look like (11) 91234-5678. How can I keep just the digits in Power Automate Desktop?

> I need to replace each sequence of digits in a string with a single asterisk. Which action and settings should I use?

With an account already configured on an unlocked Windows desktop, try a Console request.

> Open Power Automate, find Order Processing, open it for editing and tell me which subflow is active.

With your flow open in the Windows Designer, try these requests.

> Connect to my Order Processing flow. Which subflows exist, including the ones that aren't open?

> Open the Validate Customer subflow.

> Switch back to Main.

> Which actions are on lines 6 through 10 in Main? Tell me if any positions could not be read.

> What does the Designer show about the block starting on line 4?

## Offline .NET regex

A compatible wheel includes the .NET 10 Native AOT engine for testing patterns before editing a flow. See the [regex guide](docs/regex.md) for JSON examples, limits and measured behavior of Ignore case, inline switches and replacement escapes. Only `desktop_regex_replace` accepts `activate_escape_sequences`. Leave it off for literal paths. Turn it on to interpret PAD escapes such as `\n` before expanding group references.

## Available tools

| Tool                           | What it does                                                                              | Requires                          |
| ------------------------------ | ----------------------------------------------------------------------------------------- | --------------------------------- |
| `desktop_action_search`        | Finds catalog entries and returns stable action IDs.                                      | Packaged catalog                  |
| `desktop_action_describe`      | Shows parameters, outputs and variants for the supplied settings.                         | Packaged catalog                  |
| `desktop_action_serialize`     | Generate a classic Robin fragment from one action or a batch.                             | Packaged catalog                  |
| `desktop_regex_validate`       | Check .NET syntax and list capture groups.                                                | Packaged native library           |
| `desktop_regex_match`          | Inspect matches, UTF-16 offsets and repeated captures.                                    | Packaged native library           |
| `desktop_regex_replace`        | Preview bounded native substitutions with optional PAD escapes.                           | Packaged native library           |
| `desktop_console_open`         | Starts or reuses the app and returns a Console ID, current page and observed environment. | Interactive Windows desktop       |
| `desktop_console_navigate`     | Selects and checks Home, Flows or Templates.                                              | Console ID                        |
| `desktop_console_refresh`      | Requests a library refresh and checks for completion.                                     | Console ID                        |
| `desktop_environment_current`  | Reads the active environment label.                                                       | Console ID                        |
| `desktop_environment_list`     | Searches the environment panel and reports coverage and active rows.                      | Console ID                        |
| `desktop_environment_select`   | Switches to a verified environment and returns the applicable Console ID.                 | Console ID and exact destination  |
| `desktop_flow_list`            | Searches own or shared flows by name and reports observed status.                         | Console ID                        |
| `desktop_flow_edit`            | Opens or reuses the matching Designer and returns a session ID.                           | Console ID and exact target       |
| `desktop_flow_create`          | Starts a blank flow or uses a selectable template.                                        | Console ID and new name           |
| `desktop_flow_rename`          | Renames a flow after checking for collisions.                                             | Console ID and exact target       |
| `desktop_flow_copy`            | Requests a separate copy and checks the observed name and source.                         | Console ID and exact target       |
| `desktop_flow_run`             | Starts an authorized flow or reports an input prompt.                                     | Console ID and exact target       |
| `desktop_flow_stop`            | Requests Stop for a verified execution.                                                   | Console ID and exact target       |
| `desktop_template_list`        | Searches the template library by name and ownership.                                      | Console ID                        |
| `desktop_template_create`      | Saves a new template from a blank automation or an exact source flow.                     | Console ID and new name           |
| `desktop_session_discover`     | Lists open Designers, optionally filtered by flow name, and returns candidate IDs.        | Interactive Windows desktop       |
| `desktop_session_bind`         | Rechecks a selected candidate and returns a session ID and environment details.           | Windows and a discovered Designer |
| `desktop_subflow_list`         | Lists available subflows, open tabs and the active selection.                             | Bound Windows Designer            |
| `desktop_subflow_select`       | Opens or switches to an existing subflow by exact name.                                   | Bound Windows Designer            |
| `desktop_action_read`          | Reads a page of numbered actions and reports structural evidence and gaps.                | Bound Windows Designer            |
| `desktop_designer_status`      | Reads available state from a bound Designer without changing its view.                    | Bound Windows Designer            |
| `desktop_designer_update_view` | Applies supported partial Designer view changes and reports uncertain effects.            | Bound Windows Designer            |

### Run an open Designer

Use full mode and review all reachable subflows first. `desktop_flow_run` and `desktop_flow_stop` use the Console. The following calls operate on the open Designer, including unsaved changes. They never save, publish or retry a command.

| Tool                      | Example arguments                                                 | Meaning                                                                   |
| ------------------------- | ----------------------------------------------------------------- | ------------------------------------------------------------------------- |
| `desktop_designer_run`    | `{"session_id":"S","wait_ms":30000}`                              | Start once and watch for idle.                                            |
| `desktop_designer_run`    | `{"session_id":"S","start_from":{"subflow":"Main","position":3}}` | Select a current one-based margin and run from here with native defaults. |
| `desktop_designer_pause`  | `{"session_id":"S","target":"current"}`                           | Request pause. Check for `paused`.                                        |
| `desktop_designer_resume` | `{"session_id":"S","target":"current","wait_ms":0}`               | Continue an observed pause.                                               |
| `desktop_designer_stop`   | `{"session_id":"S","target":"current"}`                           | Request interruption. Partial effects can remain.                         |
| `desktop_designer_wait`   | `{"session_id":"S","until":"paused","timeout_ms":10000}`          | Observe without controlling execution.                                    |

**Current means whichever execution is active at dispatch**, including a manual run. No durable run ID was verified. Do not send controls if authorization applies only to an earlier run. Avoid competing input. Recheck positions after edits. Positional starts require foreground, active Main, a fully materialized flat canvas and a verified enabled action. Skipped producers can leave variables uninitialized or using defaults. A failed check never falls back to ordinary Run.

Read `before` and `state` separately from `dispatched` (invocation attempted, false or unknown) and `activity_observed` (activity seen after Run or Resume). A pause or stop can remain pending after `requested`. Fast executions can escape observation. Reconcile `EFFECT_UNKNOWN` independently before any new attempt.

Run and Resume accept `wait_ms` from 0 to 60000. Zero skips the extra wait after initial confirmation. Wait accepts `until` equal to `running`, `paused` or `idle` (default) and `timeout_ms` from 1 to 60000 (default 10000). The `wait` field reports `met`, `timeout` or `unavailable`. Cancellation and timeout leave the flow alone. If no reliable sample arrives before the deadline, Wait returns `UNAVAILABLE` with `wait="timeout"`. Otherwise a timeout preserves the last reliable state. You can sample again while an outstanding read finishes under its own deadline. A wait can span different runs.

Read-only clients can use `desktop_designer_status` and its existing `view.execution_status`. Idle includes `ready`, `errors` and `runtime_error`. Ready proves neither success nor interruption. Errors may predate the command. A handled error can allow further actions. Check independent outcomes before proceeding. Selection and active tab do not identify the executing action.

### Debug an open draft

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

**Steps can change external systems.** Even Next can delete a file or call a service. To start from Ready, use `desktop_designer_step` with `{"session_id":"S","target":"new","mode":"next"}`. The first pause can precede the first action. Use `current` only to advance a pause with one verifiable Running marker on the visible canvas. With Stepping Mode already enabled in the Designer, `{"session_id":"S","target":"current","mode":"over"}` can execute an entire marked Run subflow call. In a marked child, `{"session_id":"S","target":"current","mode":"out"}` can execute the remainder up to the caller. Out is refused in Main. The server leaves Stepping Mode unchanged. Button availability alone does not authorize dispatch.

The location is a native Running marker on the active tab. Manual selection, call stack, last completed action and execution identity are separate questions. The marker can precede execution and repeat in a loop. Missing evidence yields null. Breakpoint operations require Ready and a fully visible, recognizable canvas of up to 100 actions. Changes require a verified action and can move selection. An unavailable inventory leaves presence unknown.

After `EFFECT_UNKNOWN`, timeout or cancellation, sample debug status, inspect breakpoints and check independent outputs before considering another command. A long action may still be running. There is no `run_ref`. A later run can occupy the same document. UI Automation checks are sequential. A manual change between the final check and a command or response can still race with the client. Leave the active tab, selection and variable controls undisturbed during a call. Wait for actual Paused before advancing or resuming. On `runtime_error`, use `desktop_error_list` with `{"session_id":"S","subflow":"Main"}`. Check completeness, severity, position and the current source before editing. A filtered or unavailable panel cannot establish zero errors.

**Previews can contain private data.** Request only authorized names. The Variables panel must show the selected scope and expanded flow-variable group. Request up to 25 selectors in one scope. For a local variable, select Calculate and its Local tab and send `{"session_id":"S","variables":[{"name":"Result","scope":"local","subflow":"Calculate"}]}`. For a flow variable previously listed in this session, replace V in `{"session_id":"S","variables":[{"variable_ref":"V"}]}`. References resolve to names and owners. Renaming or recreating a variable can invalidate assumptions about its identity.

Reads can focus and scroll to requested rows. The server can reopen an expanded panel if the tab content is missing. It stops starting new items after seven seconds and marks the remainder unavailable. In Ready, Paused or runtime error, a preview may reflect a default, an earlier assignment or a residual value from another execution. Each item reports `complete:false`. Text is localized, possibly shortened by the Designer and bounded to 2,048 characters. For a list, `{"session_id":"S","variables":[{"name":"Products","scope":"global"}]}` requests only the displayed summary. There is no typed conversion, element indexing, property evaluation or file access. Unavailable includes missing or empty previews. Reads are sequential and cannot guarantee an atomic snapshot.

The reader skips protected rows and requires positive evidence that sensitivity is off. Ordinary variables may contain secrets, including copies of sensitive values. Protect both MCP result projections and client logs. `desktop_variable_list` continues to return metadata only.

### Inspect one variable

Use `desktop_variable_inspect` in full mode for one authorized flow variable. Bring the Designer to the foreground, select the intended subflow and Variables scope and leave them undisturbed. The tool focuses the row, opens Edit and View, closes the viewer and cancels the editor. It can change scroll position and keyboard focus. Paused dialogs may offer editing. The tool never sets values or confirms edits. Paused Boolean inspection is unavailable when the viewer exposes a combo box. No clipboard value extraction, evaluation or file access is involved.

| Request                     | Arguments                                                                      |
| --------------------------- | ------------------------------------------------------------------------------ |
| Global                      | `{"session_id":"S","name":"Result","scope":"global"}`                          |
| Local                       | `{"session_id":"S","name":"Result","scope":"local","subflow":"Calculate"}`     |
| Reference from this session | `{"session_id":"S","variable_ref":"V"}`                                        |
| Third text list item        | `{"session_id":"S","name":"Products","scope":"global","path":[2]}`             |
| Next text list page         | `{"session_id":"S","name":"Products","scope":"global","offset":25,"limit":25}` |

An example of a successful read during a pause follows.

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
- `list` returns `total`, zero-based `offset` and ordered `items` for a list identified as text. Each cell is display text up to 2,048 characters. Even the last page has `complete:false`. Use one integer in `path` or request 1–25 items (default 25). Advance by the number returned until reaching the total. Separate calls can observe different collections. No snapshot or cursor is retained.
- `protected` and all refusals have null content. An [empty string](docs/compatibility.md#blank-and-empty-values) can look identical to a variable before assignment. Expect `UNAVAILABLE` for missing evidence, unsupported types or exceeded limits. Input/output arguments, nested paths, objects, tables and binary data are outside this contract.

Each call has a seven-second native reading budget within the normal worker timeout. Oversized values are refused without a partial result. The bounded shape keeps the compact UTF-8 result below 512 KiB and both escaped MCP projections together below 2 MiB. The server checks the selected variable and sensitivity repeatedly. Ordinary variables can still hold secrets. After `UI_UNCONFIRMED`, cancellation or a lost connection, check for an open menu or dialog before continuing. A terminated worker cannot finish cleanup. Never retry blindly.

### Save and close a Designer

Use full mode and one verified session. With [version control](https://learn.microsoft.com/en-us/power-automate/desktop-flows/version-control), a saved draft can still be unpublished. Saving makes edits persistent. Publishing releases an official version and is outside these tools.

| Tool                               | Effect                                                                                                                                   |
| ---------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------- |
| `desktop_designer_save`            | Save the current draft. A verified clean document returns `already_saved` without a save command.                                        |
| `desktop_designer_save_as`         | Create a new personal flow including local edits. Call `desktop_console_open` on the same connection first. Supply an exact unused name. |
| `desktop_designer_discard_changes` | Remove local edits and reload the last saved content in the open Designer. Obtain explicit authorization first.                          |
| `desktop_designer_close`           | Close the window. The default `refuse` protects edits. Choose `save` or `discard` only with permission.                                  |

These independent MCP `tools/call` parameter objects use `S` for the session returned by Edit or Bind. Substitute a fresh token as needed. Review each operation separately.

```jsonl
{"name":"desktop_designer_status","arguments":{"session_id":"S"}}
{"name":"desktop_designer_save","arguments":{"session_id":"S"}}
{"name":"desktop_designer_save_as","arguments":{"session_id":"S","name":"Invoice review copy"}}
{"name":"desktop_designer_discard_changes","arguments":{"session_id":"S"}}
{"name":"desktop_designer_close","arguments":{"session_id":"S","on_unsaved":"refuse"}}
```

Status remains passive in read-only and full modes. Look for `"persistence":{"save_state":"modified","has_unsaved_changes":true}`. Hidden or inconclusive version history normally returns `unknown` and `null`. A progress marker can establish `saving`. The full-mode operations can open version history and leave it visible. An unsupported or incomplete state can prevent saving or closing.

A protected close with edits returns `{"status":"UNSAVED_CHANGES","dispatched":false,"session_id":null,"completed_before_close":null}`. A successful save and close can return `{"status":"closed","dispatched":true,"session_id":null,"completed_before_close":"saved"}`. Check the completed step even after a failed close. Dispatch refers to the document command, excluding panel navigation.

After a submitted close, discard or Save as, rediscover and bind again before using the original document. Refresh dependent references. Save as returns `created` after a native receipt and Console checks. A non-null `session_id` belongs to the verified destination. A null token leaves its Designer unbound. `SAVED_UNLISTED` means the receipt was observed and library verification remains incomplete. Verify both names and contents independently. For `EFFECT_UNKNOWN`, cancellation or a lost reply, inspect the windows, status and Console list before deciding what to do. Never automatically repeat the command.

### Inspect or change the Designer view

For a bound Designer, `desktop_designer_status` accepts `{"session_id":"S"}` and returns
observed view information. Unknown values are `null`; the bottom panel is not yet established by
this implementation. The English status-bar action count was observed to follow the active subflow
and include actions inside a collapsed block. `desktop_designer_update_view` accepts partial changes such as
`{"session_id":"S","panels":{"actions":false}}` or
`{"session_id":"S","panels":{"sidebar":"variables"}}`. It supports selecting a subflow,
opening or closing Actions, and opening or closing the Variables, UI elements or Images sidebar.
Changes to the bottom panel are currently refused. Check `applied`, `refused` and `unknown` before
continuing; effects are not atomic. Errors and Find results were disabled in the investigated
Designer and are not bypassed.

### Choose an environment

Call `desktop_environment_current` with `{"console_id":"C"}` and check `environment`. The observed Console exposes a display name. The server cannot infer a native ID or environment type from that name.

- Call `desktop_environment_list` with `{"console_id":"C","query":"Lab","limit":10}`. The query is optional. Read `environments`, `complete` and `next_cursor`. Repeat the query with `cursor` for the next page. A partial inventory or duplicate name can leave `active` and `environment_ref` null. The tool may focus the Console. Check `restored` for recovery of the panel and search text.
- For an explicitly requested switch, call `desktop_environment_select` with `{"console_id":"C","environment_ref":"E"}` or `{"console_id":"C","name":"Lab"}`. A unique match to the current environment returns `changed=false`.
- After a change, use the returned `console_id` and repeat searches. Designers can stay open in their original environments. Sessions with an observed Designer environment are rechecked on use. Rediscover other windows. The server never closes Designers or accepts a consequential dialog. After a timeout or unconfirmed switch, reopen the Console and check the current environment before taking further action.

A visible subscription requirement returns `PREMIUM_REQUIRED`. Native permission failures return `ACCESS_DENIED`. A disabled control returns `COMMAND_DISABLED` and an unavailable feature returns `UNAVAILABLE`. See [environment selection](docs/architecture.md#environment-selection) for the observed controls and limitations.

### From the Console to an active subflow

Use the same connection for all four calls. Replace the example tokens with the returned values.

1. Call `desktop_console_open` with `{}`. Check the observed environment before continuing. Sign in manually if required.
2. Call `desktop_flow_list` with `{"console_id":"C","query":"Order Processing"}`. Check the group, coverage and exact name.
3. Call `desktop_flow_edit` with `{"console_id":"C","flow_ref":"F"}`. An exact, unique `name` can replace `flow_ref`. The tool navigates to Flows itself.
4. Call `desktop_subflow_list` with `{"session_id":"S"}` and read `current`. A null value needs further inspection.

Listings change the visible page, group, search and scroll position. Use `group` set to `mine` (default) or `shared`. Repeat the group for flow commands. Continue with `next_cursor` as `cursor`, repeating the group and query. A missing cursor can still mean partial coverage. On `complete=false`, narrow the query. List again after refresh, context changes or persistent operations.

The Store build was tested from a closed Console through Edit, session binding and subflow selection. Opening a closed Designer can take longer than ten seconds. Repeated Edit requests can reuse the same session after revalidation.

Creation and Rename names must contain a non-whitespace character and fit within 100 characters. For a blank flow, use `desktop_flow_create` with `{"console_id":"C","source":"blank","name":"Example","mode":"sequence","power_fx":false}`. For an available published template, use `{"console_id":"C","source":"template","template_ref":"T","name":"Example"}`. A Designer session confirms readiness for authoring. Check `listed`, `saved` and `published` separately. Null means unknown. The server never requests publication. On the tested Store client, a new unsaved flow appeared in the list while open and disappeared after closing. Save the draft in the Designer to retain it.

Use `new_name` for Rename and optionally for Copy. Rename can create a new draft version when PAD requests confirmation of that exact change. Check the actual copy name and `requested_name_matched`. For `desktop_template_create`, supply the new template `name` and either `source="blank"` or `source="flow"` with a `flow_ref` or `flow_name`. This authorizes saving a new template. Check `saved` separately from `listed`. An unpublished template can appear in My templates and remain unavailable in the creation picker. Save as can switch the same Designer window to the new template. Rediscover the window after saving. If the only evidence is a library entry, the result is `EFFECT_UNKNOWN`. Verify the draft before trying again.

**Run and Stop have real effects.** Use only authorized targets. Run can be available during editing. Check native availability through the command result. Run returns after observed startup or an input prompt. It supplies no inputs and reports no final success. Check status with a filtered listing. Stop requires evidence of the same execution. The tested drafts had disabled Console Run and Copy controls. A local Designer run left the Console in editing state with Stop disabled. Console commands never switch to Designer execution controls. No Console execution identifier was verified on this installation. A running row without one returns `UNKNOWN_STATE`. Do not rely on Stop until this has been verified on an authorized test flow. Inspect the application before retrying any command with an uncertain outcome, including a timeout or lost response. See [Console behavior and limitations](docs/architecture.md#console-lifecycle).

<details>
<summary>Example arguments for action search and description</summary>

Call `desktop_action_search` with an alias.

```json
{ "query": "substitute", "limit": 10 }
```

Pass the returned ID to `desktop_action_describe`. Omitting the selector keeps both variants visible.

```json
{ "action": "text.replace" }
```

Compare a literal search using ordinal comparison with a regular expression search.

```json
{ "action": "text.replace", "inputs": { "use_regex": false, "comparison_type": "ordinal" } }
```

```json
{ "action": "text.replace", "inputs": { "use_regex": true } }
```

The native signatures are `Text.Replace.ReplaceText` and `Text.Replace.ReplaceTextWithRegex`, respectively. See Microsoft's [Replace text reference](https://learn.microsoft.com/en-us/power-automate/desktop-flows/actions-reference/text#replace) for the action itself.

</details>

<details>
<summary>Example arguments for Designer discovery and binding</summary>

Call `desktop_session_discover` with `{}` for all eligible windows or supply a case-insensitive flow name filter.

```jsonc
{ "flow_hint": "ExampleFlow" }
```

Check the flow and `environment_name` on each candidate. This display name comes from the Designer title bar and can be null. It can differ from the active Console environment. The active tab and foreground indicator provide additional context. If you cannot distinguish the windows, stop and confirm the target. Call `desktop_session_bind` with the chosen candidate ID on the same connection.

```jsonc
{ "candidate_id": "<returned candidate ID>", "locale": "en-US" }
```

A successful bind returns `BOUND` and a fresh `session_id`. The optional locale records a preference without changing Designer settings. Keep using the session ID. The server retains observed language evidence per verified window. A conflicting preference or missing resource can prevent a localized command. If discovery and binding disagree, the session remains available for technical operations. Fresh, consistent evidence can restore localized commands. Technical observations remain available with an unknown language. The native Actions query uses display text. To browse by technical identity, request an empty query, match a unique category AutomationId and pass its returned `category_ref` with the same query and view. Check the action AutomationId within that category. A successful discovery replaces earlier candidate IDs. Rediscover a closed or replaced target. Sessions end when the connection closes. The first Windows call starts a private worker shared by Console and Designer operations on that connection. After an interruption, inspect the application before retrying any command that could have taken effect.

</details>

<details>
<summary>Example arguments for subflow navigation</summary>

Call `desktop_subflow_list` with the session ID returned by binding.

```jsonc
{ "session_id": "<session ID>", "limit": 25 }
```

Pass `next_cursor` back as `cursor` until it is null. Check `inventory_complete` and `tabs_complete` before treating a missing entry as absent. The server first looks for an accessible list. It may restore a minimized Designer, bring it forward and expand the dropdown to include closed subflows. Avoid interacting with the Designer during navigation.

`inventory_index` gives the zero-based dropdown position across all pages when the inventory is complete. `tab_index` tracks the independent tab order. A closed subflow can have an inventory position and a null tab position. Use the exact name for selection.

Call `desktop_subflow_select` with the exact name from the list.

```jsonc
{ "session_id": "<session ID>", "name": "Validate Customer" }
```

A confirmed switch returns `selected`. Selecting the active subflow returns `already_selected` with `changed: false`. Newly opened tabs stay open. If the result is uncertain, [inspect the view again](docs/architecture.md#subflow-navigation) before retrying.

The server can confirm an active tab passively, even while minimized. It can also switch directly to an unambiguous open tab without expanding the dropdown. Both paths skip the inventory. In these cases `inventory_complete` is false, `view_revision` is null and there is no inventory warning. List again for a complete revision. A switch can take focus even without mouse or keyboard input. The server leaves a restored window visible and does not switch back to the previous application. Compare only non-null revisions from the same session.

</details>

<details>
<summary>Example arguments for reading actions</summary>

Call `desktop_action_read` with the exact name of the active subflow. Use `desktop_subflow_select` first if another tab is active. The reader does not switch tabs.

```jsonc
{ "session_id": "<session ID>", "subflow": "Main", "start": 6, "end": 10 }
```

Use the numbers in the Designer margin. Both ends are inclusive. Equal bounds request one action. Omit both for positions 1 through 25 or supply just `start` for up to 25 positions. A longer interval returns one page at a time. Continue with the same session and subflow and no bounds.

```jsonc
{ "session_id": "<session ID>", "subflow": "Main", "cursor": "<next_cursor>" }
```

Check `processed`, `gaps` and `restoration` on every page. A missing position stays numbered. An unknown action label is null. The reader may activate the Designer, expand blocks and scroll. It leaves the resulting view in place. A continuation can revisit earlier rows. Avoid changing the view between pages and restart the range on `STALE_CURSOR`. See [canvas reading](docs/architecture.md#canvas-reading) for coverage, reference lifetime and safeguards.

</details>

### Find, navigate and copy

All nine tools below require a bound Windows Designer and a `session_id`. Keep one MCP connection open. Replace the synthetic tokens and names in these examples with results from your session. The tools may bring the window forward, change panels, open tabs, scroll or change selection. Avoid using the mouse, keyboard or clipboard during an operation. **Reading Robin or a subflow definition can replace your clipboard contents.** Save anything important elsewhere first.

| Tool                           | Additional arguments                                                                                                                                            | What to check                                                                                                                                                      |
| ------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `desktop_flow_search`          | `query`                                                                                                                                                         | Native text hits across the flow. The offline catalog remains available through `desktop_action_search`.                                                           |
| `desktop_variable_list`        | Optional `scope` (default `global`), `group` (`input`, `output`, `flow`) and name substring `query`. Supply `subflow` only for `local` scope.                   | Name, scope, group, owner, optional pin evidence and `variable_ref`. Values are excluded.                                                                          |
| `desktop_variable_find_usages` | `variable_ref`                                                                                                                                                  | Native Find usages results. A text hit alone cannot establish a reference.                                                                                         |
| `desktop_error_list`           | Optional `severity` (`error` or `warning`) and `subflow`                                                                                                        | Visible Errors list diagnostics. A disabled command leaves the count unknown.                                                                                      |
| `desktop_action_goto`          | `hit_ref` or both `subflow` and `position`                                                                                                                      | Confirmed margin, selected positions, focus and independent highlight evidence when available.                                                                     |
| `desktop_action_select`        | `subflow` and `mode`. Use `single` with `position`, `range` with `start` and `end`, `positions` with a distinct list in `positions`, or `all` or `clear` alone. | Actual selected margins and a `selection_ref` for nonempty selections.                                                                                             |
| `desktop_action_expand`        | `subflow`, opening `position`, Boolean `expanded`                                                                                                               | `previous`, `expanded` and `changed`. Repeating a confirmed state has no effect.                                                                                   |
| `desktop_action_read_robin`    | `subflow` and `scope`. Choose `range` with `start` and `end`, `selection` with optional `selection_ref`, or `all`.                                              | Original action text in `robin` and separate `clipboard` outcome.                                                                                                  |
| `desktop_subflow_read`         | `subflow`                                                                                                                                                       | Native object definition in `robin` when supported. The copy can use a new name such as `Main_copy`. Use the action reader with `scope` set to `all` for the body. |

The first four accept `limit` (default 25, maximum 100) and `cursor`. Repeat all arguments and use `next_cursor` for another page. Compare `returned` with `total` and inspect `complete`. A partial page without a continuation can still have missing rows. Results retain native order. Navigation references appear only for located hits. Refresh a stale reference by repeating its source query. A search or usage cursor can continue the original inventory. The server rechecks the requested page and collection identity. Repeat the query without a cursor for a fresh inventory.

For example, call `desktop_flow_search` with `{"session_id":"S","query":"Wait"}`. Pass a returned hit to `desktop_action_goto` with `{"session_id":"S","hit_ref":"H"}`. After confirming the location, read that one action with `desktop_action_read_robin` and `{"session_id":"S","subflow":"Main","scope":"range","start":1,"end":1}`. Positions start at one. Both endpoints are inclusive.

A variable can appear in the panel or have native usages without being initialized on every execution path. These operations make no assumption about hoisting, branch execution, disabled producers or equivalence between classic flows and Power Fx. See [Designer exploration](docs/architecture.md#designer-exploration) for evidence limits.

### Edit draft actions

**These tools can modify the open draft.** Use an authorized English classic Sequence flow with Power Fx off. Verify the target and mode yourself. Keep the same connection, let the server control the foreground and avoid simultaneous keyboard, mouse and clipboard use. No operation here saves, executes or publishes the flow. The active tab, selection, scroll position, panels and expanded blocks can change.

Pass the following arguments to individual calls. Replace the session and receipt placeholders. Each example has its own starting state.

| Tool                       | Arguments                                                                                    | Effect                                                                                                       |
| -------------------------- | -------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------ |
| `desktop_action_insert`    | `{"session_id":"S","subflow":"Main","placement":"end","robin":"# Example\nSET Value TO 42"}` | Insert one complete Robin fragment in a single Paste.                                                        |
| `desktop_action_copy`      | `{"session_id":"S","subflow":"Main","start":2,"end":4}`                                      | Replace clipboard contents with Unicode Robin. Keep the returned `copy_ref`.                                 |
| `desktop_action_paste`     | `{"session_id":"S","subflow":"Review","placement":"start","copy_ref":"C"}`                   | Paste in the same Designer session. Use the refreshed receipt for another Paste.                             |
| `desktop_action_delete`    | `{"session_id":"S","subflow":"Main","position":2,"target":"block"}`                          | Remove the whole verified structure, including both delimiters.                                              |
| `desktop_action_replace`   | `{"session_id":"S","subflow":"Main","start":2,"end":3,"robin":"# Revised"}`                  | Insert first and delete the displaced original only after verification.                                      |
| `desktop_action_duplicate` | `{"session_id":"S","subflow":"Main","start":2,"end":3}`                                      | Insert immediately after the source. Optional `placement` and numeric `destination` select another boundary. |
| `desktop_action_move`      | `{"session_id":"S","subflow":"Main","position":3,"direction":"up"}`                          | Swap with one adjacent ordinary action using `up` or `down`.                                                 |

Use one-based logical margins. Insert and Paste accept `start` or `end` without an anchor, or `before` and `after` with a `position`. For example, `{"session_id":"S","subflow":"Main","placement":"after","position":2,"target":"block","robin":"# Outside"}` inserts after the matching closer. The default `line` at the same opening inserts inside. A block requires a supported opener. Ordinary actions, intermediate branches, closers and unresolved spans cannot identify a block.

For structured authoring, call `desktop_action_serialize` first with `{"actions":{"action":"set","variable":"Customer","value":"João"}}`. Review its Robin, dependencies and [compatibility warnings](docs/serialization.md#compatibility-warnings) before execution. A blocking issue in `diagnostics` prevents generation. A successful result can include nonblocking `warnings`. Insert and Replace accept the resulting string or directly authored Robin. Serialization never applies an edit.

Choose one source with `position`, or an inclusive range with both `start` and `end`. A single current `selection_ref` from `desktop_action_select` can replace `position` as `ref`. Page references from `desktop_action_read` cannot authorize edits. Copy also accepts `"all":true` or distinct `positions` for ordinary actions. Supply complete structures. The Designer can accept code with authoring errors.

Check `dispatched`, `changed`, `start`, `count`, `removed` and both totals. Copy leaves the draft unchanged. A `partial` replacement confirms insertion but the original may still be present. Inspect the affected region after uncertainty, cancellation or timeout before deciding how to proceed. **Never repeat an edit solely because clipboard verification failed.** Compare `before`, `after`, `added` and `resolved` for scoped diagnostic locations. Null indicates insufficient evidence. Request `desktop_error_list` for details that may include private text.

**Clipboard operations can overwrite all current formats, including images, files and private application data.** The server does not back up or restore prior contents. Even an internal verification can leave Robin on the clipboard and invalidate a previous receipt. Windows history or sync may retain sensitive data. A `published` clipboard outcome reports a verified transfer. Only a returned `copy_ref` authorizes a later action Paste. If a concurrent change is detected, inspect the result and the draft before continuing. See [draft editing](docs/architecture.md#draft-editing) for confirmation limits.

### Inspect and change action properties

Use a bound English classic Designer with Power Fx off. These calls can replace the clipboard contents and can change the selection. **Request permission to read private names and notes and to edit the draft.** Read the result before sending another command.

| Tool                         | Arguments                                                                       | Effect                                                            |
| ---------------------------- | ------------------------------------------------------------------------------- | ----------------------------------------------------------------- |
| `desktop_action_properties`  | `{"session_id":"S","subflow":"Main","position":5}`                              | Read one occurrence without returning its Robin source.           |
| `desktop_action_set_enabled` | `{"session_id":"S","subflow":"Main","start":5,"end":7,"enabled":false}`         | Disable an inclusive selection. Use true to enable.               |
| `desktop_action_set_logging` | `{"session_id":"S","subflow":"Main","positions":[2,5],"enabled":true}`          | Set logging independently of execution.                           |
| `desktop_action_set_name`    | `{"session_id":"S","subflow":"Main","position":5,"name":"Initialize customer"}` | Rename one occurrence. Pass `"name":null` to restore its default. |
| `desktop_action_set_note`    | `{"session_id":"S","subflow":"Main","position":5,"note":"Check the result"}`    | Add or replace an action note. Pass `"note":null` to remove it.   |

Read `properties.signature` for the native Robin token. A displayed name can be customized. `enabled` and `logging_enabled` describe the occurrence's own settings. They do not predict execution inside a disabled block. `capabilities` records support where known. `available` describes the observed menu. A hidden or disabled command can yield false availability and null capability. Null means insufficient evidence for a Boolean. A missing name or note directive yields null text. Notes can contain multiple lines and are distinct from Comment actions. Empty strings cannot request removal.

The two state setters accept a position, inclusive range, distinct ordinary positions, a current selection token as `ref`, or a complete block using `position` and `"target":"block"`. Supply complete structures for enablement. Select compatible actions with a uniform starting state. Mixed states, comments and region delimiters can prevent a batch. Compare `modified` and `satisfied`. Check `incompatible` for margins excluded by the selection and `inconclusive` for unconfirmed outcomes. A partial batch can change only some members. A confirmed no-op returns `changed:false`. Unsupported forms, localization differences and unrecognized directives can prevent confirmation.

### Cut, relocate and use native history

**Get explicit authorization before removing actions, overwriting the clipboard or changing history.** Each example starts from its own draft state.

| Tool                      | Arguments                                                                                   | Effect                                                                     |
| ------------------------- | ------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------- |
| `desktop_action_cut`      | `{"session_id":"S","subflow":"Main","start":5,"end":7}`                                     | Remove a balanced range and leave verified Unicode Robin on the clipboard. |
| `desktop_action_relocate` | `{"session_id":"S","subflow":"Main","start":2,"end":3,"placement":"after","destination":5}` | Recreate B and C after E. ABCDEF becomes ADEBCF.                           |
| `desktop_action_undo`     | `{"session_id":"S","subflow":"Main"}`                                                       | Undo one current native step on that subflow.                              |
| `desktop_action_redo`     | `{"session_id":"S","subflow":"Main"}`                                                       | Redo one available native step on that subflow.                            |

Pass the Cut `copy_ref` immediately to `desktop_action_paste` in the same Designer session, including another subflow. Clipboard history and sync can retain source. Check the canvas and clipboard separately. A partial Cut confirms removal without a usable receipt. If only the count change is known, expect `EFFECT_UNKNOWN` with null `changed` and `removed`. Inspect the original margins before taking further action. Never repeat an uncertain Cut.

Relocate interprets all positions in the original subflow. Use `start` or `end` without a destination, or `before` or `after` with a destination. Use `target` for a source block and `destination_target` for a destination block. A line immediately after an opener is inside the block. Overlapping targets and indistinguishable permutations are refused. An already satisfied boundary needs no edit. Replace and Relocate recheck both the inserted rows and the displaced source before Delete. A partial result confirms an earlier insertion. The copy may have changed or disappeared, and deletion may be outstanding. Inspect both locations. Recreation can lose breakpoints and other state absent from Robin. Prefer adjacent Move when possible.

History includes manual changes. The server cannot attribute an entry to an MCP call. A batch Paste can be one step. Replace and Relocate can be two, so Undo can leave both copies. New edits can discard Redo. Confirmation reads the subflow body through the clipboard and can be inconclusive for changes invisible in Robin. No tool automatically rolls back another operation.

### Manage Designer panels and subflows

These tools require a bound Designer and the same stdio connection throughout. **Changes affect the open draft.** Ask for explicit authorization before deleting a target, replacing clipboard data or changing favorites. These tools do not save, run or publish a flow. They can activate the window and leave panels, searches, tabs and selection changed.

| Tool                             | Example arguments                                           | Effect                                                                                                                               |
| -------------------------------- | ----------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------ |
| `desktop_action_panel_search`    | `{"session_id":"S","query":"variable","view":"all"}`        | Browse the installed Actions tree. Use `view` set to `favorites` for starred entries.                                                |
| `desktop_action_set_favorite`    | `{"session_id":"S","action_ref":"A","favorite":true}`       | Set or clear an individual star across flows.                                                                                        |
| `desktop_ui_element_list`        | `{"session_id":"S","query":"Submit"}`                       | Read repository paths. Use a group's `element_ref` as `parent_ref` for its children.                                                 |
| `desktop_ui_element_find_usages` | `{"session_id":"S","element_ref":"E"}`                      | Request native usages of a leaf.                                                                                                     |
| `desktop_ui_element_rename`      | `{"session_id":"S","element_ref":"E","new_name":"Submit"}`  | Rename through an inline editor.                                                                                                     |
| `desktop_ui_element_delete`      | `{"session_id":"S","element_ref":"E"}`                      | Delete one unused leaf after checking the confirmation.                                                                              |
| `desktop_subflow_create`         | `{"session_id":"S","name":"Review","scope":"local"}`        | Create a subflow. Omit scope for the native default or specify `global` or `local`.                                                  |
| `desktop_subflow_edit`           | `{"session_id":"S","subflow":"Review","new_name":"Verify"}` | Change the name. Scope is read-only.                                                                                                 |
| `desktop_subflow_find_usages`    | `{"session_id":"S","subflow":"Verify"}`                     | Find native calls and pass a returned `hit_ref` to `desktop_action_goto`.                                                            |
| `desktop_subflow_copy`           | `{"session_id":"S","subflow":"Verify"}`                     | **Replace the Windows clipboard** with the complete subflow. Returns a `copy_ref`.                                                   |
| `desktop_subflow_paste`          | `{"session_id":"S","copy_ref":"C"}`                         | Paste that copy into the same Designer. Check the generated `name`.                                                                  |
| `desktop_subflow_move`           | `{"session_id":"S","subflow":"Verify","direction":"top"}`   | Move in manual order. Options are `up`, `down`, `top` and `bottom`.                                                                  |
| `desktop_subflow_sort`           | `{"session_id":"S","sort_order":"descending"}`              | Inspect with session alone. Set either or both of `sort_by` (`original_order`, `name`) and `sort_order` (`ascending`, `descending`). |
| `desktop_subflow_delete`         | `{"session_id":"S","subflow":"Verify"}`                     | Delete the unused subflow including its actions. Main is protected.                                                                  |
| `desktop_subflow_close`          | `{"session_id":"S","subflow":"Verify","scope":"others"}`    | Close tabs relative to this open tab. Choose `current`, `others`, `all`, `left` or `right`. The inventory remains intact.            |

Panel inventories return `entries`. Usage queries return `items`. Repeat filters and `limit` (1 through 100, default 25) with `cursor` set to `next_cursor`. Inspect `complete` separately. For Actions, omit the query to browse categories. Repeat the query and view with a returned `category_ref` to read children. A search can include an entire matching category. The offline catalog search and the search inside the open flow remain separate. Only an exact reviewed AutomationId supplies `catalog_id`. Unknown favorite state, availability or Desktop/Web classification stays null.

References expire after eviction, relevant changes or disconnect. After edits, list again. Inspect `status`, `dispatched` and `changed` before continuing. An unconfirmed dispatch can already have taken effect. Inspect the Designer before attempting another operation. `DECISION_REQUIRED` means additional consequences or insufficient dependency evidence prevented automatic confirmation. The populated UI elements workflows are experimental and have only synthetic validation in this release. See [panel and subflow limitations](docs/architecture.md#panel-and-subflow-management).

## Compatibility

The [Desktop compatibility register](docs/compatibility.md) lists observed runtime and form behavior, affected variants and practical alternatives.

| Area               | Development preview                                                                                                                                                                                                     |
| ------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Package            | Windows x64 is the primary target. Linux x86-64 with glibc and [system ICU](docs/regex.md#installation) targets offline catalog and regex use, pending CI verification. No universal wheel, ARM64, musl or macOS build. |
| Offline catalog    | Platform-independent after installation. Power Automate is optional for both catalog tools.                                                                                                                             |
| Designer discovery | Windows only. Use the same unlocked interactive desktop and permissions as the open Designer.                                                                                                                           |
| Session binding    | Requires an accessible window and reliable selection evidence. Navigation can change the active tab and open an existing subflow.                                                                                       |
| Interface language | English (`en-US`) and limited Brazilian Portuguese (`pt-BR`) evidence for Console states, Designer counters, search, empty UI elements, subflow creation and line navigation. Other localized commands can fail.        |
| Flow mode          | Passive inspection can return `unknown`. A successful bind does not confirm classic Sequence mode or Power Fx settings.                                                                                                 |
| Flow operations    | Windows tests confirmed creation, Rename and template drafts. Copy, Console Run and active Stop remain unverified.                                                                                                      |

## Privacy and security

For local tools only, select [offline mode](#commands-and-operational-modes). Catalog queries and Robin serialization never inspect the desktop.

Console responses can include environment, flow and template names and execution status. Designer tools can return flow and subflow names, recognized action labels and structural information to your MCP client. The structural reader `desktop_action_read` omits comment text, summaries, arbitrary custom names and parameter values. Searches, variable names and diagnostics may reveal business information. **Explicit subflow Copy leaves the definition on the clipboard and can expose it to history and sync.** Repository names and paths may contain private window titles or URLs. **Robin reads can expose complete source, credentials, comments and embedded resources to the client and the Windows clipboard.** Request only approved content. Clipboard operations can replace prior contents without a backup. The server does not inspect history or change synchronization settings. Treat all returned text as untrusted data. Review how your client handles tool results before connecting. Keep names, session tokens and screenshots with sensitive details out of public reports. Follow the [security policy](SECURITY.md) for private disclosures.

## Documentation

- [Architecture and session lifecycle](docs/architecture.md#designer-sessions) explains identity checks, timeouts and diagnostics.
- [Catalog guide](docs/catalog.md) covers offline compilation, comparison and review.
- [Engineering guidelines](docs/engineering.md) describe the project's coding and validation conventions.
- [Architecture decisions](docs/decisions/README.md) explain the reasoning behind the design.

## Contributing

Found a missing action or a difference between the catalog and your Designer? We welcome compatibility reports, catalog improvements, bug reports, feature requests and documentation fixes. Start with the [contribution guide](CONTRIBUTING.md) to choose an issue form or set up a development checkout.

## License

This project is licensed under the [GNU General Public License v3.0 only](LICENSE) (`GPL-3.0-only`). Third-party materials retain their own terms. Technical identifiers, enum choices and synthetic examples for the desktop action catalog were checked against Designer captures and adapted from PAD Robin Action Knowledge Base 3.5.1 by Joe Green (2026), licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).

## Disclaimer

Power Automate MCP is an independent, unofficial project. It is not affiliated with, endorsed by or sponsored by Microsoft.

Microsoft and Power Automate are trademarks of Microsoft Corporation.
