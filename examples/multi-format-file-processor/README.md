# Multi-Format File Processor

Download the raw [incoming-batch.zip](input/incoming-batch.zip) into a fresh test folder. Give your assistant read access to the sample and its location. Use [full mode](../../docs/configuration.md#access-modes) on a signed-in test desktop with permission to create flows. Choose an unused flow name.

## Create the draft

> I regularly receive ZIP archives containing order reports, customer contact lists and invoices.
>
> Create a desktop flow that extracts the archive and processes each file according to its extension.
>
> For CSV files, generate a report containing only paid orders and calculate the total collected. For text files, extract customer email addresses, remove duplicates and sort them alphabetically.
>
> Keep files that do not have a processing routine in a separate folder called `Unprocessed`, preserving their original contents.
>
> Organize the solution into separate subflows for each file type and use a Switch to decide which one to run.
>
> Create a summary showing how many files were processed, how many were left unprocessed and the total amount collected across all paid orders.
>
> Package the generated reports, summary and unprocessed documents into a new ZIP archive. Keep the original archive unchanged and leave the flow open for review without running it.

## Review before running

Use only trusted synthetic archives with collision-free names. Check extraction into a fresh folder, the Switch branches and each subflow. Review both CSV layouts and contact lists. Preserve PDFs and PNGs byte for byte in `Unprocessed` without interpreting them. This archive contains two PDFs and no PNG. Check that the original is unchanged and no output exists yet. If the draft is missing or incomplete, [check the Designer and Console](../../docs/automation.md#if-a-change-is-uncertain) before asking for changes.

## Authorize a test run

Once you approve the draft, allow the flow to write to your test folder. Send a separate request.

> Run this reviewed draft once. Stop if the target has changed.

Open the new ZIP. Check two paid-order CSVs, two sorted contact lists, a summary and the two original invoices under `Unprocessed`. Expect four processed files, two preserved and 2805.36 collected. Only paid CSV orders contribute to the total. The sample freight invoices `8E4B7C-0038.pdf` and `8E4B7C-0039.PDF` must retain their names and contents. Compare each extracted PDF with its original using `Get-FileHash`. Compare with [summary.txt](expected/summary.txt). If results differ, check [execution and variables](../../docs/debugging.md) before another run.

[All examples](../README.md)
