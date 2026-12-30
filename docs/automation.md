# Automate a desktop flow

Use [variable management](variables.md) to prepare inputs and outputs for local subflows. Check [local access policies](access-policies.md) before discovery. A filtered inventory covers permitted resources only. Confirm both source and destination before requesting a new resource.

Use [full access](configuration.md#access-modes) on a test desktop. Check the account before opening the Console. Keep one connection throughout. Replace C with `console_id` from `desktop_console_open`, F with the chosen `flow_ref` from the listing and S with `session_id` from Edit, Create or Bind. Never reuse these across connections.

1. [Check the environment](#choose-an-environment) and [open a flow](#from-the-console-to-an-active-subflow).
2. [Inspect the view](#inspect-or-change-the-designer-view), [find an action](#find-navigate-and-copy) and [review the edit](#edit-draft-actions).
3. [Manage subflows](#manage-designer-panels-and-subflows). Recheck the active tab after each change.
4. [Save or discard](#save-and-close-a-designer) only with permission. Before closing, [run the draft](debugging.md#run-an-open-designer) only if separately authorized. Verify outputs and idle state.

## If a change is uncertain

On `EFFECT_UNKNOWN` stop issuing changes. Allow for a delayed effect. Check dialogs, rediscover the exact window and compare current evidence with the intended result. For example, after an uncertain insert, reread the affected range and both neighbors. After an uncertain close, check whether the document is still open and whether a preceding save completed. A missing reply does not prove failure. If you cannot distinguish the old state from the new one, ask the owner to inspect it.

## If the clipboard is busy

`CLIPBOARD_BUSY` means the server could not acquire the clipboard in time. `COPY_TIMEOUT` means it could not verify publication in time. `CLIPBOARD_CHANGED` signals interference. Stop competing clipboard activity. Check the draft separately because Cut may already have removed actions. The server makes no backup.

## Requests to try

With an account already configured on an unlocked Windows desktop, try a Console request.

> Open Power Automate, find Sample Flow, open it for editing and tell me which subflow is active.

With your flow open in the Windows Designer, try these requests.

> Connect to Sample Flow. Which subflows exist, including the ones that aren't open?

> Open the Validate Input subflow.

> Switch back to Main.

> Which actions are on lines 6 through 10 in Main? Tell me if any positions could not be read.

> What does the Designer show about the block starting on line 4?

## Choose an environment

Start with `desktop_console_open` and `{}`. Confirm the signed-in account and copy the returned `console_id` into the following calls.

Call `desktop_environment_current` with `{"console_id":"C"}` and check `environment`. The Console can return just a display name. The server cannot infer a native ID or environment type from that name.

- Call `desktop_environment_list` with `{"console_id":"C","query":"Lab","limit":10}`. The query is optional. Read `environments`, `complete` and `next_cursor`. Repeat the query with `cursor` for the next page. A partial inventory or duplicate name can leave `active` and `environment_ref` null. The tool may focus the Console. Check `restored` for recovery of the panel and search text.
- For an explicitly requested switch, call `desktop_environment_select` with `{"console_id":"C","environment_ref":"E"}` or `{"console_id":"C","name":"Lab"}`. A unique match to the current environment returns `changed=false`.
- After a change, use the returned `console_id` and repeat searches. Designers can stay open in their original environments. Sessions with an observed Designer environment are rechecked on use. Rediscover other windows. The server never closes Designers or accepts a consequential dialog. After a timeout or unconfirmed switch, reopen the Console and check the current environment before taking further action.

A visible subscription requirement returns `PREMIUM_REQUIRED`. Native permission failures return `ACCESS_DENIED`. A disabled control returns `COMMAND_DISABLED` and an unavailable feature returns `UNAVAILABLE`. See [environment selection](architecture.md#environment-selection) for the observed controls and limitations.

## From the Console to an active subflow

Use the same connection for all four calls. Replace the example tokens with the returned values.

1. Call `desktop_console_open` with `{}`. Check the observed environment before continuing. Sign in manually if required.
2. Call `desktop_flow_list` with `{"console_id":"C","query":"Sample Flow"}`. Check the group, coverage and exact name.
3. Call `desktop_flow_edit` with `{"console_id":"C","flow_ref":"F"}`. An exact, unique `name` can replace `flow_ref`. The tool navigates to Flows itself.
4. Call `desktop_subflow_list` with `{"session_id":"S"}` and read `current`. A null value needs further inspection.

Listings change the visible page, group, search and scroll position. Use `group` set to `mine` (default) or `shared`. Repeat the group for flow commands. Continue with `next_cursor` as `cursor`, repeating the group and query. A missing cursor can still mean partial coverage. On `complete=false`, narrow the query. List again after refresh, context changes or persistent operations.

If Edit returns `EFFECT_UNKNOWN` and the Console shows editing, use discovery and binding below. Compare the flow and environment before continuing. Avoid a second Edit.

Opening a closed Designer can take longer than ten seconds. Repeated Edit requests can reuse the same session after revalidation.

Creation and Rename names must contain a non-whitespace character and fit within 100 characters. For a blank flow, use `desktop_flow_create` with `{"console_id":"C","source":"blank","name":"Example","mode":"sequence","power_fx":false}`.

For an available published template, use `{"console_id":"C","source":"template","template_ref":"T","name":"Example"}`. A Designer session confirms readiness for authoring. Check `listed`, `saved` and `published` separately. Null means unknown. Creation never requests publication. In the Store client, an unsaved flow can appear in the list until you close it. Save the draft in the Designer to retain it.

Use `new_name` for Rename and optionally for Copy. Rename can create a new draft version when PAD requests confirmation of that exact change. Check the actual copy name and `requested_name_matched`.

For `desktop_template_create`, supply the new template `name` and either `source="blank"` or `source="flow"` with a `flow_ref` or `flow_name`. This authorizes saving a new template. Check `saved` separately from `listed`. An unpublished template can appear in My templates and remain unavailable in the creation picker. Save as can switch the same Designer window to the new template. Rediscover the window after saving. If the only evidence is a library entry, the result is `EFFECT_UNKNOWN`. Verify the draft before trying again.

### Run a published flow

Use full mode and confirm permission for the flow's effects. With version control enabled, Console Run and Copy use the published version even after you save a newer draft. To test local edits, [run the open Designer](debugging.md#run-an-open-designer). To release them, call `desktop_designer_publish` with `{"session_id":"S"}`.

Open the Console and list flows. Pass the stopped flow's reference as `F`. If Run returns `started`, check `items[0].execution_identified` before requesting Stop.

- **True** means Run associated the reference with a specific execution. Keep `items[0].flow_ref` and use it as `R` on the same connection. Stop checks again because the execution can end, change or become inaccessible.
- **False** means startup was observed without enough evidence to identify the execution. Check the flow in the Console. The reference cannot authorize an active Stop.

Send each call separately.

```jsonl
{"name":"desktop_flow_run","arguments":{"console_id":"C","flow_ref":"F"}}
{"name":"desktop_flow_stop","arguments":{"console_id":"C","flow_ref":"R"}}
```

- `started` confirms startup. Check the flow's outputs to determine success. For `input_required`, complete or cancel the form in Power Automate.
- Stop requires a verified Console execution. Close the Designer before Run to allow inspection of flow properties. A name or fresh listing alone cannot identify an active run. `UNKNOWN_STATE`, `RUN_CHANGED` and `STALE_REFERENCE` require inspection before proceeding.
- `already_stopped` indicates an idle flow. `ended` leaves the cause open. `stop_requested` indicates stopping in progress and `stopped` confirms the observed stopping sequence.

To create a separate draft, close the Designer and call `desktop_flow_copy` with `{"console_id":"C","flow_ref":"F","new_name":"Sample Flow Copy"}`. Omit `new_name` to use the suggested name. Inspect My flows for `SAVED_UNLISTED`. Publish the copy separately to make it runnable. For `EFFECT_UNKNOWN` or a lost response, inspect the dialog, list and any external effects before deciding whether another request is safe. A short run can finish between observations.

### Discover and bind a Designer

Call `desktop_session_discover` with `{}` for all eligible windows or supply a case-insensitive flow name filter.

```jsonc
{ "flow_hint": "ExampleFlow" }
```

Check the flow and `environment_name` on each candidate. This display name comes from the Designer title bar and can be null. It can differ from the active Console environment. The active tab and foreground indicator provide additional context. If you cannot distinguish the windows, stop and confirm the target. Call `desktop_session_bind` with the chosen candidate ID on the same connection.

```jsonc
{ "candidate_id": "<returned candidate ID>", "locale": "en-US" }
```

A successful bind returns `BOUND` and a fresh `session_id`. The optional locale records a preference without changing Designer settings. Keep using the session ID. The server retains observed language evidence per verified window. A conflicting preference or missing resource can prevent a localized command. If discovery and binding disagree, the session remains available for technical operations. Fresh, consistent evidence can restore localized commands. Technical observations remain available with an unknown language. The native Actions query uses display text. To browse by technical identity, request an empty query, match a unique category AutomationId and pass its returned `category_ref` with the same query and view. Check the action AutomationId within that category.

A successful discovery replaces earlier candidate IDs. Rediscover a closed or replaced target. Sessions end when the connection closes. The first Windows call starts a private worker shared by Console and Designer operations on that connection. After an interruption, inspect the application before retrying any command that could have taken effect.

### Navigate subflows

Call `desktop_subflow_list` with the session ID returned by binding.

```jsonc
{ "session_id": "<session ID>", "limit": 25 }
```

Pass `next_cursor` back as `cursor` until it is null. Check `inventory_complete` and `tabs_complete` before treating a missing entry as absent. The server first looks for an accessible list. It may restore a minimized Designer, bring it forward and expand the dropdown to include closed subflows. Avoid interacting with the Designer during navigation.

`inventory_index` gives the zero-based dropdown position across all pages when the inventory is complete. `tab_index` tracks the independent tab order. A closed subflow can have an inventory position and a null tab position. Use the exact name for selection.

Call `desktop_subflow_select` with the exact name from the list.

```jsonc
{ "session_id": "<session ID>", "name": "Validate Input" }
```

A confirmed switch returns `selected`. Selecting the active subflow returns `already_selected` with `changed: false`. Newly opened tabs stay open. If the result is uncertain, [inspect the view again](architecture.md#subflow-navigation) before retrying.

The server can confirm an active tab passively, even while minimized. It can also switch directly to an unambiguous open tab without expanding the dropdown. Both paths skip the inventory. In these cases `inventory_complete` is false, `view_revision` is null and there is no inventory warning. List again for a complete revision. A switch can take focus even without mouse or keyboard input. The server leaves a restored window visible and does not switch back to the previous application. Compare only non-null revisions from the same session.

### Read actions by position

Call `desktop_action_read` with the exact name of the active subflow. Use `desktop_subflow_select` first if another tab is active. The reader does not switch tabs.

```jsonc
{ "session_id": "<session ID>", "subflow": "Main", "start": 6, "end": 10 }
```

Use the numbers in the Designer margin. Both ends are inclusive. Equal bounds request one action. Omit both for positions 1 through 25 or supply just `start` for up to 25 positions. A longer interval returns one page at a time. Continue with the same session and subflow and no bounds.

```jsonc
{ "session_id": "<session ID>", "subflow": "Main", "cursor": "<next_cursor>" }
```

Check `processed`, `gaps` and `restoration` on every page. A missing position stays numbered. An unknown action label is null. The reader may activate the Designer, expand blocks and scroll. It leaves the resulting view in place. A continuation can revisit earlier rows. Avoid changing the view between pages and restart the range on `STALE_CURSOR`. See [canvas reading](architecture.md#canvas-reading) for coverage, reference lifetime and safeguards.

## Inspect or change the Designer view

For a bound Designer, `desktop_designer_status` accepts `{"session_id":"S"}` and returns
observed view information and a passive [command assessment](debugging.md#run-an-open-designer).
Unknown view values are `null`. Command availability uses `available`, `unavailable` or `unknown`.
In the English Designer, the status bar can count actions in the active subflow
including actions inside a collapsed block. `desktop_designer_update_view` accepts partial changes such as
`{"session_id":"S","panels":{"actions":false}}` or
`{"session_id":"S","panels":{"sidebar":"variables"}}`. It supports selecting a subflow,
opening or closing Actions, and opening or closing the Variables, UI elements or Images sidebar.
Changes to the bottom panel are currently refused. Check `applied`, `refused` and `unknown` before
continuing. Changes can take effect independently. The server cannot activate disabled
Errors or Find results controls.

## Find, navigate and copy

Use `desktop_variable_list` for metadata and `desktop_variable_read` for short batch previews. For a single variable or argument, [inspect the native viewer](debugging.md#inspect-one-variable). Keep the selected scope and group visible. Inspection can move focus and scroll the view.

All nine tools below require a bound Windows Designer and a `session_id`. Keep one MCP connection open. Replace the synthetic tokens and names in these examples with results from your session. The tools may bring the window forward, change panels, open tabs, scroll or change selection. Avoid using the mouse, keyboard or clipboard during an operation. **Reading Robin or a subflow definition can replace your clipboard contents.** Save anything important elsewhere first.

| Tool                           | Additional arguments                                                                                                                                            | What to check                                                                                                                                                      |
| ------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `desktop_flow_search`          | `query`                                                                                                                                                         | Native text hits across the flow. The action catalog remains available through `desktop_action_search`.                                                            |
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

A variable can appear in the panel or have native usages without being initialized on every execution path. These operations make no assumption about hoisting, branch execution, disabled producers or equivalence between classic flows and Power Fx. See [Designer exploration](architecture.md#designer-exploration) for evidence limits.

## Edit draft actions

**These tools can modify the open draft.** Use an authorized English classic Sequence flow with Power Fx off. Verify the target and mode yourself. Keep the same connection, let the server control the foreground and avoid simultaneous keyboard, mouse and clipboard use. No operation here saves, executes or publishes the flow. The active tab, selection, scroll position, panels and expanded blocks can change.

Pass the following arguments to individual calls. Replace S with the session and P with the appropriate copy receipt. Each example has its own starting state.

| Tool                       | Arguments                                                                                    | Effect                                                                                                       |
| -------------------------- | -------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------ |
| `desktop_action_insert`    | `{"session_id":"S","subflow":"Main","placement":"end","robin":"# Example\nSET Value TO 42"}` | Insert structured actions or Robin in one Paste.                                                             |
| `desktop_action_copy`      | `{"session_id":"S","subflow":"Main","start":2,"end":4}`                                      | Replace clipboard contents with Unicode Robin. Keep the returned `copy_ref`.                                 |
| `desktop_action_paste`     | `{"session_id":"S","subflow":"Review","placement":"start","copy_ref":"P"}`                   | Paste in the same Designer session. Use the refreshed receipt for another Paste.                             |
| `desktop_action_delete`    | `{"session_id":"S","subflow":"Main","position":2,"target":"block"}`                          | Remove the whole verified structure, including both delimiters.                                              |
| `desktop_action_replace`   | `{"session_id":"S","subflow":"Main","start":2,"end":3,"robin":"# Revised"}`                  | Insert first and delete the displaced original only after verification.                                      |
| `desktop_action_duplicate` | `{"session_id":"S","subflow":"Main","start":2,"end":3}`                                      | Insert immediately after the source. Optional `placement` and numeric `destination` select another boundary. |
| `desktop_action_move`      | `{"session_id":"S","subflow":"Main","position":3,"direction":"up"}`                          | Swap with one adjacent ordinary action using `up` or `down`.                                                 |

Use one-based logical margins. Insert and Paste accept `start` or `end` without an anchor, or `before` and `after` with a `position`. For example, `{"session_id":"S","subflow":"Main","placement":"after","position":2,"target":"block","robin":"# Outside"}` inserts after the matching closer. The default `line` at the same opening inserts inside. A block requires a supported opener. Ordinary actions, intermediate branches, closers and unresolved spans cannot identify a block.

To edit the draft directly, call `desktop_action_insert` with `actions` for a single action or an ordered batch. You can also supply `context` and `separator`. The tool validates the whole program with the [serialization rules](serialization.md) before issuing one Paste. For example, to append two actions, use the following request.

```json
{
  "session_id": "S",
  "subflow": "Main",
  "placement": "end",
  "actions": [
    { "action": "set", "variable": "Counter", "value": 10 },
    { "action": "set", "variable": "Next", "value": { "expr": "Counter + 1" } }
  ]
}
```

Use `desktop_action_serialize` separately to review the Robin, dependencies and [compatibility warnings](serialization.md#compatibility-warnings) or to work headlessly. To insert an existing fragment, supply only `robin` alongside the destination fields. Replace also accepts Robin. Keep any embedded repository intact. The Designer can add native definitions when it copies an action back. Unsupported dependencies or conflicting definitions can prevent confirmation. A single Paste can have partial effects. [Reconcile uncertain changes](#if-a-change-is-uncertain) before retrying.

Choose one source with `position`, or an inclusive range with both `start` and `end`. A single current `selection_ref` from `desktop_action_select` can replace `position` as `ref`. Page references from `desktop_action_read` cannot authorize edits. Copy also accepts `"all":true` or distinct `positions` for ordinary actions. Supply complete structures. The Designer can accept code with authoring errors.

Check `dispatched`, `changed`, `start`, `count`, `removed` and both totals. Copy leaves the draft unchanged. A `partial` replacement confirms insertion but the original may still be present. Inspect the affected region after uncertainty, cancellation or timeout before deciding how to proceed. **Never repeat an edit solely because clipboard verification failed.** Compare `before`, `after`, `added` and `resolved` for scoped diagnostic locations. Null indicates insufficient evidence. Request `desktop_error_list` for details that may include private text.

**Clipboard operations can overwrite all current formats, including images, files and private application data.** The server does not back up or restore prior contents. Even an internal verification can leave Robin on the clipboard and invalidate a previous receipt. Windows history or sync may retain sensitive data. A `published` clipboard outcome reports a verified transfer. Only a returned `copy_ref` authorizes a later action Paste. If a concurrent change is detected, inspect the result and the draft before continuing. See [draft editing](architecture.md#draft-editing) for confirmation limits.

## Inspect and change action properties

Use a bound English classic Designer with Power Fx off. These calls can replace the clipboard contents and can change the selection. **Request permission to read private names and notes and to edit the draft.** Read the result before sending another command.

| Tool                         | Arguments                                                                    | Effect                                                            |
| ---------------------------- | ---------------------------------------------------------------------------- | ----------------------------------------------------------------- |
| `desktop_action_properties`  | `{"session_id":"S","subflow":"Main","position":5}`                           | Read one occurrence without returning its Robin source.           |
| `desktop_action_set_enabled` | `{"session_id":"S","subflow":"Main","start":5,"end":7,"enabled":false}`      | Disable an inclusive selection. Use true to enable.               |
| `desktop_action_set_logging` | `{"session_id":"S","subflow":"Main","positions":[2,5],"enabled":true}`       | Set logging independently of execution.                           |
| `desktop_action_set_name`    | `{"session_id":"S","subflow":"Main","position":5,"name":"Initialize input"}` | Rename one occurrence. Pass `"name":null` to restore its default. |
| `desktop_action_set_note`    | `{"session_id":"S","subflow":"Main","position":5,"note":"Check the result"}` | Add or replace an action note. Pass `"note":null` to remove it.   |

Read `properties.signature` for the native Robin token. A displayed name can be customized. `enabled` and `logging_enabled` describe the occurrence's own settings. They do not predict execution inside a disabled block. `capabilities` records support where known. `available` describes the observed menu. A hidden or disabled command can yield false availability and null capability. Null means insufficient evidence for a Boolean. A missing name or note directive yields null text. Notes can contain multiple lines and are distinct from Comment actions. Empty strings cannot request removal.

The two state setters accept a position, inclusive range, distinct ordinary positions, a current selection token as `ref`, or a complete block using `position` and `"target":"block"`. Supply complete structures for enablement. Select compatible actions with a uniform starting state. Mixed states, comments and region delimiters can prevent a batch. Compare `modified` and `satisfied`. Check `incompatible` for margins excluded by the selection and `inconclusive` for unconfirmed outcomes. A partial batch can change only some members. A confirmed no-op returns `changed:false`. Unsupported forms, localization differences and unrecognized directives can prevent confirmation.

## Copy from Main to Review

1. Verify that the `Review` subflow exists and that lines 2–4 of Main form a complete range. Check for sensitive text before authorizing clipboard replacement.
2. Call `desktop_action_copy` with `{"session_id":"S","subflow":"Main","start":2,"end":4}`. Require a confirmed `copy_ref`.
3. Call `desktop_action_paste` with `{"session_id":"S","subflow":"Review","placement":"start","copy_ref":"P"}`. Replace P with that receipt. Check the added count and read the destination again. If the receipt is stale, reconcile both subflows first.

## Cut, relocate and use native history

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

## Manage Designer panels and subflows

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
| `desktop_subflow_paste`          | `{"session_id":"S","copy_ref":"P"}`                         | Paste that copy into the same Designer. Check the generated `name`.                                                                  |
| `desktop_subflow_move`           | `{"session_id":"S","subflow":"Verify","direction":"top"}`   | Move in manual order. Options are `up`, `down`, `top` and `bottom`.                                                                  |
| `desktop_subflow_sort`           | `{"session_id":"S","sort_order":"descending"}`              | Inspect with session alone. Set either or both of `sort_by` (`original_order`, `name`) and `sort_order` (`ascending`, `descending`). |
| `desktop_subflow_delete`         | `{"session_id":"S","subflow":"Verify"}`                     | Delete the unused subflow including its actions. Main is protected.                                                                  |
| `desktop_subflow_close`          | `{"session_id":"S","subflow":"Verify","scope":"others"}`    | Close tabs relative to this open tab. Choose `current`, `others`, `all`, `left` or `right`. The inventory remains intact.            |

Panel inventories return `entries`. Usage queries return `items`. Repeat filters and `limit` (1 through 100, default 25) with `cursor` set to `next_cursor`. Inspect `complete` separately. For Actions, omit the query to browse categories. Repeat the query and view with a returned `category_ref` to read children. A search can include an entire matching category. The action catalog search and the search inside the open flow remain separate. Only an exact reviewed AutomationId supplies `catalog_id`. Unknown favorite state, availability or Desktop/Web classification stays null.

Use the opaque `element_ref` from `desktop_ui_element_list` only for management on the same connection. Display paths alone cannot establish the [native operand for action authoring](serialization.md#desktop-and-web-controls). Read an existing action to obtain that operand. Copied repositories can contain sensitive attributes and images.

References expire after eviction, relevant changes or disconnect. After edits, list again. Inspect `status`, `dispatched` and `changed` before continuing. An unconfirmed dispatch can already have taken effect. Inspect the Designer before attempting another operation. `DECISION_REQUIRED` means additional consequences or insufficient dependency evidence prevented automatic confirmation. The populated UI elements workflows are experimental and have only synthetic validation in this release. See [panel and subflow limitations](architecture.md#panel-and-subflow-management).

## Save and close a Designer

Use full mode and one verified session. With [version control](https://learn.microsoft.com/en-us/power-automate/desktop-flows/version-control), a saved draft can still be unpublished. Saving makes edits persistent. Publish when the reviewed changes are ready for Console and cloud runs. Publishing saves local edits directly. You can publish again without editing.

| Tool                               | Effect                                                                                                                                   |
| ---------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------- |
| `desktop_designer_save`            | Save the current draft. A verified clean document returns `already_saved` without a save command.                                        |
| `desktop_designer_publish`         | Save and release the current flow. Check for `published` before relying on the new version.                                              |
| `desktop_designer_save_as`         | Create a new personal flow including local edits. Call `desktop_console_open` on the same connection first. Supply an exact unused name. |
| `desktop_designer_discard_changes` | Remove local edits and reload the last saved content in the open Designer. Obtain explicit authorization first.                          |
| `desktop_designer_close`           | Close the window. The default `refuse` protects edits. Choose `save` or `discard` only with permission.                                  |

These independent MCP `tools/call` parameter objects use `S` for the session returned by Edit or Bind. Substitute a fresh token as needed. Review each operation separately.

```jsonl
{"name":"desktop_designer_status","arguments":{"session_id":"S"}}
{"name":"desktop_designer_save","arguments":{"session_id":"S"}}
{"name":"desktop_designer_publish","arguments":{"session_id":"S"}}
{"name":"desktop_designer_save_as","arguments":{"session_id":"S","name":"Sample Flow Copy"}}
{"name":"desktop_designer_discard_changes","arguments":{"session_id":"S"}}
{"name":"desktop_designer_close","arguments":{"session_id":"S","on_unsaved":"refuse"}}
```

Status remains passive in read-only and full modes. Look for `"persistence":{"save_state":"modified","has_unsaved_changes":true}`. Hidden or inconclusive version history normally returns `unknown` and `null`. A progress marker can establish `saving` or `publishing`. The `published` result confirms a new publication receipt. A saved document can still differ from the published version. The full-mode operations can open version history and leave it visible. An unsupported or incomplete state can prevent saving or closing.

A protected close with edits returns `{"status":"UNSAVED_CHANGES","dispatched":false,"session_id":null,"completed_before_close":null}`. A successful save and close can return `{"status":"closed","dispatched":true,"session_id":null,"completed_before_close":"saved"}`. Check the completed step even after a failed close. Dispatch refers to the document command, excluding panel navigation.

After a submitted close, discard or Save as, rediscover and bind again before using the original document. Refresh dependent references. Save as returns `created` after a native receipt and Console checks. A non-null `session_id` belongs to the verified destination. A null token leaves its Designer unbound. `SAVED_UNLISTED` means the receipt was observed and library verification remains incomplete. Verify both names and contents independently. For `EFFECT_UNKNOWN`, cancellation or a lost reply, inspect the windows, status and Console list before deciding what to do. Never automatically repeat the command.
