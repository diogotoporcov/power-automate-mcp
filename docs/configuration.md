# Configure a local connection

Use stdio and start the server on the same machine as the client. For desktop tools, use the Windows session that runs Power Automate for desktop (PAD). Setup commands on this page are available in development builds after 0.1.0a3. See [installation](installation.md) for published and development builds.

## Export a configuration

```powershell
power-automate-mcp doctor
power-automate-mcp where
power-automate-mcp export config
power-automate-mcp export config --output config.json
power-automate-mcp --mode headless export config --for codex
power-automate-mcp export config --for codex --output config.toml
```

The export includes the absolute path to the installed launcher and the effective mode. If the command is missing from PATH, use the Python that installed the package.

```powershell
python -m power_automate_mcp where
python -m power_automate_mcp ensurepath
python -m power_automate_mcp export config --for codex
```

Exports go to stdout as UTF-8 by default. Use `--output PATH` to save the same bytes to a new file. The parent directory must exist, and relative paths start from the current directory. The selected `--for` target determines the format regardless of the extension. An existing destination produces an error. Review the result and merge the `power-automate` entry into the corresponding section of your client configuration. Keep machine-specific absolute paths out of shared repositories.

| Target      | Output             | Destination                                               |
| ----------- | ------------------ | --------------------------------------------------------- |
| Default     | JSON `mcpServers`  | Compatible clients, including VS Code Copilot `.mcp.json` |
| `claude`    | JSON `mcpServers`  | Claude Desktop configuration or Claude Code `.mcp.json`   |
| `cursor`    | JSON `mcpServers`  | Cursor `mcp.json`                                         |
| `jetbrains` | JSON `mcpServers`  | JetBrains Air in IDEs `mcp.json`                          |
| `codex`     | TOML `mcp_servers` | Codex `config.toml`                                       |
| `vscode`    | JSON `servers`     | Editor-managed VS Code `.vscode/mcp.json`                 |

The default and three matching targets produce the same JSON. This Windows example selects passive desktop access.

```json
{
  "mcpServers": {
    "power-automate": {
      "command": "C:/path/to/power-automate-mcp.exe",
      "args": ["--mode", "read-only"]
    }
  }
}
```

The default mode on supported Linux is `headless`. A Codex export on that platform has this structure.

```toml
[mcp_servers.power-automate]
command = "/path/to/power-automate-mcp"
args = ["--mode", "headless"]
```

### Claude Desktop

Run `export config --for claude`. In Settings → Developer, choose **Edit Config** and merge the entry into `claude_desktop_config.json`. Quit Claude Desktop completely, open it again and check for Power Automate in the available tools. Ask Claude to search for an action to verify the connection. [Claude Desktop setup](https://modelcontextprotocol.io/docs/develop/connect-local-servers)

### Claude Code

Use the same `--for claude` output in the trusted project's root `.mcp.json`. Reopen Claude Code and approve the project server when prompted. Check its status with `/mcp` or `claude mcp get power-automate`. [Claude Code MCP documentation](https://code.claude.com/docs/en/mcp)

### Cursor

Run `export config --for cursor`. Merge into a trusted project's `.cursor/mcp.json` or the user file `~/.cursor/mcp.json`. Enable the server in the local client's MCP settings and check its available tools. A hosted environment cannot use this workstation path. [Cursor MCP documentation](https://cursor.com/docs/context/mcp)

### JetBrains Air in IDEs

Run `export config --for jetbrains`. In **Settings → AI → Air → MCP Servers**, use **Edit MCPs** to open `~/.jetbrains/mcp/mcp.json`. Merge the entry, reload the configuration, select the server and apply the settings. Start a local session with an agent that supports stdio and ask it to use `desktop_action_search`. Cloud agents cannot use the local executable or attach to the desktop. [Air MCP documentation](https://www.jetbrains.com/help/air/air-in-ides-extend-agent-capabilities.html)

### OpenAI Codex

Run `export config --for codex`. Merge the table into `~/.codex/config.toml` or the trusted project's `.codex/config.toml`. Update an existing `[mcp_servers.power-automate]` table in place. Restart the session and check the server with `/mcp` or `codex mcp list`. [Codex MCP documentation](https://developers.openai.com/codex/mcp/)

### Visual Studio Code

For new Copilot setups, start with the default export and merge into the workspace-root `.mcp.json`. For Copilot's native local-server configuration, add `"tools": ["*"]` to the server entry to enable its tools. The execution mode still determines the available tools. Open **Chat: Open Customizations**, select **MCP Servers** and check the connection in the intended session.

For an existing editor-managed `.vscode/mcp.json`, use `export config --for vscode` and merge into `servers`. The entry includes `"type": "stdio"`. Trust the workspace if prompted and verify with **MCP: List Servers**. [VS Code MCP configuration](https://code.visualstudio.com/docs/agents/reference/mcp-configuration) · [Copilot local server fields](https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-command-reference#local-server-configuration-fields)

```json
{
  "servers": {
    "power-automate": {
      "type": "stdio",
      "command": "C:/path/to/power-automate-mcp.exe",
      "args": ["--mode", "full"]
    }
  }
}
```

## Command line

| Command                                   | Behavior                                   |
| ----------------------------------------- | ------------------------------------------ |
| `power-automate-mcp`                      | Run one MCP connection on stdin and stdout |
| `power-automate-mcp --help`               | Show startup options and local commands    |
| `power-automate-mcp --version`            | Print the installed version                |
| `power-automate-mcp doctor [--json]`      | Check the selected mode                    |
| `power-automate-mcp where`                | Print the verified absolute launcher path  |
| `power-automate-mcp ensurepath`           | Set up PATH for the current user           |
| `power-automate-mcp export config --help` | Show client formats and export options     |

Place `--mode` before `export config` or on either side of `doctor`. Local setup commands leave MCP and PAD inactive. A bare server invocation waits for protocol input.

## Access modes

| Mode        | Availability                      | Tools                                                                   |
| ----------- | --------------------------------- | ----------------------------------------------------------------------- |
| `full`      | Windows, default on Windows       | All 83 tools, including draft edits, persistent changes and execution   |
| `read-only` | Windows                           | Nine tools with local calculations and passive Designer access          |
| `headless`  | Windows and supported glibc Linux | Six tools for the action catalog, serialization and regular expressions |

Headless exposes `desktop_action_search`, `desktop_action_describe`, `desktop_action_serialize`, `desktop_regex_validate`, `desktop_regex_match` and `desktop_regex_replace`. It is the default outside Windows. Startup rejects `full` and `read-only` there before opening stdio. Wheel availability follows the [platform requirements](compatibility.md#platforms-and-languages).

Read-only can observe open Designers, return sensitive names and maintain connection-local references. It excludes Console access and readers that may expand a dropdown, restore a window, select actions, scroll, use Copy or change a filter. Open the intended Designer before discovery. A hidden or unknown tool returns the same invalid-parameters error. Review [privacy and execution risks](../SECURITY.md) before connecting a client.

### Environment settings and complete exports

- `POWER_AUTOMATE_MCP_MODE` accepts the same values as `--mode`. Conflicting selections are errors. Every export pins the effective mode in `args`.
- `POWER_AUTOMATE_MCP_DESKTOP=disabled` vetoes live desktop access in Windows desktop modes while preserving their tool lists. Both export variants preserve this veto. They omit the default `enabled` value and omit this switch in headless mode.
- `POWER_AUTOMATE_MCP_LOCALE` accepts a language such as `en` or a tag such as `pt-BR`. It selects preferred resources for desktop sessions without determining the Designer language. `--all` includes an explicitly configured locale in a desktop mode with live access enabled.

Exports omit the environment block when no settings apply. Restart the MCP connection after changing settings.

## A tool is missing

Compare the mode from `doctor --json` with the advertised tool count. Check the command and environment the client uses. If the tool count matches and live access fails, check the legacy desktop veto and [installation diagnostics](installation.md#check-an-installation).

On Linux, remove an inherited `POWER_AUTOMATE_MCP_MODE=full` or `read-only` setting, or set it to `headless`. If the client also passes `--mode`, remove the argument or select `headless` there too.
