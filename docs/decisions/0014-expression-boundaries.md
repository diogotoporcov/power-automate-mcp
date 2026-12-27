# ADR 0014 — Separate Classic expressions from field encoding

**Status:** Accepted
**Recorded:** 2026-12-27

## Context

[Robin authoring](0008-robin-authoring.md) needs to preserve object identity, text intent and read order. A direct reference alone gives insufficient evidence that an editor accepts mixed text.

## Decision

Extend [variant policies](0011-variant-emission.md) with an optional `editors` map. Declare a profile only for active, reviewed fields. Use `text` for ordinary composition, `multiline` for tab support, `source` for nonblank code, `sql` for nonempty statements, `required_text` for mandatory content and `imports` for CRLF normalization. Keep selectors, fixed arguments and mutation targets outside that map. Reuse an existing profile for a new field after checking insertion, recopy and representative execution.

Use flat arrays of strings and expression objects for composition. Keep `var` as a direct input when identity matters. Use a single parser for properties, keys and computed indexes. For scalar reference inputs without an editor, derive `access_only` from the parameter kind and exclude writable bindings. Preserve the distinction between a property or index read and an arbitrary calculated result.

Resolve inputs before encoding. Scan only explicit expression bodies. Carry canonical spelling and ordered root reads into the existing scope analysis. Encode adjacent literal runs together so CRLF can span segments. Keep the textual envelope even for a single expression. Project public capabilities from the same policy.

## Consequences

The schema describes input shapes. Variant checks and the grammar still run during serialization. Unknown syntax blocks emission because incomplete reads would undermine closed-context validation. Keep positional tables, dynamic parameters and structured control flow explicit. Use [contract tests](../../tests/python/test_expressions.py) and a native round trip when extending a profile.

## Revisit when

Reconsider the boundary when another editor requires a distinct transport or a new expression form changes name resolution.
