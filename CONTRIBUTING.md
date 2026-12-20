# Contributing to Power Automate MCP

A useful first contribution can be a reproducible catalog discrepancy, a clearer example or a regression test. You can work on the offline catalog without installing Power Automate for desktop.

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

## Set up a checkout

Use Python 3.12, uv and Node.js with npm. Start in a dedicated checkout. Run the following commands from its root. The sync step manages the project environment.

```sh
uv sync --locked --python 3.12
uv run pytest tests/test_catalog.py -q
```

Read the [engineering guide](docs/engineering.md) before changing code. The [architecture map](docs/architecture.md) identifies the entry points, relevant tests and module boundaries. The [decision index](docs/decisions/README.md) records the reasons behind those boundaries. Use the repository checkout for the full set of guides and templates.

## Design and review

Keep the change focused. For a defect, describe the symptom, reproduce it with synthetic inputs and show which test now passes. For a new capability, give an example and name the scenarios you verified. Explain any change to a test expectation or lint rule.

When changing catalog data, follow the [offline catalog guide](docs/catalog.md). Identify each source and its redistribution status. Distinguish what was observed in a form from what was serialized or executed. Write original English descriptions. Keep unreviewed evidence and generated reports outside commits and distribution archives.

### Logical grouping and vertical whitespace

Group related statements while writing the code. Review the result again after formatting. The [engineering guide](docs/engineering.md#logical-grouping-and-vertical-whitespace) contains the worked example and full convention.

Exercise session changes with synthetic adapters. Standard protocol tests disable live access. Keep Windows dependencies behind platform markers and verify the installed catalog on both CI platforms. Live Designer inspection requires separate authorization.

## Check your change

For a documentation edit, run `uv run pytest tests/test_docs.py tests/test_stdio.py` to check local links and exercise the README examples. The link check covers inline links and ordinary Markdown heading fragments without fetching external URLs. Check formatting and any affected package contents. For code changes, run the relevant tests first, followed by the full checks.

```sh
uv lock --check
uv run ruff format --check src tests tools
uv run ruff check src tests tools
uv run mypy src tests tools
uv run pytest tests --cov=power_automate_mcp --cov=tools.catalog
npx --yes prettier@3.10.3 --check README.md CONTRIBUTING.md SECURITY.md .prettierrc.json "docs/**/*.md" "src/**/*.json" "tests/fixtures/catalog/*.json" ".github/workflows/*.yml" ".github/ISSUE_TEMPLATE/*.yml" .github/pull_request_template.md
```

For distribution changes, start with an empty build output directory in a dedicated checkout.

```sh
uv build
uv run python tests/check_archives.py
uv run python tests/check_install.py
```

Review the expected archive entries before changing them. The default build produces a source distribution and builds the wheel from it. The installation check uses uv to install that wheel in a temporary environment and runs the stdio tests against its executable. To test another installation, set `POWER_AUTOMATE_MCP_EXECUTABLE` to its absolute executable path and run `uv run pytest tests/test_stdio.py`. The client starts the executable in a temporary directory.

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

Keep the current development version across ordinary commits. During initial development, commit history records changes between iterations. There is no per-commit version bump or changelog entry.

Change the package version when preparing an explicitly versioned build or release. A separately distributed preview needs a distinct version. Review the version, installation instructions, migration notes and distribution contents together. Use semantic versions and tags such as `v0.1.0` for public releases. Keep catalog revisions, schema revisions and Desktop build numbers distinct from the package version.
