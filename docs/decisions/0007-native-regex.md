# ADR 0007 — Bundle the native regex engine

**Status:** Accepted · **Recorded:** 2026-12-20

## Context

Users need dynamic .NET patterns, native group references, UTF-16 positions and the tested Desktop escape order. Loading Python.NET and CoreCLR in an isolated interpreter during development required a separate runtime installation and exposed split surrogate pairs at the language boundary.

## Decision

Publish a .NET 10 Native AOT shared library inside the [single Python distribution](0001-single-python-distribution.md). Build on each target OS with Hatchling and a local hook. Keep uv for project management. The reusable regex subprocess loads the library through a versioned cdecl ABI with borrowed buffers and source-generated JSON. Keep it separate from the Windows worker. Validate both boundaries and retire a blocked host without replay.

Keep the library under `src/dotnet/RegexEngine/` and its managed tests under `tests/dotnet/RegexEngine.Tests/`. Future libraries can use sibling projects. The root `Directory.Build.props` owns shared compiler and analysis settings. Only the library project enables Native AOT. The published binary remains inside `power_automate_mcp`.

Windows x64 is the primary consumer platform. Linux x86-64 with glibc targets offline catalog and regex use. Use system ICU for culture-sensitive comparisons and test the wheel with that dependency installed.

## Alternatives

Python regular expressions differ in syntax and capture semantics. An external managed executable adds another installation or process contract. A shared CoreCLR makes deployment depend on runtime discovery. The [uv build backend](https://docs.astral.sh/uv/concepts/build-backend/) targets pure Python packages. The [Hatchling wheel builder](https://hatch.pypa.io/latest/plugins/builder/wheel/) exposes platform tags and inclusion hooks.

## Consequences

Users of a compatible wheel receive a single installation. Losing the universal wheel limits even catalog-only installations on other architectures. The platform and globalization libraries must be available. The package owner must rebuild wheels for runtime security updates. Native AOT [does not support unloading](https://learn.microsoft.com/en-us/dotnet/core/deploying/native-aot/libraries). Workers own library lifetime. Test a disconnected consumer separately from the compiler and check the [ABI](../regex.md#private-interop) and observed Desktop matrices.

## Revisit when

Review this decision if another architecture needs distribution, ICU provisioning prevents deployment or .NET changes the observed Desktop semantics.
