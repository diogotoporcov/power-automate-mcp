# Manage Classic variables

[Bind the Designer](automation.md#from-the-console-to-an-active-subflow) in full mode. These commands change the open Designer or draft. They can select a tab, expand a group or leave the variables panel open. Save the draft separately. No variable command publishes a flow.

## Read a submitted form

Bind `custom_form_data` to `FormData` and `button_pressed` to `SelectedButton` in [Display custom form](custom-forms.md). Omit either binding to disable it. The object uses input IDs as keys. In a submitted form, inspection and JSON conversion returned the following values.

```json
{"Customer":"Ana","Quantity":"7","Approved":"True","Day":"2026-12-29","Hour":"13:45","One":"B","Many":"B,R","Empty":""}
```

Read `{"expr":"FormData.Quantity"}` as text and convert it before numeric operations. The toggle returned its configured string, the single choice returned its value and multiple selections returned comma-separated values. The empty text input retained its key. Buttons labeled OK and Other returned their IDs `Accept` and `Decline` in `SelectedButton`. Check the submit ID before using the data. These examples cover submission only.

For an [Input.File](custom-forms.md#select-a-file) named `Attachment`, read `{"expr":"FormData.Attachment"}`. A selection returns a full path as text. An optional empty selection keeps its key and returns an empty string. Check for empty text before using the path.

## Choose an owner and group

| Scope  | Group           | Configuration                                                                                  |
| ------ | --------------- | ---------------------------------------------------------------------------------------------- |
| Global | Input           | Name, type, default where supported, external name, description, sensitivity and optional flag |
| Global | Output          | Name, type, external name, description and sensitivity                                         |
| Global | Flow            | Name, default type, default and sensitivity                                                    |
| Local  | Input or output | Name and sensitivity                                                                           |
| Local  | Flow            | Name, default type, default and sensitivity                                                    |

Use `desktop_variable_create` for an argument. Use actions to produce Flow variables. Main has global scope. Only a locally scoped subflow accepts local arguments.

```json
{
  "session_id": "S",
  "scope": "global",
  "group": "input",
  "name": "CustomerId",
  "data_type": "text",
  "default_value": "123",
  "external_name": "Customer ID",
  "optional": true
}
```

```json
{
  "session_id": "S",
  "scope": "local",
  "subflow": "Calculate",
  "group": "output",
  "name": "Total"
}
```

The Designer initializes external names independently. Supply an explicit external name for predictable integration. Pass literal JSON to `default_value`. Text, number and boolean take matching scalars. Use `list` with an array, `custom_object` with an object and `datatable` with an array of records containing text cells. The native JSON editor can normalize numbers. Browser, Excel, Word, PowerPoint, Outlook and Access instances and Terminal sessions use their lowercase subtype as `data_type` and have no default. Check availability in the installed Designer.

## Inspect and change a variable

Use `desktop_variable_list` for metadata. Check `complete` before inferring absence. Native search and filters can hide rows. Management refuses filtered panels to preserve the current view and avoid acting on a partial list. Clear them in the Designer if necessary. A request's `query` filters the observation only. Use `desktop_variable_inspect` on the selected scope in Ready for configuration.

```json
{ "session_id": "S", "variable_ref": "V", "operation": "properties" }
```

The response identifies the owner and group. Its `content` describes the editor. `default_field` reports a control, which can be empty. A null `has_default` means the editor did not establish default availability. Neither current nor default contents are returned. Sensitive variables also omit external name and description. Use [value inspection](debugging.md#inspect-one-variable) for permitted runtime data.

Use `desktop_variable_edit` for a partial update. Omitted or null settings request no change. An empty string, zero, false and empty collections are explicit values. Changing type can cause the native editor to reset dependent fields. A Blank runtime value is distinct from an omitted setting.

```json
{ "session_id": "S", "variable_ref": "V", "name": "CustomerCode" }
```

Alternatively, identify the current variable directly.

```json
{
  "session_id": "S",
  "target_name": "CustomerCode",
  "scope": "global",
  "group": "input",
  "description": "Customer account identifier"
}
```

### Remove a default

Use `desktop_variable_edit` with a current reference or the direct target fields.

```json
{
  "session_id": "S",
  "target_name": "CustomerId",
  "scope": "global",
  "group": "input",
  "clear_default": true
}
```

The command empties the native Text field of a global input or the Text or Number field of a Flow variable in either scope. In the tested Designer, saving a cleared numeric input produced zero. The server refuses that operation. It leaves the optional flag, type and sensitivity alone unless you explicitly change them. The editor can reject an empty field. An already empty editor requires no write. The empty text field alone cannot establish whether PAD treats it as Blank or an empty string. Check `has_default` for an indeterminate result (`null`).

Omit `default_value` or pass `null` when clearing. A non-null value conflicts with `clear_default: true`. False alone requests no edit. Boolean and structured editors have no verified removal operation here. Use `false`, `[]` or `{}` only to supply those actual values. The server does not emit a Blank expression.

Text confirmation accepts LF and CRLF as equivalent and preserves other whitespace. List and table row order matter. Put the desired column order in the first record of a table and use the same columns across records. Verification checks column order as names first appear. Object property order is immaterial. If the editor rewrites a table unexpectedly, inspect it before retrying.

### Rename or merge

The Designer updates references during rename. With the default `merge_if_exists: false`, a conflicting name returns `NAME_CONFLICT` and preserves both variables. Use `desktop_variable_edit` with explicit consent only when the two variables should become one.

```json
{
  "session_id": "S",
  "target_name": "Client",
  "scope": "global",
  "group": "flow",
  "name": "Customer",
  "merge_if_exists": true
}
```

You can also pass `variable_ref` in place of the target fields. Consent requires `name`. A free name still performs an ordinary rename. Repeating the original name or changing only its capitalization does not request a merge with another row.

Within one global or local scope, the tested Designer offered Continue for Flow with Flow and for Flow with an input or output in either direction. An argument keeps its category. Two arguments cannot merge. Identical names in different local subflows or in global and local scopes do not identify a pair. The server checks both rows and accepts only the specific English confirmation from the bound Designer.

A confirmed merge returns a `VARIABLES_MERGED` warning. Reads and writes can now share the same variable. Review action order, defaults, sensitivity, pins and argument properties. In a Flow merge the source default replaced the destination default and a pin disappeared. PAD can discard protection or metadata. The server does not restore them. Refresh references and inspect the result before making further changes. If the effect is uncertain, do not repeat the merge automatically.

Use `desktop_variable_find_usages` before changes when you need to assess impact. `desktop_variable_delete` accepts the same target fields and confirms deletion of one argument. Existing calls and action references can become invalid. Review the error list afterwards.

In one local Flow test, disabling the last producing action hid the variable even with a remaining read. Re-enabling the action recovered its numeric default with sensitivity off. A later cut and paste restored the action with an empty default. Check sensitivity, pins and defaults after structural edits, including undo and redo.

References belong to one session and observation. Refresh them after changes. A recreated name can describe a different variable. The server compares native row identities for writes by reference. The Designer exposes no durable variable ID. UI virtualization can invalidate a reference even when the name still exists.

## Current values and pins

- Use `desktop_variable_set_pinned` with a target and `pinned` set to true or false.
- Use `desktop_variable_reset` for a Flow variable only when its native reset command is enabled. A configured default alone does not establish availability.
- Use `desktop_variable_clear_values` with only `session_id` to invoke the panel-wide command. This can clear residual values, including pinned previews. Configured defaults remain separate.

The output preview is a current value. Editing defaults does not set arbitrary live values. Run from here with default values is a separate execution choice. Variable management requires an idle Designer and [variable value access](access-policies.md). An enabled command, receipt or closed dialog alone cannot establish a successful run.

Check `status`, `changed` and `dispatched`. For `EFFECT_UNKNOWN`, inspect the draft and any open dialogs before deciding whether another change is necessary. A confirmation that differs from the verified English prompt needs manual review.

## Call a local subflow

Create the callee's arguments first. Use the same action in `desktop_action_serialize` and `desktop_action_insert`.

```json
{
  "actions": {
    "action": "run_subflow",
    "subflow": "Calculate",
    "inputs": { "Price": { "var": "UnitPrice" }, "Qty": 3 },
    "outputs": { "Total": "Result" }
  }
}
```

```text
CALL Calculate Price: UnitPrice Qty: 3 Total=> Result
```

Inputs accept [Classic values and compositions](expressions.md). Pass existing lists, tables and objects by variable. A local subflow can forward a received argument to another local subflow through its own CALL. Only mapped outputs produce caller variables. The compiler processes input reads before output writes. It preserves mapping order within each group. It has no live callee signature. Check the Designer after renaming or removing arguments. An argument-free call to a subflow with required inputs can produce a missing-argument error.
