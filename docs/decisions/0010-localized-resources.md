# ADR 0010 — Group localized resources by language and owner

**Status:** Accepted · **Recorded:** 2026-12-21

## Context

Console and Designer previously kept English packs in separate component directories. Category translations occupied the root of each catalog locale. A language directory must distinguish interface evidence from offline action labels.

## Decision

Keep the functional hierarchy of [ADR 0009](0009-designer-catalog-paths.md). Store localized JSON under `data/locales/<language>/`. Native adapters read their own `console.json` or `designer.json`. The catalog reads only category files in `actions/`. Validate the owner of each translation and reject unexpected entries and duplicate keys. Use package resources throughout.

## Alternatives

A single dictionary per language would be convenient for bulk translation but force each consumer to load unrelated data. Keeping separate trees would require multiple conventions for adding an audited language.

## Consequences

A language has one review location and three independent consumers. The distribution inventory must track each move. A new catalog alias cannot establish the UI language. Test ZIP traversal, conflicting native evidence and search with synthetic aliases.

## Revisit when

Reconsider pack granularity if multiple verified UI languages need independent installation or versioning.
