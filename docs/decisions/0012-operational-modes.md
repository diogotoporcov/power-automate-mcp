# ADR 0012 — Fix tool access at connection startup

**Status:** Accepted
**Recorded:** 2026-12-21

## Context

Some readers use Copy, restore a window or change selection. Clients can call unlisted names directly. MCP annotations describe possible behavior and clients can ignore them.

## Decision

Resolve the mode before opening stdio. Reject inconsistent sources and keep the legacy desktop switch as an independent veto. Classify each public name by the strongest effect reachable with any valid input. Check the complete registry before filtering and use the resulting names for dispatch before argument validation. Local calculations and passive observations may issue internal references. Only full mode permits external changes. Headless startup creates no desktop worker or session manager. The installation check uses the same mode and tool list construction to verify shared startup requirements separately from the native capabilities of each mode.

Mode selection defaults to full on Windows and headless elsewhere. Reject explicit desktop mode choices on other platforms before loading the transport or desktop integrations. The legacy veto can only restrict the chosen mode further.

## Alternatives

Registering separate servers would avoid constructing unused schemas but would duplicate contracts and invite drift. Per-request checks could expose passive branches of mixed tools but would couple authorization to provider state and fallback paths.

## Consequences

The client must restart the server to change modes. Adding a tool requires an explicit classification. Review indirect adapter changes too, including restoration on errors. The [stdio tests](../../tests/python/test_stdio.py) check transmitted hints and direct calls. The [CLI tests](../../tests/python/test_cli.py) check the boundary independently of native execution.

## Revisit when

Reassess the allowlist if provider changes introduce visible effects or a tool gains an independently verified passive route.
