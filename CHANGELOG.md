# Changelog

## 0.1.0a9

### Classic flow calls and testing

- Author [Run desktop flow and Test a desktop flow](docs/serialization.md#call-a-desktop-flow) with the target name and native flow ID. Supply named inputs and bind selected outputs. When Run desktop flow continues without waiting, omit all output bindings.
- Use [Assert](docs/serialization.md#author-a-test) with a Classic expression and an optional message. Blank assertion expressions now produce a diagnostic.
- Supply a formula to [Evaluate Power Fx expression](docs/expressions.md#evaluate-a-power-fx-formula) without switching the flow language. Bind the result when needed.

### Breaking changes

[Display custom form](docs/custom-forms.md) now requires an Adaptive Card 1.4 object in `parameters.card_template_json`. Move the former `field_id`, label and initial value into an input in `body`. Move the submit ID and title into `actions`. For example, use this object as the parameter value.

```json
{
  "type": "AdaptiveCard",
  "version": "1.4",
  "body": [{ "type": "Input.Text", "id": "Name", "label": "Name", "value": { "var": "Customer" } }],
  "actions": [{ "type": "Action.Submit", "id": "Accept", "title": "OK" }]
}
```

- Compose supported properties with Classic variables, expressions and text. Search for Adaptive Card or Input.File and describe the action to find supported properties. Diagnostics identify incompatible literal options by path.
- Bind either or both [form outputs](docs/variables.md#read-a-submitted-form). File inputs return an absolute path as text or an empty string. Multiple selections return comma-separated values. The pressed button returns its ID.

### Catalog

The packaged catalog contains 317 conventional actions, 950 Robin signatures and 950 emission policies. The server exposes 90 tools in full mode, 9 in read-only mode and 6 in headless mode.

## 0.1.0a8

### Desktop and browser automation

- Author 60 additional Classic actions through the existing catalog tools. The packaged catalog now covers 313 actions and 946 Robin signatures.
- Use [UI automation](docs/ui-automation.md) to find windows, interact with desktop controls and extract tables. Use [browser automation](docs/browser-automation.md) to launch or attach to browsers, work with web controls and wait for page conditions.
- Reuse native control operands and variables that hold controls. Insert a structured action or ordered batch with one paste. Verify embedded control and image dependencies on readback. The destination must already contain the referenced resources.
- [Send keys](docs/serialization.md#send-keys-to-a-ui-element) to a UI element with composed text and native keyboard notation. Omitted delays now default to 10 ms for all four targets.
- [Move the mouse to an image](docs/serialization.md#move-mouse-to-image) on screen or in the foreground window. Limit the search to a rectangle, choose the match and offsets, and optionally click. Review input actions before running them.

### Variables and subflows

- Manage [variables](docs/variables.md), including global and local inputs and outputs. Inspect and edit properties, clear supported defaults, rename variables and delete arguments.
- Confirm supported native merges explicitly with `merge_if_exists`. A merge can redirect existing reads and writes and change metadata. Check the merge warning and review the draft.
- Pin or unpin variables, reset eligible Flow variables and clear current values separately from configured defaults. Variable management requires full mode and the corresponding access policy.
- Pass named inputs and bind outputs when calling local subflows. Use `GLOBAL.` to distinguish global reads from local names in [Classic expressions](docs/expressions.md).

### Reliability

- Check repository identities after insertion and report incompatible operands at the affected input. Inspect the draft before retrying any operation with an uncertain effect.
- Isolate concurrent PATH configuration checks in the test suite.

## 0.1.0a7

### Classic desktop actions

- Author 96 more actions through the existing search, description and serialization tools. The catalog now covers 253 actions and 644 Robin signatures.
- Work with [Excel](docs/excel.md) workbooks and [Word](docs/word.md) documents. Validate worksheet coordinates separately from table headers and reuse Office instances across actions.
- Transfer and synchronize files over [FTP, SFTP and FTPS](docs/ftp.md). Send and process [email](docs/email.md) with SMTP and IMAP. Pass passwords and key passphrases by direct variable reference.
- Extract text and build [OCR](docs/ocr.md) conditions and waits. A wait can read a timeout variable before assigning a coordinate to the same variable.
- Author [workstation](docs/workstation.md) actions and manage [CMD](docs/cmd.md) and [terminal emulation](docs/terminal-emulation.md) sessions. Execution requires the corresponding Desktop resources or providers.

### Breaking changes

- Classic reserves `From`, `Input`, `Output` and `To` regardless of case. Rename variables that use these words. Use quoted keys such as `Messages[0]['From']` and `Messages[0]['To'][0]` to read properties. Literal text is unchanged.

### Testing and distribution

- Detect inactive stdio clients while allowing active requests to complete. Limit packaged decision records to the index and numbered documents.

## 0.1.0a6

### Designer and Console

- Publish the current flow explicitly from the Designer in full mode. Saving a draft remains a separate operation.
- Verify Console Copy against the saved receipt and the flow library. Run recognizes input prompts and reports whether it identified the execution in `execution_identified`. Stop rechecks that execution before sending a request.

### Variable inspection and access policies

- Inspect arguments, nested properties, binary metadata and selected DataTable and DataRow fields with `desktop_variable_inspect`. Choose head, tail or page projections and use `clipped` to identify shortened list items.
- Restrict desktop data, environments, flows and templates with an optional [local policy](docs/access-policies.md). Authorization checks the resolved source and destination. Flow exclusions in other environments no longer block Console Copy.
- Recheck displayed previews before returning a batch and omit contract values from debug representations. The diagnostics switch also covers edits that compare Designer errors. Accept UTF-8 policy files with a BOM and keep independent Doctor checks available when settings are invalid.

### Testing and distribution

- Run editable tests alongside platform builds from a single verified source archive. Validate the installed commands, protocol, packaged resources and native library in isolated processes.

### Breaking changes

- To stop an active run, pass the `flow_ref` returned by `desktop_flow_run` on the same connection. A name or a reference from the flow list is insufficient.
- List previews now default to five items. Use bounded projections for tables and rows, and follow `next_offset` to continue through lists and property keys.

## 0.1.0a5

### Classic flow authoring

- Author Run .NET script actions in C# and VB.NET with ordered, typed input and output bindings. The [interoperability guide](docs/dotnet-script.md) covers tables, rows, binary data, custom objects, files and folders, plus assembly resolution and runtime diagnostics.
- Open, use and close SQL connections across eight native Database signatures. Track connection handles and query results, and preserve multiline SQL batches, comments and literal percent signs. See [Database actions](docs/database.md) for provider options and result selection.
- Use bounded [Classic expressions and text composition](docs/expressions.md) for calculations, property and index access, and mixed literal and dynamic text. Serialization tracks ordered variable reads and applies escaping according to the field. Action descriptions expose direct bindings, composition-capable editors and access-only fields for each variant.

### Catalog and distribution

- Discover the official Microsoft Learn documentation and relevant authoring guides through ordered action references. Versioned guide links point to this release.
- Simplify source archive selection and validate its public inventory in CI before uploading it for wheel builds.

### Breaking changes

- Read `references[0].url` instead of `reference` in `desktop_action_describe`. Catalog records also use the ordered `references` array with `title`, `description` and `url` on each entry.
- Replace structured `root`/`path` reads with `{"expr":"Items[Index]"}` or the corresponding Classic property or index expression. Replace `interpolated` objects with flat arrays such as `["Total: ", {"expr":"Total"}]`. Inside those arrays use `expr` or `expression` for dynamic segments. Keep `{"var":"Total"}` for a direct binding outside the array.
- Rename bare variables that use reserved Classic names such as `Label` and `Mod`. Check the selected variant's `authoring` capabilities to see whether a field accepts composition, property or index access, or a direct binding.

## 0.1.0a4

### Platform-aware access

- Start in `full` mode on Windows and `headless` mode on other platforms. Desktop access through `full` and `read-only` requires Windows.
- When upgrading on Linux, remove explicit `full` or `read-only` settings from client arguments and `POWER_AUTOMATE_MCP_MODE`, or change them to `headless`. Existing MCP tool names and schemas remain compatible within each mode.

### Installation and client setup

- Run `where` to find the installed executable and `ensurepath` to add its launcher to your user PATH. Use `doctor` to diagnose installation, launcher and PATH issues.
- Run `export config` to generate MCP client configuration with the absolute launcher path and effective access mode. Export JSON for Claude, Cursor, JetBrains and VS Code, or TOML with `--for codex`.
- Use `export config --output PATH` to save configuration to a new file. Existing files are preserved.

See [installation](docs/installation.md), [upgrade instructions](docs/installation.md#updating), [offline installation](docs/installation.md#offline-installation), and [client configuration](docs/configuration.md).

## 0.1.0a3

### Data tables

- Create classic desktop data tables, insert and remove rows and columns, rename columns, update cells, retrieve columns as lists, and clear tables or remove empty or duplicate rows.
- Find and replace cell values, filter and sort rows, merge or join tables, and convert between tables and CSV text.

### Structured authoring

- Supply table literals, row values, filter rules, and join conditions as structured JSON. Use typed property and index access to read cells, and variable references to select columns and indices at runtime.
- Preserve quotes and literal percent signs in cells and column names. Send explicit empty text to clear a cell or remove matching text with a plain-text replacement across the table. The classic Designer can normalize the empty literal when the individual action form is saved.

### Catalog and compatibility

- Add 17 action definitions, 31 native Robin signatures, and 31 emission policies. The catalog now contains 153 definitions, 310 signatures, and 309 policies.
- Extend the input schema of `desktop_action_serialize` and the output schema of `desktop_action_describe`. Existing requests remain valid.

See [structured authoring](docs/serialization.md#data-tables), [installation](docs/installation.md), and [compatibility notes](docs/compatibility.md).

## 0.1.0a2

### Action catalog

- Add 30 action definitions across PDF, mouse and keyboard, cryptography, and scripting. The catalog now includes 136 definitions and 279 native Robin signatures, with 62 newly serializable variants.
- Check PDF page ranges before serialization and warn about an observed document-order reversal in Merge PDF files. On PAD 2.75.152.26342, the tested two-document lists produced reversed document order while preserving page order within each document. Verify the output before relying on document order.

### Designer execution and debugging

- Resolve logical action positions and paused markers across virtualized canvases. Recheck the target and operation state before dispatching Run or Step, and report command availability and specific impediments.
- Set or clear a breakpoint by logical position without inventorying the preceding actions. The progressive inventory removes the previous 100-action restriction and can recover from scroll rounding while paging.
- Breakpoint listing and debug status remain passive by default. Full-mode callers can opt into temporary scrolling with `scan_from` or `resolve_breakpoint`. Use explicit page coverage when combining inventories. A collapsed structure can prevent complete coverage, and comments and region delimiters remain unsupported targets for breakpoint changes.

### Engineering and distribution

- Specify types for `Final` constants and check future declarations with an AST regression test.
- Promote verified main-branch artifacts through the protected release workflow, with hash and installation checks before publication and registry verification.

Live Designer automation requires an unlocked Windows x64 session. See [installation](docs/installation.md), [compatibility notes](docs/compatibility.md), and [debugging](docs/debugging.md).

## 0.1.0a1

First Alpha candidate of Power Automate MCP (Unofficial). Connect over stdio in full, read-only or headless mode. Search 106 definitions, serialize classic Robin and test .NET regular expressions with the bundled native engine.

Live desktop automation requires an unlocked Windows x64 session. Review generated actions before running them. Brazilian Portuguese coverage is partial. On Linux x86-64 with compatible glibc and system ICU, use the six headless tools for action lookup, code generation and regular expressions. See [installation](docs/installation.md) and [security](SECURITY.md).
