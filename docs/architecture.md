# Architecture

The server answers two questions about its packaged catalog. Search identifies an action. Description shows the variants and parameter conditions that match a partial request. Both operations run locally without inspecting a desktop session.

## Follow a request

Consider a client looking for the native signature `Text.Replace.ReplaceTextWithRegex`.

1. **Startup.** The `power-automate-mcp` entry point calls `main()` in `__main__.py`. It loads the catalog once and starts the asynchronous stdio server.
2. **Loading.** `load_catalog()` reads installed package resources. The loader checks for duplicate JSON keys. Typed records check references, conditions, argument membership, duplicates and output references. The record supplies the native argument order, which tests verify against the example. The catalog builds lookup terms from separate language packs.
3. **Discovery.** `server.serve()` advertises the two tools using input and output schemas from their models.
4. **Search.** The adapter validates a `Search` request. `Catalog.search()` recognizes the exact signature, returns `text.replace` and identifies its `regex` variant. Ranking and the result limit apply to distinct actions.
5. **Description.** The client calls `desktop_action_describe` with `{"action":"text.replace","inputs":{"use_regex":true}}`. Search did not set any session state. The request supplies the selector explicitly.
6. **Response.** The catalog reports the regex signature, its active fields, ordered arguments and output metadata. The adapter emits equivalent structured and JSON text results. Closing stdin ends the process.

## Code map

Paths below are relative to `src/power_automate_mcp/` unless marked as tests.

| Location                         | Responsibility                                               | Boundary to preserve                                                 |
| -------------------------------- | ------------------------------------------------------------ | -------------------------------------------------------------------- |
| `__main__.py`                    | Compose the process                                          | Keep installation and startup separate from query rules              |
| `server.py`                      | Register tools, validate requests and translate results      | Keep transport objects and SDK details out of the catalog            |
| `models.py`                      | Typed requests, results and catalog definitions              | Reject invalid structure and broken internal references              |
| `catalog.py`                     | Load records, index terms, rank matches and resolve variants | Query behavior stays testable without an MCP session                 |
| `data/actions/text/replace.json` | Reviewed action records                                      | Preserve canonical IDs, native signatures and ordered argument lists |
| `data/locales/en-US/text.json`   | Display labels, aliases, keywords and option names           | Translating a label must preserve the technical ID                   |
| `tests/test_catalog.py`          | Catalog behavior and request rejection                       | Include ownership, alias, condition and invalid-record cases         |
| `tests/test_stdio.py`            | Process-level client behavior                                | Check tool discovery, calls, errors, schemas and EOF                 |
| `tests/check_archives.py`        | Distribution contents                                        | Review the wheel and source archive independently                    |
| `tests/check_install.py`         | Clean wheel installation                                     | Run the protocol tests against the installed executable              |
| `tests/test_docs.py`             | Public documentation links                                   | Check local targets and heading fragments offline                    |

The entry point connects the adapter and catalog. Both use shared contracts. A change to framing or SDK registration belongs in the adapter. A change to which variants remain possible belongs in catalog logic. Neither query requires a Windows import.

## One action, several identities

| Identity              | Example                             | Interpretation                               |
| --------------------- | ----------------------------------- | -------------------------------------------- |
| Canonical action      | `text.replace`                      | Input to the description tool                |
| Native tree ID        | `Text.Replace`                      | Identifier associated with the Designer tree |
| English display label | Replace text                        | User-facing name                             |
| Search alias          | substitute                          | Alternative discovery term                   |
| Literal signature     | `Text.Replace.ReplaceText`          | Native action with a comparison argument     |
| Regex signature       | `Text.Replace.ReplaceTextWithRegex` | Native action without a comparison argument  |

`use_regex` controls which signature applies. It is absent from the native argument order. Both variants describe the `Result` binding and its suggested variable name, `Replaced`. A description reports metadata only. It never runs the action.

## Failure boundaries

A request with an invalid shape fails before a catalog operation runs. A request with a valid shape can still refer to an unknown action or an inactive parameter. The catalog returns fixed diagnostics through the adapter. Unexpected input names and values remain outside those messages.

A malformed packaged definition is a data integrity problem. Diagnose it at load time. Avoid silently dropping a broken record and presenting an incomplete index as complete.

## Reviewing catalog evidence

The [offline catalog builder](catalog.md) lives under `tools/catalog/` in the source distribution. It imports shared contracts and validation from the application. Runtime modules never import the builder. Compilation and comparison produce local review artifacts. Promoting a reviewed record into packaged data is a separate change.

The distributed example is synthetic. Use the following criteria when evaluating additions. These are review criteria, not fields guaranteed in the current tool output.

| Claim              | Evidence needed                                                                        |
| ------------------ | -------------------------------------------------------------------------------------- |
| Discovered         | Native identity and source context, including build, mode and language when applicable |
| Form inspected     | Observed inputs, outputs, availability and relevant selector choices                   |
| Signature observed | Sanitized native copy linked to one configuration                                      |
| Text generated     | Structured test case and an independently checked expected representation              |
| Paste verified     | Identification and readback of the inserted range, including diagnostic changes        |
| Execution verified | Controlled input, expected result and a measured outcome on the stated environment     |

An external name match is a candidate association. Preserve uncertainty, unavailable controls and multiple possible signatures. Record what was verified per capability and variant. Give percentages a denominator. Keep redistribution approval independent of technical confidence.

The current runtime has no live discovery, flow editing, rendering or execution path. Those capabilities require separate evidence before appearing in user-facing support claims.

## Where to change things

- **New search term** — update the appropriate language pack and demonstrate that the canonical ID and display language stay stable.
- **Incorrect condition** — inspect the action record and variant resolution together. Test omitted, explicit and contradictory inputs.
- **Changed result field** — update the model, inspect the client-visible schema and exercise an installed server.
- **New packaged file** — verify provenance and inclusion in each intended artifact. Review the distribution test.

See the [engineering guidelines](engineering.md) for code and review conventions and the [decision index](decisions/README.md) for the design rationale.
