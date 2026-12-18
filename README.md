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

- **Look up actions offline.** Search by name, alias or native identifier without opening Power Automate.
- **Compare action variants.** See how a setting changes the available parameters and the native serialization signature.
- **Inspect a Designer.** Find open windows by flow name, check the active subflow and bind to a specific window. Review the detected build, interface language and any unresolved environment details.
- **Navigate subflows.** Find subflows even when their tabs are closed. Switch to an open tab or open an existing subflow by name.

The development preview includes one reviewed synthetic action definition, **Replace text**, with literal and regular expression variants.

## Getting started

Open PowerShell in the root of a fresh checkout. Use **Python 3.12 or later** and choose either pip or uv. The examples use Python 3.12 on Windows.

**Using pip**

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install .
```

<details>
<summary>Using uv instead</summary>

```powershell
uv venv --python 3.12 .venv
uv pip install --python .\.venv\Scripts\python.exe .
```

</details>

Both methods install `pywin32` and `comtypes` automatically on Windows. You can run the server without activating the virtual environment.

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

## Usage examples

Ask your assistant for help configuring **Replace text** using the offline catalog.

> My phone numbers look like (11) 91234-5678. How can I keep just the digits in Power Automate Desktop?

> I need to replace each sequence of digits in a string with a single asterisk. Which action and settings should I use?

With your flow open in the Windows Designer, try these requests.

> Connect to my Order Processing flow. Which subflows exist, including the ones that aren't open?

> Open the Validate Customer subflow.

> Switch back to Main.

## Available tools

| Tool                       | What it does                                                                       | Requires                          |
| -------------------------- | ---------------------------------------------------------------------------------- | --------------------------------- |
| `desktop_action_search`    | Finds catalog entries and returns stable action IDs.                               | Packaged catalog                  |
| `desktop_action_describe`  | Shows parameters, outputs and variants for the supplied settings.                  | Packaged catalog                  |
| `desktop_session_discover` | Lists open Designers, optionally filtered by flow name, and returns candidate IDs. | Interactive Windows desktop       |
| `desktop_session_bind`     | Rechecks a selected candidate and returns a session ID and environment details.    | Windows and a discovered Designer |
| `desktop_subflow_list`     | Lists available subflows, open tabs and the active selection.                      | Bound Windows Designer            |
| `desktop_subflow_select`   | Opens or switches to an existing subflow by exact name.                            | Bound Windows Designer            |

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

Check the flow name, active tab and foreground indicator before choosing. If you cannot distinguish the windows, stop and confirm the target. Call `desktop_session_bind` with the chosen candidate ID on the same connection.

```jsonc
{ "candidate_id": "<returned candidate ID>", "locale": "en-US" }
```

A successful bind returns `BOUND` and a fresh `session_id`. The optional locale selects language resources without changing Designer settings. A successful discovery replaces earlier candidate IDs. Rediscover a closed or replaced target. Sessions end when the connection closes.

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

## Compatibility

| Area               | Development preview                                                                                                               |
| ------------------ | --------------------------------------------------------------------------------------------------------------------------------- |
| Offline catalog    | Platform-independent after installation. Power Automate is optional for both catalog tools.                                       |
| Designer discovery | Windows only. Use the same unlocked interactive desktop and permissions as the open Designer.                                     |
| Session binding    | Requires an accessible window and reliable selection evidence. Navigation can change the active tab and open an existing subflow. |
| Interface language | English (`en-US`). The server reports missing or conflicting language evidence.                                                   |
| Flow mode          | Passive inspection can return `unknown`. A successful bind does not confirm classic Sequence mode or Power Fx settings.           |
| Flow operations    | The server cannot modify flow content, create or delete subflows, save, execute or debug flows.                                   |

## Privacy and security

For catalog-only use, set `POWER_AUTOMATE_MCP_DESKTOP=disabled` in the server's environment. Catalog queries never inspect the desktop.

Designer tools can return flow and subflow names to your MCP client. Review how your client handles tool results before connecting. Keep names, session tokens and screenshots with sensitive details out of public reports. Follow the [security policy](SECURITY.md) for private disclosures.

## Documentation

- [Architecture and session lifecycle](docs/architecture.md#designer-sessions) explains identity checks, timeouts and diagnostics.
- [Catalog guide](docs/catalog.md) covers offline compilation, comparison and review.
- [Engineering guidelines](docs/engineering.md) describe the project's coding and validation conventions.
- [Architecture decisions](docs/decisions/README.md) explain the reasoning behind the design.

## Contributing

Found a missing action or a difference between the catalog and your Designer? We welcome compatibility reports, catalog improvements, bug reports, feature requests and documentation fixes. Start with the [contribution guide](CONTRIBUTING.md) to choose an issue form or set up a development checkout.

## License

This project is licensed under the [GNU General Public License v3.0 only](LICENSE) (`GPL-3.0-only`). Third-party materials retain their own terms.

## Disclaimer

Power Automate MCP is an independent, unofficial project. It is not affiliated with, endorsed by or sponsored by Microsoft.

Microsoft and Power Automate are trademarks of Microsoft Corporation.
