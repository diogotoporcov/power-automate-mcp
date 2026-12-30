# Serialize classic Robin

[Example coverage](#how-the-examples-were-authored) · [Start with one action](#start-with-one-action) · [Compose a fragment](#compose-a-fragment) · [Text actions](#text-actions) · [Compatibility warnings](#compatibility-warnings) · [Replace text](#replace-text) · [Failures and limits](#failures-and-limits) · [Enable a catalog variant](#enable-a-catalog-variant) · [Additional actions](#additional-actions) · [Desktop data and control flow](#desktop-data-and-control-flow) · [Cross-category programs](#cross-category-programs)

Call `desktop_action_serialize` to generate a complete fragment for classic Sequence flows. The tool runs in Python with packaged data, including when `POWER_AUTOMATE_MCP_DESKTOP=disabled`. It needs no session, Power Automate installation, network, regex engine or clipboard. A successful result establishes only that the fragment passed the supported encoding and boundary checks. Designer acceptance, successful execution and the intended runtime result each need separate evidence.

## Classic desktop actions

Use [email](email.md) and [terminal](terminal-emulation.md) objects through variable references. For [CMD](cmd.md), supply literal percent signs once. For [OCR](ocr.md) predicates, provide a nonempty `then` body and an optional `else` body. The serializer emits the complete conditional. Review the effects of [workstation](workstation.md) actions before running the flow.

## Office and file transfer actions

Bind an output once and pass it as a variable to subsequent operations. Use `excel_instance`, `word_instance` and `ftp_connection` fields with a direct reference such as `{"var":"Book"}`. For complete fragments, see [Excel](excel.md), [Word](word.md) and [FTP](ftp.md). Passwords and key passphrases also require direct references. For worksheet coordinates, `excel_column` accepts column letters or a one-based index and `excel_row` accepts a one-based row. These fields use worksheet limits. Table headers and DataTable selectors have separate rules.

## How the examples were authored

The [Paid Orders](../examples/paid-orders/README.md) draft uses structured actions for the supplied report layout. [File Organizer](../examples/file-organizer/README.md) and [Multi-Format File Processor](../examples/multi-format-file-processor/README.md) combine structured actions with hand-written Robin for operations such as property access and interpolation. Review generated drafts independently. Assistant responses can vary.

## Start with one action

Use the same `actions` key for one object or a nonempty array. Only the outer request accepts `context` and `separator`. Supply ordinary JSON objects, never a JSON string containing a document.

```json
{ "actions": { "action": "set", "variable": "SourceText", "value": "Sample text" } }
```

```json
{
  "status": "complete",
  "robin": "SET SourceText TO $'''Sample text'''",
  "action_count": 1,
  "logical_count": 1,
  "line_count": 1,
  "dependencies": {
    "variables": [],
    "subflows": [],
    "used": [],
    "produced": ["SourceText"],
    "unresolved_variables": [],
    "unresolved_subflows": []
  },
  "diagnostics": [],
  "warnings": []
}
```

Inspect the result before passing its `robin` string to [Insert or Replace](automation.md#edit-draft-actions). Both tools also accept directly written Robin. Keep generated text private when the input contains sensitive data.

## Desktop and web controls

Use an existing control in a catalog action. Look up the action and its parameter IDs with `desktop_action_describe`. See [UI automation](ui-automation.md) and [Browser automation](browser-automation.md) for control variables, window and browser instances, conditions and waits.

Use `element_ref` for one complete native operand. Copy the operand from an existing action with [Read Robin](automation.md#find-navigate-and-copy). Keep the symbol, brackets, quoting and escapes exactly as the Designer supplied them. In JSON, double each backslash.

```json
{
  "actions": {
    "action": "web_automation.click",
    "parameters": {
      "browser": { "var": "Browser" },
      "mouse_click": false,
      "wait_for_page_to_load_timeout": 5,
      "element": { "element_ref": "appmask['Web Page \\'Login\\'']['Button \\'Submit\\'']" }
    }
  }
}
```

```text
WebAutomation.Click.Click BrowserInstance: Browser Control: appmask['Web Page \'Login\'']['Button \'Submit\''] ClickType: WebAutomation.ClickType.LeftClick MouseClick: False WaitForPageToLoadTimeout: 5
```

With `{"element_ref":"Controls['Key']"}`, you declare a native repository operand. With `{"expr":"Controls['Key']"}`, you read the flow variable `Controls`. Both can emit the same Robin. Only the latter declares a variable dependency. Use indexed or property access only where the catalog supports it. Reserve `imgrepo` for image references.

Use `var` for a flow variable that already holds the appropriate control. A string containing a selector cannot supply that control.

```json
{
  "actions": {
    "action": "ui_automation.click",
    "parameters": { "element": { "var": "SubmitControl" } }
  }
}
```

```text
UIAutomation.Click.Click Element: SubmitControl ClickType: UIAutomation.ClickType.LeftClick MousePositionRelativeToElement: UIAutomation.RectangleEdgePoint.MiddleCenter OffsetX: 0 OffsetY: 0
```

The serializer records the control variable as a read. It preserves a native operand verbatim, including percent signs. Neither a repository symbol nor an element name becomes a variable dependency. Headless serialization checks the operand's structure. It cannot check existence, register an element or resolve a management token. The destination must already contain the referenced control. Live insertion supports verified local paths with a screen and a leaf.

### Move mouse to image

[Move mouse to image](https://learn.microsoft.com/en-us/power-automate/desktop-flows/actions-reference/mouseandkeyboard#movemousetoimage) searches visible pixels. Pass one or more existing image operands in search order. Copy them from the destination flow. This example assumes its repository already contains the illustrated marker.

```json
{
  "actions": {
    "action": "mouse_and_keyboard.move_mouse_to_image",
    "parameters": {
      "images": {
        "image_refs": [
          "imgrepo['Marker']"
        ]
      },
      "search_for_image_on": "foreground_window",
      "offset_x": 3,
      "offset_y": -4,
      "timeout": 2
    },
    "outputs": {
      "x": "FoundX",
      "y": "FoundY"
    }
  }
}
```

```text
MouseAndKeyboard.MoveMouseToImage.MoveMouseToImage Images: [imgrepo['Marker']] SearchForImageOn: MouseAndKeyboard.SearchTarget.ForegroundWindow MousePositionOnImage: MouseAndKeyboard.PositionOnImage.MiddleCenter OffsetX: 3 OffsetY: -4 Tolerance: 10 MovementStyle: MouseAndKeyboard.MovementStyle.Instant Occurence: 1 Timeout: 2 SearchAlgorithm: MouseAndKeyboard.ImageFinderAlgorithm.Legacy X=> FoundX Y=> FoundY
```

- Set `search_for_image_on` to `entire_screen` (default) or `foreground_window`. The window must already be in front. Set `search_mode` to `subregion` and supply `x1`, `y1`, `x2` and `y2` relative to that target to limit the search. The default is `whole`.
- Choose `legacy` (Basic) or `template` (Advanced) with `search_algorithm`. Defaults are Basic, tolerance 10 and occurrence 1. Robin spells the occurrence argument `Occurence`. Set `timeout` to zero to disable waiting. The tested Designer defaults to five seconds. Handle missing images as action errors.
- The pointer moves instantly to `middle_center` by default. Choose one of nine anchors with `position_relative_to_image`. Signed offsets move right and down for positive values. Use `movement_style` for animation. Bind optional outputs `x` and `y` to read the resulting screen coordinates.
- Set `send_click` to `true` only when a click is intended. This activates `click_type` and `seconds_before_click`, initially `left_click` and zero. Check the foreground application, match and offsets before enabling clicks.
- Use variables or property and index reads for numeric inputs. Supply literal selectors. Only `image_refs` accepts repository images. Serialization checks the operand syntax offline and emits no repository. Review the actual images and any Designer diagnostics before running. A missing repository entry can leave an invalid action on the canvas with `EFFECT_UNKNOWN`. Inspect the affected range before making further edits.

### Send keys to a UI element

Choose the target with the `variant` of [Send keys](https://learn.microsoft.com/en-us/power-automate/desktop-flows/actions-reference/mouseandkeyboard#sendkeys).

| Variant                                     | Target inputs       |
| ------------------------------------------- | ------------------- |
| `focus_and_send_keys`                       | Foreground window   |
| `focus_and_send_keys_by_control`            | `control`           |
| `focus_and_send_keys_by_instance_or_handle` | `window_instance`   |
| `focus_and_send_keys_by_title_class`        | `title` and `class` |

Use an existing desktop UI element. Pass its complete native operand in `element_ref`, bind the output of [Get UI control](ui-automation.md#reuse-a-desktop-control) to a variable or read a stored control with an access such as `{"expr":"Controls[ControlIndex]"}`. A management token and a selector string are invalid. Check the runtime type separately. The compiler cannot determine whether the destination is a desktop or web control from its name.

This fragment expects a UI control in `CustomerInput` and a record in `Customer`.

```json
{
  "actions": {
    "action": "mouse_and_keyboard.send_keys",
    "parameters": {
      "variant": "focus_and_send_keys_by_control",
      "control": { "var": "CustomerInput" },
      "text_to_send": ["Cliente: ", { "expr": "Customer.Name" }, "{Tab}10%{Enter}"]
    }
  }
}
```

```text
MouseAndKeyboard.SendKeys.FocusAndSendKeysByControl TextToSend: $'''Cliente: %Customer.Name%{Tab}10%%{Enter}''' SendTextAsHardwareKeys: False Control: CustomerInput DelayBetweenKeystrokes: 10
```

Supply nonempty `text_to_send` using the [text editor](expressions.md). A direct variable or expression stays bare. A composition keeps its text envelope even with one expression. Write a literal percent sign once. The Robin codec doubles it and preserves braces.

PAD interprets key notation after evaluating the text, including notation from variables. Check dynamic input before sending it. Tab can move focus and Enter can submit a form. In a multiline field that accepted both keys, `{Tab}` inserted a tab and `{Enter}` inserted a line break. The tested build recognized `{Back}`, `{Delete}`, `{Left}`, `{F6}` and `{Shift}({A})`. It typed `{Backspace}` and `{{Enter}}` literally. To type the seven characters `{Enter}`, three consecutive sends of `{`, `Enter` and `}` worked with stable focus.

All four targets default to 10 ms between keystrokes. Supply a nonnegative integer, variable, property read or indexed read for `delay_between_keystrokes`. Zero requests no additional delay. Actual timing depends on the application and system. The literal Boolean `send_text_as_hardware_keys` defaults to `false`. For ordinary letters the test application received Unicode packets in normal mode and individual letter keys with hardware emulation enabled. Check the keyboard layout and focus before running.

## Compose a fragment

```json
{
  "actions": [
    { "action": "set", "variable": "SourceText", "value": "Sample text" },
    { "action": "set", "variable": "Price", "value": 100 },
    { "action": "set", "variable": "Quantity", "value": 3 },
    { "action": "set", "variable": "Total", "value": { "expr": "Price * Quantity" } },
    { "action": "wait", "seconds": 5 }
  ]
}
```

```text
SET SourceText TO $'''Sample text'''
SET Price TO 100
SET Quantity TO 3
SET Total TO Price * Quantity
WAIT 5
```

Classic reserves `From`, `Input`, `Output` and `To` regardless of case. Use names such as `SourceText` and `CommandOutput` for variable bindings. To read an object key called `Output`, use `{"expr":"Item['Output']"}`. Quoted keys and literal text keep their spelling.

Generated separators default to CRLF. Set `"separator":"lf"` for LF. There is no terminal newline. Internal LF and CRLF in strings and comments are preserved, except that Run .NET script normalizes literal namespace separators to CRLF. Count JSON nodes including nested actions with `action_count`. Count logical positions including generated margins with `logical_count`. Directives and the inline handler belong to their opening action. Use `line_count` for physical lines only.

### Values

- SET and IF operands accept strings, signed 32-bit integers, finite fixed-point numbers (integral floats share the signed integer limits), booleans, `{"var":"SourceText"}` or `{"expr":"Price * Quantity"}`. Empty SET text emits `$''''''`. Strings such as `"0012"`, `"False"` and `"SourceText"` stay literal. JSON null is unsupported. Supply each special object with exactly one key.
- Enter text with normal JSON escaping. The serializer escapes backslashes and both kinds of quotes for Robin and doubles literal percent signs. It preserves spaces and Unicode. It rejects standalone CR, NUL and Unicode line separators. Source, multiline and SQL editors also accept tabs.
- Names start with an ASCII letter and contain ASCII letters, digits or underscores. Avoid `true`, `false`, `null`, `and`, `or`, `not`, `mod` and `label` as names. Use exact spelling for dependency matching.
- Use [Classic expressions and text](expressions.md) for nested access, calculations and predicates. SET values and compatible catalog fields accept a flat array such as `["Total: ", {"expr":"Price * Quantity"}]`. A one-expression array still emits text.
- WAIT accepts positive integer or fractional seconds through 2147483647, for example `0.3`. A floating-point value must have a fixed-point Python representation. Supply a number directly. WAIT references remain unsupported. Decimal literals use the JSON number value with a dot. Keep identifiers and high-precision numbers as text when spelling or precision matters.

### Dependencies and control flow

```json
{
  "context": { "variables": ["Value"], "subflows": ["Process"], "complete": true },
  "actions": [
    {
      "action": "region",
      "name": "Classification",
      "body": [
        {
          "action": "if",
          "condition": { "left": { "var": "Value" }, "operator": ">=", "right": 18 },
          "then": [{ "action": "set", "variable": "Group", "value": "High" }],
          "else_if": [
            {
              "condition": { "left": { "var": "Value" }, "operator": ">=", "right": 13 },
              "then": [{ "action": "set", "variable": "Group", "value": "Medium" }]
            }
          ],
          "else": [{ "action": "set", "variable": "Group", "value": "Low" }]
        },
        { "action": "run_subflow", "subflow": "Process" }
      ]
    }
  ]
}
```

```text
**REGION Classification
IF Value >= 18 THEN
    SET Group TO $'''High'''
ELSE IF Value >= 13 THEN
    SET Group TO $'''Medium'''
ELSE
    SET Group TO $'''Low'''
END
CALL Process
**ENDREGION
```

Supported comparisons are `=`, `<>`, `<`, `>`, `<=` and `>=`. Omit unused branches. Each body is a nonempty array. Nested regions keep their surrounding indentation. Use words separated by single spaces in region names. CALL accepts a simple target with optional [named inputs and outputs](variables.md#call-a-local-subflow). Input expressions read caller variables before output assignments. Argument labels add no variable dependencies.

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

Comments require nonblank text without `/#` or `#/`. Spaces before the closing delimiter belong to the comment text. The native ControlRepository header is reserved. Use signed integer bounds and a nonzero step directed toward the end. Each of these fields also accepts a variable reference. For each accepts a nonempty array of integers and strings or a reference such as `{"var":"Rows"}`. Only the rethrow handler is enabled. Never supply separate END actions.

### Occurrence metadata

```json
{
  "actions": [
    {"action":"set","variable":"TryCount","value":0,"metadata":{"logging":false,"name":"Initialize","note":"First\nSecond"}},
    {"action":"set","variable":"TryCount","value":1,"metadata":{"enabled":false}}
  ]
}
```

SET accepts the following occurrence properties. Logging off emits `@@EnableLogging: 'False'`. Name and note follow as `@@CustomName` and `@@CustomNote`. Use nonblank values without backslashes. Names are single-line and allow escaped apostrophes. Omit apostrophes in notes. LF and CRLF in a note both emit the doubled escapes in `@@CustomNote: 'First\\r\\nSecond'` to match Designer Copy. Single escapes can display the same note but fail the exact content check after Paste. Set enabled to false for DISABLE alone. Omit logging for the ordinary behavior. Explicit logging on, null properties and directives combined with DISABLE are rejected.

[Run .NET script](dotnet-script.md#description-and-action-note) also accepts `metadata.note`. Its `parameters.description` is a separate script summary. The two directives precede the same logical action. Other catalog actions do not inherit these properties.

## Text actions

Use canonical IDs and bind outputs explicitly. The Text actions below accept literal text or variable references for text inputs. Selectors and switches take literal values. A mode changes the signature for Crop and emits an enum argument for Trim and Change case. Description leaves unspecified choices open. Serialization applies the defaults below.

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

Consult the [compatibility register](compatibility.md) for tested builds, evidence, alternatives and revalidation criteria.

On success, `diagnostics` is empty. Each entry in `warnings` identifies a possible runtime issue with a stable code, a JSON Pointer to the input and a message. Review warnings before running the flow. They leave the Robin, counts, dependencies and MCP success status unchanged. Both the structured result and the equivalent text include the list, which is empty when there are no warnings. Clients with a strict response schema should refresh the output schema for `desktop_action_serialize`.

When two or more active outputs of one action target the same variable, the serializer emits `DUPLICATE_OUTPUT_VARIABLE` with the following message.

> Multiple outputs of the same action are assigned to the same variable. This may result in inconsistent behavior.

Only bindings emitted for the selected variant are active. Omit an optional output to disable it. A name left in a disabled Designer field has no effect on this check. Required bindings still need a name. The `enabled` metadata on SET applies to that assignment alone.

The check ignores case within the supported ASCII names. It reports each repeated variable once per action, at its second binding in Robin order. Reusing a variable in another action or reading it as input is valid. The serializer keeps the original names and order. Choose distinct names yourself if you need each result. Avoid relying on an assignment order at runtime.

This request succeeds with one warning at `/actions/0/outputs/file_name_without_extension` and retains all three bindings.

```json
{
  "actions": [
    {
      "action": "file.get_path_part",
      "parameters": { "file": "C:\\Temp\\file.csv" },
      "outputs": {
        "file_name": "Result",
        "file_name_without_extension": "Result",
        "extension": "Result"
      }
    }
  ]
}
```

```json
{
  "status": "complete",
  "robin": "File.GetPathPart File: $'''C:\\\\Temp\\\\file.csv''' FileName=> Result FileNameWithoutExtension=> Result Extension=> Result",
  "action_count": 1,
  "logical_count": 1,
  "line_count": 1,
  "dependencies": {
    "variables": [],
    "subflows": [],
    "used": [],
    "produced": [
      "Result"
    ],
    "unresolved_variables": [],
    "unresolved_subflows": []
  },
  "diagnostics": [],
  "warnings": [
    {
      "code": "DUPLICATE_OUTPUT_VARIABLE",
      "path": "/actions/0/outputs/file_name_without_extension",
      "message": "Multiple outputs of the same action are assigned to the same variable. This may result in inconsistent behavior."
    }
  ]
}
```

This request omits the optional stem and uses distinct names. It succeeds without a warning.

```json
{
  "actions": {
    "action": "file.get_path_part",
    "parameters": { "file": "C:\\Temp\\file.csv" },
    "outputs": { "file_name": "FileName", "extension": "Extension" }
  }
}
```

```text
File.GetPathPart File: $'''C:\\Temp\\file.csv''' FileName=> FileName Extension=> Extension
```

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

For `web.invoke_web_service`, a GET with a nonempty literal or a variable reference in `request_body` emits `HTTP_GET_REQUEST_BODY_MAY_BE_IGNORED` at that parameter. Designer 2.74.215.26322 retained the body in Robin, but the loopback server received no body in five tests covering file, folder and authenticated destinations. The same warning applies preventively to the plain `request` variant. Omitting the body or supplying an empty string produces no warning. The serializer preserves the method and body. The warning never reproduces request data.

Warnings follow action traversal and native argument order. A blocking error anywhere discards all accumulated warnings along with the partial fragment. The existing 4 MiB result budget includes both representations and their warnings.

## Replace text

```json
{
  "actions": {
    "action": "text.replace",
    "parameters": {
      "text": "A63",
      "find": "6",
      "replacement": "x",
      "use_regex": true,
      "ignore_case": false,
      "escape_sequences": false
    },
    "outputs": { "result": "Result" }
  }
}
```

```text
Text.Replace.ReplaceTextWithRegex Text: $'''A63''' TextToFind: $'''6''' ReplaceWith: $'''x''' IgnoreCase: False ActivateEscapeSequences: False Result=> Result
```

Supply an explicit result variable. Each of `text`, `find` and `replacement` accepts a nonempty string or a variable reference. Context checks cover all three references. They cannot establish runtime values or types. All switches default to false. The selector `use_regex` chooses the signature and is never emitted. Both modes support `ignore_case` and `escape_sequences`. The serializer neither evaluates regex nor processes replacement escapes. Use the [regex tools](regex.md) separately to examine matching and substitution.

Literal mode places IgnoreCase before ReplaceWith. The default `comparison_type` is `culture_sensitive`. Choose `ordinal` to compare character codes, for example when a composed accent should match only the same representation. Regex mode uses replacement-first order and rejects `comparison_type`. The catalog description retains its original ordering for both variants.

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

In classic Sequence flows on Desktop 2.74.215.26322, replacing `a` with `X` in `Aa.a` with both switches off returns `AX.X`. Omit ComparisonType in regex mode to avoid an unknown argument error. Saving an action form can rewrite the original Robin.

To remove matches, assign empty text with SET and reference that variable in `replacement`. Saving an empty field through the form can trigger a [required-field error](compatibility.md#pad-003). The serializer rejects empty literal arguments and an omitted replacement.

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
| Expression bodies              | 512 characters, 63 tokens and 16 parsing levels                                                                              |
| Context and collections        | 500 names per list, 500 distinct variable reads, 500 list items                                                              |
| Request guard                  | 64 members per object, 500 items per array, 20,000 visited values, 48 container steps, 1,048,576 string characters in values |
| Generated Robin and MCP result | 512 KiB UTF-8 and 4 MiB serialized tool result                                                                               |

## Enable a catalog variant

1. Follow the [catalog review process](catalog.md). Add the action record and labels using the existing naming and redistribution rules. Preserve selectors, available_when, parameter_order and ordered output IDs in the action record.
2. In the action JSON, omit `emission` on a descriptive-only variant. Add `"emission": {}` to opt into default behavior, including required arguments and explicit output names. Supply a populated object for reviewed exceptions or additional bindings. Explicit null and unknown fields are invalid. The loader checks the policy against that variant. Clients cannot supply policies in tool calls.
3. List allowed variable references in `references`. Supply reviewed `enums` maps from option IDs to native qualified tokens. Use `defaults` to fill otherwise missing arguments, `fixed` to restrict supported values and `optional` for fields that can remain absent after defaults. Catalog defaults take precedence. Use `order` only for an independently verified permutation. Declare [editor profiles](decisions/0014-expression-boundaries.md) such as `"editors":{"text":"text"}` to enable expression and composition inputs. Keep executable code and templates out of policy definitions.
4. Record independent form samples before generating fixtures. Vary one control at a time, copy each result immediately and distinguish selector changes from enum tokens. Use `available_when` for exact equality conditions. For a field shared by a subset of variants, map its ID to the applicable variant IDs in the action's `available_in` record. Each `parameter_order` must contain exactly the active native arguments. Optional text also accepts an empty literal. List independently suppressible bindings in `optional_outputs`.
5. Test exact strings, omissions, inactive fields, references and failed batches. Use the [program fixtures](../tests/fixtures/text_programs.json) as examples. Update archive inventories and exercise the installed tools in headless mode. In a disposable classic flow, insert the generated Robin, copy it back, inspect forms and errors, run and check typed results. Save a draft, reopen with a new session and repeat the checks.

Reject structurally invalid requests and restrict confirmed incompatible combinations. When Robin is valid and the evidence is specific to an installation, report a nonblocking compatibility warning. For a supplementary Unicode risk, map the text field to a static code and message under `supplementary_unicode` in the emission policy. Keep input values out of messages.

The synthetic catalog in `tests/python/test_serialization.py` exercises this extension without modifying the emitter. A new syntax family or value kind requires additional reviewed code.

## Additional actions

Use `desktop_action_search` for a display label or AutomationId and `desktop_action_describe` for argument types, choices, defaults and output IDs. Supply `variant` in `inputs` to narrow a description and in `parameters` to select a serializer variant. Omit it for single-signature records. Inactive inputs and bindings fail the request. Supply only the desired output names for the following records. Some fields have no verified default and require an explicit value.

| Action                                       | Variant         | Active arguments in emission order                                                                      | Bindings                      |
| -------------------------------------------- | --------------- | ------------------------------------------------------------------------------------------------------- | ----------------------------- |
| `if_system.if_process`                       | absent          | process_name                                                                                            | -                             |
| `if_system.if_process`                       | running         | process_name                                                                                            | -                             |
| `if_system.if_process`                       | absent_user     | process_user, process_name                                                                              | -                             |
| `if_system.if_process`                       | running_user    | process_user, process_name                                                                              | -                             |
| `system.delete_environment_variable`         | -               | name, type                                                                                              | -                             |
| `system.get_environment_variable`            | inherited       | name                                                                                                    | value                         |
| `system.get_environment_variable`            | scoped          | scope, name                                                                                             | value                         |
| `system.ping`                                | -               | host_name, timeout                                                                                      | ping_result, round_trip_time  |
| `system.run_application`                     | immediate       | window_style?, working_directory?, application_path, command_line_arguments?                            | process_id                    |
| `system.run_application`                     | completion      | window_style?, working_directory?, application_path, command_line_arguments?, timeout                   | process_id, exit_code         |
| `system.run_application`                     | load            | window_style?, working_directory?, application_path, command_line_arguments?, timeout                   | window_handle, process_id     |
| `system.set_environment_variable`            | -               | name, value, type                                                                                       | -                             |
| `system.terminate_process`                   | id              | process_id                                                                                              | -                             |
| `system.terminate_process`                   | id_user         | process_user, process_id                                                                                | -                             |
| `system.terminate_process`                   | name            | process_name                                                                                            | -                             |
| `system.terminate_process`                   | name_user       | process_user, process_name                                                                              | -                             |
| `text.convert_date_time_to_text`             | custom          | custom_format, date_time                                                                                | result                        |
| `text.convert_date_time_to_text`             | standard        | date_time, standard_format                                                                              | result                        |
| `text.convert_text_to_date_time`             | standard        | text                                                                                                    | date_time                     |
| `text.convert_text_to_date_time`             | custom          | text, custom_format                                                                                     | date_time                     |
| `text.create_html_content`                   | -               | html_editor                                                                                             | html_content                  |
| `text.escape_for_regular_expression`         | -               | text                                                                                                    | escaped_text                  |
| `text.from_number`                           | -               | number, decimal_places, use_thousands_separator                                                         | formatted_number              |
| `text.get_subtext`                           | position_length | text, character_position, number_of_chars                                                               | subtext                       |
| `text.get_subtext`                           | position        | text, character_position                                                                                | subtext                       |
| `text.get_subtext`                           | length          | text, number_of_chars                                                                                   | subtext                       |
| `text.get_subtext`                           | whole           | text                                                                                                    | subtext                       |
| `text.join_text`                             | none            | list                                                                                                    | result                        |
| `text.join_text`                             | custom          | list, custom_delimiter                                                                                  | result                        |
| `text.join_text`                             | standard        | list, standard_delimiter, delimiter_times?                                                              | result                        |
| `text.pad`                                   | -               | text?, pad_position, total_length, padding_text                                                         | padded_text                   |
| `text.parse_text`                            | literal_all     | starting_position?, text, text_to_find, ignore_case?                                                    | occurrence_positions          |
| `text.parse_text`                            | literal_first   | text, text_to_find, starting_position?, ignore_case?                                                    | occurrence_position           |
| `text.parse_text`                            | regex_all       | starting_position?, text, text_to_find, ignore_case?                                                    | occurrence_positions, matches |
| `text.parse_text`                            | regex_first     | starting_position?, text, text_to_find, ignore_case?                                                    | occurrence_position, match    |
| `text.random`                                | -               | use_upper_case_letters, use_lower_case_letters, use_digits, use_symbols, minimum_length, maximum_length | random_text                   |
| `text.recognize_entities_in_text`            | -               | text, mode, language                                                                                    | recognized_entities           |
| `text.split_text`                            | standard        | text, standard_delimiter, delimiter_times?                                                              | result                        |
| `text.split_text`                            | interval        | split_interval, text                                                                                    | result                        |
| `text.split_text`                            | custom          | text, is_reg_ex?, custom_delimiter                                                                      | result                        |
| `text.to_number`                             | -               | text                                                                                                    | number                        |
| `variables.add_item_to_list`                 | -               | item, list                                                                                              | -                             |
| `variables.clear_list`                       | -               | list                                                                                                    | -                             |
| `variables.convert_custom_object_to_json`    | -               | custom_object                                                                                           | json                          |
| `variables.convert_json_to_custom_object`    | -               | json                                                                                                    | custom_object                 |
| `variables.create_new_list`                  | -               | -                                                                                                       | list                          |
| `variables.decrease_variable`                | -               | value, decrement_value                                                                                  | -                             |
| `variables.find_common_list_items`           | -               | first_list, second_list                                                                                 | output_list                   |
| `variables.generate_random_number`           | multiple        | minimum_value, numbers_count, maximum_value, allow_duplicates?                                          | random_numbers                |
| `variables.generate_random_number`           | single          | minimum_value, maximum_value                                                                            | random_number                 |
| `variables.increase_variable`                | -               | value, increment_value                                                                                  | -                             |
| `variables.merge_lists`                      | -               | first_list, second_list                                                                                 | output_list                   |
| `variables.remove_duplicate_items_from_list` | -               | list, ignore_case?                                                                                      | -                             |
| `variables.remove_item_from_list`            | index           | item_index, list                                                                                        | -                             |
| `variables.remove_item_from_list`            | value           | list, item_match_all_occurrences?, item                                                                 | -                             |
| `variables.reverse_list`                     | -               | list                                                                                                    | -                             |
| `variables.shuffle_list`                     | -               | list                                                                                                    | -                             |
| `variables.sort_list`                        | simple          | list                                                                                                    | -                             |
| `variables.sort_list`                        | property        | sort_direction1?, sort_direction3?, sort_direction2?, property1, list, property3?, property2?           | -                             |
| `variables.subtract_lists`                   | -               | first_list, second_list                                                                                 | output_list                   |
| `variables.truncate_number`                  | decimal         | number                                                                                                  | result                        |
| `variables.truncate_number`                  | integer         | number                                                                                                  | result                        |
| `variables.truncate_number`                  | round           | number, decimal_places                                                                                  | result                        |
| `wait_system.wait_for_process`               | start           | process_name                                                                                            | -                             |
| `wait_system.wait_for_process`               | stop            | process_name                                                                                            | -                             |
| `wait_system.wait_for_process`               | start_user      | process_user, process_name                                                                              | -                             |
| `wait_system.wait_for_process`               | stop_user       | process_user, process_name                                                                              | -                             |

Random number and text bounds are inclusive. Known inverted bounds and requests for more distinct integers than the interval contains produce `INVALID_RANGE`. Dynamic endpoints defer these checks to runtime.

A question mark marks an optional argument or a field with a default. Boolean flags and enums require literals. The remaining native inputs in this table accept variable references. Check each action’s contract for structured fields and literal-only metadata. List, custom object, datetime and mutation targets require references. SourceText types describe the expected value at runtime. A reference validates only the identifier and its availability. JSON conversion takes encoded JSON text. Pass its result by reference for the inverse conversion. Entity recognition returns an opaque table. A variable in `html_editor` supplies the entire markup string. A percent sign in literal markup stays literal.

List actions with a single list target in Variables read and modify it. Merge, subtraction and common items write separate lists. Increment and decrement also report their target in both `used` and `produced`. The following program preserves repeated items and produces `Item A|Item B|Item A`.

```json
{
  "actions": [
    {
      "action": "text.split_text",
      "parameters": {
        "variant": "custom",
        "text": " Item A , Item B , Item A ",
        "custom_delimiter": ","
      },
      "outputs": {
        "result": "Parts"
      }
    },
    {
      "action": "variables.create_new_list",
      "parameters": {},
      "outputs": {
        "list": "CleanItems"
      }
    },
    {
      "action": "for_each",
      "item": "Part",
      "values": {
        "var": "Parts"
      },
      "body": [
        {
          "action": "text.trim",
          "parameters": {
            "text": {
              "var": "Part"
            }
          },
          "outputs": {
            "result": "Clean"
          }
        },
        {
          "action": "variables.add_item_to_list",
          "parameters": {
            "list": {
              "var": "CleanItems"
            },
            "item": {
              "var": "Clean"
            }
          },
          "outputs": {}
        }
      ]
    },
    {
      "action": "text.join_text",
      "parameters": {
        "variant": "custom",
        "list": {
          "var": "CleanItems"
        },
        "custom_delimiter": "|"
      },
      "outputs": {
        "result": "Joined"
      }
    }
  ]
}
```

```text
Text.SplitText.SplitWithDelimiter Text: $''' Item A , Item B , Item A ''' IsRegEx: False CustomDelimiter: $''',''' Result=> Parts
Variables.CreateNewList List=> CleanItems
LOOP FOREACH Part IN Parts
    Text.Trim Text: Part TrimOption: Text.TrimOption.Both TrimmedText=> Clean
    Variables.AddItemToList Item: Clean List: CleanItems
END
Text.JoinText.JoinWithCustomDelimiter List: CleanItems CustomDelimiter: $'''|''' Result=> Joined
```

### Conditional and loop syntax

Use the structural action names directly. The Actions panel also exposes these language constructs. Catalog search covers module signatures. Set variable uses `set`. An `if` includes `condition`, `then`, optional ordered `else_if` branches and optional `else`. The process predicate `if_system.if_process` uses the table parameters and requires `then`, with optional `else`. Wait for process emits a WAIT predicate. Its observed form has no timeout field.

Use `=`, `<>`, `<`, `<=`, `>` or `>=` with two operands. Text predicates `contains`, `starts_with`, `ends_with` and their `not_` forms take `left`, `right` and optional `ignore_case`. Supply only `left` and `operator` for `is_empty`, `is_not_empty`, `is_blank` and `is_not_blank`. A `switch` takes ordered comparison cases and an optional default body. Cases accept the same operators. Supply `value` for binary cases and omit it for unary tests. Only text predicates accept `ignore_case`. The first matching case runs. Names must be defined along every path that reaches the next statement. A branch ending in an unconditional loop transfer drops out of that intersection. Without a fallback, the unmatched path remains possible. Loop bodies never guarantee assignments outside the loop. Unreachable statements still undergo structural validation and emission but add no dependencies.

Use `loop_condition` with a condition and a body. Check dynamic steps and termination before running. A `next_loop` or `exit_loop` targets the nearest enclosing loop through intermediate branches and regions. Standalone transfers fail with `INVALID_STRUCTURE`. This example collects 1, 3 and 4.

```json
{
  "actions": [
    {
      "action": "variables.create_new_list",
      "parameters": {},
      "outputs": {
        "list": "Processed"
      }
    },
    {
      "action": "loop",
      "index": "Counter",
      "from": 1,
      "to": 5,
      "step": 1,
      "body": [
        {
          "action": "if",
          "condition": {
            "left": {
              "var": "Counter"
            },
            "operator": "=",
            "right": 2
          },
          "then": [
            {
              "action": "next_loop"
            }
          ]
        },
        {
          "action": "if",
          "condition": {
            "left": {
              "var": "Counter"
            },
            "operator": "=",
            "right": 5
          },
          "then": [
            {
              "action": "exit_loop"
            }
          ]
        },
        {
          "action": "switch",
          "value": {
            "var": "Counter"
          },
          "cases": [
            {
              "operator": "=",
              "value": 1,
              "body": [
                {
                  "action": "variables.add_item_to_list",
                  "parameters": {
                    "list": {
                      "var": "Processed"
                    },
                    "item": 1
                  },
                  "outputs": {}
                }
              ]
            },
            {
              "operator": "=",
              "value": 3,
              "body": [
                {
                  "action": "variables.add_item_to_list",
                  "parameters": {
                    "list": {
                      "var": "Processed"
                    },
                    "item": 3
                  },
                  "outputs": {}
                }
              ]
            }
          ],
          "default": [
            {
              "action": "variables.add_item_to_list",
              "parameters": {
                "list": {
                  "var": "Processed"
                },
                "item": {
                  "var": "Counter"
                }
              },
              "outputs": {}
            }
          ]
        }
      ]
    },
    {
      "action": "text.join_text",
      "parameters": {
        "variant": "custom",
        "list": {
          "var": "Processed"
        },
        "custom_delimiter": "|"
      },
      "outputs": {
        "result": "TraceText"
      }
    }
  ]
}
```

```text
Variables.CreateNewList List=> Processed
LOOP Counter FROM 1 TO 5 STEP 1
    IF Counter = 2 THEN
        NEXT LOOP
    END
    IF Counter = 5 THEN
        EXIT LOOP
    END
    SWITCH Counter
        CASE = 1
            Variables.AddItemToList Item: 1 List: Processed
        CASE = 3
            Variables.AddItemToList Item: 3 List: Processed
        DEFAULT
            Variables.AddItemToList Item: Counter List: Processed
    END
END
Text.JoinText.JoinWithCustomDelimiter List: Processed CustomDelimiter: $'''|''' Result=> TraceText
```

### Compatibility and verification

On classic PAD 2.74.215.26322, parse positions use UTF-16 units and a regex split can retain captured delimiters. Treat random output as a set of constraints. String conversions depend on culture. Successful serialization does not verify regex syntax, JSON validity, object shape, reference types, application paths or privileges. Review process and environment operations before execution. Bound waits independently.

The expanded description response adds parameter and output families. Consumers with exhaustive enum handling should update before reading new records. The serializer accepts additional nodes and wider numeric inputs. Earlier IDs and warning behavior remain available.

### PDF, mouse and keyboard, cryptography and scripting

These four groups contain 32 actions and 68 serializable signatures. The [native action fixtures](../tests/fixtures/native_actions.json) cover 67 signatures. The [Run .NET script fixtures](../tests/fixtures/dotnet_script.json) cover the remaining signature with multiple Designer captures for C# and VB.NET. Use `desktop_action_serialize` to generate a fragment. Searching, describing and serializing leave the desktop and files untouched. Review scripts and input actions before running a flow.

| Designer group                                                                                                          | Actions | Serializable signatures | Scope                                                                                                                                                                                                                                                                                 |
| ----------------------------------------------------------------------------------------------------------------------- | ------- | ----------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| [PDF](https://learn.microsoft.com/en-us/power-automate/desktop-flows/actions-reference/pdf)                             | 5       | 11                      | Extract embedded text, tables or images from all pages, one page or a range. Split pages with a selection such as `1,3-5`. Merge from a list reference and [verify document order](compatibility.md#pad-005).                                                                         |
| [Mouse and keyboard](https://learn.microsoft.com/en-us/power-automate/desktop-flows/actions-reference/mouseandkeyboard) | 13      | 23                      | Mouse position and movement, clicks, keys, keyboard identifiers and waits. Windows OCR supports waiting for text on the entire screen. All four [Send keys targets](#send-keys-to-a-ui-element) support emission. [Move mouse to image](#move-mouse-to-image) can also click a match. |
| [Cryptography](https://learn.microsoft.com/en-us/power-automate/desktop-flows/actions-reference/cryptography)           | 8       | 20                      | AES with optional salt and initialization vector, hashes and keyed hashes. Match the encoding to the file contents. Supply keys, salt, initialization vectors and PDF passwords by variable reference.                                                                                |
| [Scripting](https://learn.microsoft.com/en-us/power-automate/desktop-flows/actions-reference/scripting)                 | 6       | 14                      | DOS commands with optional working directory and code page, VBScript, JavaScript, PowerShell, Python and Run .NET script (C# and VB.NET). Choose a timeout variant where available.                                                                                                   |

For example, extract the text layer of one PDF page. Scanned pages may require separate OCR.

```json
{
  "actions": {
    "action": "pdf.extract_text_from_pdf",
    "parameters": {
      "variant": "extract_text_from_page",
      "pdf_file": { "var": "Document" },
      "page_number": 1,
      "detect_layout": true
    },
    "outputs": { "extracted_text": "DocumentText" }
  }
}
```

```text
Pdf.ExtractTextFromPDF.ExtractTextFromPage PDFFile: Document DetectLayout: True PageNumber: 1 ExtractedText=> DocumentText
```

For [Run .NET script](dotnet-script.md), use `dotnet_parameters` with ordered `items` for typed bindings. The script, imports and DLL root accept literal text, a direct variable or a [composition](expressions.md) with ordered segments. The description and action note accept only literal text. Pass scalar choices to `desktop_action_describe` and structured values to `desktop_action_serialize`.

For `scripting.run_python_script`, select `ironpython_27`, `ironpython_34` or `cpython`. Only `cpython` takes a required `python_path` pointing to the installation folder. [Desktop release 2607](https://learn.microsoft.com/en-us/power-platform/released-versions/power-automate-desktop/2607) introduced support for CPython 3.7 and later. The engine runs inside the desktop flow independently of the Python environment hosting the MCP server.

```json
{
  "actions": {
    "action": "scripting.run_python_script",
    "parameters": {
      "variant": "cpython",
      "python_path": { "var": "PythonFolder" },
      "module_folder_paths": { "var": "ModuleFolders" },
      "python_code": "print(42)"
    },
    "outputs": { "script_output": "PythonScriptOutput", "script_error": "ScriptError" }
  }
}
```

```text
Scripting.RunPythonScript.RunPythonScriptCPython PythonPath: PythonFolder PythonCode: $'''print(42)''' ModuleFolderPaths: ModuleFolders ScriptOutput=> PythonScriptOutput ScriptError=> ScriptError
```

Omit `module_folder_paths` or supply a reference to a list of folders. Script strings preserve line breaks and literal percent signs. Use `{"var":"Code"}` to supply the entire source from a flow variable. A string containing `%Code%` stays literal.

## Desktop data and control flow

Use `parameters.variant` when the action defines a variant selector. Supply the active native inputs and output variable names for that variant. A parameter hidden by another variant is invalid even when its value is false. The [signature examples](../tests/fixtures/desktop_actions.json) show complete requests with their native argument order.

- File and folder fields accept paths and variable references. Collection and archive sources also accept references to collections. Use references for binary data, XML documents and nodes, lists and DataTables. File lists, folder lists and XML node lists describe what an action produces. The serializer checks the reference shape and availability, while Designer checks the actual object. A type in a description expresses the expected value family.
- For file, folder, service and safe stop predicates, provide `then` and optionally `else`. File and service waits accept an optional top-level positive `timeout_seconds` or a reference. A service installation test can depend on its display name. State tests use the technical name. Start, stop, pause and resume were checked through insertion and recopy only.
- For `web.invoke_web_service`, combine a destination (response text, file or directory), an authentication mode and a request mode. Each combination selects one of 30 signatures. The ordinary request mode takes `method` from `get`, `head`, `delete`, `options`, `patch`, `connect` or `trace`. POST and PUT have dedicated text and upload modes. Include query parameters in the URL. Custom headers and a text request body are optional where active. Upload uses `attachments`, a DataTable reference with Name and Attachment columns. Bind response headers, status and the selected text or file output. For `web.download_from_web`, choose one of 12 GET or POST signatures by destination and authentication. Where a POST table is required, supply a reference. Keep credentials out of literal examples and logs.
- Use [Display custom form](#display-a-custom-form) to collect values by component ID. For a Power Fx formula in a Classic flow, see [Evaluate a Power Fx formula](expressions.md#evaluate-a-power-fx-formula).
- For `variables.filter_list`, provide a source reference and one or more rules. Reuse the comparison, text or unary operators of a condition. Omit `value` for unary tests. Supply `join` as `and` or `or` after the first rule. The case flag defaults to false. Filtering creates a list and leaves the source available.
- XML edits count as both a read and a write of the target. XPath validity, namespace resolution and matching nodes depend on the document. Clipboard actions run inside the flow. Copying a Robin fragment during editing uses a separate operation and captures the result immediately.
- Date and time support includes signed offsets and date differences. The Designer can display a [deprecation notice for Specific time zone](compatibility.md#pad-004). Only the `current` variant emits `SPECIFIC_TIME_ZONE_DEPRECATION`.

### Call a desktop flow

Use the Run flow category to add a call to a Classic program. Select the target in the Designer and copy the configured action. Take `desktop_flow.id` from `FlowId` and `desktop_flow.name` from `@@flowname`. Replace the synthetic GUID and name below. A Console `flow_ref` belongs to its connection and cannot supply this GUID. The compiler works offline and never resolves names. The captured reference has no environment field.

```json
{
  "actions": {
    "action": "language_constructs.run_flow",
    "parameters": {
      "desktop_flow": {
        "id": "00000000-0000-4000-8000-000000000001",
        "name": "Example"
      },
      "inputs": {
        "CustomerId": {
          "var": "CurrentCustomer"
        },
        "Quantity": 3,
        "Description": [
          "Customer: ",
          {
            "expression": "Customer.Name"
          }
        ]
      }
    },
    "outputs": {
      "Total": "CalculatedTotal"
    }
  }
}
```

```text
@@flowname: 'Example'
External.RunFlow FlowId: '00000000-0000-4000-8000-000000000001' WaitToComplete: True @CustomerId: CurrentCustomer @Quantity: 3 @Description: $'''Customer: %Customer.Name%''' @Total=> CalculatedTotal
```

Use the argument token following `@` exactly as copied, without the prefix. Keep the target argument separate from the caller's variable. For example, `CustomerId` reads `CurrentCustomer` and `Total` writes `CalculatedTotal`. Pass lists and objects by variable. Omit unused optional inputs and disabled outputs. With no arguments, omit both maps. Supply any required target arguments yourself. The compiler checks binding syntax and caller scope. It cannot verify the remote declaration, defaults or types.

`wait_for_flow_to_complete` defaults to true. Set it to false to emit `WaitToComplete: False` and omit all outputs. Supplying output bindings in this mode fails serialization. See [Run desktop flow](https://learn.microsoft.com/en-us/power-automate/desktop-flows/actions-reference/runflow).

### Author a test

Both Testing actions are available for headless authoring and appeared in the Classic Designer. Use the [test case workflow](https://learn.microsoft.com/en-us/power-automate/desktop-flows/test-desktop-flows) for test execution. Test a desktop flow uses the same reference and argument maps as Run desktop flow. It always waits. Omit the wait field.

```json
{
  "actions": {
    "action": "language_constructs.run_test_flow",
    "parameters": {
      "desktop_flow": {
        "id": "00000000-0000-4000-8000-000000000001",
        "name": "Example"
      },
      "inputs": {
        "CustomerId": {
          "var": "CurrentCustomer"
        }
      }
    },
    "outputs": {
      "Total": "CalculatedTotal"
    }
  }
}
```

```text
@@flowname: 'Example'
External.RunTestFlow FlowId: '00000000-0000-4000-8000-000000000001' @CustomerId: CurrentCustomer @Total=> CalculatedTotal
```

Use a nonblank `assert_expression` and an optional `assertion_message`. Each accepts literal text, a variable, an expression or a text composition. The Designer flags empty and whitespace-only assertions. PAD evaluates the condition. This standalone example assumes `Total` is already defined.

```json
{
  "actions": {
    "action": "testing.assert",
    "parameters": {
      "assert_expression": {
        "expr": "Total = 100"
      },
      "assertion_message": [
        "Unexpected total: ",
        {
          "expr": "Total"
        }
      ]
    }
  }
}
```

```text
Testing.Assert ValueToAssert: Total = 100 ErrorMessage: $'''Unexpected total: %Total%'''
```

### Display a custom form

Supply an Adaptive Card 1.4 object in `parameters.card_template_json`. See [Custom forms](custom-forms.md) for component IDs, field bindings, literal options and examples. Bind either or both [submitted values](variables.md#read-a-submitted-form).

### Local jumps and recovery

Declare `label` with a unique `name`. A `go_to` uses `label` in the same or an enclosing body. Labels are local to the fragment. Missing, duplicate and inaccessible targets produce `UNKNOWN_LABEL`, `DUPLICATE_LABEL` and `INVALID_JUMP`. Labels merge incoming assignments with reachable fallthrough. An unconditional jump, `exit_subflow`, `stop_flow` or an unhandled custom error ends the current path. Syntax after transfers is still checked. Subflows can have runtime effects that the caller cannot infer.

Use `get_last_error` with `variable` and optional `reset` to capture the error object. A block accepts `throw_error`, `end_block`, `next_action`, `repeat_action`, `repeat_block` or a `go_to` object as its handler. Optional `retry` takes a positive count and a nonnegative wait. Set `exponential` to true and supply ordered minimum and maximum intervals for exponential backoff. An error can precede any assignment in a protected block. Recovery paths therefore start with the incoming scope. With `next_action`, an assignment that can fail does not establish a definite value. Regions only group their children. Wrapping a jump, exit or loop transfer in a region leaves subsequent unreachable reads out of the dependencies while retaining structural checks. Repeat handlers and backward jumps can create unbounded runs. Check termination separately before running a fragment.

## Cross-category programs

These requests for `desktop_action_serialize` produce classic Robin locally. The adjacent fragments are regression tests. Running a fragment in Designer is a separate decision. Use a fresh sandbox with an empty `expanded` subdirectory. The HTTP examples expect a loopback fixture that returns a JSON object at `/200`, XML containing `/r/x` at `/xml` and accepts multipart uploads at `/201`. The port is illustrative. Run the first example before the archive and filter examples.

### Write and check a file

Create a directory, write UTF-8 text without a byte order mark and compare the value read back.

```json
{
  "actions": [
    {
      "action": "folder.create",
      "parameters": {
        "folder_path": "C:\\Sandbox",
        "folder_name": "set"
      },
      "outputs": {
        "folder": "NewFolder"
      }
    },
    {
      "action": "file.write_text",
      "parameters": {
        "file": "C:\\Sandbox\\set\\one.txt",
        "append_new_line": false,
        "if_file_exists": "overwrite",
        "encoding": "utf8_no_bom",
        "text_to_write": "abc"
      }
    },
    {
      "action": "file.read_text_from_file",
      "parameters": {
        "variant": "read_text",
        "file": "C:\\Sandbox\\set\\one.txt",
        "encoding": "utf8"
      },
      "outputs": {
        "content": "FileContents"
      }
    },
    {
      "action": "if",
      "condition": {
        "left": {
          "var": "FileContents"
        },
        "operator": "=",
        "right": "abc"
      },
      "then": [
        {
          "action": "set",
          "variable": "Matched",
          "value": true
        }
      ]
    }
  ]
}
```

```text
Folder.Create FolderPath: $'''C:\\Sandbox''' FolderName: $'''set''' Folder=> NewFolder
File.WriteText File: $'''C:\\Sandbox\\set\\one.txt''' AppendNewLine: False IfFileExists: File.IfFileExists.Overwrite Encoding: File.FileEncoding.UTF8NoBOM TextToWrite: $'''abc'''
File.ReadTextFromFile.ReadText File: $'''C:\\Sandbox\\set\\one.txt''' Encoding: File.TextFileEncoding.UTF8 Content=> FileContents
IF FileContents = $'''abc''' THEN
    SET Matched TO True
END
```

### Round-trip a directory

Supply a source path or a reference to the source collection. The comment, password and exclusion mask are optional. Verify the extracted files independently.

```json
{
  "actions": [
    {
      "action": "compression.zip_files",
      "parameters": {
        "archive_path": "C:\\Sandbox\\bundle.zip",
        "sources": "C:\\Sandbox\\set",
        "compression_level": "best_speed",
        "archive_comment": ""
      },
      "outputs": {
        "zip_file": "ZipFile"
      }
    },
    {
      "action": "compression.unzip_files",
      "parameters": {
        "archive_path": "C:\\Sandbox\\bundle.zip",
        "destination_folder": "C:\\Sandbox\\expanded",
        "include_mask": "*",
        "exclude_mask": "*.nothing"
      }
    }
  ]
}
```

```text
Compression.ZipFiles ArchivePath: $'''C:\\Sandbox\\bundle.zip''' FilesOrFoldersToZip: $'''C:\\Sandbox\\set''' CompressionLevel: Compression.CompressionLevel.BestSpeed ArchiveComment: $'''''' ZipFile=> ZipFile
Compression.UnzipFiles ArchivePath: $'''C:\\Sandbox\\bundle.zip''' DestinationFolder: $'''C:\\Sandbox\\expanded''' IncludeMask: $'''*''' ExcludeMask: $'''*.nothing'''
```

### Filter files before iteration

Filter list binds a new list. A matching item can be passed to a file action by reference.

```json
{
  "actions": [
    {
      "action": "folder.get_files",
      "parameters": {
        "folder": "C:\\Sandbox\\set",
        "file_filter": "*.txt",
        "include_subfolders": false,
        "fail_on_access_denied": true,
        "sort_by1": "name",
        "sort_descending1": false,
        "sort_by2": "no_sort",
        "sort_descending2": false,
        "sort_by3": "no_sort",
        "sort_descending3": false
      },
      "outputs": {
        "files": "Files"
      }
    },
    {
      "action": "variables.filter_list",
      "parameters": {
        "list_to_filter": {
          "var": "Files"
        },
        "ignore_case": true,
        "filter_parameters": [
          {
            "operator": "contains",
            "value": "one.txt"
          }
        ]
      },
      "outputs": {
        "filtered_list": "Subset"
      }
    },
    {
      "action": "for_each",
      "item": "Entry",
      "values": {
        "var": "Subset"
      },
      "body": [
        {
          "action": "file.get_path_part",
          "parameters": {
            "file": {
              "var": "Entry"
            }
          },
          "outputs": {
            "file_name": "Leaf"
          }
        }
      ]
    }
  ]
}
```

```text
Folder.GetFiles Folder: $'''C:\\Sandbox\\set''' FileFilter: $'''*.txt''' IncludeSubfolders: False FailOnAccessDenied: True SortBy1: Folder.SortBy.Name SortDescending1: False SortBy2: Folder.SortBy.NoSort SortDescending2: False SortBy3: Folder.SortBy.NoSort SortDescending3: False Files=> Files
Variables.FilterList ListToFilter: Files FilterParameters: { ^['RULE', 'OPERATOR', 'VALUE'], [$'''''', $'''Contains''', $'''one.txt'''] } IgnoreCase: True FilteredList=> Subset
LOOP FOREACH Entry IN Subset
    File.GetPathPart File: Entry FileName=> Leaf
END
```

### Parse a local response

Use the request variant for GET and bind the text response before converting the JSON.

```json
{
  "actions": [
    {
      "action": "web.invoke_web_service",
      "parameters": {
        "variant": "request",
        "url": "http://127.0.0.1:8080/200?q=7",
        "method": "get",
        "accept": "application/json",
        "content_type": "application/json",
        "connection_timeout": 4,
        "follow_redirection": true,
        "clear_cookies": false,
        "fail_on_error_status": false,
        "encode_request_body": false,
        "user_agent": "Local",
        "encoding": "auto_detect",
        "accept_untrusted_certificates": false,
        "trim_request_body": true,
        "custom_headers": "X-Example: demo"
      },
      "outputs": {
        "response_headers": "RAresponseheaders",
        "response": "RAresponse",
        "status_code": "RAstatuscode"
      }
    },
    {
      "action": "variables.convert_json_to_custom_object",
      "parameters": {
        "json": {
          "var": "RAresponse"
        }
      },
      "outputs": {
        "custom_object": "Decoded"
      }
    }
  ]
}
```

```text
Web.InvokeWebService.InvokeWebService Url: $'''http://127.0.0.1:8080/200?q=7''' Method: Web.Method.Get Accept: $'''application/json''' ContentType: $'''application/json''' ConnectionTimeout: 4 FollowRedirection: True ClearCookies: False FailOnErrorStatus: False EncodeRequestBody: False UserAgent: $'''Local''' Encoding: Web.Encoding.AutoDetect AcceptUntrustedCertificates: False TrimRequestBody: True CustomHeaders: $'''X-Example: demo''' ResponseHeaders=> RAresponseheaders Response=> RAresponse StatusCode=> RAstatuscode
Variables.ConvertJsonToCustomObject Json: RAresponse CustomObject=> Decoded
```

### Upload a file

Prepare upload.csv in the sandbox with header Name;Attachment and one row containing a field name and an absolute path separated by a semicolon. Pass the resulting table by reference.

```json
{
  "actions": [
    {
      "action": "file.read_from_csv_file",
      "parameters": {
        "variant": "read_csv_with_custom_separator",
        "first_line_contains_column_names": true,
        "encoding": "utf8",
        "trim_fields": true,
        "custom_columns_separator": ";",
        "csv_file": "C:\\Sandbox\\upload.csv"
      },
      "outputs": {
        "csv_table": "CSVTable"
      }
    },
    {
      "action": "web.invoke_web_service",
      "parameters": {
        "variant": "post_upload",
        "clear_cookies": false,
        "fail_on_error_status": false,
        "user_agent": "Local",
        "custom_headers": "X-Example: demo",
        "connection_timeout": 4,
        "follow_redirection": true,
        "trim_request_body": true,
        "encoding": "auto_detect",
        "accept_untrusted_certificates": false,
        "url": "http://127.0.0.1:8080/201",
        "encode_request_body": false,
        "accept": "application/json",
        "attachments": {
          "var": "CSVTable"
        },
        "upload_type": "file_path"
      },
      "outputs": {
        "status_code": "RUploadstatuscode",
        "response": "RUploadresponse",
        "response_headers": "RUploadresponseheaders"
      }
    }
  ]
}
```

```text
File.ReadFromCSVFile.ReadCSVWithCustomSeparator FirstLineContainsColumnNames: True Encoding: File.CSVEncoding.UTF8 TrimFields: True CustomColumnsSeparator: $''';''' CSVFile: $'''C:\\Sandbox\\upload.csv''' CSVTable=> CSVTable
Web.InvokeWebService.InvokeWebServicePostUpload ClearCookies: False FailOnErrorStatus: False UserAgent: $'''Local''' CustomHeaders: $'''X-Example: demo''' ConnectionTimeout: 4 FollowRedirection: True TrimRequestBody: True Encoding: Web.Encoding.AutoDetect AcceptUntrustedCertificates: False Url: $'''http://127.0.0.1:8080/201''' EncodeRequestBody: False Accept: $'''application/json''' Attachments: CSVTable UploadType: Web.UploadType.FilePath StatusCode=> RUploadstatuscode Response=> RUploadresponse ResponseHeaders=> RUploadresponseheaders
```

### Edit an XML document

Download a small local document. The attribute operation writes through the document reference. The XPath result has its own binding.

```json
{
  "actions": [
    {
      "action": "web.download_from_web",
      "parameters": {
        "variant": "download_to_file",
        "user_agent": "example",
        "url": "http://127.0.0.1:8080/xml",
        "connection_timeout": 4,
        "accept_untrusted_certificates": false,
        "clear_cookies": false,
        "file_path": "C:\\Sandbox\\source.xml",
        "follow_redirection": true,
        "encoding": "auto_detect"
      },
      "outputs": {
        "downloaded_file": "DownloadedFile"
      }
    },
    {
      "action": "xml.read_from_file",
      "parameters": {
        "file": "C:\\Sandbox\\source.xml",
        "encoding": "utf8"
      },
      "outputs": {
        "xml_document": "XmlDocument"
      }
    },
    {
      "action": "xml.execute_x_path_query",
      "parameters": {
        "variant": "execute_x_path",
        "xml_document": {
          "var": "XmlDocument"
        },
        "xpath_query": "/r/x"
      },
      "outputs": {
        "xpath_results": "XPathResults"
      }
    },
    {
      "action": "xml.set_element_attribute",
      "parameters": {
        "document": {
          "var": "XmlDocument"
        },
        "attribute_name": "id",
        "attribute_value": "ok",
        "xpath_query": "/r/x"
      }
    },
    {
      "action": "xml.write_xml_to_file",
      "parameters": {
        "variant": "write_to_file",
        "xml": {
          "var": "XmlDocument"
        },
        "encoding": "utf8",
        "file": "C:\\Sandbox\\changed.xml"
      }
    }
  ]
}
```

```text
Web.DownloadFromWeb.DownloadToFile UserAgent: $'''example''' Url: $'''http://127.0.0.1:8080/xml''' ConnectionTimeout: 4 AcceptUntrustedCertificates: False ClearCookies: False FilePath: $'''C:\\Sandbox\\source.xml''' FollowRedirection: True Encoding: Web.Encoding.AutoDetect DownloadedFile=> DownloadedFile
XML.ReadFromFile File: $'''C:\\Sandbox\\source.xml''' Encoding: XML.FileEncoding.UTF8 XmlDocument=> XmlDocument
XML.ExecuteXPathQuery.ExecuteXPath XmlDocument: XmlDocument XPathQuery: $'''/r/x''' XPathResults=> XPathResults
XML.SetElementAttribute Document: XmlDocument AttributeName: $'''id''' AttributeValue: $'''ok''' XPathQuery: $'''/r/x'''
XML.WriteXmlToFile.WriteToFile Xml: XmlDocument Encoding: XML.FileEncoding.UTF8 File: $'''C:\\Sandbox\\changed.xml'''
```

### Recover from a missing file

Start with not_here.txt absent. Read the error only on the recovery path. Both paths meet at Finish.

```json
{
  "actions": [
    {
      "action": "block",
      "name": "Catch",
      "handler": {
        "go_to": "Recovery"
      },
      "body": [
        {
          "action": "file.read_text_from_file",
          "parameters": {
            "variant": "read_text",
            "file": "C:\\Sandbox\\not_here.txt",
            "encoding": "utf8"
          },
          "outputs": {
            "content": "FileContents"
          }
        }
      ]
    },
    {
      "action": "go_to",
      "label": "Finish"
    },
    {
      "action": "label",
      "name": "Recovery"
    },
    {
      "action": "get_last_error",
      "variable": "Caught",
      "reset": true
    },
    {
      "action": "set",
      "variable": "Handled",
      "value": true
    },
    {
      "action": "label",
      "name": "Finish"
    }
  ]
}
```

```text
BLOCK Catch
ON BLOCK ERROR
    GOTO Recovery
END
    File.ReadTextFromFile.ReadText File: $'''C:\\Sandbox\\not_here.txt''' Encoding: File.TextFileEncoding.UTF8 Content=> FileContents
END
GOTO Finish
LABEL Recovery
ERROR => Caught Reset: True
SET Handled TO True
LABEL Finish
```

## Database

Use [Database actions](database.md) to open a connection, run a SQL statement and close the connection. Supply a connection variable for a sequence that shares session state. For a single statement, set `get_connection_by` to `connection_string`. Connection strings, SQL statements and Oracle provider paths accept literal text, variable references and [ordered text segments](expressions.md).

## Data tables

Search for `data table` or an operation such as `update cell`. Use the returned canonical ID with `desktop_action_describe`. Supply selectors such as `location`, `column_by`, `mode`, `scope` and `use_regex` to narrow the result. The [catalog](catalog.md#look-up-an-action) lists the applicable parameters and output bindings.

Use a literal with `kind: "table"`, an ordered `columns` array and an ordered `rows` array. Each row must have exactly one cell per header. Both arrays can be empty. An empty rows array with named columns creates a table with a schema and no records. Use ordinary JSON strings, numbers and Booleans for cells. An empty string supplies empty text. A reference such as `{"var":"Value"}` reads a value from the flow. Supply the desired headers when creating the table.

Use nonempty, distinct headers. Header literals and indexed text keys support spaces, quotes, literal percent signs and Unicode. Backslashes and line breaks in those keys are outside the supported encoding. Cell text uses Robin text literal escaping. JSON null is outside the cell contract. To read back a table, project the properties and cells you need into scalar variables, then inspect those variables.

### Filter and sort rows

This program keeps rows with values above 100 and sorts them in ascending order. The filtered table contains two rows with values 125 and 200. The input table retains its three original rows.

```json
{
  "actions": [
    {
      "action": "variables.create_new_data_table",
      "parameters": {
        "input_table": {
          "kind": "table",
          "columns": ["ItemId", "Value"],
          "rows": [[101, 200], [102, 50], [103, 125]]
        }
      },
      "outputs": { "data_table": "Items" }
    },
    {
      "action": "variables.filter_data_table",
      "parameters": {
        "data_table": { "var": "Items" },
        "filters": {
          "kind": "table_filters",
          "rules": [{ "column": "Value", "operator": ">", "value": 100 }]
        }
      },
      "outputs": { "filtered_data_table": "Selected" }
    },
    {
      "action": "variables.sort_data_table",
      "parameters": {
        "data_table": { "var": "Selected" },
        "column_name": "Value",
        "order": "ascending"
      }
    }
  ]
}
```

```text
Variables.CreateNewDatatable InputTable: { ^['ItemId', 'Value'], [101, 200], [102, 50], [103, 125] } DataTable=> Items
Variables.FilterDataTable DataTable: Items FilterParameters: { ^['RULE', 'COLUMN', 'OPERATOR', 'VALUE'], [$'''''', $'''Value''', $'''GreaterThan''', 100] } MatchCase: True FilteredDataTable=> Selected
Variables.SortDataTable.SortWithColumnName DataTable: Selected ColumnName: $'''Value''' Order: Variables.SortDirection.Ascending
```

A filter rule takes a column header, a zero-based index or a variable reference. Add a `join` value of `"and"` or `"or"` to each rule after the first. The Designer evaluates AND before OR. Use a `value` for binary operators and omit it for `is_empty`, `is_not_empty`, `is_blank` and `is_not_blank`. The filtered result uses the output binding even when no rows match.

For Join, pass the first and second table references, select `join_operation` (`inner`, `left` or `full`), and pass `rules` as an object such as `{"kind":"table_join","rules":[{"left":"ItemId","operator":"=","right":"ItemId"}]}`. Each rule compares a column from each input. Join returns a new table. If both inputs have a `ItemId` column, the Designer can name the second one `ItemId (2)`. Inspect the output schema before using a generated column name.

Merge appends rows to the first table. It aligns columns by name even when their order differs. `add_extra_columns` adds columns found in the second table and leaves cells with no corresponding value blank. Use `ignore_extra_columns` to retain the first table's schema or `error_on_extra_columns` to require compatible input columns.

Row insertion accepts `{"kind":"row","cells":[101,"Item 'A'","50%"]}` or a reference to a List or DataRow. Row cells accept apostrophes, backslashes, literal percent signs, LF and CRLF. Tabs and an isolated carriage return are rejected by the text codec. The restrictions on headers and indexed text keys apply separately.

Row and column insertion, deletion, cell updates, sort, clear and replacement modify the input table. Find and replace can also bind a result table containing zero-based match coordinates. To clear a cell, supply `"value": ""` in Update data table item. To remove a matching substring with a plain-text replacement across the table, supply `"replacement": ""`. Both parameters are required for their respective operations. Read from CSV text and Convert data table to text use their own delimiter settings. Retrieving a column binds a new list.

In classic flows, saving the draft can preserve an empty literal even when saving the individual Update or Replace form would leave the field unconfigured. Check the copied Robin after saving either form.

An indexed read such as `{"expr":"Items[0]['Value']"}` emits `Items[0]['Value']`. Use `Items[RowIndex][ColumnName]` for dynamic selectors or `Items.RowsCount` for a property. Use these reads in assignments and supported action inputs. A mutation target still requires a direct variable reference. The Designer checks actual table shapes, variable types, column membership and index bounds during evaluation.

Use JSON integers such as `0` for literal indices. The server's strict input model treats decimal spellings such as `0.0` as numbers even when a JSON Schema validator classifies them as mathematical integers. Update data table item can interpret numeric text such as `"0"` as an index, including when that text comes from a variable. Use an explicit name selector when the action offers one, or supply the position of a numeric column header. In an expression, `{"expr":"Items[0]['0']"}` selects the column named `0` in the first row.
