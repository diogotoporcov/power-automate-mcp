# Configure a local connection

Use the [README configuration](../README.md#2-connect-your-assistant-to-the-server) for clients that accept `mcpServers`. Merge the entry with existing settings. Give the client the absolute path printed by

```powershell
(Resolve-Path .\.venv\Scripts\power-automate-mcp.exe).Path
```

Select stdio and pass `--mode` and `full` as separate arguments. Start the process on the Windows desktop that runs PAD. Restart the server and check the advertised tools after each change. These notes follow the linked client documentation. Protocol tests exercise the server independently of the four client interfaces.

<details>
<summary>Claude Desktop</summary>

Open the developer settings and edit `claude_desktop_config.json`. Use the README entry under `mcpServers`. Quit and reopen Claude Desktop. See [local servers](https://modelcontextprotocol.io/docs/develop/connect-local-servers) and [Claude connector differences](https://support.claude.com/en/articles/11175166-get-started-with-custom-connectors-using-remote-mcp).

</details>

<details>
<summary>Codex</summary>

Use [Codex configuration](https://developers.openai.com/codex/config-reference/) in `config.toml`. Replace the placeholder with the path printed above. TOML literal strings preserve backslashes.

```toml
[mcp_servers.power-automate]
command = '<full path to power-automate-mcp.exe>'
args = ["--mode", "full"]
```

</details>

<details>
<summary>Cursor</summary>

In a trusted project use `.cursor/mcp.json` with the README `mcpServers` entry. Check the server in [MCP settings](https://cursor.com/docs/context/mcp). Keep machine-specific paths out of source control.

</details>

<details>
<summary>VS Code</summary>

Check the [configuration reference](https://code.visualstudio.com/docs/copilot/reference/mcp-configuration) for your agent. The Copilot harness accepts the portable `mcpServers` format in a workspace-root `.mcp.json`. For the editor-managed `.vscode/mcp.json` format used by the Local harness, use `servers` instead.

```json
{
  "servers": {
    "power-automate": {
      "type": "stdio",
      "command": "<full path to power-automate-mcp.exe>",
      "args": ["--mode", "full"]
    }
  }
}
```

</details>

## Command line

With the installation environment on your PATH, use the commands below. You can also replace `power-automate-mcp` with `python -m power_automate_mcp` from the same environment. Without arguments the process waits for MCP messages on stdin. Only protocol messages go to stdout.

```powershell
power-automate-mcp
power-automate-mcp --help
power-automate-mcp --version
power-automate-mcp doctor
power-automate-mcp doctor --json
power-automate-mcp --mode full
power-automate-mcp --mode read-only
power-automate-mcp --mode headless
power-automate-mcp --mode headless doctor --json
```

## Access modes

| Mode             | Tools advertised and accepted                                                                                                                                           |
| ---------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `full` (Windows default) | All 83 tools, including draft edits, persistent changes and flow execution.                                                                                             |
| `read-only`      | Nine tools. The six local tools plus `desktop_session_discover`, `desktop_session_bind` and `desktop_designer_status`.                                                  |
| `headless`       | Six tools. `desktop_action_search`, `desktop_action_describe`, `desktop_action_serialize`, `desktop_regex_validate`, `desktop_regex_match` and `desktop_regex_replace`. |

Use headless mode to explore actions, generate Robin code, and work with regular expressions without opening Power Automate Desktop or the Designer. It cannot run flows. Read-only can observe open Designers, return sensitive names and maintain connection-local references. It excludes the entire Console and even readers that might expand a dropdown, restore a window, select actions, scroll, use Copy or change a filter. Open the intended Designer yourself before using discovery. A hidden or unknown tool returns the same invalid-parameters error.

Set `POWER_AUTOMATE_MCP_MODE` to the same lowercase values as `--mode`. For example, set `POWER_AUTOMATE_MCP_MODE=headless` in the client environment. Different values from multiple sources are an error. Restart after changing settings. The legacy `POWER_AUTOMATE_MCP_DESKTOP=disabled` keeps the selected tool list but prevents live access even with `--mode full`. Leaving that variable unset or using `enabled` respects the mode. `POWER_AUTOMATE_MCP_LOCALE` accepts a language such as `en` or a tag such as `pt-BR`. It selects preferred resources without changing or identifying the actual Designer language.

The server checks every supplied mode, including repeated flags. Matching values agree. A conflict exits with code 2 before startup. With no selection it uses `full` on Windows and `headless` elsewhere. Explicit `full` and `read-only` requests require Windows. Locale tags use two lowercase letters and optionally a hyphen and two uppercase letters. A binding preference can refine the locale for that Designer.

Headless mode restricts the available tools. It does not block network access. Your assistant may still need internet access or send data to a provider. Review [privacy and execution risks](../SECURITY.md).

## A tool is missing

Check the executable and environment inherited by the client. Compare `--mode read-only doctor --json` with the expected nine tools, or six for `headless`. If the count matches but live access fails, check the legacy switch, then follow [installation diagnostics](installation.md). Reconnect to refresh the tool list.
