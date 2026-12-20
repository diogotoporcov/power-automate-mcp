# ADR 0002 — Separate catalog logic from MCP transport

**Status:** Accepted · **Recorded:** 2026-12-18

## Context

Search ranking and variant selection should be reproducible without starting a process. Clients also depend on protocol details such as argument handling, response encoding and clean shutdown.

## Decision

Keep catalog operations synchronous and independent of MCP types. Share typed request and result models across the application. Let the asynchronous adapter register tools, validate requests and translate query outcomes into MCP results. Compose the process at the entry point.

Keep [session state](../architecture.md#designer-sessions) on the asynchronous connection owner. Serialize scans and [subflow navigation](../architecture.md#subflow-navigation) through the same worker. Revalidate the bound window inside the worker before interaction. Run operations on the dedicated MTA thread of the [connection worker](0006-persistent-windows-worker.md). Only validated observations cross the boundary. A caller timeout cannot interrupt a blocked provider reliably inside a shared Python thread.

## Alternatives

Putting catalog rules directly inside SDK handlers would reduce the initial file count. It would also couple tests of simple domain rules to SDK behavior. A separate service would add deployment and failure modes without an independent consumer.

## Consequences

Domain tests can exercise a catalog directly. A second layer of tests must exercise the installed process because a correct domain result can still be exposed through an incorrect schema or response envelope.

Review the adapter for accidental input coercion, sensitive errors and stdout output. Keep domain rules in a single place.

## Revisit when

Revisit process lifetime if measured startup costs become prohibitive or a verified operation requires long-lived native objects. Preserve request cancellation and session isolation.

[Decision index](README.md) · [Architecture](../architecture.md)
