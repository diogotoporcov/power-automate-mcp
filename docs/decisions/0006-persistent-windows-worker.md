# ADR 0006 — Retain one isolated Windows worker per connection

**Status:** Accepted
**Recorded:** 2026-12-19

## Context

[ADR 0002](0002-core-and-transport-separation.md) keeps automation separate from transport. Starting a helper for every observation also repeated interpreter startup, UI Automation initialization and unrelated window inspections. A single blocked provider can stall every later request on its thread.

## Decision

Start one child lazily on the first native operation. Serialize private requests on a single MTA thread. Keep the process alive until connection shutdown or failure. A new child gets a new generation. Both ends check sequence numbers. The parent checks each response against its request before publishing data.

The parent owns opaque bindings and references. The child owns COM objects and bounds its cache by window and structural role. Recheck process creation time, window identity and relevant live state on every request. Recover stale controls individually. Discard a lost identity without adopting a replacement window.

## Alternatives

A new child for every operation has simple cleanup and a higher startup cost. A shared in-process thread removes pipe overhead but cannot reliably interrupt a hung provider. Several workers could dispatch competing effects into one desktop.

## Consequences

A blocked call delays other windows until the deadline. Cancellation can leave a dispatched command in effect. Retire the channel and never retry the command automatically. An opaque reference can survive process replacement only through independent checks against current observations. [Lifecycle tests](../../tests/python/test_sessions.py) exercise generation changes, queue cancellation and cleanup.

## Revisit when

Reconsider this lifetime if native memory grows without bound, isolation requirements change or the transport serves multiple independent desktops.
