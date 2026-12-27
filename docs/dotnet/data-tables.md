# Data tables and data rows

[Run .NET script guide](../dotnet-script.md) · [Native table actions](../serialization.md#data-tables)

Use [DataTable](#datatable) to work with a table and [DataRow](#datarow) to pass a single record. For the examples on this page, select **C#** and leave **.NET script imports** and **References to be loaded** empty.

## DataTable

Power Automate for desktop uses the standard .NET [System.Data.DataTable](https://learn.microsoft.com/en-us/dotnet/api/system.data.datatable?view=netframework-4.8) type for tabular data. Use the **Datatable** parameter type. The action references `System.Data` automatically.

| Direction | Purpose                                          |
| --------- | ------------------------------------------------ |
| In        | Receive a table from the flow.                   |
| Out       | Return a new table or a copy.                    |
| In-Out    | Receive a table and return its updated contents. |

### Receive an existing table

Use **Create new data table** to make `Existing` with one column named `Name` and one row containing `before`. Choose separate destinations when the flow needs both the original and the edited result.

| Parameter  | Type      | Direction | Input value  | Output variable |
| ---------- | --------- | --------- | ------------ | --------------- |
| `original` | Datatable | In        | `%Existing%` | —               |
| `copy`     | Datatable | Out       | —            | `Independent`   |

```csharp
copy = original.Copy();
copy.Rows[0][0] = "copy";
```

Read `%Existing[0][0]%` and `%Independent[0][0]%` in PAD. Expect `before` and `copy` respectively. An In binding supplies the table to the script. Use Out or In-Out to send edits back to the flow.

### Fill an empty table with In-Out

Create `Empty` with **Create new data table** and no columns or rows. Set `empty` to Datatable **In-Out**, input `%Empty%` and output `Populated`. This body expects a table without a schema.

```csharp
empty.Columns.Add("Label");
empty.Rows.Add("filled");
```

For `desktop_action_serialize`, supply the existing flow variable as a reference. The destination belongs to the parameter row.

```json
{
  "actions": {
    "action": "scripting.run_dot_net_script",
    "parameters": {
      "language": "csharp",
      "script": "empty.Columns.Add(\"Label\");\nempty.Rows.Add(\"filled\");",
      "script_parameters": {
        "kind": "dotnet_parameters",
        "items": [
          {
            "name": "empty",
            "type": "datatable",
            "direction": "in_out",
            "input": {
              "var": "Empty"
            },
            "output": "Populated"
          }
        ]
      }
    }
  }
}
```

Expect `%Populated[0][0]%` to read `filled`. The separate destination leaves `Empty` unchanged. To replace the flow variable, set `output` to `Empty`. This replaces the flow value without requiring a shared CLR instance.

### Create and return a data table

This example has no inputs. The second output captures the schema and cell checks inside the script so that you can compare them with the native result.

| Parameter     | Type      | Direction | Output variable |
| ------------- | --------- | --------- | --------------- |
| `outputTable` | Datatable | Out       | `People`        |
| `schema`      | String    | Out       | `Check`         |

```csharp
var table = new System.Data.DataTable();
table.Columns.Add("Name", typeof(string));
table.Columns.Add("Age", typeof(int));
table.Rows.Add("Sam", 30);
table.Rows.Add("Alice", 12);
table.Rows.Add("", System.DBNull.Value);
schema = table.Columns["Age"].DataType.Name + "|" +
    table.Columns["Age"].Ordinal + "|" +
    table.Rows[2].IsNull(1) + "|" + table.Rows[2].IsNull(0);
outputTable = table;
```

Expect `Check` to contain `Int32|1|True|False`. The second column has ordinal 1 and type `Int32` inside the script. The last row contains a missing age ([DBNull](https://learn.microsoft.com/en-us/dotnet/api/system.dbnull?view=netframework-4.8)) and a present, empty name.

Run **Sort data table** on `%People%` by column name `Age` in ascending order. The missing age sorts first. Verify `%People[1][0]%` returns `Alice`. Check column types again if a later conversion depends on them.

## DataRow

A [System.Data.DataRow](https://learn.microsoft.com/en-us/dotnet/api/system.data.datarow?view=netframework-4.8) represents one record in a table. **Run .NET script** has no separate DataRow parameter type. Use **Dynamic** to receive, return or update a row.

For these examples, create a table called `Customers` with one column, `CustomerId`, and one row containing the text `C01`. Select **C#** and leave imports and references empty.

### Receive a data row

Use **Set variable** to assign `%Customers[0]%` to `NativeRow`. Add **Run .NET script** with these parameters.

| Parameter    | Type    | Direction | Input value   | Output variable |
| ------------ | ------- | --------- | ------------- | --------------- |
| `inputRow`   | Dynamic | In        | `%NativeRow%` | —               |
| `customerId` | String  | Out       | —             | `IdText`        |

```csharp
customerId = inputRow["CustomerId"].ToString();
```

`IdText` contains `C01`. Editing the row through an In parameter leaves `NativeRow` and `Customers` unchanged. Use In-Out to return changes.

### Return a data row

Pass a nonempty table to the script and return the first row.

| Parameter    | Type      | Direction | Input value   | Output variable |
| ------------ | --------- | --------- | ------------- | --------------- |
| `inputTable` | Datatable | In        | `%Customers%` | —               |
| `outputRow`  | Dynamic   | Out       | —             | `Row`           |

```csharp
outputRow = inputTable.Rows[0];
```

To pass the result to another script, use `%Row%` as the Dynamic input in [Receive a data row](#receive-a-data-row). The second script reads the same customer ID.

### Access a data row in Power Automate

Use either expression in **Set variable** to retrieve `C01` from `Row`.

| Expression            | Access                           |
| --------------------- | -------------------------------- |
| `%Row[0]%`            | First column by zero-based index |
| `%Row['CustomerId']%` | Column by name                   |

For more expressions, see [Variable data types](https://learn.microsoft.com/en-us/power-automate/desktop-flows/variable-data-types#datarow).

### Return an updated row

Set `currentRow` to **Dynamic**, direction **In-Out**, input `%Row%` and output `UpdatedRow`.

```csharp
currentRow["CustomerId"] = "C03";
```

Read `%UpdatedRow['CustomerId']%` for `C03`. With this separate destination, `%Row[0]%` and `%Customers[0][0]%` still contain `C01`.

To replace the row variable, use its name as the output. Returning a row to the same variable doesn't update its source table. To change the table, return the entire [DataTable](#datatable) through In-Out or use a native table action.
