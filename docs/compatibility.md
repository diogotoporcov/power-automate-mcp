# Power Automate Desktop compatibility

## Classic variables

The [variable editor](variables.md) integration uses English form titles and exact confirmation prompts. A recreated or virtualized row can invalidate an earlier reference. Other languages and Designer builds may return an unavailable command or an unconfirmed effect.

## Classic desktop actions

[Email](email.md) requires a compatible mail server for execution. [Terminal emulation](terminal-emulation.md) requires a supported provider. [OCR](ocr.md) depends on local language resources. [Workstation](workstation.md) and [CMD](cmd.md) actions run in the target Windows environment. Discovery and serialization work without these runtime resources.

## Office and file transfer actions

Author [Excel](excel.md), [Word](word.md) and [file transfer](ftp.md) actions headlessly. To run the resulting flow, use Power Automate for desktop with the corresponding desktop Office application or an accessible server. Classic imports and execution are separate checks. In particular, the FTPS client requires a trusted certificate, and Office macro policies still apply.

## Supported platforms

| Operating system | Architecture | Distribution requirements                                   | Access modes                              |
| ---------------- | ------------ | ----------------------------------------------------------- | ----------------------------------------- |
| Windows          | x64          | Python 3.12+ and a Windows wheel                            | `full` (default), `read-only`, `headless` |
| Linux            | x86-64       | Python 3.12+, glibc 2.39+, system ICU and a manylinux wheel | `headless` (default)                      |
| macOS            | —            | No supported distribution                                   | —                                         |

See [installation requirements](installation.md#requirements) and [access modes](configuration.md#access-modes). ARM64, musl and universal wheels are outside the supported builds.

## Feature availability

| Feature                                                   | Windows                          | Linux       |
| --------------------------------------------------------- | -------------------------------- | ----------- |
| Action catalog search and description                     | All modes                        | Headless    |
| Classic Robin serialization                               | All modes                        | Headless    |
| .NET regular expression validation, match and replacement | All modes                        | Headless    |
| Passive Designer discovery, binding and status            | Full and read-only               | Unavailable |
| Designer authoring and draft lifecycle                    | Full                             | Unavailable |
| Console discovery and flow management                     | Full                             | Unavailable |
| Flow execution and debugging                              | Full, subject to native evidence | Unavailable |

Desktop features require [PAD and an interactive session](installation.md#desktop-automation). The legacy desktop veto can disable live access even when the selected mode advertises desktop tools.

## Interface languages

| Interface language             | Native evidence                                                                                                        |
| ------------------------------ | ---------------------------------------------------------------------------------------------------------------------- |
| English (`en-US`)              | Primary validation language for the Console and Designer                                                               |
| Brazilian Portuguese (`pt-BR`) | Partial coverage of Console states, Designer counters, search, empty UI elements, subflow creation and line navigation |
| Other languages                | Features requiring localized control labels can fail                                                                   |

## Validated operations

| Surface                          | Evidence                                                                                                                                                                                                                                    |
| -------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Linux package and native regex   | At `d7ed631`, GitHub Actions passed the Python suite, wheel build and audit, archive and installed-wheel checks on Ubuntu 24.04. The same job passed first use without network, compilers or shared .NET in a Debian 13 container with ICU. |
| Windows package and native regex | The Windows job at `d7ed631` passed native and Python tests, wheel and archive checks, and installed-wheel tests.                                                                                                                           |
| Windows Console and Designer     | Native checks confirmed discovery, binding, creation, draft Rename, and template saving. The [architecture map](architecture.md) records the tested layouts and operations.                                                                 |
| Windows execution and debugging  | See [Designer execution evidence](#designer-execution-evidence) and [debugging evidence](#debugging-evidence) for the tested controls, flow state and variable viewers.                                                                     |

The [recorded CI run](https://github.com/diogotoporcov/power-automate-mcp/actions/runs/51360923579) covers the revision named above. Client-specific setup instructions describe supported configuration formats and local procedures.

## Known limitations

| Area                     | Limit                                                                                                                                                                          |
| ------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Designer session binding | Requires an accessible window and reliable selection evidence. Navigation can change the active tab and open an existing subflow.                                              |
| Flow mode                | Passive inspection can return `unknown`. Binding does not establish classic Sequence mode or the Power Fx setting.                                                             |
| Console operations       | See [Console execution](#console-execution) for the limits of execution identification.                                                                                        |
| Generated Robin          | Serialization checks structure. Designer acceptance, form editing, reopening a draft and execution each require their own evidence. See the [version matrix](#version-matrix). |

## Scope and evidence

Include a behavior when a controlled example or explicit native diagnostic identifies a consequence for users. Record the action, build, mode, relevant inputs, expected outcome, observed outcome and how to check it. Keep raw captures private. Publish sanitized examples and distinguish a maintainer report from artifacts reviewed by the project. An untested path and a license restriction do not establish a technical defect.

Use **observed** for a scoped result, **documented** for an explicit product or standards statement, and **resolved** for a later verified change. Describe the impact separately. A limitation may be a possible defect with an unknown cause. Call a combination incompatible only when the evidence demonstrates a conflict. Track adapter errors in the MCP issue history. Retain the original record when a later build corrects the behavior.

## Version matrix

These records concern classic Sequence flows with English UI on Windows. The build column identifies the observation. No later build has been verified for these entries. A missing validation date means the native run date was not established from the retained evidence.

| Record              | PAD build      | Status                 | Impact                                                 | MCP response                           |
| ------------------- | -------------- | ---------------------- | ------------------------------------------------------ | -------------------------------------- |
| [PAD-001](#pad-001) | 2.74.215.26322 | Observed               | Reverse text execution stalled                         | `REVERSE_SUPPLEMENTARY_UNICODE`        |
| [PAD-002](#pad-002) | 2.74.215.26322 | Observed               | A GET body did not reach the server                    | `HTTP_GET_REQUEST_BODY_MAY_BE_IGNORED` |
| [PAD-003](#pad-003) | 2.74.215.26322 | Observed               | Saving an empty Replace with field prevented execution | Empty literal rejected                 |
| [PAD-004](#pad-004) | 2.74.215.26322 | Documented by Designer | Specific time zone is marked for future removal        | `SPECIFIC_TIME_ZONE_DEPRECATION`       |
| [PAD-005](#pad-005) | 2.75.152.26342 | Observed               | Merged PDFs reversed document order                    | `PDF_MERGE_DOCUMENT_ORDER`             |

### PAD-001

**Reverse text with supplementary Unicode** · Text · `text.reverse` · AutomationId and signature `Text.Reverse`.

The test used a literal containing a supplementary character between two ASCII letters. The serializer preserved the characters, and the insertion and copy records retained the literal. The expected result was reversed text and continued execution. Instead the native run stalled and the Designer remained in **Stopping**. A native status control reported that state even when the adapter reported ready. This incident does not establish the internal cause or predict the result for every supplementary character, environment or version.

Use a static check for this case. Confirm that a literal containing a code point above U+FFFF survives serialization and receives one nonblocking warning on the text parameter. Do not replay the hanging flow as a routine test. The warning covers a broader range than the single observed input. It does not infer a variable's future contents. The caller can skip execution or use a separately verified text operation appropriate to the required Unicode units. Native validation date unavailable.

### PAD-002

**GET request body omitted during execution** · HTTP · `web.invoke_web_service` · AutomationId `Web.InvokeWebService`.

The form accepted a request body and Designer retained it in copied Robin. The test compared that configured value with the bytes seen by a local HTTP server. Of **42** HTTP signatures exercised, **37** matched the expected method and body. In the following five cases the server received GET with zero body bytes. The signature column follows the exact prefix `Web.InvokeWebService.`.

| Case | Variant                   | Signature suffix                      |
| ---- | ------------------------- | ------------------------------------- |
| 18   | `save_to_file`            | `InvokeWebServiceSaveToFile`          |
| 23   | `save_to_folder`          | `InvokeWebServiceSaveToFolder`        |
| 28   | `use_auth`                | `InvokeWebServiceUseAuth`             |
| 33   | `use_auth_save_to_file`   | `InvokeWebServiceUseAuthSaveToFile`   |
| 38   | `use_auth_save_to_folder` | `InvokeWebServiceUseAuthSaveToFolder` |

The maintainer also reported an independent Node.js capture of an HTTP/1.1 GET. All 246 bytes belonged to the request line, headers and separator. The custom header arrived. Neither Content-Length nor Transfer-Encoding appeared. The capture ended at the separator and the saved body was zero bytes. This is supplemental testimony. The original Node.js files were unavailable for review.

[RFC 9110 §9.3.1](https://www.rfc-editor.org/rfc/rfc9110.html#section-9.3.1) gives GET content no generally defined semantics. Some implementations can reject such requests. This interoperability risk does not establish a Microsoft defect. Use URL parameters for suitable nonsensitive values or POST or another method defined by the API. Avoid relying on a GET body.

To recheck, use a synthetic body and a loopback receiver. Compare the form, copied argument, received method, headers and body bytes for the same call. Include a POST control. The six configurable variants receive a warning for GET with nonempty literal content or a reference. Coverage of `request` (`Web.InvokeWebService.InvokeWebService`) is preventive. The matrix did not specifically reproduce that variant with a GET body. The serializer preserves both method and body. This observation does not cover Download from web. Native validation date unavailable.

### PAD-003

**Empty replacement in the form** · Text · `text.replace` · AutomationId `Text.Replace` · signature `Text.Replace.ReplaceTextWithRegex`.

The regex example removed the digits from `abc123` with `[0-9]+`. A pasted empty Robin literal and a reference to empty text both returned `abc`. Saving an empty **Replace with** field through the form changed the replacement to two backticks. The error grid reported a required value and execution was unavailable. Pasting and saving through the form were incompatible for this input. Persistence of the literal without opening the form was not established.

For a controlled comparison, check the argument before and after form save, the error grid and the output separately. Use [SET and a variable reference](serialization.md#replace-text) for deletion. Structured authoring rejects an empty literal here, so there is no warning. The recorded form experiment ran on 2026-12-20. The reference workaround also survived draft reopening.

### PAD-004

**Specific time zone deprecation** · Date time · Get current date and time · `date_time.get_current_date_time` · AutomationId `DateTime.GetCurrentDateTime` · signature `DateTime.GetCurrentDateTime.Current`.

Selecting Specific time zone in the tested Designer produced a diagnostic announcing future removal. The option remained selectable. The evidence establishes a deprecation notice, with no demonstrated incorrect clock result or confirmed removal date. Inspect the native diagnostic for the `current` variant and compare it with `windows`. Consider the Windows time zone option after checking the intended zone and offset behavior. Only `current` receives the compatibility warning. Native validation date unavailable.

### PAD-005

**Document order in Merge PDF files** · PDF · `pdf.merge_files` · AutomationId and signature `Pdf.MergeFiles`.

On December 22, 2026, a classic Sequence flow with the English Designer merged two PDFs with distinct page labels. The input list contained two text paths, two File objects or one of each in either type order. Each combination ran with both document orders. The flow recorded both indexed entries immediately before each merge. The copied Robin matched the inserted source and each form referenced the same list variable.

With A followed by B, the expected pages were A1, A2, B1, B2, B3. An independent PDF reader found B1, B2, B3, A1, A2. Reversing the inputs produced A1, A2, B1, B2, B3. All eight runs preserved page order within each document. These results cover two-document lists on this build. Longer lists and other builds remain unverified.

The serializer emits `PDF_MERGE_DOCUMENT_ORDER` and preserves the list reference. Before relying on the output, repeat the two orders with labeled pages and compare the indexed inputs with the page sequence in the resulting PDF.

## Warning policy and revalidation

[Compatibility warnings](serialization.md#compatibility-warnings) are nonblocking and static. Target the relevant parameter or action without disclosing values. Retain the generated Robin and let the consumer decide whether to run it. Reject structurally invalid requests independently. Keep compatibility checks independent of the installed build so callers get deterministic results.

1. Record the exact new build, UI language, flow mode, relevant culture and test date. Keep prior rows and stable IDs.
2. Select safe, authorized cases and controls. For a known hang, use static checks and require a separately reviewed recovery plan before considering any native reproduction.
3. Compare form settings, original and recopied Robin, diagnostics and any reopened draft separately. Check observable results independently, including receiver bytes where applicable.
4. Append the build and evidence to the matrix. State the tested variants and conditions for a non-reproduction. Distinguish a verified fix from an untested path.
5. Review warning coverage against the evidence and supported builds. Narrow a warning only with tests distinguishing affected inputs. Retire it only after the risk no longer applies to supported use or the operation has been removed. Preserve the historical entry and rationale. Installing a newer build alone changes no warning.

## Designer lifecycle

The Windows Store client with version control and an English classic Sequence exposed Save draft and a version history pane. The unsaved row survived Undo back to identical Robin. The draft button could remain enabled on a clean document. Neither an unpublished draft nor an enabled action establishes pending changes. Passive observation returns unknown without the required evidence.

The verified clean layout showed a ready or saved marker and the visible message "There are no other versions" in the selected version panel. That message describes history. Local changes need separate evidence. In flows with earlier published versions, the adapter may be unable to verify a clean draft, confirm a save or discard, or proceed with Close. Never infer a clean document from missing rows or a virtualized list. Further validation needs an authorized synthetic flow with existing history, distinct saved and local markers, and independent reopening after each transition.

Other history layouts, missing draft controls, execution states without readiness evidence and deployments without version control have no general fallback. A saved receipt confirms a native response. Verify durable contents by reopening independently when needed. See [Designer persistence](architecture.md#designer-persistence).

## Designer execution evidence

The Store preview exposed a shared Start control, separate Pause and Stop controls and a status text element that changed its automation ID. Parsing, running, paused and runtime error markers were observable. A short run can finish between samples. Unknown, hidden or competing markers cannot authorize control. A blocked window can prevent observation. A runtime error marker gives no run identity or exception history.

[Microsoft debugging guidance](https://learn.microsoft.com/en-us/power-automate/desktop-flows/debugging-flow) describes execution from a selected action. The tested context command specified default values. Positional execution requires active Main with complete, flat materialization and a verified enablement command. Other layouts, collapsed blocks and missing localized evidence can be refused. Console run history cannot establish the result of an open draft.

## Debugging evidence

The English Store Designer exposed separate Next, Over and Out toolbar owners. With Stepping Mode enabled the advanced buttons worked even when the corresponding Debug menu entries were disabled. A paused Running marker preceded the marked write. The English breakpoint suffix appeared in the row name. Recheck those identities, ordinals, selection, native sensitivity controls and display truncation after updates. In a division-by-zero case, a counted panel title still owned the ErrorsGrid control.

The [debugging example](debugging.md#debug-an-open-draft) documents the supported subset of [native stepping](https://learn.microsoft.com/en-us/power-automate/desktop-flows/debugging-flow) and [variable inspection](https://learn.microsoft.com/en-us/power-automate/desktop-flows/manage-variables). Localized display text alone cannot identify a native type or establish provenance.

### Variable value viewer

The English viewer exposes **More** on nested list items and compound members of **List of General values**. The reader verifies each path against the new title. A positional cell request reached column 150 in a 151-column table. Binary metadata uses a property named after the variable with a leading dot. The viewer reported the expected byte counts from zero through 4 MiB.

The English Store Designer exposed two modal siblings owned by the Designer. Edit and View were reachable through Invoke. The editor preview flattened line breaks. In the detailed text field, Value and Text agreed on embedded line breaks. Numeric, Boolean and date/time viewers had distinct control IDs. During a pause the text and date fields became editable, and the numeric viewer used a nested text box. The English Boolean combo box exposes one selected ListBoxItem. The reader checks the selection container and the paired label twice. In Ready, a DataTable exposes a separate index column. A DataRow omits it. Paused tables use an editable grid without this column. A virtualized header can require realization. The grid value pattern exposed both lines of a multiline cell even when its text block showed only the first line. Other [viewer representations](https://learn.microsoft.com/en-us/power-automate/desktop-flows/manage-variables) can shorten values. The server treats grid values as display text. The text viewer and list readers require recognized English type evidence. A 321-item text grid exposed four materialized rows and allowed direct access to row 320. See [inspection limits](debugging.md#inspect-one-variable).

After an update, repeat the checks with synthetic values. Verify protected rows, modal ownership, exact headings, state-specific field roles, GridItem positions, last-page access, focus return and unchanged source. A blank preview with View disabled also occurred before execution. Do not infer an empty string from that state.

### Blank and empty values

On 2026-12-22 the English Store Designer 11.2612.152.0 ran these synthetic **If** conditions in a classic Sequence with Power Fx off. Each condition wrote a distinct marker in each branch. The negative operators returned the complementary values for these cases.

| Producer                                                                                  | Is blank | Is empty | Equals `%''%` |
| ----------------------------------------------------------------------------------------- | -------- | -------- | ------------- |
| JSON property assigned from explicit `null`                                               | True     | True     | True          |
| `%''%` (length zero)                                                                      | False    | True     | True          |
| One space, one line break, or ordinary text                                               | False    | False    | False         |
| Number zero or Boolean False                                                              | False    | False    | False         |
| Empty list, empty JSON object, or table with zero rows                                    | False    | True     | False         |
| List containing one item sourced from JSON null, or a table with one row of empty strings | False    | False    | False         |

The viewer showed **List of Text values** and one empty cell for the item sourced from JSON null. This display does not establish whether the list preserved the original null type.

For null checks use **Is blank**. To check cardinality, verify the type and inspect `Count` or `RowsCount` where applicable. A skipped numeric assignment displayed zero. A missing preview does not establish that an assignment ran. Immediately before and after stepping over an empty text assignment, the same row had no preview control, an empty current field and disabled View. The editor also looked identical after a skipped text assignment. Inspection leaves the flow untouched and returns `UNAVAILABLE` in these ambiguous cases.

To revalidate, use a fresh synthetic variable for each producer. Read back the inserted expression, run all four [conditional operators](https://learn.microsoft.com/en-us/power-automate/desktop-flows/actions-reference/conditionals) independently and check both branch markers and completion. Compare [type properties](https://learn.microsoft.com/en-us/power-automate/desktop-flows/datatype-properties) and the [IsEmpty function](https://learn.microsoft.com/en-us/power-automate/desktop-flows/variable-manipulation) separately. Repeat with a breakpoint just before assignment, step once and compare the preview, current and default fields and View availability. Preserve the selected Robin predicate in If, Loop condition and Case even when the results coincide on a fixture.

## Console execution

On Store build 2.75.152.26342 with the English version-controlled Sequence layout, publication reported Published even when version history remained empty. The same status identifier also reported Saved draft. Publishing a disabled assignment was possible. Check the actual button and receipt.

Copy used the published content and produced a separate draft. The Console ran published content while the Designer ran the open draft. Run can require a native input form. Short runs can escape observation. Stop depends on a matching local Store runtime and the reference from Run. Editing, unavailable Properties, other installation layouts, missing process access or multiple candidates can prevent identification. A Console stop cannot control a Designer run.
