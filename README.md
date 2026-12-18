# Power Automate MCP

[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB?style=flat&logo=python&logoColor=white)](#installation)
[![MCP stdio](https://img.shields.io/badge/MCP-stdio-333333?style=flat&logo=modelcontextprotocol&logoColor=white)](#installation)
[![Development Preview](https://img.shields.io/badge/Status-Development_Preview-B45309?style=flat)](#offline-catalog)

Connect an MCP assistant to a local catalog of Power Automate for desktop actions. This development preview includes one synthetic example, **Replace text**, with literal and regular expression variants.

## Installation

From a source checkout, use Python 3.12 or later in a virtual environment.

```sh
python -m pip install .
```

Configure your MCP client to run the installed `power-automate-mcp` executable over stdio with no arguments.

## Offline catalog

Use `desktop_action_search` to find an action by name or alias. Pass its ID to `desktop_action_describe` to compare parameters and native signatures. Both tools work without Power Automate installed.

<details>
<summary>Example tool arguments</summary>

Search for an alias.

```json
{ "query": "substitute", "limit": 10 }
```

Describe both variants.

```json
{ "action": "text.replace" }
```

Choose literal matching with ordinal comparison.

```json
{ "action": "text.replace", "inputs": { "use_regex": false, "comparison_type": "ordinal" } }
```

Choose regular expressions.

```json
{ "action": "text.replace", "inputs": { "use_regex": true } }
```

</details>

## Read-only Designer sessions

On Windows, installation also selects the automation dependencies. Use the same unlocked desktop as your open Designer. Call `desktop_session_discover` to list candidates, then pass a chosen `candidate_id` to `desktop_session_bind` on the same connection.

Binding reports session metadata, including the selected subflow and available build and language evidence. Flow mode can remain unknown. The server cannot edit or run flows. Set `POWER_AUTOMATE_MCP_DESKTOP=disabled` for catalog-only use.

## Documentation

[Architecture](docs/architecture.md) | [Catalog guide](docs/catalog.md) | [Contributing](CONTRIBUTING.md) | [Security](SECURITY.md)

Power Automate MCP is an independent, unofficial project unaffiliated with Microsoft.
