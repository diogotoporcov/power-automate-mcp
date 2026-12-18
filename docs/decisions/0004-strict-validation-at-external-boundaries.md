# ADR 0004 — Validate external inputs strictly

**Status:** Accepted · **Recorded:** 2026-12-18

## Context

An MCP client can send a numeric string as a limit, a Boolean as a number or a JSON string in place of an object. Coercion can conceal a caller error. Diagnostics can reveal sensitive values through rejected keys as well as values.

## Decision

Validate tool arguments and catalog records using strict typed contracts. Reject undeclared model fields and invalid shapes. Check action-specific parameter names, values and combinations against the selected catalog definition. Preserve omitted selectors independently of observed defaults.

Return actionable public errors without reflecting rejected input. Keep valid empty search results distinct from failures.

## Alternatives

Automatic conversions can help a particular client but make behavior depend on transport preprocessing. Relying only on JSON Schema leaves catalog-specific relationships unchecked. A documented compatibility adapter can be considered for a concrete interoperability problem.

## Consequences

Callers may need to correct payloads that permissive validators accept. Maintainers must test the actual process boundary as well as model validation. Use synthetic markers in rejected field names and values and verify they stay out of responses and diagnostics.

A `limit` of `10` is valid. The string `"10"` and the Boolean `true` must be rejected. An omitted `use_regex` must leave both example variants available.

## Revisit when

A supported client cannot express a required value through the advertised schema. Reproduce the mismatch and evaluate the narrowest possible compatibility rule before changing validation for other clients.

[Decision index](README.md) · [Engineering guidelines](../engineering.md)
