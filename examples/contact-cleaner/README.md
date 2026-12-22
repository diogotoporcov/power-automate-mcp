# Contact Cleaner

Download the raw [customer-contacts.txt](input/customer-contacts.txt) into a fresh test folder. Give your assistant read access to the sample and its location. Use [full mode](../../docs/configuration.md#access-modes) on a signed-in test desktop with permission to create flows. Choose an unused flow name.

## Create the draft

> This file contains customer notes and email addresses. Create a desktop flow that extracts the email addresses, converts them to lowercase, removes duplicates and sorts them alphabetically.
>
> Save one address per line in `contacts.txt` and keep the number of unique addresses in `ContactCount`. Leave the original file untouched. Do not run the flow yet.

## Review before running

Check the plus sign and dot in the addresses. Exclude incomplete addresses such as `x@local`. Deduplicate after lowercasing. This exercise covers the sample notation only. Check that the original is unchanged and no output exists yet. If the draft is missing or incomplete, [check the Designer and Console](../../docs/automation.md#if-a-change-is-uncertain) before asking for changes.

## Authorize a test run

Once you approve the draft, allow the flow to write to your test folder. Send a separate request.

> Run this reviewed draft once. Stop if the target has changed.

Expect four unique lowercase addresses in alphabetical order and `ContactCount` equal to 4. Compare with [contacts.txt](expected/contacts.txt). If results differ, check [execution and variables](../../docs/debugging.md) before another run.

[All examples](../README.md)
