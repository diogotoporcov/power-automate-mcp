# Catalog builder

## Classic desktop actions

Search the same catalog for [email](email.md), [CMD sessions](cmd.md), [OCR](ocr.md), [workstation](workstation.md) and [terminal emulation](terminal-emulation.md). Use the selector inputs from the action description to identify active fields before serializing.

| Designer category | Action                                                                     | Catalog ID                              | Robin signature                      |
| ----------------- | -------------------------------------------------------------------------- | --------------------------------------- | ------------------------------------ |
| Run flow          | [Run desktop flow](serialization.md#call-a-desktop-flow)                   | `language_constructs.run_flow`          | `External.RunFlow`                   |
| Testing           | [Test a desktop flow](serialization.md#author-a-test)                      | `language_constructs.run_test_flow`     | `External.RunTestFlow`               |
| Testing           | [Assert](serialization.md#author-a-test)                                   | `testing.assert`                        | `Testing.Assert`                     |
| Variables         | [Evaluate Power Fx expression](expressions.md#evaluate-a-power-fx-formula) | `language_constructs.evaluate_power_fx` | `External.EvaluatePowerFxExpression` |
| Message boxes     | [Display custom form](custom-forms.md)                                     | `display.show_custom_dialog`            | `Display.ShowCustomDialog`           |

A description lists fixed bindings. For both desktop flow calls, the selected flow determines the names and types in the dynamic `inputs` and `outputs` maps. A description with empty fixed outputs can still accept those bindings.

## Office and file transfer actions

See [Excel](excel.md), [Word](word.md) and [FTP, SFTP and FTPS](ftp.md) for Classic selectors, instance references and complete serialization examples. Catalog search and serialization work headlessly. Desktop execution requires the corresponding applications or server. A successful serialization does not check credentials, document permissions or connectivity.

## Look up an action

Ask your assistant for help configuring **Replace text** using the action catalog.

> My phone numbers look like (11) 91234-5678. How can I keep just the digits in Power Automate Desktop?

> I need to replace each sequence of digits in a string with a single asterisk. Which action and settings should I use?

Call `desktop_action_search` with an alias.

```json
{ "query": "substitute", "limit": 10 }
```

Pass the returned ID to `desktop_action_describe`. Omitting the selector keeps both variants visible.

```json
{ "action": "text.replace" }
```

Check `authoring` in the description for direct references, property and index reads, [text composition](expressions.md) and modified variables by variant. Supply scalar selectors to narrow the description. Pass expressions and lists only when serializing.

Compare a literal search using ordinal comparison with a regular expression search.

```json
{ "action": "text.replace", "inputs": { "use_regex": false, "comparison_type": "ordinal" } }
```

```json
{ "action": "text.replace", "inputs": { "use_regex": true } }
```

The native signatures are `Text.Replace.ReplaceText` and `Text.Replace.ReplaceTextWithRegex`, respectively. See Microsoft's [Replace text reference](https://learn.microsoft.com/en-us/power-automate/desktop-flows/actions-reference/text#replace) for the action itself.

Use the returned parameters, choices and output bindings to configure and serialize conventional actions. Consult `references` only when you need more detail. The official link is `references[0].url`. For example, the regex guide explains replacement escapes, while the serialization guide shows how to supply an empty replacement. Search returns compact matches. Neither tool downloads documentation.

## Maintain action references

Every reviewed action requires a nonempty `references` array. Each entry has three fields.

- `title` identifies the resource using **Source — Subject**. Use the same title for sections of one Microsoft Learn article.
- `description` tells a reader or agent what the linked section covers and when it helps. For a simple action, “Official documentation for the Clear clipboard contents action.” is enough. Add topics only when they help someone choose a resource. Leave functional behavior to the action description and parameter details to the structured metadata. Keep validation findings out of link descriptions.
- `url` is a public HTTPS link without credentials. Keep URLs unique within the action. Different sections can share a page.

Put Microsoft Learn first. Verify the final English page, section heading and HTML fragment after redirects. If a dedicated section is missing, link to the closest official explanation and describe its actual scope. For example, the release notes for **Filter list** announce availability.

Add a project guide only when it explains an MCP input structure, serialization rule, interoperability issue, compatibility limit or recovery step that the official section leaves open. Reuse guides across related actions. This excerpt from **Parse text** shows both types of reference.

```json
{
  "references": [
    {
      "title": "Microsoft Learn — Text actions",
      "description": "Official documentation for Parse text, covering regex searches, starting positions and multiple matches.",
      "url": "https://learn.microsoft.com/en-us/power-automate/desktop-flows/actions-reference/text#parsetext"
    },
    {
      "title": "Power Automate MCP — Regular expressions",
      "description": "Examples of .NET captures, UTF-16 positions and first versus all matches.",
      "url": "https://raw.githubusercontent.com/diogotoporcov/power-automate-mcp/v0.1.0a8/docs/regex.md"
    }
  ]
}
```

Link to raw Markdown at a published tag that covers the installed behavior. For a new guide under development, use its planned `main` path and read the matching file under `docs/` in the checkout until it is published. Before release, verify each raw URL and pin moving links to a published revision containing the guide. Resolve relative links against the document URL. A fragment doesn't limit a raw download to one section.

The builder's dataset-level `reference` identifies an evidence source. A variant's `emission.references` lists variable inputs. Keep both separate from action documentation.

## Build and compare records

For reviewed runtime definitions, follow [Enable a catalog variant](serialization.md#enable-a-catalog-variant). A description can remain available with no emission policy. The builder never enables emission from a match or a verification claim.

Use the builder from a development checkout or an extracted source distribution. It compiles local evidence for review and compares two compilations. The installed server reads only reviewed package resources. It never opens a build artifact or exposes a maintenance tool.

For the current [action and variant matrix](serialization.md#additional-actions), use the canonical ID and narrow a description with its selector. Numeric inputs retain their JSON type. Reference-only fields describe runtime expectations and can be omitted from a partial query. To add a category, check AutomationIds in the native panel, compile and review the evidence, add records under their Designer category and keep English labels in the matching locale pack. Review mutation targets, bounds and binding order separately in the emission policy. Add differential fixtures, archive membership checks and installed protocol tests before enabling emission.

## Try a synthetic update

Run `uv sync --locked --python 3.12` once in a dedicated checkout. Choose a new output name for each command. The parent directory must already exist. These examples use the ignored build directory.

```sh
mkdir build
uv run --offline python -m tools.catalog build --input tests/fixtures/catalog/baseline.json --out build/baseline.json
uv run --offline python -m tools.catalog build --input tests/fixtures/catalog/partial.json --out build/partial.json
uv run --offline python -m tools.catalog diff build/baseline.json build/partial.json --out build/changes.json
```

The [baseline](../tests/fixtures/catalog/baseline.json) includes an incomplete observation.

```json
{ "id": "Demo.Scan", "path": ["Demo"], "enabled": true, "label": "Scan", "priority": "P1" }
```

Two external candidates match this family. Its native variants remain empty and its parameters remain unknown. The other action, `Demo.Check`, carries a reviewed definition, an observed signature and a synthetic readback reference. Neither external candidate acquires that evidence.

The [partial update](../tests/fixtures/catalog/partial.json) disables Scan and omits Check. Expect one changed path, `~/enabled`, one unconfirmed identity and zero confirmed removals. Find the omitted record in the baseline by its key under `content.actions`. Its digest appears in `preserved`. Keep the baseline and its source material. A diff is a review plan and contains no replacement records.

## Inputs and ownership

Use only authorized, sanitized data. Keep raw snapshots, reference files, outputs and diffs in a private directory outside the checkout. Reports may contain labels, help, defaults, references and technical identifiers. The builder does not sanitize arbitrary text. Remove credentials, private paths, usernames, timestamps and session values before preparing inputs. Never commit an entire report.

Choose one input format. Optionally supply `--sha256` with the expected lowercase SHA-256 of the input or root manifest from an independent source. A checksum detects change. Authenticity depends on the origin of that checksum.

### Evidence JSON

The [typed models](../tools/catalog/models.py) define the input contract. Inspect it locally with `uv run --offline python -c "from tools.catalog.models import Dataset; print(Dataset.model_json_schema())"`.

- Supply `source` with a name and revision, `complete` for the observed inventory scope and an `actions` array. Include build, locale, method, limitations, rights and attribution when known. Completeness says nothing about form or signature coverage.
- Identify a leaf by its exact `id` and ordered parent `path`. Optional `categories` use the same format. When supplied, include the full ancestor chain. Category anchors, action labels, aliases and priority remain separate.
- Omit an unknown parameter or output map. Use `{}` only for a known empty set. Map stable keys to observed facts such as native name, type, limits, units, requiredness, section and options. Omit unknown defaults. An explicit null is a recorded observation. Empty strings, zero and false are distinct explicit values. Reviewed defaults must satisfy the declared type. Record disabled, unavailable, absent, redacted and not-applicable states explicitly. Leave connection and license flags unknown unless observed.
- A `form` records controls with their parent, container, visibility, enabled state and observation status. Preserve nested controls and unexplored sections. Record observed transitions separately from reviewed equalities. Do not infer a required field, default or executable signature from a widget.
- A native `variant` records an exact signature, ordered arguments and output names with source and confidence. Under `verification`, key synthetic or independently verified evidence IDs by signature and capability. Rendering, insertion, readback and execution each require their own evidence.
- A `review` contains a complete runtime definition, locale records and a separate redistribution decision. Validation reuses the server models and catalog checks. A declaration of approval requires human review of every contributing source.
- Optional `candidates` require an attributed `reference`. Each candidate has an ID, kind and optional declared selector and ordered input/output facts. No canonical ID is assigned from display text.

### Manifest inventory

Pass `--snapshot DIRECTORY` for a version-one inventory. The root `manifest.json` supplies the schema and catalog versions, build, locale, coverage and a map of relative JSON filenames to SHA-256 digests. The loader checks each listed file before interpreting it. Use the [synthetic adapter test](../tests/python/test_builder.py) as a minimal example.

The snapshot includes `inventory.json`, `sources.json`, `locales/<language>.json`, `locales/<language>.labels.json`, optional `forms/*.json`, `combo_transitions.json` and `variants.json`. Locale labels use JSON-encoded arrays of kind, parent IDs and native ID. Forms join by full identity. Transitions identified by a display query require a unique local association. Source text for native copies is discarded. Scan time and file locations stay outside semantic content.

To add a pinned classic reference, provide `--reference FILE --metadata PIN --attribution CREDIT`. The pin records `repository`, `commit` and `files` keyed by filename with `bytes` and `sha256`. The adapter reads action IDs, kinds, selectors and parameter facts from the reference's `actions` array. It excludes template and example bodies. All inputs are data. No reference code runs.

An optional `--crosswalk FILE` supplies historical priorities and expected associations for the same reference revision. Its `source` identifies the commit. Each `local` row has a path, ID, priority, enabled flag, classification and candidate IDs. The builder recomputes the edges and checks them and `EXTERNAL_ONLY` against the supplied expectations. Omit this option when investigating changed associations.

## Identity and matching

Reviewed IDs use `namespace.action`. Start with the exact AutomationId. Split ASCII alphanumeric components before an uppercase letter following lowercase or a digit and at the end of an acronym before a capitalized word. Lowercase and join words with underscores. For example, `UIAutomation.ReadCSVFile` becomes `ui_automation.read_csv_file`. Preserve digits in their word. For three components, fold the recognized `If`, `Wait` or `While` prefix into the namespace (`If.File.IfFile` becomes `if_file.if_file`). The reviewed spelling exception `Variables.CreateNewDatatable` maps to `variables.create_new_data_table`. These examples illustrate naming only.

Reject unsupported shapes, unsafe Windows components, canonical collisions and path mismatches at review or loading. Provider paths remain observations pending explicit mapping. Never derive a name from the visual tree or a translation. An explicitly empty reviewed `parameters` map confirms zero inputs. Omitting it is invalid.

Store a reviewed definition at `data/actions/<category>/<optional subcategories>/<action>.json`. Follow the English Actions panel through every real subcategory. A directory may hold both files and child directories. Use one label pack per top-level category at `data/locales/<locale>/actions/<category>.json`, keyed by the full canonical ID. For example, `data/actions/system/if_process.json` describes `if_system.if_process` with AutomationId `If.System.IfProcess`. The English pack is `data/locales/en-US/actions/system.json`. The `console.json` and `designer.json` files next to `actions/` under `en-US/` belong to native adapters. Only English ships today.

Use lowercase ASCII words from the English label. Keep adjacent letters and digits together, including acronyms. Expand an optional plural `(s)` to `s`, then replace each run of punctuation, whitespace or other non-ASCII-alphanumeric characters with one underscore and trim outer underscores. For example, Copy file(s) becomes `copy_files.json` and HTTP becomes `http/`. Components must start with a letter, use at most 250 characters before the file extension and avoid reserved Windows device names. Reject case-insensitive collisions. If two labels collapse to one name, review their native paths and record an explicit naming decision before adding either conflicting file. Never append an arbitrary counter.

Discovery visits sorted children recursively through `importlib.resources`. The English pack validates the filename. Each locale must refer to definitions in its own category. A translated label never changes the resource path or the technical identity. See [ADR 0009](decisions/0009-designer-catalog-paths.md).

Assignments, branches, loops, block error handlers, delimiters, regions and comments may use distinct native forms. A signature alone cannot establish a grammar. Custom names and notes preceding a serialized occurrence belong to that occurrence. They never determine identity. Support for each capability remains unknown until independently observed.

Observation storage keys are SHA-256 hashes of compact UTF-8 JSON arrays containing node kind, ordered category path and original ID. Native identifiers never become filenames. Keep canonical IDs, localized terms and native signatures independent.

Match whole technical families by case folding. Local prefixes `If.`, `Wait.` and `While.` select Condition, Wait and While respectively. Other entries use Action. Remove only an external ID's terminal dot and declared selector when present. Match kinds exactly. An identical original ID is exact. Other family matches are normalized. Exact takes precedence among siblings. Shared ownership is ambiguous. Keep all candidate edges, unmatched leaves and external-only IDs. Neither a match nor an observed signature implies successful execution.

## Read the report

Compiled artifact schema 2 records scope and execution mode and preserves omitted external defaults. Recompile schema 1 artifacts from original inputs before comparison. Earlier projections could conflate missing and null defaults. The inventory manifest input remains version 1.

The artifact contains `sha256` over canonical `content`, including the schema version, sources, categories, observations, candidates, lookup tables, priority mapping digest and coverage. Lookup separates exact technical keys from case-folded terms. Record order, alias order and equivalent widget ordering do not affect the digest. Paths, option order and native argument sequences retain their meaning.

Use `coverage.all.inventory` as the denominator for action counts. Each top-level category and priority bucket has its own inventory denominator. Missing bucket counters mean zero. A leaf counts once per capability. Overlapping measures must not be summed.

- Description counts nonempty help or reviewed documentation. Inspection counts observed forms. Options and transitions measure recorded evidence, including widget observations.
- Parameters and outputs count supplied maps or reviewed definitions, including known empty maps. Numeric limits count observed bounds. Conditions count declared field predicates separately from sampled transitions.
- Native counts actions with observed signatures. The separate signature count has no assumed universe. Verified capabilities count actions with at least one referenced signature for that capability.
- Reviewed and review-approved counts distinguish technical review from its redistribution flag. Private evidence stays private regardless of coverage. Inspect diagnostics and source rights before any promotion.

Comparison validates both digests and recomputes derived content. Changes use JSON Pointer paths prefixed by `+`, `-` or `~`. Ordered arrays are compared as units. Build changes and missing evidence can mark observations stale.

Only compare membership when both inventories are complete, with matching source name, method, limitations, locale, `scope` and `execution_mode`. Supply these last two fields on the local source or inventory manifest. Use a stable scope identifying the population, filters, permissions and environment. Leave unknown fields absent. Both builds must be known but can differ, as can revisions. Inspect `comparison_blockers` before interpreting a diff.

Exact observation keys retain field-level differences even across incompatible scans. Within comparable inventories a unique exact native ID can link two paths. The `relocated` map links the baseline key to the current key and both paths. Other changes remain under the baseline key in `changed`. Duplicated or case-ambiguous IDs and diagnostic conflicts prevent automatic reconciliation. Uncertain missing records are `unconfirmed` and uncertain new records are `unresolved`. Only unambiguous differences qualify as `removed` or `added`. Changes within a record always require review. The builder never updates a baseline in place.

## Promote a reviewed correction

1. Resolve conflicts and inspect the original evidence. Confirm identity, conditions, defaults, options, exact argument order and output bindings. Document remaining uncertainty.
2. Confirm redistribution rights and attribution. Write original descriptions. Keep third-party prose, examples and translations private pending clearance.
3. Explicitly add or edit only the reviewed definition in `src/power_automate_mcp/data/actions/` and its labels in the locale pack. Update the archive allowlist for a new file. Never copy an observation bundle into runtime data.
4. Add regression tests for omitted, explicit and incompatible choices. Follow the [contribution checks](../CONTRIBUTING.md#check-your-change), including a clean installed process.

## Add a conventional action

1. Identify the native AutomationId and actual English panel category and subcategories. Derive the canonical ID from the technical identity and the path from the English labels.
2. Create one reviewed JSON resource under `data/actions/`. Add [action references](#maintain-action-references) and specify parameters, types, availability, defaults and output bindings.
3. Define each selector, Robin signature, argument order and output order. A description may include variants that have never been emitted.
4. Add [emission](serialization.md#enable-a-catalog-variant) inside each independently verified variant. Only the package reader accepts that property. Evidence imports remain descriptive.
5. Add the canonical key and labels to the owning English category pack. Keep native language anchors separate.
6. Add positive and negative cases, exact Robin fixtures and installed-tool checks. Track configuration, copy, execution and persistence separately.
7. Update the inventory in `tests/python/check_archives.py`, the relevant guides and any explicit source inclusion list. Record reproducible version-specific observations separately.

## Desktop action variants

See [UI automation](ui-automation.md) and [Browser automation](browser-automation.md) for control operands and instance lifetimes.

All 950 registered signatures across 317 conventional actions have emission policies. This count covers the packaged catalog only. Execution evidence varies by signature. Exact technical identities and labels rank first. A category keyword or an exact namespace precedes incidental word matches. For example, searching for `Text` returns all 19 Text actions before other matches from other categories. File and folder predicates, service checks and safe stop use the same catalog lookup as ordinary actions. In a program they require a branch body. A label, a jump or an automatic closing delimiter belongs to the language grammar.

Use the canonical ID when calling `desktop_action_describe`. For example, `web.invoke_web_service` lives in the HTTP category. Set `inputs.variant` to `post_upload` to narrow the description to one signature. Read its parameter order and output bindings before constructing a request. The enum keys are the public choices. A native enum token can differ from its public spelling. A partial description does not certify that any particular runtime variable has the required type.

The [worked examples](serialization.md#cross-category-programs) exercise real requests. The [desktop fixtures](../tests/fixtures/desktop_actions.json) and [additional native actions](../tests/fixtures/native_actions.json) pair synthetic requests with the expected Robin. They are serialization tests. Some fragments require variables, local resources or permissions and can modify files or services if executed.
