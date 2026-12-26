# Install and check the server

Use 64-bit Python 3.12 or later. For desktop tools, use Windows x64 and sign in to Power Automate for desktop (PAD) on the same unlocked desktop as the client. Check the [platform limits](compatibility.md#platforms-and-languages) before choosing a wheel.

## Alpha installation

Install the current Alpha release with the Python you want to use for the server.

```powershell
python -m pip install --pre power-automate-mcp
```

For an isolated installation, choose one of these commands.

```powershell
uv tool install power-automate-mcp
pipx install power-automate-mcp --pip-args="--pre"
```

Omit the prerelease option once a stable release is available. Use `power-automate-mcp --mode headless doctor` to check the catalog and regex engine without desktop automation. Linux requires a compatible glibc x86-64 wheel and system ICU.

### Locate the launcher in 0.1.0a3

The published 0.1.0a3 has `doctor` and uses manual client configuration. In PowerShell, run `(Get-Command power-automate-mcp.exe).Source` to find the installed launcher. On Linux, use `command -v power-automate-mcp` and use the absolute path in the client. If the command is missing, activate its virtual environment or locate the launcher in the installation's scripts directory. See [client configuration](configuration.md).

## Set up a development installation

The next release introduces `where`, `ensurepath` and `export config`. With a development wheel, run `power-automate-mcp doctor`, then `power-automate-mcp export config --for codex --output config.toml` or choose another [client target](configuration.md#export-a-configuration).

Use `python -m power_automate_mcp where`, `python -m power_automate_mcp ensurepath` and `python -m power_automate_mcp export config --for codex` if PATH is missing the launcher. For a virtual environment, activate it or invoke its Python by absolute path. For a pip user install use the Python whose user site received the wheel. For persistent pipx or uv tool installs, use the exposed command or the Python inside that tool's environment. Cache-backed `uvx` and `pipx run` environments are unsuitable for exporting a stable launcher. Install the tool persistently first.

`ensurepath` appends to the current user's PATH configuration. On Windows it uses the user registry and sends a bounded environment change notification. On Linux it updates Bash login and interactive startup files, interactive Zsh startup, or the login profile for sh and dash. Use manual setup for other shells, redirected startup files or custom overrides. A GUI client can retain an earlier environment. Restart the terminal when prompted and use the exported absolute path in the MCP client.

The command checks startup files and launcher destinations before writing. If a write fails, it removes additions it can still verify. If it reports a partial change, review the affected startup files or user registry PATH before retrying.

When the launcher belongs to a virtual environment, setup can reuse a verified launcher already exposed by pipx or uv. Otherwise it uses a dedicated symlink under the user's local application data on Windows or `~/.local/share/power-automate-mcp/bin` on Linux. The virtual environment's other commands stay off permanent PATH. Windows may require Developer Mode or symlink privileges. If links are unavailable, activate the environment or use the absolute path. The link follows reinstalls in place. After removing or moving the environment, review and remove the old link before rerunning setup. The command refuses to replace existing or conflicting launchers.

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
[PASS] Action catalog             153 definitions
[PASS] Robin policies             310 signatures, 309 policies, 1 descriptive only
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

- **The command is missing or starts a different version.** Run the development CLI through the intended Python and compare its `where` result with the launcher's path in your shell. Run `doctor` to check discovery and PATH. Resolve a precedence conflict before running `ensurepath` or use the verified absolute path.
- **The launcher cannot be verified.** Reinstall into a persistent environment with the intended Python. Use `uv sync --locked` for an editable checkout. Reinstall moved environments at their destination so launcher bindings can be regenerated.
- **Platform linker not found.** Check that Visual Studio Installer detects the x64 C++ workload and Windows SDK. Restart PowerShell after installation and repeat the sync.
- **Native regex fails after a checkout change.** Close the client and workers. Run `uv sync --locked --reinstall-package power-automate-mcp` and repeat doctor. For a wheel, recreate the environment with the matching architecture.
- **Doctor passes but the server appears to hang.** A bare invocation waits for input. Let the [client start it over stdio](configuration.md). Remove `doctor` from server arguments.
- **PAD is missing or inaccessible.** Check registration, sign-in, session and permissions. To check just the local tools run `power-automate-mcp --mode headless doctor` in the activated environment.
