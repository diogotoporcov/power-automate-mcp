# Contributing to Power Automate MCP

A useful first contribution can be a reproducible catalog discrepancy, a clearer example or a regression test. You can work on the action catalog without installing Power Automate for desktop.

Follow the [contract evolution policy](docs/architecture.md#contract-evolution) when changing MCP inputs or outputs. Update schemas, examples and tests together, and verify native behavior separately.

## Choose a starting point

Search existing issues first. Open the most specific form in the repository's **New issue** menu.

| What you observed                                                | Form                 |
| ---------------------------------------------------------------- | -------------------- |
| An existing Desktop action has no catalog entry                  | Missing action       |
| A mapped variant fails or disagrees with the Designer            | Action compatibility |
| An action still works but lacks an option, alias or other detail | Catalog improvement  |
| A search, installation or protocol operation fails               | Bug report           |
| You want the server to support a new operation                   | Feature request      |
| A public guide is incorrect, unclear or incomplete               | Documentation        |

Use the [security policy](SECURITY.md) for possible vulnerabilities. Never attach real flows, browser profiles, full logs, credentials, private paths or unreviewed clipboard contents.

Small fixes can go directly to a pull request. For a new tool, public contract change or dependency with significant cost, open a discussion in an issue first. Include the task you need to complete and one example of the desired outcome.

## Development prerequisites

See [Installation](docs/installation.md#requirements) for wheel users.

### Common requirements

Install Python 3.12, uv, Node.js with npm and the exact .NET 10 SDK pinned in [global.json](global.json). Allow access to the Python and NuGet package indexes or pre-provision their caches. Follow the [.NET Native AOT prerequisites](https://learn.microsoft.com/en-us/dotnet/core/deploying/native-aot/) for your platform.

### Windows

Use Windows x64. Install Visual Studio Build Tools with **Desktop development with C++**, the x64 MSVC tools and a Windows SDK. Use an interactive Windows desktop with Power Automate installed and signed in for authorized native validation.

### Linux

Use Ubuntu 24.04 x86-64 for the CI build environment. Install `clang`, `zlib1g-dev` and `libicu74`. The development toolchain builds the Native AOT library, while the [wheel audit](https://github.com/diogotoporcov/power-automate-mcp/blob/main/.github/workflows/checks.yml) uses `patchelf` and `auditwheel` to check and tag it for manylinux.

## Set up a checkout

Start in a dedicated checkout. Run these commands from its root. The sync step manages the project environment.

```sh
dotnet tool restore
dotnet restore tests/dotnet/RegexEngine.Tests --locked-mode
uv sync --locked --python 3.12
uv run pytest tests/python/test_catalog.py -q
```

The SDK and shared compiler policy live in `global.json` and `Directory.Build.props` at the repository root. The library and test projects live under `src/dotnet/` and `tests/dotnet/`. The editable hook publishes Release into the package on sync. uv tracks the project files, C# sources, lock and SDK as cache keys. After a missing or stale library, close running workers and use `uv sync --locked --reinstall-package power-automate-mcp`. Compare the installed file with the RID-specific output under `src/dotnet/RegexEngine/bin/Release/net10.0`. Never copy a binary from another architecture. Use `dotnet csharpier format Directory.Build.props src/dotnet tests/dotnet` when editing C# or project XML.

Read the [engineering guide](docs/engineering.md) before changing code. The [architecture map](docs/architecture.md) identifies the entry points, relevant tests and module boundaries. The [decision index](docs/decisions/README.md) records the reasons behind those boundaries. Use the repository checkout for the full set of guides and templates.

## Design and review

Keep the change focused. For a defect, describe the symptom, reproduce it with synthetic inputs and show which test now passes. For a new capability, give an example and name the scenarios you verified. Explain any change to a test expectation or lint rule.

When changing catalog data, follow the [action checklist](docs/catalog.md#add-a-conventional-action). Keep verified emission rules with their variants. Add localized labels to the owning category under `data/locales/en-US/actions/`. Identify each source and its redistribution status. Distinguish what was observed in a form from what was serialized or executed. Write original English descriptions. Follow the [documentation conventions](docs/engineering.md#documentation-and-review) for examples and the [reference checklist](docs/catalog.md#maintain-action-references) for links. Keep unreviewed evidence and generated reports outside commits and distribution archives.

### Logical grouping and vertical whitespace

Group related statements while writing the code. Review the result again after formatting. The [engineering guide](docs/engineering.md#logical-grouping-and-vertical-whitespace) contains the worked example and full convention.

Exercise session changes with synthetic adapters. Standard protocol tests disable live access. Keep Windows dependencies behind platform markers and verify the installed catalog on both CI platforms. Live Designer inspection requires separate authorization.

## Check your change

Keep Python tests, simulators and distribution checks directly in `tests/python/`. The managed tests live under `tests/dotnet/`. Both suites read shared data from `tests/fixtures/`. Run `uv run pytest tests` from the repository root for the sequential suite. To focus on a single integration, run `uv run pytest tests/python/test_stdio.py::test_regex_then_catalog`. Add `--durations=50` to profile a run.

The full check below uses four pytest-xdist workers. Each worker collects the same cases and pytest-cov combines their results. Keep parametrization ordered, use private temporary directories and give each independent protocol scenario its own connection.

For a documentation edit, run `uv run pytest tests/python/test_docs.py tests/python/test_stdio.py` to check local links and exercise the [catalog](docs/catalog.md#look-up-an-action) and [inspection](docs/debugging.md#inspection-receipt) examples. The link check covers inline links and ordinary Markdown heading fragments without fetching external URLs. Check formatting and any affected package contents. For code changes, run the relevant tests first, followed by the full checks.

```sh
dotnet csharpier check Directory.Build.props src/dotnet tests/dotnet
dotnet build tests/dotnet/RegexEngine.Tests -c Release --no-restore -warnaserror
dotnet test tests/dotnet/RegexEngine.Tests -c Release --no-build --collect:"XPlat Code Coverage" -- DataCollectionRunSettings.DataCollectors.DataCollector.Configuration.ExcludeByFile=**/*.g.cs
uv lock --check
uv run ruff format --check src tests/python tools hatch_build.py
uv run ruff check src tests/python tools hatch_build.py
uv run mypy src tests/python tools hatch_build.py
uv run pytest tests -n 4 --maxschedchunk=2 --cov=power_automate_mcp --cov=tools.catalog
npx --yes prettier@3.10.3 --check README.md CONTRIBUTING.md SECURITY.md .prettierrc.json "docs/**/*.md" "examples/**/*.md" "src/power_automate_mcp/**/*.json" "tests/fixtures/**/*.json" global.json .config/dotnet-tools.json ".github/workflows/*.yml" ".github/ISSUE_TEMPLATE/*.yml" .github/pull_request_template.md
```

Edit the introduction of [the tool reference](docs/tools.md) above its generated marker. Update groups in `tools/reference.py`. Run `uv run python -m tools.reference` to refresh the inventory and `uv run python -m tools.reference --check` for a read-only comparison. Keep the [example inputs](examples/README.md) byte-for-byte intact. Follow the [distribution inventory rules](docs/engineering.md#distribution-inventories) when adding files.

For distribution changes, start with an empty build output directory in a dedicated checkout.

```sh
uv build --sdist
python tests/python/check_archives.py --sdist-only
uv build --wheel dist/power_automate_mcp-<version>.tar.gz
python tests/python/check_archives.py
uv run python tests/python/check_install.py
```

Run these commands from the repository root with Python 3.12 or newer, an empty `dist/` and the actual sdist filename in the wheel command. The source check uses the standard library and runs before CI uploads the sdist. The full check also verifies the platform wheel. The installation check installs the wheel with runtime dependencies in a temporary environment. It runs `check_installed_package.py` with the consumer interpreter in two fresh processes, first to verify the installation and then to test imports without Windows bindings. After the installed tests it disables the native library for a separate failure check. The archive check runs `check_native_abi.py` before installation so the Native AOT library leaves memory with the probe process.

Mark new CLI tests with `@pytest.mark.installed` when they invoke the selected launcher or its adjacent Python through `_run`. The entire stdio module uses that installation, including the synthetic Designer. Keep controller-only checks, mocks and modified source copies in the main suite. Preview the selection with `uv run pytest --collect-only -m installed tests/python/test_cli.py tests/python/test_stdio.py`. To test another installation, set `POWER_AUTOMATE_MCP_EXECUTABLE` to its absolute executable path and run `uv run pytest tests/python/test_stdio.py`. The client starts the executable in a temporary directory.

The wheel hook runs `dotnet publish src/dotnet/RegexEngine -c Release -r win-x64 -p:RestoreLockedMode=true -warnaserror` on Windows and substitutes `linux-x64` on Linux. Audit Windows imports with `dumpbin /dependents /exports`. The local Linux wheel uses the build host tag. Follow the workflow to check symbols with auditwheel, repair for manylinux 2.39, repeat archive and installation checks and run the disconnected ICU consumer before distribution. Check dynamically loaded modules as well. Never retag by renaming.

When upgrading .NET, pin the SDK, intentionally refresh both locks with `dotnet restore tests/dotnet/RegexEngine.Tests --force-evaluate`, compare the MIT license and third-party notices against both Native AOT runtime packs and update `licenses/`. Rebuild and retest every wheel even for servicing fixes. Users receive the fix by upgrading the package. A system runtime update cannot patch embedded code.

### Continuous integration

Checks runs on pull requests, pushes to main and manual dispatch. A new PR update cancels superseded checks for that PR. Re-runs and manual diagnostics run independently. Use **Actions → Checks → Run workflow** to validate a development branch before opening a PR.

Windows and Linux run the editable suite alongside a single source build. Each platform builds its wheel from that verified source archive and installs it into the test controller without an editable build. The runtime installation stays separate. Only pushes to main upload wheels for promotion. Other runs retain the shared source for one day. Re-run all jobs if that temporary source has expired.

## Before opening a pull request

- Review changed and newly created files, including generated data and lockfile changes.
- State the observable impact on callers. Include an example request for a tool change and migration guidance for incompatible changes.
- Update the closest guide. Include the checks run and any relevant environment you could not test.
- Keep examples synthetic and remove sensitive details from failure messages and attachments.

## Commit messages

Follow [Conventional Commits](https://www.conventionalcommits.org/en/v1.0.0/). Use a short English subject with an optional scope and a lowercase summary without a final period. Prefer an imperative verb. Every commit, including small documentation, style, configuration and test changes, must have an English body.

```text
docs: explain local installation

- Describe the supported setup and verification steps
```

Leave one blank line after the subject. Write informative bullets that describe the actual change and its responsibilities without repeating the subject. Start each bullet with a capitalized imperative verb, omit the final period, and prefer lines of at most 72 characters with consistent continuation indentation. Use as many bullets as the change needs; one is enough for a small commit. Add applicable footers after the body and preserve the required blank line before them.

```text
feat(catalog): match action aliases

- Deduplicate matches by canonical ID
- Preserve the English display name
```

When callers must adapt, include both `!` and an uppercase `BREAKING CHANGE:` footer with migration advice. A hypothetical rename would look like this.

```text
fix(catalog)!: standardize the action argument

- Rename the request field used by description calls

BREAKING CHANGE: Replace action_id with action in description requests.
```

## Versions and releases

Keep the current version across ordinary commits. For a release, set `project.version` in `pyproject.toml` to a canonical public [PEP 440 version](https://packaging.python.org/en/latest/specifications/version-specifiers/). Use the exact same spelling for the server and the PyPI package in `server.json`. Run `uv lock` and review the project entry. Update CHANGELOG.md, installation pins, migration notes, maturity classifiers and badges as appropriate. Keep catalog, schema and Desktop revisions separate.

Run the checks above and `mcp-publisher validate`.

### Protect release authority

Keep the default branch main protected. Require reviewed changes to workflows and release scripts. For all four environments (`testpypi`, `pypi`, `github-release`, `mcp-registry`), select deployment branches and tags, allow only the **branch** main and retain required reviews. Bind each Python Trusted Publisher to its own environment and `release.yml`.

Before enabling releases, create two active tag rulesets targeting `refs/tags/v*`. Restrict creation to release maintainers using a creation rule with their bypass. Block updates and deletions in a separate ruleset without bypass. The tag signal requires a protected ref. Only tag trusted commits already on main.

### Ship a version

1. Commit the version changes above and push main. Keep main at that commit until the Release authorization job succeeds. Later pushes can advance main. Collection and promotion use the original run SHA and pinned tag object, including when you re-run failed jobs. Re-running authorization itself requires the original commit to be the protected main tip again. Never move main back to retry. Only a successful [Checks](#continuous-integration) push run on main for that exact commit can supply release artifacts.
2. Optionally select **Actions → Release → Run workflow** on main. This rehearses candidate retrieval, metadata, hashes and Twine without publishing.
3. Confirm the reviewed HEAD equals remote main and the tag is unused. Set `$tag` to the letter v followed by the exact project version. Run `git tag -a $tag -m $tag HEAD` and `git push origin "refs/tags/$tag"`. Push one tag at a time. Lightweight tags also work.
4. Watch **Release tag**, then **Release** on main. Approve protected environments when prompted. The signal runs without repository permissions. Release verifies its origin and waits up to about 30 minutes for successful main Checks at the same commit. It checks artifact digests, archive identities and SHA256SUMS. Tag pushes run no second suite.
5. TestPyPI and PyPI receive the same three files in sequence. Each download must match before isolated installation and the headless diagnostic. GitHub publishes those files and SHA256SUMS, marking development and prerelease versions as previews. Asset verification precedes Registry publication and comparison with server.json.

### Recover safely

Inspect the job summaries and the first failing step. Visibility checks start immediately and retry transient failures or missing files for up to five minutes per service. Delays start at 5, 10 and 20 seconds, then stay at 30 seconds unless Retry-After requires more time. Identity, origin and digest errors stop promotion.

Keep the original run and artifacts. Use **Re-run failed jobs** after checking the service. Existing records skip writing and require complete reconciliation. A write intent with an uncertain outcome requires investigation before another attempt. Never retry an upload blindly. Stop on conflicting or partial records, missing evidence, expired artifacts or changed refs. Preserve published versions and tags. Prepare a new version when safe recovery is impossible.
