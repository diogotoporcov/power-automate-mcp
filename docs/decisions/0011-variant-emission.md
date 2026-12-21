# ADR 0011 — Store emission policies on reviewed variants

**Status:** Accepted · **Recorded:** 2026-12-21

## Context

The opt-in rule in [ADR 0008](0008-offline-robin-authoring.md) originally used a separate `data/emission.json` indexed by action and variant. Changing a selector or binding required a coordinated edit across two resources. The public description and the evidence builder share strict descriptive models.

## Decision

Add an optional `emission` object to a stored variant. Omission preserves a descriptive variant. An explicit empty object authorizes default emission. Reject null. The package reader extracts only this field while reading each resource once. Validate the remaining record as an ordinary action and check each policy against its owner before returning the catalog.

## Alternatives

A central index makes it easy to scan all policies but repeats the ownership map. Extending the public variant model would expose internal rules in tool schemas and allow external evidence to carry execution policy.

## Consequences

Reviewers can compare native order with emission rules in one file. Direct readers of packaged JSON must use the internal loader. External evidence stays descriptive. Verify exact signatures, negative diagnostics, absent and empty policies, and the installed public schemas.

## Revisit when

Revisit storage if independently distributed policy sets need a separate trust boundary or lifecycle.
