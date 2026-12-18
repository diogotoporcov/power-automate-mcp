# ADR 0001 — Ship one Python distribution

**Status:** Accepted · **Recorded:** 2026-12-18

## Context

The server, its catalog records and their validators must agree about the fields and variants they exchange. An installation with incompatible versions could start successfully and fail on the first query.

## Decision

Ship one distribution named `power-automate-mcp`, one import package named `power_automate_mcp` and one executable named `power-automate-mcp`. Keep the runtime data inside that package. Develop and release the components together.

The core remains usable by other modules in the package. Individual Python imports carry no separate public compatibility promise.

## Alternatives

A separate Python SDK could serve consumers who need catalog access without MCP. It would also require its own compatibility policy, packaging tests and release coordination. The current use case needs only one installation.

## Consequences

A wheel contains the matching code and data. Changes to either ship together. Direct users of the internal catalog incur the distribution's runtime dependencies. Keep optional platform requirements under review.

Verify the installed entry point from a directory outside the checkout. It must find its catalog without access to source files or a development environment.

## Revisit when

A concrete SDK consumer needs independent releases, or a platform dependency makes the offline installation impractical even with optional dependencies.

[Decision index](README.md) · [Core and transport](0002-core-and-transport-separation.md)
