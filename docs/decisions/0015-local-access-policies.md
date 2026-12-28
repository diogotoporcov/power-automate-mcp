# ADR 0015 — Authorize desktop resources per connection

**Status:** Accepted
**Recorded:** 2026-12-27

## Context

The mode fixes the tool list. It cannot distinguish two open Designers or an edit that copies sensitive source. The Console exposes more identity evidence during some execution transitions than during ordinary discovery.

## Decision

Load an explicit operator-owned TOML file once in the parent. Classify desktop data dependencies alongside effects. Filter discovery before issuing references and check resolved endpoints before sending commands. Match exact display names, optionally paired with the environment, using each Designer’s own label. Keep native identity checks, receipt validation and mandatory sensitivity guards in the worker. See [access policies](../access-policies.md).

## Alternatives

Stable native identifiers would distinguish renamed resources but are unavailable across the supported observation paths. Filtering only replies would leave effects and opaque references unguarded. Reopening the file in each worker would change permissions after a restart.

## Consequences

Missing evidence can block a command, including Console Copy when any possible destination in the current environment is restricted. Names cannot distinguish every resource. Clients must reconnect after changes. Check the [policy tests](../../tests/python/test_access.py) and [stdio tests](../../tests/python/test_stdio.py) when adding tools or identity evidence.

## Revisit when

Reconsider the matching contract if PAD exposes stable identifiers for both pre-existing Designers and Console targets before dispatch.
