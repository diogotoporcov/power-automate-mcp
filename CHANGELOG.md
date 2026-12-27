# Changelog

## Unreleased

### Breaking changes

- `desktop_action_describe` and reviewed catalog definitions now require `references`, an ordered array of objects with `title`, `description` and `url`. Replace reads of `reference` with `references[0].url` for the official link. Use the other entries for task-specific guidance. Search results and variable references in emission policies are unchanged.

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
