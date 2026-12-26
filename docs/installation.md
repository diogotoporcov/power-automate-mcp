# Install and check the server

Use 64-bit Python 3.12 or later. For desktop tools, use Windows x64 and sign in to Power Automate for desktop (PAD) on the same unlocked desktop as the client. Check the [platform limits](compatibility.md#platforms-and-languages) before choosing a wheel.

## Alpha installation

These commands target the planned release. Until it is available on PyPI, use a verified local wheel below. In an empty folder on Windows x64 run

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --only-binary=:all: power-automate-mcp==0.1.0a3
.\.venv\Scripts\power-automate-mcp.exe --mode headless doctor
(Resolve-Path .\.venv\Scripts\power-automate-mcp.exe).Path
```

Use the printed absolute path as the [client command](configuration.md). GUI clients may inherit a different PATH. For a one-off check use
`uvx --python 3.12 --from power-automate-mcp==0.1.0a3 power-automate-mcp --mode headless doctor`.
For stdio use the absolute path from `(Get-Command uvx.exe).Source` and the same arguments without `doctor`. Keep `--mode headless` for catalog, serialization and regex work. Linux requires a compatible glibc x86-64 wheel and system ICU.

## Build from source

Install uv and the [pinned .NET SDK, C++ tools and Windows SDK](../CONTRIBUTING.md#set-up-a-checkout). Node and npm are for repository checks. Allow access to Python and NuGet packages or populate their caches first. From the checkout root run

```powershell
uv sync --locked --python 3.12
.\.venv\Scripts\power-automate-mcp.exe doctor
```

The editable build publishes the Release Native AOT library and copies it into the package. Keep this checkout in place while the client uses it.

## Install a local wheel

Use a trusted `py3-none-win_amd64.whl` in a new working directory. Supply its actual path when prompted. Python installs Windows dependencies, including pywin32 and comtypes. No compiler or .NET installation is required.

```powershell
$wheel = Read-Host 'Full path to the local wheel'
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install $wheel
.\.venv\Scripts\power-automate-mcp.exe doctor --json
```

With uv, substitute `uv venv --python 3.12 .venv` and `uv pip install --python .\.venv\Scripts\python.exe $wheel` for the environment and installation commands.

## Check an installation

Run `doctor` outside the MCP client. It reads local package and platform information and runs a small isolated regex match. The wheel includes the engine. Consumers need no .NET SDK or shared .NET runtime. On Windows the desktop checks read registration, process names, input desktop availability and the UI Automation type library. They never start PAD or inspect flows. A readable type library does not establish a live UIA session. The Store package version can differ from the Designer file version.

Example excerpt from a Windows installation

```text
[PASS] Action catalog             136 definitions
[PASS] Robin policies             279 signatures, 278 policies, 1 descriptive only
[PASS] Server startup             Imports and 83 tool schemas ready
[PASS] Native regex engine        Isolated match passed
[PASS] UI Automation              Type library readable, session untested
```

`doctor --json` emits one object with integer `format_version` (1), effective `mode`, overall `status` and a `checks` array. Each entry has string fields `name`, `status`, `detail` and a nullable string `remedy`. Use status values for automation. Details and order can change.

| Exit | Meaning and recovery                                                                                                                                                                                                 |
| ---- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 0    | `healthy` or `warning`. A closed installation is usable. Optional warnings and inconclusive checks merit review before live use.                                                                                     |
| 1    | `failed`. Correct a failed requirement and run doctor again. Missing metadata, dependencies, catalog data or functional regex support affect every mode. Reinstall the matching wheel and check system ICU on Linux. |
| 2    | Invalid arguments or configuration. Read stderr, remove conflicting options or correct the setting. No diagnostic document is produced.                                                                              |

Checks use `pass`, `info`, `disabled`, `not_applicable`, `warning`, `inconclusive` or `fail`. A failure takes precedence. When desktop access is enabled, use Windows x64 with an accessible interactive desktop and PAD installed. If PAD is not found, check Store registration or the machine installation. An inaccessible registration or a process without installation evidence is inconclusive. Headless and legacy-disabled configurations skip live prerequisites. Development builds default to headless on Linux and report desktop automation as inapplicable in that mode.

The installation check reads the direct requirements from installed metadata and applies their environment markers and version constraints. It also imports the server and builds the selected tool schemas without starting stdio or creating a desktop worker. If a module imports but the wrong SDK version or a missing API prevents startup, reinstall the wheel with its dependencies in a clean environment.

| Component                                                          | When required                                                                                                                                                     |
| ------------------------------------------------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Catalog, English action labels and canonical English Designer pack | All modes, including desktop-disabled installations. A descriptive variant can lack an emission policy. It remains searchable but cannot be serialized.           |
| Additional Designer languages                                      | Optional to install. A malformed installed pack breaks shared desktop discovery, so it fails checks with desktop access enabled and produces a warning otherwise. |
| English Console pack and validity of other installed Console packs | Full mode with desktop access enabled. Other modes report a warning for invalid Console data or a missing English Console pack.                                   |
| Windows automation libraries                                       | Only with matching platform markers and desktop access enabled.                                                                                                   |

A successful startup probe covers imports and schema construction. Check the individual results too. A server can start with missing native regex support or unusable desktop resources and still be unable to perform those operations.

## Troubleshoot by symptom

- **Platform linker not found.** Check that Visual Studio Installer detects the x64 C++ workload and Windows SDK. Restart PowerShell after installation and repeat the sync.
- **Native regex fails after a checkout change.** Close the client and workers. Run `uv sync --locked --reinstall-package power-automate-mcp` and repeat doctor. For a wheel, recreate the environment with the matching architecture.
- **Doctor passes but the server appears to hang.** A bare invocation waits for input. Let the [client start it over stdio](configuration.md). Remove `doctor` from server arguments.
- **PAD is missing or inaccessible.** Check registration, sign-in, session and permissions. To check just the local tools run `power-automate-mcp --mode headless doctor` in the activated environment.
