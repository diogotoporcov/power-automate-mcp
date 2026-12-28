# Excel actions

Use `desktop_action_search` with `Excel` to find worksheet and workbook operations. Pass the returned ID and selector inputs to `desktop_action_describe` before building a request for `desktop_action_serialize`.

## Write and read a cell

This example opens a blank workbook in a new process and discards the changes when it closes. Bind the instance once and pass it as a direct variable. A string such as `"Book"` is a literal.

<!-- serialize:excel -->

```json
{
  "actions": [
    {
      "action": "excel.launch_excel",
      "parameters": {
        "launch_in_new_instance": true
      },
      "outputs": {
        "instance": "Book"
      }
    },
    {
      "action": "excel.write_to_excel",
      "parameters": {
        "instance": {
          "var": "Book"
        },
        "column": "AA",
        "row": 1,
        "value": "Total"
      }
    },
    {
      "action": "excel.read_from_excel",
      "parameters": {
        "instance": {
          "var": "Book"
        },
        "start_column": "AA",
        "start_row": 1
      },
      "outputs": {
        "cell_value": "Heading"
      }
    },
    {
      "action": "excel.close_excel",
      "parameters": {
        "instance": {
          "var": "Book"
        }
      }
    }
  ],
  "separator": "lf"
}
```

The serializer returns the following Robin source.

<!-- serialize:excel -->

```text
Excel.LaunchExcel.Launch Visible: True LoadAddInsAndMacros: False UseMachineLocale: False Instance=> Book
Excel.WriteToExcel.WriteCell Instance: Book Value: $'''Total''' Column: $'''AA''' Row: 1
Excel.ReadFromExcel.ReadCell Instance: Book StartColumn: $'''AA''' StartRow: 1 GetCellContentsMode: Excel.GetCellContentsMode.TypedValues CellValue=> Heading
Excel.CloseExcel.Close Instance: Book
```

## Choose a workbook and range

- To open Report.xlsx, set `launch_excel_mode` to `stored_document` and supply `path`. Set `read_only` for inspection. Supply protection passwords only through variables. For an open workbook, use `excel.attach` with `document_name` and bind its `instance`.
- Use one-based row and column numbers or column letters. For example, column 27 is AA. A named cell takes a defined name. Range variants take separate starting and ending coordinates.
- For `excel.read_from_excel`, use `read_mode` to choose a single cell, range, selection, used area or defined name. Bind `cell_value` for a scalar and `range_value` for a DataTable when offered. Use `first_line_is_header` for column names. Choose `get_cell_contents_mode` to distinguish typed values from plain or formatted text. Use `excel.read_cell_formula` for the formula itself.
- Use separate source and target instance references when copying worksheets. A workbook variable identifies a document. Two workbook variables can share the same Excel process. If copying fails between separate Excel processes, open both workbooks in the same Excel application and use `excel.attach` for each document. Check the destination sheet list after copying. Close each workbook after its final use. To keep a new workbook, use `excel.save_excel` with `save_mode` set to `save_as` and a destination in `document_path`. The default format follows the extension.

## Specify worksheet coordinates

Supply one column and one row per endpoint. Use letters from A to XFD or a one-based column index from 1 to 16384. Rows run from 1 to 1048576. Numeric text such as `"01"` is also accepted. Column letters are case-insensitive. A dollar sign can qualify the column alone, as in `"$A"`.

For A2, pass `"column": "A", "row": 2`. The serializer rejects a full address in a column field. Power Automate can combine `A1` with row 2 to target A12, or write across an entire row when the column is a space. Validate dynamic inputs before writing. Use a named-cell variant for defined names and separate start and end fields for ranges.

## Interpret worksheet values

When writing at a specified cell, a list fills a column downwards. A DataRow fills one row. A DataTable writes its data rows without inserting the column names. Write headers separately if needed. Empty fields keep their positions. With General formatting, numeric text such as `001` can become the number 1.

A value starting with `=` can create a formula. Prefix it with an apostrophe to write text such as `'=1+2`. Check the result separately from the localized display of the formula.

Use `plain_text` when you need the displayed cell text. A percentage can read as `25%`, and a date can read as a row of number signs if the column is too narrow. Widen the column or request `typed_values` for the underlying number or date. The numeric value of that percentage is `0.25`. A formula error can appear as an error number in a typed result and as `#DIV/0!` in displayed text.

The first free row and column can reflect formatting beyond the last data value. For a sheet with only a format in AZ10 beyond the data, the next column and row can be 53 and 11. To find gaps inside the data, use `excel.get_empty_cell_from_excel` with a bounded range.

Use six hexadecimal digits without a leading `#` for `color_hex_value`. For example, set `color_mode` to `hex_value` and pass `00FF00` for green.

## Append and sort rows

Copy the source cells before `excel.append_cells`. Choose a starting column or set `has_headers` and supply a header name. The action appends the copied cells below existing data.

For `excel.sort_cells_from_excel`, pass a DataTable variable as `sort_parameters`. Use two columns for the column identifier and the direction. For example, a row containing `A` and `Desc` sorts column A in descending order. Use `Asc` for ascending order. Full words such as `Descending` cause a runtime error. Set `first_row_is_header` to keep the first row out of the sort.

## Troubleshooting

If a field is inactive, describe the action with its mode first. For example, writing to the active cell omits row and column. Macro execution depends on Office policy. The serializer cannot authorize a workbook or check macro availability.

See [Excel actions in Microsoft Learn](https://learn.microsoft.com/en-us/power-automate/desktop-flows/actions-reference/excel) for application errors and format restrictions.
