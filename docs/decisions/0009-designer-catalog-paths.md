# ADR 0009 — Locate records by Designer category

**Status:** Accepted · **Recorded:** 2026-12-21

[ADR 0010](0010-localized-resources.md) extends the locale layout while retaining the action paths.

## Context

System actions span three technical namespaces. Contributors looking for a native action see one category. Nested categories also need a stable place in the package.

## Decision

Supersede the physical grouping rule of [ADR 0003](0003-data-driven-action-catalog.md). Mirror English Designer categories and action names using [portable components](../catalog.md#identity-and-matching). Read installed resources recursively in sorted order and verify category membership for translations. Continue checking each public ID against its native identity.

## Alternatives

A namespace tree offers direct lookup by ID but separates related actions. A second manifest would duplicate the mapping already available by reading the resources.

## Consequences

Moving a record can require a locale move and changes to the archive inventory. English renames require reviewing filenames. Neither affects a consumer's canonical request. The loader detects collisions and inconsistent labels during initialization.

## Revisit when

Reconsider the layout if the same category contains distinct native identities with indistinguishable normalized labels.
