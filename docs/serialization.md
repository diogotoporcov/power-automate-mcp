# Serialize classic Robin offline

Call `desktop_action_serialize` to generate a complete fragment for classic Sequence flows. The tool runs in Python with packaged data, including when `POWER_AUTOMATE_MCP_DESKTOP=disabled`. It needs no session, Power Automate installation, network, regex engine or clipboard. A successful result establishes only that the fragment passed the supported encoding and boundary checks. Designer acceptance, successful execution and the intended runtime result each need separate evidence.

## Start with one action

Use the same `actions` key for one object or a nonempty array. Only the outer request accepts `context` and `separator`. Supply ordinary JSON objects, never a JSON string containing a document.

```json
{ "actions": { "action": "set", "variable": "Customer", "value": "João" } }
```

```json
{
  "status": "complete",
  "robin": "SET Customer TO $'''João'''",
  "action_count": 1,
  "logical_count": 1,
  "line_count": 1,
  "dependencies": {
    "variables": [],
    "subflows": [],
    "used": [],
    "produced": ["Customer"],
    "unresolved_variables": [],
    "unresolved_subflows": []
  },
  "diagnostics": [],
  "warnings": []
}
```

Inspect the result before passing its `robin` string to [Insert or Replace](../README.md#edit-draft-actions). Both tools also accept directly written Robin. Keep generated text private when the input contains sensitive data.

## Compose a fragment

```json
{
  "actions": [
    { "action": "set", "variable": "Customer", "value": "João" },
    { "action": "set", "variable": "Price", "value": 100 },
    { "action": "set", "variable": "Quantity", "value": 3 },
    { "action": "set", "variable": "Total", "value": { "expr": "Price * Quantity" } },
    { "action": "wait", "seconds": 5 }
  ]
}
```

```text
SET Customer TO $'''João'''
SET Price TO 100
SET Quantity TO 3
SET Total TO Price * Quantity
WAIT 5
```

Generated separators default to CRLF. Set `"separator":"lf"` for LF. There is no terminal newline. Internal LF and CRLF in strings and comments are preserved. Count JSON nodes including nested actions with `action_count`. Count logical positions including generated margins with `logical_count`. Directives and the inline handler belong to their opening action. Use `line_count` for physical lines only.

### Values

- SET and IF operands accept strings, signed 32-bit integers, booleans, `{"var":"Customer"}` or `{"expr":"Price * Quantity"}`. Empty SET text emits `$''''''`. Strings such as `"0012"`, `"False"` and `"Customer"` stay literal. JSON null is unsupported. Supply each special object with exactly one key.
- Enter text with normal JSON escaping. The serializer escapes backslashes and both kinds of quotes for Robin and doubles literal percent signs. It preserves spaces and Unicode. It rejects control characters including tabs, standalone CR, NUL and Unicode line separators.
- Names start with an ASCII letter and contain ASCII letters, digits or underscores. Avoid true, false, null, and, or and not as names. Use exact spelling for dependency matching.
- Arithmetic accepts simple variable names, unsigned decimal integers up to 2147483647 without leading zeros and binary `+`, `-`, `*`, `/`. Spaces are optional between tokens. The tool emits single spaces and preserves operator order. It performs no arithmetic or type inference. Use structured IF comparisons. Calls, parentheses, indexing, free-form Robin and decimal expressions are unsupported.
- WAIT accepts positive integer or fractional seconds through 2147483647, for example `0.3`. A floating-point value must have a fixed-point Python representation. Supply a number directly. SET decimals and WAIT references remain unsupported.

### Dependencies and control flow

```json
{
  "context": { "variables": ["Age"], "subflows": ["Process"], "complete": true },
  "actions": [
    {
      "action": "region",
      "name": "Eligibility",
      "body": [
        {
          "action": "if",
          "condition": { "left": { "var": "Age" }, "operator": ">=", "right": 18 },
          "then": [{ "action": "set", "variable": "Group", "value": "Adult" }],
          "else_if": [
            {
              "condition": { "left": { "var": "Age" }, "operator": ">=", "right": 13 },
              "then": [{ "action": "set", "variable": "Group", "value": "Teen" }]
            }
          ],
          "else": [{ "action": "set", "variable": "Group", "value": "Child" }]
        },
        { "action": "run_subflow", "subflow": "Process" }
      ]
    }
  ]
}
```

```text
**REGION Eligibility
IF Age >= 18 THEN
    SET Group TO $'''Adult'''
ELSE IF Age >= 13 THEN
    SET Group TO $'''Teen'''
ELSE
    SET Group TO $'''Child'''
END
CALL Process
**ENDREGION
```

Supported comparisons are `=`, `<>`, `<`, `>`, `<=` and `>=`. Omit unused branches. Each body is a nonempty array. Nested regions keep their surrounding indentation. Use words separated by single spaces in region names. CALL accepts a simple target without arguments.

`used` and `produced` list unique variable reads and possible writes in traversal order. Disabled assignments do not define a name. A read before a definite assignment requires an external variable. Regions share scope. A name assigned in every branch including ELSE becomes available afterward. Loop variables and assignments inside loops and error blocks stay local for this conservative check. The tool does not predict runtime reachability or effects of subflows.

`variables` and `subflows` list external requirements, including declared ones. The two unresolved lists contain requirements absent from the supplied context. Such names are legal until `context.complete` is true. A closed context rejects undeclared requirements. Supplying a name never verifies its existence in the Designer.

### Loops, comments and error handling

```json
{
  "actions": [
    { "action": "comment", "text": "Start" },
    { "action": "comment", "text": "Phase one\nPhase two" },
    { "action": "loop", "index": "Index", "from": 1, "to": 10, "step": 1, "body": [{ "action": "wait", "seconds": 1 }] },
    { "action": "for_each", "item": "Item", "values": [1, 2], "body": [{ "action": "set", "variable": "Last", "value": { "var": "Item" } }] },
    { "action": "block", "name": "Guard", "handler": "throw_error", "body": [{ "action": "wait", "seconds": 1 }] }
  ]
}
```

```text
# Start
/# Phase one
Phase two#/
LOOP Index FROM 1 TO 10 STEP 1
    WAIT 1
END
LOOP FOREACH Item IN [1, 2]
    SET Last TO Item
END
BLOCK Guard
ON BLOCK ERROR
    THROW ERROR
END
    WAIT 1
END
```

Comments require nonblank text without `/#` or `#/`. Spaces before the closing delimiter belong to the comment text. The native ControlRepository header is reserved. Count upward from nonnegative integers with a positive integer step. For each accepts a nonempty array of nonnegative integers or a reference such as `{"var":"Rows"}`. Only the rethrow handler is enabled. Never supply separate END actions.

### Occurrence metadata

```json
{
  "actions": [
    {"action":"set","variable":"TryCount","value":0,"metadata":{"logging":false,"name":"Initialize","note":"First\nSecond"}},
    {"action":"set","variable":"TryCount","value":1,"metadata":{"enabled":false}}
  ]
}
```

Only SET accepts metadata. Logging off emits `@@EnableLogging: 'False'`. Name and note follow as `@@CustomName` and `@@CustomNote`. Use nonblank values without backslashes. Names are single-line and allow escaped apostrophes. Omit apostrophes in notes. LF and CRLF in a note both emit the doubled escapes in `@@CustomNote: 'One\\r\\nTwo'` to match Designer Copy. Single escapes can display the same note but fail the exact content check after Paste. Set enabled to false for DISABLE alone. Omit logging for the ordinary behavior. Explicit logging on, null properties and directives combined with DISABLE are rejected.

## Text actions

Use canonical IDs and bind outputs explicitly. Every text field accepts a literal or a variable reference. Selectors and switches take literal values. A mode changes the signature for Crop and emits an enum argument for Trim and Change case. Description leaves unspecified choices open. Serialization applies the defaults below.

| Action                          | Parameters                                                                   | Outputs                                        |
| ------------------------------- | ---------------------------------------------------------------------------- | ---------------------------------------------- |
| `text.append_line`              | Required `text`, optional `line`                                             | `result`                                       |
| `text.trim`                     | Optional `text`, `mode` of `start`, `end` or `both` (default)                | `result`                                       |
| `text.reverse`                  | Required `text`                                                              | `result`                                       |
| `text.change_case`              | Optional `text`, `mode` of `upper` (default), `lower`, `title` or `sentence` | `result`                                       |
| `text.crop_text`                | Required `text`, flags according to `mode`, `ignore_case` (default false)    | Optional `result` (text) and `found` (Boolean) |
| [`text.replace`](#replace-text) | `text`, `find`, `replacement` and matching options                           | `result`                                       |

Omitting optional text leaves the argument out. An explicit empty string emits an empty literal. Append inserts CRLF even if the original text already ends in a newline. Case conversion follows the Desktop runtime. Reverse can separate combining marks. Review [compatibility warnings](#compatibility-warnings) before executing a generated fragment.

Crop requires only `end_flag` in `before` (default), only `start_flag` in `after`, and both in `between`. Omit an output key to disable that binding. Test `found` to distinguish a missing delimiter from an empty match.

```json
{
  "actions": {
    "action": "text.crop_text",
    "parameters": { "text": "ABC[123]XYZ", "mode": "between", "start_flag": "[", "end_flag": "]" },
    "outputs": { "result": "Content", "found": "Found" }
  }
}
```

```text
Text.CropText.CropTextBetweenFlags Text: $'''ABC[123]XYZ''' FromFlag: $'''[''' ToFlag: $''']''' IgnoreCase: False CroppedText=> Content IsFlagFound=> Found
```

## Compatibility warnings

On success, `diagnostics` is empty. Each entry in `warnings` identifies a possible runtime issue with a stable code, a JSON Pointer to the input and a message. Review warnings before running the flow. They leave the Robin, counts, dependencies and MCP success status unchanged. Both the structured result and the equivalent text include the list, which is empty when there are no warnings. Clients with a strict response schema should refresh the output schema for `desktop_action_serialize`.

Reverse text preserves the supplied literal. It emits one `REVERSE_SUPPLEMENTARY_UNICODE` warning per literal containing any code point above U+FFFF, including supplementary characters outside the emoji range. Execution stalled on one installation of Power Automate Desktop 2.74.215.26322. The scope of that behavior across versions and environments is unknown. The serializer does not evaluate variable references, even after a literal SET. Check the possible runtime values yourself.

```json
{
  "actions": {
    "action": "text.reverse",
    "parameters": { "text": "A🙂B" },
    "outputs": { "result": "Reversed" }
  }
}
```

```json
{
  "status": "complete",
  "robin": "Text.Reverse Text: $'''A🙂B''' ReversedText=> Reversed",
  "action_count": 1,
  "logical_count": 1,
  "line_count": 1,
  "dependencies": {
    "variables": [],
    "subflows": [],
    "used": [],
    "produced": ["Reversed"],
    "unresolved_variables": [],
    "unresolved_subflows": []
  },
  "diagnostics": [],
  "warnings": [
    {
      "code": "REVERSE_SUPPLEMENTARY_UNICODE",
      "path": "/actions/parameters/text",
      "message": "The Reverse text action may hang during execution when processing certain Unicode characters. This behavior was observed in Power Automate Desktop 2.74.215.26322 and may vary across versions and environments."
    }
  ]
}
```

Warnings follow action traversal and native argument order. A blocking error anywhere discards all accumulated warnings along with the partial fragment. The existing 4 MiB result budget includes both representations and their warnings.

## Replace text

```json
{
  "actions": {
    "action": "text.replace",
    "parameters": {
      "text": "R63",
      "find": "6",
      "replacement": "x",
      "use_regex": true,
      "ignore_case": false,
      "escape_sequences": false
    },
    "outputs": { "result": "R63Result" }
  }
}
```

```text
Text.Replace.ReplaceTextWithRegex Text: $'''R63''' TextToFind: $'''6''' ReplaceWith: $'''x''' IgnoreCase: False ActivateEscapeSequences: False Result=> R63Result
```

Supply an explicit result variable. Each of `text`, `find` and `replacement` accepts a nonempty string or a variable reference. Context checks cover all three references. They cannot establish runtime values or types. All switches default to false. The selector `use_regex` chooses the signature and is never emitted. Both modes support `ignore_case` and `escape_sequences`. The serializer neither evaluates regex nor processes replacement escapes. Use the [regex tools](regex.md) separately to examine matching and substitution.

Literal mode places IgnoreCase before ReplaceWith. The default `comparison_type` is `culture_sensitive`. Choose `ordinal` to compare character codes, for example when a composed accent should match only the same representation. Regex mode uses the observed replacement-first order and rejects `comparison_type`. The catalog description retains its original ordering for both variants.

```json
{
  "actions": {
    "action": "text.replace",
    "parameters": {
      "text": "Aa.a",
      "find": { "var": "Needle" },
      "replacement": { "var": "Substitute" },
      "comparison_type": "ordinal",
      "ignore_case": true
    },
    "outputs": { "result": "Updated" }
  },
  "context": { "variables": ["Needle", "Substitute"], "complete": true }
}
```

```text
Text.Replace.ReplaceText Text: $'''Aa.a''' TextToFind: Needle IgnoreCase: True ReplaceWith: Substitute ActivateEscapeSequences: False ComparisonType: Text.TextComparisonType.Ordinal Result=> Updated
```

On Desktop 2.74.215.26322 (classic Sequence), both argument orders survived Copy and returned `AX.X` when replacing `a` with `X` in `Aa.a` with both switches off. The literal form showed culture-sensitive comparison even when ComparisonType was omitted. Supplying ComparisonType to the regex signature produced an unknown argument error. Saving an action form can rewrite the original Robin.

To remove matches, assign empty text with SET and reference that variable in `replacement`. In the tested Designer, the reference survived saving and reopening the draft. A pasted empty literal removed digits in a regex test, but saving the empty field through the form produced a required-field diagnostic. The serializer rejects empty literal arguments and an omitted replacement.

## Failures and limits

An invalid request produces `status: "invalid"`, null Robin, zero counts, empty dependencies and one blocking diagnostic. Correct it and retry. JSON Pointer paths include zero-based array positions. Unknown keys are reported at their enclosing object so rejected text stays private. Transport-level malformed JSON can fail before this tool runs. Send unique keys because the transport may collapse duplicates.

```json
{
  "code": "INACTIVE_PARAMETER",
  "path": "/actions/2/parameters/comparison_type",
  "message": "Remove this parameter or change the selector."
}
```

Check `UNKNOWN_ACTION` against canonical IDs. `UNSUPPORTED_ACTION` and `UNSUPPORTED_VARIANT` indicate missing emission policy. For `AMBIGUOUS_VARIANT`, supply a selector. `INVALID_ENUM` identifies an unknown choice and `UNSUPPORTED_ENUM` a known choice without a spelling. For `UNRESOLVED_REFERENCE`, check spelling and the complete context. For `UNSUPPORTED_EXPRESSION`, split complex calculations or use directly authored Robin.

These are local budgets for validation, editing compatibility and the duplicated text and structured reply. They do not establish PAD limits.

| Resource                       | Limit                                                                                                                        |
| ------------------------------ | ---------------------------------------------------------------------------------------------------------------------------- |
| Action nodes and nesting       | 500 total, 12 levels including the outer action                                                                              |
| Text or comment                | 32,768 characters per value                                                                                                  |
| Identifier or region name      | 128 characters                                                                                                               |
| Custom name and note           | 128 and 1,024 characters                                                                                                     |
| Arithmetic                     | 512 characters and 63 tokens                                                                                                 |
| Context and collections        | 500 names per list, 500 distinct variable reads, 500 list items                                                              |
| Request guard                  | 64 members per object, 500 items per array, 20,000 visited values, 48 container steps, 1,048,576 string characters in values |
| Generated Robin and MCP result | 512 KiB UTF-8 and 4 MiB serialized tool result                                                                               |

## Enable a catalog variant

1. Follow the [catalog review process](catalog.md). Add the action record and labels using the existing naming and redistribution rules. Preserve selectors, available_when, parameter_order and ordered output IDs in the action record.
2. Add the canonical action ID and variant ID to `src/power_automate_mcp/data/emission.json`. An empty policy enables ordinary nonempty text and boolean literals with required arguments and explicit output names. Leave a variant absent to keep it descriptive.
3. List allowed text references in `references`. Supply reviewed `enums` maps from option IDs to native qualified tokens. Use `defaults` to fill otherwise missing arguments, `fixed` to restrict supported values and `optional` for fields that can remain absent after defaults. Catalog defaults take precedence. Use `order` only for an independently verified permutation. No policy accepts raw source, expressions or executable templates.
4. Record independent form samples before generating fixtures. Vary one control at a time, copy each result immediately and distinguish selector changes from enum tokens. Use `available_when` for exact equality conditions. For a field shared by a subset of variants, map its ID to the applicable variant IDs in the action's `available_in` record. Each `parameter_order` must contain exactly the active native arguments. Optional text also accepts an empty literal. List independently suppressible bindings in `optional_outputs`.
5. Test exact strings, omissions, inactive fields, references and failed batches. Use the [program fixtures](../tests/fixtures/text_programs.json) as examples. Update archive inventories and exercise the installed tools offline. In a disposable classic flow, insert the generated Robin, copy it back, inspect forms and errors, run and check typed results. Save a draft, reopen with a new session and repeat the checks.

Reject structurally invalid requests and restrict confirmed incompatible combinations. When Robin is valid and the evidence is specific to an installation, report a nonblocking compatibility warning. For a supplementary Unicode risk, map the text field to a static code and message under `supplementary_unicode` in the emission policy. Keep input values out of messages.

The synthetic catalog in `tests/python/test_serialization.py` exercises this extension without modifying the emitter. A new syntax family or value kind requires additional reviewed code.
