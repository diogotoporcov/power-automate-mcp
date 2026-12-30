# Restrict desktop access

Use a local policy to limit which Power Automate environments, flows and desktop data an MCP client can access. Start with the narrowest [access mode](configuration.md#access-modes) that supports the task. A policy can only remove permissions. It never enables a hidden tool or overrides the desktop veto.

## Configure the server

1. Save a UTF-8 TOML file with or without a byte order mark (BOM) in a directory controlled by the operator. Restrict write access to the file, its directory and the client launch configuration.
2. Set `POWER_AUTOMATE_MCP_POLICY` to the absolute path in the environment of the server process.
3. Check the configuration and restart the client connection.

```powershell
$env:POWER_AUTOMATE_MCP_POLICY = 'C:\Policies\desktop.toml'
power-automate-mcp doctor --json
power-automate-mcp export config
```

Both export variants include the path, so protect the exported configuration. They omit the rules. Doctor reports which rule groups are active and which data categories are restricted without listing resources. Run it with the same environment as the launcher. It checks the file on disk. An existing connection retains its startup snapshot across file changes and worker restarts.

Without the setting, the server keeps its normal permissions. It never searches the working directory. An empty file, a single BOM or comments alone add no restrictions. Both LF and CRLF line endings work.

To create a new file in Windows PowerShell 5.1, use an existing operator-controlled folder and a new filename. The UTF-8 signature written by this command is supported.

```powershell
'[privacy]', 'variable_values = false' |
    Out-File -FilePath 'C:\Policies\restricted.toml' -Encoding utf8 -NoClobber
```

### Troubleshoot an invalid policy

`INVALID_POLICY` prevents startup and export. Doctor continues independent installation checks, skips desktop probes and returns a failure. Use the accompanying message to check the file path and read permissions, UTF-8 encoding, TOML syntax, field names, types or rule structure. Remove duplicate keys or a second leading BOM. Use arrays for rules and unquoted booleans for switches. The diagnostic omits paths and file contents.

## Allow a flow in one environment

```toml
[environments]
allow = ["Development"]

[flows]
allow = [{ environment = "Development", name = "Build sample" }]

[privacy]
variable_values = false
clipboard = false
```

The Designer can report status for **Build sample** in **Development**. Other flows disappear from discovery. Structural action reads remain available in full mode. Source copies and edits that need the clipboard are refused.

## Combine grants and exclusions

```toml
[environments]
deny = ["Production"]

[flows]
allow = ["Inventory", "Reports"]
deny = [{ environment = "Staging", name = "Reports" }]
```

A string in a flow rule matches that name in every permitted environment. A table matches only the specified pair. The environment and flow checks must both pass. Templates use the same name rules as flows. Only the Console environment rules apply when listing environments.

- Omit `allow` to allow all names except explicit exclusions. Use `allow = []` to allow none.
- Omit `deny` or use `deny = []` for no exclusions. A matching exclusion always wins. Repeating an entry has no extra effect.
- Copy display labels exactly, including case, spaces and Unicode composition. A case-insensitive search can find a candidate, but commands must resolve an exact native label. A case variant can still conflict with an existing name at creation. There are no patterns, aliases or normalization.
- Rules apply to every matching label across accounts and ownership groups. A renamed resource can lose a grant or escape a name exclusion. Prefer an allowlist. Avoid granting names shared by resources with different trust levels. Native commands requiring a unique match still reject ambiguity.

## Limit desktop data

Each optional switch defaults to `true`. Set a switch to `false` to reject the whole operation. The server keeps legitimate text intact.

| Switch            | Operations refused when disabled                                                                                                                          |
| ----------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `variable_values` | Variable previews, detailed inspection, configuration and all six variable management commands, including default removal. Variable names remain visible. |
| `action_source`   | Robin and subflow transfers, action edits and properties, text search, usage searches and error listings.                                                 |
| `clipboard`       | Source reads, Copy, Cut, Paste and edits that use the clipboard to verify actions, including Undo and Redo.                                               |
| `ui_elements`     | UI element management, text search, error listings and source transfers or edits that can carry selectors and embedded metadata.                          |
| `diagnostics`     | Error listings and edits that compare diagnostics (Insert, Paste, Delete, Replace, Duplicate, Move and Cut). Fixed outcome codes remain available.        |

An operation can require several categories. For example, copying Robin requires clipboard, source and UI element access. These switches do not modify client-supplied local catalog, serialization or regex inputs. PAD sensitivity checks always apply to value readers. A literal in source, note, selector or diagnostic can still disclose a secret. Restrict those channels separately.

## Understand authorization outcomes

The tool list reflects the startup mode. Resource rules filter candidates and library rows before references and pages are created. A missing candidate can also mean that its identity is incomplete. Each Designer uses its own environment label. A flow rule requires both labels, even for exclusions. The active Console must be allowed before the client can navigate or switch environments. If necessary, select an allowed environment manually and reopen the Console connection.

Create, Rename, Save As and template operations check source and destination as applicable. Console Copy can create a flow before accepting the requested name. It requires an allowed environment with no flow allowlist and no global or matching environment flow exclusions. A deny rule scoped only to another environment does not block Copy. Paste requires an existing receipt in the same binding and a valid clipboard generation.

- For `RESOURCE_DENIED` or `DATA_RESTRICTED`, ask the server operator to review the rule. Tool arguments cannot change it.
- For `IDENTITY_INSUFFICIENT`, check the visible environment and target. For Console Copy, even an explicit name cannot guarantee the first destination. For `DESTINATION_UNAVAILABLE`, choose an authorized, distinct name.
- For stale references or invalid sessions, rediscover the resource. Never reuse an identifier from another connection.
- A policy refusal returns an MCP tool error with matching JSON text and structured data. Check `dispatched` before deciding what to do next. Opening the Console can precede identification of the active environment. For an uncertain effect or a lost reply, reconcile native state before issuing another command.

## Understand the limits

The server checks observable identities at operation boundaries. Windows UI Automation cannot make a series of observations atomic. Keep exclusive control during a request. A same-name replacement or a change between samples can be indistinguishable. Hidden resources can still affect native timing, conflicts, incomplete inventories and availability.

These rules govern MCP operations. They cannot confine an automation, prevent access through other tools or erase previously copied content. An authorized flow can invoke scripts, SQL, files, applications, network services and other flows with its own permissions. Use Windows and Power Platform permissions to enforce those boundaries. Review [security and privacy](../SECURITY.md) before granting execution.
