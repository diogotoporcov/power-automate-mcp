# ADR 0008 — Serialize classic Robin offline

**Status:** Accepted · **Recorded:** 2026-12-20

[ADR 0011](0011-variant-emission.md) moved emission policies from a separate index to individual variants. Each variant still needs explicit approval for emission.

## Context

Agents need to compose fragments for existing flows. A fragment can read a variable assigned outside the request. The catalog records descriptive choices, some of which lack a verified native spelling. A single action can produce multiple logical margins or physical lines.

## Decision

Add one offline serialization tool. Accept an action or batch under a common key, with optional name declarations and closed-context validation. Preserve primitive JSON types and distinguish explicit references and restricted arithmetic. Fail the entire request on a blocking diagnostic.

Opt each conventional variant into emission through a reviewed policy linked to the [existing catalog](0003-data-driven-action-catalog.md). Keep argument and output identities in that catalog. Allow a reviewed argument permutation where multiple native orders exist. Use dedicated syntax for blocks and positional constructs. Check the finished fragment with the editing boundary reader.

Return text and dependencies without dispatching edits. Direct Robin remains a supported editing input. See the [contract](../serialization.md).

## Alternatives

A Python model and emitter for every action would duplicate selectors and order across code and data. Free-form templates could support more syntax initially but would require callers to supply escaped operands and manage delimiters. Extending public description models with emission policy would change existing schemas.

## Consequences

The package needs no additional runtime. New conventional actions can reuse codecs. Maintainers must check policy links, review native evidence per variant and distinguish serialization, Designer acceptance and execution. Offline reference checks rely on caller declarations. They cannot verify a remote environment.

## Revisit when

Revisit the contract before adding another expression language, resource bundles, persisted authoring documents or automatic application of generated fragments.
