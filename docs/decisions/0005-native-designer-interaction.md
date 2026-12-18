# ADR 0005 — Choose native Designer interactions automatically

**Status:** Accepted · **Recorded:** 2026-12-18

## Context

A provider can activate a covered Designer or display a popup without moving the pointer. On a tested installation, a tab selection confirmed while minimized reverted when the window was restored. Treating every successful API call as a stable outcome can direct later work to the wrong subflow.

## Decision

The server chooses one route for each operation. Prefer structured data, passive Win32 queries, UI Automation properties and collections, UI Automation control patterns, other supported native or COM interfaces, then targeted window messages. Reserve physical input for cases that need it and visual recognition or OCR for last resort. This order guides engineering. Never cycle through mechanisms after an uncertain dispatch.

Start with the least disruptive route that can establish the requested facts. Restore or activate the verified Designer on demand. Respect Windows restrictions, bound recovery and reacquire controls after transitions. Recheck the target, state and intended effect independently. A focus change alone does not invalidate a binding. A different target must never inherit the operation.

Keep event hints and caches subordinate to current observations. Treat clipboard-based Robin serialization as a separate interaction with shared state and privacy consequences.

## Alternatives

Caller-selected modes could enforce a strict ban on visible changes. They would also require callers to anticipate provider behavior and decide how to escalate. Automatic routing keeps these decisions in the adapter and permits foreground changes for requested operations. Always activating first would unnecessarily interrupt passive reads.

## Consequences

Clients can request a complete inventory without choosing a mechanism. They must allow for visual changes. Each route needs evidence for its prerequisites, interference and postcondition. Verify covered and minimized cases, focus loss before and after dispatch, and selection after restoration. See [subflow navigation](../architecture.md#subflow-navigation) and the [worker boundary](0002-core-and-transport-separation.md).

## Revisit when

Reconsider the decision if a supported document API becomes available, provider behavior changes, or deployment requires a strict guarantee against activation.
