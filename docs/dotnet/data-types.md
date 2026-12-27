# Bind values in Run .NET script

[Run .NET script guide](../dotnet-script.md) · [Inspect a received value](troubleshooting.md#identify-a-value-after-a-handoff)

Choose a typed parameter when your script requires a specific CLR type. Use **Dynamic** for SDK objects and individual data rows. Power Automate can convert values between actions, even when the value in the variables pane looks the same.

## Parameter types

Use these bindings with C# or VB.NET. Binding a value requires no additional imports or DLLs. If your code names an SDK class, add the [assembly reference](assemblies.md#compiler-references).

| MCP type ID | Robin type | CLR input type                                                                                                                                    |
| ----------- | ---------- | ------------------------------------------------------------------------------------------------------------------------------------------------- |
| `string`    | String     | [`System.String`](https://learn.microsoft.com/en-us/dotnet/api/system.string?view=netframework-4.8)                                               |
| `boolean`   | Bool       | [`System.Boolean`](https://learn.microsoft.com/en-us/dotnet/api/system.boolean?view=netframework-4.8)                                             |
| `datatable` | Datatable  | [`System.Data.DataTable`](https://learn.microsoft.com/en-us/dotnet/api/system.data.datatable?view=netframework-4.8)                               |
| `datetime`  | Datetime   | [`System.DateTime`](https://learn.microsoft.com/en-us/dotnet/api/system.datetime?view=netframework-4.8)                                           |
| `decimal`   | Decimal    | [`System.Decimal`](https://learn.microsoft.com/en-us/dotnet/api/system.decimal?view=netframework-4.8)                                             |
| `double`    | Double     | [`System.Double`](https://learn.microsoft.com/en-us/dotnet/api/system.double?view=netframework-4.8)                                               |
| `dynamic`   | Dynamic    | Depends on the value                                                                                                                              |
| `integer`   | Int        | [`System.Int32`](https://learn.microsoft.com/en-us/dotnet/api/system.int32?view=netframework-4.8)                                                 |
| `list`      | List       | [`System.Collections.Generic.List<object>`](https://learn.microsoft.com/en-us/dotnet/api/system.collections.generic.list-1?view=netframework-4.8) |
| `long`      | Long       | [`System.Int64`](https://learn.microsoft.com/en-us/dotnet/api/system.int64?view=netframework-4.8)                                                 |

Start each parameter name with an ASCII letter. Use only ASCII letters, digits and underscores. Choose names that are valid in the script language and unique regardless of case. For values outside the [scalar limits](../serialization.md#failures-and-limits), pass a variable.

## Bindings for MCP authors

The parameter name belongs to the script. The output is a PAD variable name without percent signs. In the designer, the input value can be a literal or a flow expression such as `%Total%`. In a serialization request, use `{"var":"Total"}` for that reference.

| Designer | Direction ID | Required row fields beyond `name`, `type` and `direction` |
| -------- | ------------ | --------------------------------------------------------- |
| In       | `in`         | `input`                                                   |
| Out      | `out`        | `output`                                                  |
| In-Out   | `in_out`     | `input` and `output`                                      |

Set `script_parameters.kind` to `dotnet_parameters`. Keep the rows in `items` in the desired order. An input and an output can point to the same PAD variable. Use distinct destinations when several outputs must survive. Every input must exist before the action, even if an earlier row names that variable as an output. Use the [complete requests](../dotnet-script.md) as templates.

## What reaches the next script

Compare a typed Integer input (`System.Int32`) with an Integer output passed through PAD to a Dynamic input (`System.Decimal`). The preview can look identical in both cases.

| First script or flow value                         | Value received by Dynamic                                                                                      |
| -------------------------------------------------- | -------------------------------------------------------------------------------------------------------------- |
| Int32, Int64, Double and Decimal outputs           | `System.Decimal` in all four cases. Use a typed input when the receiving API requires a specific numeric type. |
| String, Boolean and DateTime inside a list         | Each item keeps its CLR type.                                                                                  |
| `List<int>`, `int[]` or Newtonsoft.Json `JArray`   | `List<object>`. Access items by index.                                                                         |
| [DataTable or DataRow](data-tables.md)             | Both retain their CLR types. Access [row fields](data-tables.md#datarow) by name or index.                     |
| [BinaryObject](binary-data.md)                     | Read the bytes from `Data`.                                                                                    |
| [CustomObject](custom-objects.md)                  | Access properties by name. A `JObject` can arrive as nested lists.                                             |
| [FileObject or FolderObject](files-and-folders.md) | The same SDK types as those returned by native file and folder actions.                                        |

## Handle empty and missing values

Assign each output before the script ends. Returning null through Dynamic or leaving a String output unassigned can cause the action to fail.

| Value                 | How to use it                                                                                                                                                |
| --------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Null property         | Keep the enclosing [custom object](custom-objects.md) non-null. A property can contain JSON null.                                                            |
| `System.DBNull.Value` | Represent a missing [table cell](data-tables.md#create-and-return-a-data-table).                                                                             |
| Empty string          | Return present but empty text. For Integer inputs, supply a number or a numeric string such as `"23"`. Empty and nonnumeric strings fail integer conversion. |

## Check a result

Check the value in the next PAD action and the [type in the receiving script](troubleshooting.md#identify-a-value-after-a-handoff). Matching values and types don't establish that two variables share a mutable instance. Return edits explicitly and use a separate copy when the source must stay unchanged.
