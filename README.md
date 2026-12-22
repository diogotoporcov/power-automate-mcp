# Power Automate MCP (Unofficial)

[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB?style=flat&logo=python&logoColor=white)](#get-started)
[![Platform Windows](https://img.shields.io/badge/Platform-Windows-0078D4?style=flat)](https://github.com/diogotoporcov/power-automate-mcp/blob/main/docs/compatibility.md)
[![MCP stdio](https://img.shields.io/badge/MCP-stdio-333333?style=flat&logo=modelcontextprotocol&logoColor=white)](#2-connect-your-assistant-to-the-server)
[![Alpha](https://img.shields.io/badge/Status-Alpha-B45309?style=flat)](https://github.com/diogotoporcov/power-automate-mcp/blob/main/docs/compatibility.md)
[![Ruff](https://img.shields.io/badge/Lint-Ruff-5B21B6?style=flat&logo=ruff&logoColor=white)](https://github.com/diogotoporcov/power-automate-mcp/blob/main/CONTRIBUTING.md#check-your-change)
[![mypy strict](https://img.shields.io/badge/mypy-strict-166534?style=flat)](https://github.com/diogotoporcov/power-automate-mcp/blob/main/CONTRIBUTING.md#check-your-change)
[![GPLv3 only](https://img.shields.io/badge/License-GPLv3_only-245B91?style=flat)](https://github.com/diogotoporcov/power-automate-mcp/blob/main/LICENSE)

**Power Automate MCP** is a local Model Context Protocol (MCP) server for Microsoft Power Automate for desktop. It lets your AI assistant build, run, and debug desktop flows directly in the Designer on Windows.

[Get started](#get-started) · [Tool reference](https://github.com/diogotoporcov/power-automate-mcp/blob/main/docs/tools.md) · [Compatibility](https://github.com/diogotoporcov/power-automate-mcp/blob/main/docs/compatibility.md) · [Contributing](https://github.com/diogotoporcov/power-automate-mcp/blob/main/CONTRIBUTING.md)

## Without Power Automate MCP

Every month, you get an orders report that your accounting software rejects. The report has a title above the column names, and amounts look like `$1,249.90`. You clean up the file, filter out unpaid orders, and add up the payments by hand.

## With Power Automate MCP

Give your assistant access to a sample report and describe what your accounting software needs.

> Look at `orders-report.csv` and use Power Automate MCP to create a desktop flow called **Paid Orders**. I need a comma-separated file called `paid-orders.csv` in the same folder, with one row per paid order. The first line should be `Name,Total`. Keep the order numbers intact and format amounts like `1249.90`.
>
> Calculate the total collected across all paid orders and keep it in `PaidTotal`. Leave the original file untouched. Open the new flow in the Designer so I can review it. **Don’t run it.**

<details>
<summary>View the sample report and expected result</summary>

**Input · `orders-report.csv`**

```csv
Monthly Orders Report — December 2026
Name;Financial Status;Total
#1001;paid;$1,249.90
#1002;paid;$89.50
#1003;pending;$230.00
#1004;paid;$35.75
```

**Expected output · `paid-orders.csv`**

```csv
Name,Total
#1001,1249.90
#1002,89.50
#1004,35.75
```

The three paid orders total **$1,375.15**. Order `#1003` is still pending. The flow should create the output file only when it runs.

</details>

## Get started

This project is in **Alpha**. For live automation, use Windows x64, Python 3.12 or later, and an unlocked desktop with Power Automate installed and signed in. English is the best-tested interface language. Brazilian Portuguese support is partial.

### 1. Install the server

After publication, use the [pinned Alpha installation instructions](https://github.com/diogotoporcov/power-automate-mcp/blob/main/docs/installation.md#alpha-installation). To build this candidate from source, check the [Windows build prerequisites](https://github.com/diogotoporcov/power-automate-mcp/blob/main/CONTRIBUTING.md#set-up-a-checkout). Then run these commands in PowerShell from the repository root.

```powershell
uv sync --locked --python 3.12
.\.venv\Scripts\power-automate-mcp.exe doctor
```

### 2. Connect your assistant to the server

Add a local **stdio** server to your MCP client. Select `power-automate-mcp.exe` from the installation’s `.venv\Scripts` folder.

If your client uses `mcpServers`, replace the placeholder below with the executable’s full path. Use forward slashes or double each backslash in JSON.

```json
{
  "mcpServers": {
    "power-automate": {
      "command": "<full path to power-automate-mcp.exe>",
      "args": ["--mode", "full"]
    }
  }
}
```

This configuration uses `full` mode so your assistant can edit and run flows. Use `read-only` to limit desktop access to finding open Designers, connecting to one, and checking its status. Use `headless` mode to explore actions, generate Robin code, and work with regular expressions without opening Power Automate Desktop. See [all access modes](https://github.com/diogotoporcov/power-automate-mcp/blob/main/docs/configuration.md).

> [!WARNING]
> Any AI agent with access to your tools may receive private data. Depending on your client and settings, it may send flow definitions, variable values, or other tool results to a model provider. Review your client’s data handling settings before connecting.
>
> Running a flow can change files or contact external services. Some Designer operations replace the Windows clipboard contents without a backup. Use a test flow with sample data.

### 3. Test the MCP server

Save the [sample report](https://github.com/diogotoporcov/power-automate-mcp/blob/main/examples/paid-orders/input/orders-report.csv) in any folder your assistant has permission to read. Select the file in your chat or tell your assistant where to find it. Then send the [Paid Orders prompt](#with-power-automate-mcp).

The **Paid Orders** flow should open in the Designer without running. Check that the original report is unchanged and that the flow hasn’t created `paid-orders.csv`.

Want to try a different task? [Browse all five examples](https://github.com/diogotoporcov/power-automate-mcp/blob/main/examples/README.md).

## Documentation

- [Installation](https://github.com/diogotoporcov/power-automate-mcp/blob/main/docs/installation.md) — requirements, installation checks, and troubleshooting.
- [Configuration](https://github.com/diogotoporcov/power-automate-mcp/blob/main/docs/configuration.md) — client settings, access modes, and command-line options.
- [Tool reference](https://github.com/diogotoporcov/power-automate-mcp/blob/main/docs/tools.md) — commands, arguments, and examples for the 83 available tools.
- [Desktop automation](https://github.com/diogotoporcov/power-automate-mcp/blob/main/docs/automation.md) — create, edit, save, and run flows.
- [Debugging](https://github.com/diogotoporcov/power-automate-mcp/blob/main/docs/debugging.md) — step through a flow and inspect variables.
- [Structured authoring](https://github.com/diogotoporcov/power-automate-mcp/blob/main/docs/serialization.md) — generate Power Automate actions and programs from JSON.
- [.NET regular expressions](https://github.com/diogotoporcov/power-automate-mcp/blob/main/docs/regex.md) — test matches, replacements, and escaping.
- [Compatibility](https://github.com/diogotoporcov/power-automate-mcp/blob/main/docs/compatibility.md) — known Designer behavior and workarounds.
- [Privacy and security](https://github.com/diogotoporcov/power-automate-mcp/blob/main/SECURITY.md) · [Report a vulnerability](https://github.com/diogotoporcov/power-automate-mcp/blob/main/SECURITY.md) · [Contribute](https://github.com/diogotoporcov/power-automate-mcp/blob/main/CONTRIBUTING.md)

## License

[GPL-3.0-only](https://github.com/diogotoporcov/power-automate-mcp/blob/main/LICENSE). Third-party materials retain their own terms. The action catalog includes technical identifiers, enum choices, and synthetic examples adapted from Joe Green’s PAD Robin Action Knowledge Base 3.5.1 (2026) under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).

## Disclaimer

Power Automate MCP is an independent project. Microsoft does not sponsor, endorse, or maintain it. Microsoft and Power Automate are trademarks of Microsoft Corporation.

<!-- mcp-name: io.github.diogotoporcov/power-automate-mcp -->
