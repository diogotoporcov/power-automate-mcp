# ADR 0013 — Bind local setup to the installed launcher

**Status:** Accepted
**Recorded:** 2026-12-26

## Context

Several installations can expose the same command. A client needs a stable stdio launcher, and PATH may contain a different version or have stale process values. Permanently exposing an isolated environment's scripts directory would also expose its unrelated commands.

## Decision

Identify the loaded distribution and verify its console entry point, installer records and interpreter-bound launcher. When the launcher record is missing, consider only the scripts directories for the installation schemes associated with that distribution. Reject temporary tool caches and unverifiable launchers. Use PATH to compare the first visible command with the verified launcher, including links and byte-identical manager copies. Export the installation path.

Only an explicit setup command can add to the user PATH. Append in Windows user registry or supported Linux shell startup files and preserve existing precedence. Use a dedicated launcher symlink for isolated environments. Reuse an identical link and report an occupied location or scope that needs manual setup. Exports pin the resolved mode and carry forward the desktop veto.

Serialize concurrent setup attempts for the same user. Check permission and precedence before creating the link. Lock and revalidate shell profiles before appending. On failure, remove only the operation's verified additions. Report partial changes when concurrent edits make a rollback unsafe. Diagnose the persisted directory together with the launcher it would expose.

Exports use stdout by default. When a destination is given, write a temporary file in the same directory and publish it with a no-replace operation. This keeps an existing client file and its contents intact.

## Alternatives

Trusting the first PATH command can export another installation. Copying launchers creates files that can outlive the installation and hide changes to its entry point. Exposing a virtual environment's scripts directory permanently changes how unrelated commands resolve. A symlink limits the scope and requires link support.

## Consequences

Updates in place reuse stable paths. Moved environments require reinstalling their bindings and reviewing existing links. Windows systems that restrict symbolic links can use the verified executable by absolute path or activate an isolated environment. Shell startup files are configuration programs, so support is limited to known locations and managed entries. Client configurations remain under user control.

## Revisit when

Revisit the launcher checks when installers change entry-point formats or support for a new shell or platform is added.
