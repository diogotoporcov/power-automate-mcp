# Changelog

## 0.1.0a2

### Action catalog

- Add 30 action definitions across PDF, mouse and keyboard, cryptography, and scripting. The catalog now includes 136 definitions and 279 native Robin signatures, with 62 newly serializable variants.
- Check PDF page ranges before serialization and warn about an observed document-order reversal in Merge PDF files. On PAD 2.75.152.26342, the tested two-document lists produced reversed document order while preserving page order within each document. Verify the output before relying on document order.

### Designer execution and debugging

- Resolve logical action positions and paused markers across virtualized canvases. Recheck the target and operation state before dispatching Run or Step, and report command availability and specific impediments.
- Set or clear a breakpoint by logical position without inventorying the preceding actions. The progressive inventory removes the previous 100-action restriction and can recover from scroll rounding while paging.
- Breakpoint listing and debug status remain passive by default. Full-mode callers can opt into temporary scrolling with `scan_from` or `resolve_breakpoint`. Use explicit page coverage when combining inventories. A collapsed structure can prevent complete coverage, and comments and region delimiters remain unsupported targets for breakpoint changes.

### Engineering and distribution

- Specify types for `Final` constants and check future declarations with an AST regression test.
- Promote verified main-branch artifacts through the protected release workflow, with hash and installation checks before publication and registry verification.

Live Designer automation requires an unlocked Windows x64 session. See [installation](docs/installation.md), [compatibility notes](docs/compatibility.md), and [debugging](docs/debugging.md).

## 0.1.0a1

First Alpha candidate of Power Automate MCP (Unofficial). Connect over stdio in full, read-only or headless mode. Search 106 definitions, serialize classic Robin and test .NET regular expressions with the bundled native engine.

Live desktop automation requires an unlocked Windows x64 session. Review generated actions before running them. Brazilian Portuguese coverage is partial. On Linux x86-64 with compatible glibc and system ICU, use the six headless tools for action lookup, code generation and regular expressions. See [installation](docs/installation.md) and [security](SECURITY.md).
