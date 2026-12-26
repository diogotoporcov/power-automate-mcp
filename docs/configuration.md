# Configure a local connection

Run the server over stdio on the machine where the client launches its tools. For live desktop tools, use the Windows session that runs Power Automate for desktop (PAD). See [Installation](installation.md).

## Export a configuration

```bash
power-automate-mcp doctor
power-automate-mcp export config
power-automate-mcp export config --for codex --output config.toml
```

The export includes the absolute launcher path and pins the effective mode. If the launcher is missing from PATH, activate its virtual environment or use the interpreter from the installation.

```bash
python -m power_automate_mcp where
python -m power_automate_mcp export config
```

## Export options

| Option          | Behavior                                                                                                                                                                                                                                              |
| --------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `--for CLIENT`  | Selects a client format. Omitting it produces JSON with a top-level `mcpServers` object.                                                                                                                                                              |
| `--output PATH` | Saves the same UTF-8 output to a new file. The parent directory must exist. Relative paths start at the current working directory. The CLI refuses to overwrite an existing destination. The target determines the format regardless of the filename. |
| `--all`         | Includes additional applicable [environment settings](#environment-variables). Both variants preserve an active desktop veto.                                                                                                                         |
| `--mode MODE`   | Goes before `export config` and selects an [access mode](#access-modes) supported by the host.                                                                                                                                                        |

Export to a separate file when the client configuration already exists. Merge the `power-automate` entry into the corresponding section, preserving other servers and settings. Update an existing entry in place. Keep machine-specific launcher paths out of shared repositories.

## Supported clients

| Client                                                                 | `--for`      | Output             |
| ---------------------------------------------------------------------- | ------------ | ------------------ |
| [OpenAI Codex](#openai-codex)                                          | `codex`      | TOML `mcp_servers` |
| [Claude Desktop](#claude-desktop)                                      | `claude`     | JSON `mcpServers`  |
| [Claude Code](#claude-code)                                            | `claude`     | JSON `mcpServers`  |
| [Cursor](#cursor)                                                      | `cursor`     | JSON `mcpServers`  |
| [JetBrains Air in IDEs](#jetbrains-air-in-ides)                        | `jetbrains`  | JSON `mcpServers`  |
| [Visual Studio Code](#visual-studio-code) with Copilot                 | Omit `--for` | JSON `mcpServers`  |
| [Visual Studio Code](#visual-studio-code) editor-managed configuration | `vscode`     | JSON `servers`     |

### OpenAI Codex

**Export**

```bash
power-automate-mcp export config --for codex
```

**Configuration file.** Use `%USERPROFILE%\.codex\config.toml` on Windows or `~/.codex/config.toml` on Linux. If you set `CODEX_HOME`, use the `config.toml` there. For a trusted project, place `.codex/config.toml` at the project root. The CLI and IDE extension share these settings.

**Configuration example** (Linux)

```toml
[mcp_servers.power-automate]
command = "/path/to/power-automate-mcp"
args = ["--mode", "headless"]
```

**Verify the connection.** Restart Codex and inspect the server with `/mcp` in the CLI. Run `codex mcp list` to check the configured entry. See [OpenAI's Codex MCP setup](https://developers.openai.com/resources/docs-mcp).

### Claude Desktop

**Export**

```bash
power-automate-mcp export config --for claude
```

**Configuration file.** Open **Settings → Developer → Edit Config** to locate the app's `claude_desktop_config.json`. The standard Windows path is `%APPDATA%\Claude\claude_desktop_config.json`. In the Linux beta, use the file opened by the app (typically `~/.config/Claude/claude_desktop_config.json` with the default XDG configuration directory).

**Configuration example.** Use the [shared JSON example](#shared-json-configuration-example).

**Verify the connection.** Quit Claude Desktop completely, reopen it and check that Power Automate tools are available in a local chat. See [local server setup](https://modelcontextprotocol.io/docs/develop/connect-local-servers) and [Claude Desktop platform availability](https://support.claude.com/en/articles/10065433-install-claude-desktop).

### Claude Code

**Export**

```bash
power-automate-mcp export config --for claude
```

**Configuration file.** On Windows or Linux, use `.mcp.json` at the trusted project's root. Keep machine-specific launcher paths in a local copy. To configure the server for all your projects, use `claude mcp add-json --scope user` with the single server object.

**Configuration example.** Use the [shared JSON example](#shared-json-configuration-example).

**Verify the connection.** Open Claude Code from the project, approve the server if prompted and check `/mcp`. See the [Claude Code MCP guide](https://code.claude.com/docs/en/mcp).

### Cursor

**Export**

```bash
power-automate-mcp export config --for cursor
```

**Configuration file.** For a local project on Windows or Linux, use `.cursor/mcp.json` in the project root. For all projects, use `%USERPROFILE%\.cursor\mcp.json` on Windows or `~/.cursor/mcp.json` on Linux.

**Configuration example.** Use the [shared JSON example](#shared-json-configuration-example).

**Verify the connection.** Enable the server in the local client's MCP settings and check its tools in an agent session. Hosted agents run on a different machine and cannot use your local launcher. See the [Cursor MCP guide](https://cursor.com/docs/context/mcp).

### JetBrains Air in IDEs

**Export**

```bash
power-automate-mcp export config --for jetbrains
```

**Configuration file.** Open **Settings → AI → Air → MCP Servers → Edit MCPs**. The file is `%USERPROFILE%\.jetbrains\mcp\mcp.json` on Windows and `~/.jetbrains/mcp/mcp.json` on Linux.

**Configuration example.** Use the [shared JSON example](#shared-json-configuration-example).

**Verify the connection.** Reload the server list, enable Power Automate and start a local session with an agent that supports stdio. Ask it to call `desktop_action_search`. See the [Air MCP guide](https://www.jetbrains.com/help/air/air-in-ides-extend-agent-capabilities.html).

### Visual Studio Code

#### Copilot configuration

**Export**

```bash
power-automate-mcp export config
```

**Configuration file.** In the local Copilot session, open **Chat: Open Customizations → MCP Servers**. The Copilot user file is `%USERPROFILE%\.copilot\mcp-config.json` on Windows or `~/.copilot/mcp-config.json` on Linux, unless you set `COPILOT_HOME`. To use `.mcp.json` at the workspace root, enable `chat.mcp.workspaceRootConfig.enabled` if required by your VS Code version.

**Configuration example.** Add `"type": "stdio"` and `"tools": ["*"]` to the default export for native Copilot. The selected server mode still determines which tools the server exposes.

```json
{
  "mcpServers": {
    "power-automate": {
      "type": "stdio",
      "command": "/path/to/power-automate-mcp",
      "args": ["--mode", "headless"],
      "tools": ["*"]
    }
  }
}
```

**Verify the connection.** Check the server in the **MCP Servers** customization view for the intended local Copilot session.

#### Editor-managed configuration

**Export**

```bash
power-automate-mcp export config --for vscode
```

**Configuration file.** For existing editor-managed definitions, merge into the workspace's `.vscode/mcp.json` or use **MCP: Open User Configuration** to locate the active VS Code profile's `mcp.json`. These files use the VS Code `servers` format.

**Configuration example** (Windows)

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

**Verify the connection.** Trust the workspace if prompted, then use **MCP: List Servers**. To reuse the definition with native Copilot, follow the editor's [forwarding or migration guidance](https://code.visualstudio.com/docs/agents/reference/mcp-configuration). See [Copilot local server fields](https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-command-reference#local-server-configuration-fields).

### Shared JSON configuration example

This format applies to Claude Desktop, Claude Code, Cursor and JetBrains Air. The example selects passive Designer access on Windows. On Linux, supply the absolute Linux launcher path and select `headless`.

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

| Mode        | Windows x64 | Supported Linux x86-64 | Tools                                                            |
| ----------- | ----------- | ---------------------- | ---------------------------------------------------------------- |
| `full`      | Default     | Unavailable            | 83, including draft edits, persistent changes and execution      |
| `read-only` | Available   | Unavailable            | 9, including local calculations and passive Designer access      |
| `headless`  | Available   | Default and only mode  | 6, for the action catalog, serialization and regular expressions |

Headless exposes `desktop_action_search`, `desktop_action_describe`, `desktop_action_serialize`, `desktop_regex_validate`, `desktop_regex_match` and `desktop_regex_replace`. It is the default outside Windows. Startup rejects `full` and `read-only` there before opening stdio. Wheel availability follows the [platform requirements](compatibility.md#supported-platforms).

Read-only can observe open Designers, return sensitive names and maintain connection-local references. It excludes Console access and readers that may expand a dropdown, restore a window, select actions, scroll, use Copy or change a filter. Open the intended Designer before discovery. A hidden or unknown tool returns the same invalid-parameters error. Review [privacy and execution risks](../SECURITY.md) before connecting a client.

## Environment variables

- `POWER_AUTOMATE_MCP_MODE` accepts the same values as `--mode`. Conflicting selections are errors. Every export pins the effective mode in `args`.
- `POWER_AUTOMATE_MCP_DESKTOP=disabled` vetoes live desktop access in Windows desktop modes while preserving their tool lists. Both export variants preserve this veto. They omit the default `enabled` value and omit this switch in headless mode.
- `POWER_AUTOMATE_MCP_LOCALE` accepts a language such as `en` or a tag such as `pt-BR`. It selects preferred resources for desktop sessions without determining the Designer language. `--all` includes an explicitly configured locale in a desktop mode with live access enabled.

Exports omit the environment block when no settings apply. Restart the MCP connection after changing settings.

## Troubleshooting

**The launcher is missing from PATH.** Use the Python interpreter from the intended installation and run `python -m power_automate_mcp where`. See [PATH setup and diagnostics](installation.md#troubleshooting).

**Export is unavailable in your installed version.** Use your client's configuration example and replace the placeholder with the absolute launcher path. Activate the virtual environment if needed, then run `(Get-Command power-automate-mcp.exe).Source` in PowerShell or `command -v power-automate-mcp` on Linux. On Linux with 0.1.0a3, set `args` explicitly to `["--mode", "headless"]`.

**The editor displays a server but cannot start it.** Check that the host running the agent can access the exported launcher. Remote sessions, containers and WSL can have a different filesystem and environment from the client window. Use the format the intended session reads.

**A tool is missing.** Compare the mode from `doctor --json` with the advertised tool count. Check the command and environment the client uses. If the tool count matches and live access fails, check the legacy desktop veto and [installation diagnostics](installation.md#verify-your-installation).

On Linux, remove an inherited `POWER_AUTOMATE_MCP_MODE=full` or `read-only` setting, or set it to `headless`. If the client also passes `--mode`, remove the argument or select `headless` there too.
