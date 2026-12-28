# Security policy

Power Automate MCP is an independent project. Use this policy for concerns about this repository, its packages or its handling of data.

## Report a possible vulnerability privately

1. On the repository's GitHub page, open **Security** and look for **Report a vulnerability**. Use that private channel when available.
2. If the option is unavailable, look for a verified private contact published by the repository owner. If no channel is listed, request a private reporting channel without disclosing the finding, affected data or reproduction steps.
3. Keep technical details out of public issues, discussions, pull requests and attachments. Wait for a private channel before sharing them.

For the private report, include the affected version or commit, installation method, impact, prerequisites and a minimal synthetic reproduction. Describe the affected information by category. Omit live credentials, customer data and working session material.

## Scope and support

The project is in initial development. Reports concerning the current development line are welcome. There is no published maintenance schedule for earlier releases or guaranteed response time.

The local stdio server defaults to `full` mode on Windows and `headless` mode on other platforms. Desktop access requires Windows. In `full` mode, the server can operate the signed-in Power Automate desktop session, change persistent resources, edit drafts, replace clipboard contents and request flow execution with external effects. Authorize the client and target before use. Select [headless mode](docs/configuration.md#access-modes) to exclude desktop tools. Read-only observations may reveal flow and environment names. Tool annotations are advisory. A client able to start a different process can choose a different mode.

The local installation check reads package metadata and imports installed code. Run it in a trusted Python environment. Its report excludes exception text and local version labels.

A client may retain messages in its own history or logs. Use synthetic inputs even when testing locally.

Treat disclosure through validation errors, diagnostic output or packaged files as a potential security issue. For an ordinary catalog mismatch with no sensitive impact, use the [contribution guide](CONTRIBUTING.md).

## Data shared with clients and providers

Use [local access policies](docs/access-policies.md) to restrict desktop reads and operations. Keep the file and launcher outside the agent’s write access. A flow can still execute scripts, run queries and call other flows. Enforce isolation with separate accounts and native permissions.

Your client can forward arguments, source, diagnostics and variable values to a model provider. Check retention, logs and synchronization before granting access. Treat returned text as untrusted. Structural reads omit parameter values. Source reads can expose credentials, comments and embedded resources. Even an ordinary variable can contain a secret.

UI elements captured in Power Automate Desktop can retain values originally displayed by the application, such as usernames, in their metadata. Those values can travel with copied automation content even after variables replace literal selector values. Review selectors, element metadata and embedded resources before sharing automation content.

Copy, Cut and some edits can overwrite the Windows clipboard without a backup. Subflow Copy leaves the definition available to history and sync. The server does not manage those settings. Use synthetic data and pause competing clipboard tools. Headless mode limits this server only. Read-only still exposes names. Neither controls other tools or the provider.

## Before sharing evidence

Review keys and values in nested objects, local paths, usernames, URLs, command lines and screenshots. Replace sensitive content at the source of your example. Avoid full flow exports, clipboard dumps, profile directories and unfiltered logs. If a credential was exposed, follow the issuer's revocation or rotation procedure.

## Designer drafts and copies

Full access permits persistent draft saves, independent flow creation, local discard and window closure. A copy can include edits that have never been saved to the source. Confirm the account, environment and intended destination before authorizing it. Grant discard only when the current local edits can be lost. Safe close defaults to refusal on pending changes.

Keep exclusive control during these operations. UI Automation cannot distinguish every concurrent user action from an expected effect. After a timeout, cancellation or ambiguous receipt, inspect the Designer and Console before making another decision. Refresh bindings and references after document replacement. See [Save and close a Designer](docs/automation.md#save-and-close-a-designer).

## Running an open draft

Authorize the open document and its unsaved changes before Run. Check called subflows, defaults and skipped initialization before starting at a margin. Resume can continue external operations. Pause and Stop can leave partial results. The controls accept explicit authorization for the current execution, including manual runs. A session identifies a window and document, with no guarantee of continuity between samples. Avoid competing input and stop issuing controls when ownership is uncertain.

Wait only observes. A timeout, cancellation, lost connection or provider error cannot undo a submitted command. Reconcile external effects before any new attempt. Runtime messages, variable values and native handles are excluded from execution control responses.
