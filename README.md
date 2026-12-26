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

> The export commands below require a development build. For the published version, see [setup with 0.1.0a3](https://github.com/diogotoporcov/power-automate-mcp/blob/main/docs/installation.md#locate-the-launcher-in-010a3).

### 1. Install the server

Install Power Automate MCP using your preferred Python package manager.

**pip**

```bash
pip install --pre power-automate-mcp
```

**uv**

```bash
uv tool install power-automate-mcp
```

**pipx**

```bash
pipx install power-automate-mcp --pip-args="--pre"
```

Alternatively, download a prebuilt wheel from [GitHub Releases](https://github.com/diogotoporcov/power-automate-mcp/releases) or [build from source](https://github.com/diogotoporcov/power-automate-mcp/blob/main/docs/installation.md#build-from-source).

### 2. Connect your assistant to the server

Run the following command from any directory to print your MCP configuration.

```bash
power-automate-mcp export config
```

To save the configuration to a file, use `--output`.

```bash
power-automate-mcp export config --output config.json
```

You can also export the configuration for a specific client.

**Codex**

```bash
power-automate-mcp export config --for codex --output config.toml
```

**Claude**

```bash
power-automate-mcp export config --for claude --output config.json
```

See the [configuration guide](https://github.com/diogotoporcov/power-automate-mcp/blob/main/docs/configuration.md) for all supported clients and setup instructions.

### 3. Test the MCP server

Save the [sample report](https://github.com/diogotoporcov/power-automate-mcp/blob/main/examples/paid-orders/input/orders-report.csv) in any folder your assistant has permission to read. Select the file in your chat or tell your assistant where to find it. Then send the [Paid Orders prompt](#with-power-automate-mcp).

The **Paid Orders** flow should open in the Designer without running. Check that the original report is unchanged and that the flow hasn’t created `paid-orders.csv`.

Want to try a different task? [Browse all five examples](https://github.com/diogotoporcov/power-automate-mcp/blob/main/examples/README.md).

## Security and privacy

When using AI assistants with access to local resources, sensitive information may become part of the model’s context, depending on the tools used, permissions granted, and client configuration.

Depending on the [selected access mode](https://github.com/diogotoporcov/power-automate-mcp/blob/main/docs/configuration.md#access-modes), Power Automate MCP may inspect, modify, and run desktop flows. Developing and running automations may expose sensitive information displayed in desktop applications and websites.

Review our [security and privacy guidelines](https://github.com/diogotoporcov/power-automate-mcp/blob/main/SECURITY.md) for recommended practices when working with sensitive data and production environments.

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
