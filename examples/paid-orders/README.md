# Paid Orders

Download the raw [orders-report.csv](input/orders-report.csv) into a fresh test folder. Give your assistant read access to the sample and its location. Use [full mode](../../docs/configuration.md#access-modes) on a signed-in test desktop with permission to create flows. Choose an unused flow name.

## Create the draft

> Look at `orders-report.csv` and use Power Automate MCP to create a desktop flow called **Paid Orders**. I need a comma-separated file called `paid-orders.csv` in the same folder, with one row per paid order. The first line should be `Name,Total`. Keep the order numbers intact and format amounts like `1249.90`.
>
> Calculate the total collected across all paid orders and keep it in `PaidTotal`. Leave the original file untouched. Open the new flow in the Designer so I can review it. **Don’t run it.**

## Review before running

Check that the flow skips the title, reads semicolon-separated fields, removes dollar signs and thousands separators and preserves the leading `#`. Use exact cents. This fictional layout is specific to the sample. It is neither an official Shopify export nor a general CSV parser. Check that the original is unchanged and no output exists yet. If the draft is missing or incomplete, [check the Designer and Console](../../docs/automation.md#if-a-change-is-uncertain) before asking for changes.

## Authorize a test run

Once you approve the draft, allow the flow to write to your test folder. Send a separate request.

> Run this reviewed draft once. Stop if the target has changed.

Expect `#1001`, `#1002` and `#1004` in that order. `PaidTotal` should equal 1375.15. Exclude the pending order. Compare with [paid-orders.csv](expected/paid-orders.csv). If results differ, check [execution and variables](../../docs/debugging.md) before another run.

[All examples](../README.md)
