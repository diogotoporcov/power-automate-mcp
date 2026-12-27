# ADR 0003 — Describe actions with catalog records

**Status:** Accepted · **Recorded:** 2026-12-18

[ADR 0009](0009-designer-catalog-paths.md) supersedes the grouping by namespace. The identity and modeling decisions still apply.

## Context

A single Designer action can have several native signatures. Replace text changes its signature and its available arguments when regular expressions are enabled. A localized display name adds another identity with a different purpose.

## Decision

Represent reviewed actions with shared typed definitions and separate locale records. Preserve canonical IDs, exact native tree IDs, ordered arguments, outputs and variant conditions. Use common search and description tools for ordinary records. Keep [ordered documentation references](../catalog.md#maintain-action-references) on the shared record and expose them in descriptions. Search returns compact matches so callers can choose an action before retrieving its documentation.

Derive reviewed IDs from native AutomationIds using the [namespace rules](../catalog.md#identity-and-matching). The original layout grouped resources by canonical namespace. Moving an action in the visual hierarchy preserves its public identity. Keep occurrence metadata separate from reusable definitions.

Keep incomplete observations and external matches outside the reviewed runtime set until their meaning and redistribution status are established.

The [catalog builder](../catalog.md) keeps partial observations separate from complete runtime definitions. A candidate edge, a verification claim and redistribution approval represent independent decisions. Comparison preserves the baseline for explicit review.

## Alternatives

A Python class or MCP tool for every action could express specialized behavior, but ordinary additions would require code changes and a growing public tool surface. A flat list of signatures would lose the conditions that explain when to choose each one.

## Consequences

A common record can describe multiple variants. The project must validate references, conditional availability, output bindings and ambiguous identities. The format may eventually need extensions for specialized editors. The existence of an entry proves neither successful insertion nor execution.

Exercise omitted, literal, regex and conflicting inputs against the same record. Verify exact native identifiers after localization changes.

## Revisit when

A demonstrated action family cannot be described clearly with shared records, or third-party catalog authors need a separately versioned interchange format.

[Decision index](README.md) · [Strict validation](0004-strict-validation-at-external-boundaries.md)
