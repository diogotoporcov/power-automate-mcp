# File Organizer

Download the raw [incoming.zip](input/incoming.zip) into a fresh test folder. Extract it once. You can also copy the `input/incoming` folder from the checkout. Point the assistant at `incoming`. Give your assistant read access to the sample and its location. Use [full mode](../../docs/configuration.md#access-modes) on a signed-in test desktop with permission to create flows. Choose an unused flow name.

## Create the draft

> My incoming folder contains different types of files. Create a desktop flow that organizes copies of them into separate folders according to their file extensions.
>
> Put files without an extension in a folder called `Other`. Treat uppercase and lowercase extensions as equivalent. Keep the original files unchanged and leave the flow open for review. Do not run it.

## Review before running

Use a dedicated empty `Organized` folder beside `incoming`. The tested flow overwrites files with matching names. Check that it copies each file and uses only the last extension. Never use a shared destination. Check that the original is unchanged and no output exists yet. If the draft is missing or incomplete, [check the Designer and Console](../../docs/automation.md#if-a-change-is-uncertain) before asking for changes.

## Authorize a test run

Once you approve the draft, allow the flow to write to your test folder. Send a separate request.

> Run this reviewed draft once. Stop if the target has changed.

Expect nine copies in six folders. Count three in `csv`, two in `pdf` and one each in `log`, `txt`, `xml` and `Other` (the extensionless `README`). Check that `8E4B7C-0038.pdf` and `8E4B7C-0039.PDF` both appear in `pdf` with their original filenames. Compare each original and copy with `Get-FileHash`. Each pair must have the same SHA-256. If results differ, check [execution and variables](../../docs/debugging.md) before another run.

[All examples](../README.md)
