# Installation

While the project is in alpha, some package managers may require a pre-release flag, such as --pre.

- [Requirements](#requirements)
- [Windows](#windows)
- [Linux](#linux)
- [macOS](#macos)
- [Install a local wheel](#install-a-local-wheel)
- [Offline installation](#offline-installation)
- [Build from source](#build-from-source)
- [Updating](#updating)
- [Verify your installation](#verify-your-installation)
- [Troubleshooting](#troubleshooting)

## Requirements

| Requirement  | Windows | Linux    |
| ------------ | ------- | -------- |
| Architecture | x64     | x86-64   |
| Python       | 3.12+   | 3.12+    |
| glibc        | —       | 2.39+    |
| ICU          | —       | Required |

### Desktop automation

To create, edit, and run desktop flows, you also need:

- Power Automate for desktop installed and signed in.
- An active, unlocked Windows desktop session.

## Windows

Choose one installation method and run it in PowerShell. If you have several Python installations, use `--python` with uv or pipx to select a compatible interpreter.

**[uv](https://docs.astral.sh/uv/getting-started/installation/) (recommended)**

```powershell
uv tool install power-automate-mcp
```

**[pip](https://pip.pypa.io/en/stable/installation/)**

This example selects Python 3.12 with the Windows Python launcher. If you already activated a compatible virtual environment, use `python -m pip` to install into it.

```powershell
py -3.12 -m pip install --pre power-automate-mcp
```

**[pipx](https://pipx.pypa.io/stable/how-to/install-pipx.html)**

```powershell
pipx install power-automate-mcp --pip-args="--pre"
```

## Linux

Check the architecture and glibc version before installing. The commands below cover Ubuntu 24.04 and Debian 13.

```bash
uname -m
getconf GNU_LIBC_VERSION
```

### 1. Update the package index

```bash
sudo apt update
```

### 2. Install system dependencies

**Ubuntu 24.04**

```bash
sudo apt install libicu74
```

**Debian 13**

```bash
sudo apt install libicu76
```

See the package indexes for [Ubuntu](https://packages.ubuntu.com/en/noble/amd64/libicu74) and [Debian](https://packages.debian.org/trixie/libicu76). Use your distribution's ICU package on other compatible glibc systems.

### 3. Install Python and virtual environment support

```bash
sudo apt install python3 python3-venv
python3 --version
```

If your distribution's `python3` is older than 3.12, use a compatible interpreter with virtual environment support. Select it with `--python` for uv or pipx, or use it to create the pip virtual environment.

### 4. Install Power Automate MCP

Choose one installation method.

**[uv](https://docs.astral.sh/uv/getting-started/installation/) (recommended)**

```bash
uv tool install power-automate-mcp
```

**[pip](https://pip.pypa.io/en/stable/installation/)**

Use a virtual environment to keep the install separate from your distribution's Python packages (PEP 668).

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install --pre power-automate-mcp
```

**[pipx](https://pipx.pypa.io/stable/how-to/install-pipx.html)**

```bash
pipx install power-automate-mcp --pip-args="--pre"
```

## macOS

Power Automate MCP has no supported macOS distribution. See [supported platforms](compatibility.md#supported-platforms).

## Install a local wheel

Download a trusted wheel from [GitHub Releases](https://github.com/diogotoporcov/power-automate-mcp/releases) or build it from source. Use the `py3-none-win_amd64.whl` build for Windows or the `py3-none-manylinux_2_39_x86_64.whl` build for Linux. The files include the [native regex engine](regex.md#installation).

### Windows wheel

```powershell
$wheel = Read-Host 'Full path to the local wheel'
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install $wheel
.\.venv\Scripts\power-automate-mcp.exe doctor --json
```

### Linux wheel

Install [system ICU](#linux) first. Run this with Python 3.12 or later.

```bash
read -r -p 'Full path to the local wheel: ' wheel
python3 -m venv .venv
.venv/bin/python -m pip install "$wheel"
.venv/bin/power-automate-mcp doctor --json
```

With uv, use `uv venv --python 3.12 .venv` and `uv pip install --python` with the virtual environment's interpreter path and the wheel path.

### Offline installation

1. On a connected machine or VM, match the target operating system, architecture, Python version and Python implementation. On Linux, use the same distribution version or an older compatible glibc baseline. Create and activate a virtual environment with that Python and start with an empty `wheels` directory. This lets pip evaluate environment markers and select compatible wheels.

   ```text
   python -m pip download --only-binary=:all: --pre --dest ./wheels power-automate-mcp
   ```

   To stage a particular release, append its version to the package name with `==`. To stage a wheel from GitHub Releases, substitute the matching local wheel path for the package name so pip also downloads its dependencies. The main wheel alone may leave dependencies missing. If a dependency has no compatible wheel, obtain or build one for the target before transferring the bundle.

2. Transfer the whole `wheels` directory to the disconnected machine. Make [the external requirements](#requirements) available there first, including Python with pip and virtual environment support, and system ICU on Linux. If these are missing, bring the distribution packages and their dependencies on installation media or from an offline package repository. The Python wheel directory supplies Python packages.

3. Open a shell in the directory containing `wheels`. Create and activate a fresh virtual environment.

   On Windows:

   ```powershell
   py -3.12 -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```

   On Linux:

   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   ```

4. Install and check the server using the local files.

   ```text
   python -m pip install --no-index --find-links=./wheels --only-binary=:all: --pre power-automate-mcp
   python -m pip check
   power-automate-mcp --version
   power-automate-mcp --mode headless doctor
   ```

   Doctor checks local startup, the catalog and an isolated regex match. This example selects [headless mode](configuration.md#access-modes) to check those features without desktop prerequisites. Network connectivity and access modes are independent. AI clients and flows using external services can still require a connection.

The [Linux CI run at `d7ed631`](https://github.com/diogotoporcov/power-automate-mcp/actions/runs/51360923579) exercised wheel installation and first use in a Debian 13 container with ICU and networking disabled.

## Build from source

Install the [development prerequisites](../CONTRIBUTING.md#development-prerequisites) for your host. Run the locked editable build from the repository root.

```text
uv sync --locked --python 3.12
uv run power-automate-mcp doctor
```

The build publishes the Release Native AOT library into the package. Keep the checkout in place while the client uses the exported launcher. Follow the [distribution checks](../CONTRIBUTING.md#check-your-change) to build and verify wheel and source archives.

## Updating

Close connected MCP clients and let their server and regex worker processes exit before updating. On Windows, a running process can keep the launcher or native library locked.

Use the manager that installed the server. Keep any intentional version constraint in mind when checking the result.

**[uv](https://docs.astral.sh/uv/getting-started/installation/) (recommended)**

```text
uv tool upgrade power-automate-mcp
```

uv upgrades the existing tool environment according to its recorded package requirements and pre-release policy. Its default policy accepts pre-releases for packages with only pre-release versions. See [upgrading tools](https://docs.astral.sh/uv/guides/tools/#upgrading-tools).

**[pip](https://pip.pypa.io/en/stable/installation/)**

Activate the original virtual environment, or use the interpreter that owns the existing installation. The `--pre` flag lets pip consider pre-release versions.

```text
python -m pip install --upgrade --pre power-automate-mcp
```

**[pipx](https://pipx.pypa.io/stable/how-to/install-pipx.html)**

pipx upgrades the existing application environment using its recorded installer. The extra argument allows the installer to consider pre-releases.

```text
pipx upgrade power-automate-mcp --pip-args="--pre"
```

**Local wheel.** Use the matching replacement wheel in the existing environment. With pip, run `python -m pip install --upgrade PATH_TO_WHEEL`, replacing `PATH_TO_WHEEL` with the quoted path. On a disconnected machine, stage the new dependency bundle and reuse the [offline installation](#offline-installation) options with `--upgrade`.

**Source checkout.** Update your checkout to the intended revision and run `uv sync --locked --reinstall-package power-automate-mcp` from the repository root to rebuild the editable package and its native library.

Check the version and run diagnostics using the updated launcher.

```text
power-automate-mcp --version
power-automate-mcp doctor
```

## Verify your installation

```text
power-automate-mcp doctor
power-automate-mcp where
```

On Linux with 0.1.0a3, run `power-automate-mcp --mode headless doctor`. That release prints diagnostics through `doctor` and predates `where` and `ensurepath`. See [manual client configuration](configuration.md#troubleshooting) for locating its launcher.

If PATH is missing the launcher, activate the installation's virtual environment or invoke its interpreter by absolute path. On Windows use `python` from that environment. On Linux use `python3` or the environment's `bin/python`.

```bash
python -m power_automate_mcp doctor
python -m power_automate_mcp where
python -m power_automate_mcp ensurepath
```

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

Checks use `pass`, `info`, `disabled`, `not_applicable`, `warning`, `inconclusive` or `fail`. A failure takes precedence. When desktop access is enabled, use Windows x64 with an accessible interactive desktop and PAD installed. If PAD is not found, check Store registration or the machine installation. An inaccessible registration or a process without installation evidence is inconclusive. Headless and legacy-disabled configurations skip live prerequisites. On Linux, headless is the default and desktop automation is inapplicable.

The installation check reads the direct requirements from installed metadata and applies their environment markers and version constraints. It also imports the server and builds the selected tool schemas without starting stdio or creating a desktop worker. If a module imports but the wrong SDK version or a missing API prevents startup, reinstall the wheel with its dependencies in a clean environment.

| Component                                                          | When required                                                                                                                                                     |
| ------------------------------------------------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Catalog, English action labels and canonical English Designer pack | All modes, including desktop-disabled installations. A descriptive variant can lack an emission policy. It remains searchable but cannot be serialized.           |
| Additional Designer languages                                      | Optional to install. A malformed installed pack breaks shared desktop discovery, so it fails checks with desktop access enabled and produces a warning otherwise. |
| English Console pack and validity of other installed Console packs | Full mode with desktop access enabled. Other modes report a warning for invalid Console data or a missing English Console pack.                                   |
| Windows automation libraries                                       | Only with matching platform markers and desktop access enabled.                                                                                                   |

A successful startup probe covers imports and schema construction. Check the individual results too. A server can start with missing native regex support or unusable desktop resources and still be unable to perform those operations.

## Troubleshooting

For a pip user install use the Python whose user site received the wheel. For persistent pipx or uv tool installs, use the exposed command or the Python inside that tool's environment. Cache-backed `uvx` and `pipx run` environments are unsuitable for exporting a stable launcher. Install the tool persistently first.

`ensurepath` appends to the current user's PATH configuration. On Windows it uses the user registry and sends a bounded environment change notification. On Linux it updates Bash login and interactive startup files, interactive Zsh startup, or the login profile for sh and dash. Use manual setup for other shells, redirected startup files or custom overrides. A GUI client can retain an earlier environment. Restart the terminal when prompted and use the exported absolute path in the MCP client.

The command checks startup files and launcher destinations before writing. If a write fails, it removes additions it can still verify. If it reports a partial change, review the affected startup files or user registry PATH before retrying.

When the launcher belongs to a virtual environment, setup can reuse a verified launcher already exposed by pipx or uv. Otherwise it uses a dedicated symlink under the user's local application data on Windows or `~/.local/share/power-automate-mcp/bin` on Linux. The virtual environment's other commands stay off permanent PATH. Windows may require Developer Mode or symlink privileges. If links are unavailable, activate the environment or use the absolute path. The link follows reinstalls in place. After removing or moving the environment, review and remove the old link before rerunning setup. The command refuses to replace existing or conflicting launchers.

- **The command is missing or starts a different version.** Run the CLI through the intended Python and compare its `where` result with the launcher's path in your shell. Run `doctor` to check discovery and PATH. Resolve a precedence conflict before running `ensurepath` or use the verified absolute path.
- **The launcher cannot be verified.** Reinstall into a persistent environment with the intended Python. Use `uv sync --locked` for an editable checkout. Reinstall moved environments at their destination so launcher bindings can be regenerated.
- **Platform linker not found.** On Windows, check the x64 C++ workload and Windows SDK, then open a fresh PowerShell before retrying. On Linux, check that clang and the zlib development headers are installed.
- **Native regex fails after a checkout change.** Close the client and workers. Run `uv sync --locked --reinstall-package power-automate-mcp` and repeat doctor. For a wheel, recreate the environment with the matching architecture.
- **Doctor passes but the server appears to hang.** A bare invocation waits for input. Let the [client start it over stdio](configuration.md). Remove `doctor` from server arguments.
- **PAD is missing or inaccessible.** Check registration, sign-in, session and permissions. To check just the local tools run `power-automate-mcp --mode headless doctor` in the activated environment.
