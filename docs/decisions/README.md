# Architecture decisions

Start with the [architecture map](../architecture.md) for current behavior. Use this index to understand the trade-offs behind it.

| ID   | Decision                                                                                 | Status   |
| ---- | ---------------------------------------------------------------------------------------- | -------- |
| 0001 | [Ship one Python distribution](0001-single-python-distribution.md)                       | Accepted |
| 0002 | [Separate catalog logic from MCP transport](0002-core-and-transport-separation.md)       | Accepted |
| 0003 | [Describe actions with catalog records](0003-data-driven-action-catalog.md)              | Accepted |
| 0004 | [Validate external inputs strictly](0004-strict-validation-at-external-boundaries.md)    | Accepted |
| 0005 | [Choose native Designer interactions automatically](0005-native-designer-interaction.md) | Accepted |
| 0006 | [Retain one isolated Windows worker per connection](0006-persistent-windows-worker.md)   | Accepted |
| 0007 | [Bundle the native regex engine](0007-native-regex.md)                                   | Accepted |
| 0008 | [Serialize classic Robin](0008-robin-authoring.md)                                       | Accepted |
| 0009 | [Locate records by Designer category](0009-designer-catalog-paths.md)                    | Accepted |
| 0010 | [Group localized resources by language and owner](0010-localized-resources.md)           | Accepted |
| 0011 | [Store emission policies on reviewed variants](0011-variant-emission.md)                 | Accepted |
| 0012 | [Fix tool access at connection startup](0012-operational-modes.md)                       | Accepted |
| 0013 | [Bind local setup to the installed launcher](0013-local-launcher-setup.md)               | Accepted |
| 0014 | [Separate Classic expressions from field encoding](0014-expression-boundaries.md)        | Accepted |
| 0015 | [Authorize desktop resources per connection](0015-local-access-policies.md)              | Accepted |

For current access rules, see [configuration](../configuration.md#access-modes) and the [tool index](../tools.md#index).

## When to write a record

Write an architecture decision record (ADR) when reversing a decision would require a public migration, move a trust boundary, change a persistent format or require coordinated work across components. Keep routine style choices in the [engineering guide](../engineering.md).

Use one short Markdown file per decision. Choose the next available four-digit number and a descriptive lowercase slug. Add it to this index and the [source distribution inventory](../engineering.md#distribution-inventories) in the same change. Follow the [template](#template) and explain the strongest alternative and at least one cost of the choice.

## Lifecycle

- **Proposed** — open for review. Revise the proposal in place.
- **Accepted** — the project follows this decision. Clarify wording and repair references directly.
- **Deprecated** — the decision no longer guides new work and has no direct replacement.
- **Superseded** — a later decision replaced it. Link both records and update this index.

During early development, refine a record in place while the underlying choice stays the same. Preserve the rationale when a different choice takes effect. A new commit or package version alone does not require a new ADR.

## Template

```markdown
# ADR NNNN — Short decision title

**Status:** Proposed
**Recorded:** YYYY-MM-DD

## Context

What constraint or concrete problem requires a decision?

## Decision

What will the project do, and where does the rule apply?

## Alternatives

Which credible option was considered, and what trade-off ruled it out?

## Consequences

What improves, what becomes harder, and how can a reviewer check the result?

## Revisit when

What new evidence would justify changing the decision?
```

Add links to relevant tests, public specifications or related ADRs when they help a reader evaluate the choice.
