# Text Normalizer

Download the raw [customer-names.txt](input/customer-names.txt) into a fresh test folder. Give your assistant read access to the sample and its location. Use [full mode](../../docs/configuration.md#access-modes) on a signed-in test desktop with permission to create flows. Choose an unused flow name.

## Create the draft

> I received a text file containing customer names, but the formatting is inconsistent. Create a desktop flow that removes unnecessary spaces, skips blank lines and converts the names to uppercase.
>
> Save the cleaned names in a new file called `cleaned-names.txt` in the same folder. Keep the original file unchanged and store the number of processed names in `ProcessedCount`. Leave the flow open for review without running it.

## Review before running

Check that the flow trims both ends, collapses internal spaces, skips empty lines and keeps Unicode. Check the UTF-8 output path. Check that the original is unchanged and no output exists yet. If the draft is missing or incomplete, [check the Designer and Console](../../docs/automation.md#if-a-change-is-uncertain) before asking for changes.

## Authorize a test run

Once you approve the draft, allow the flow to write to your test folder. Send a separate request.

> Run this reviewed draft once. Stop if the target has changed.

Expect four uppercase names in input order and `ProcessedCount` equal to 4. Compare the accents and Chinese characters. Compare with [cleaned-names.txt](expected/cleaned-names.txt). If results differ, check [execution and variables](../../docs/debugging.md) before another run.

[All examples](../README.md)
