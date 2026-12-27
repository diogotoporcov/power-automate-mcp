# Run .NET script in a classic desktop flow

Use **Run .NET script** to process flow variables in C# or VB.NET and return results to Power Automate for desktop. This guide covers classic flows with Power Fx turned off. The action supports [C# 5 and VB.NET 11](https://learn.microsoft.com/en-us/power-automate/desktop-flows/actions-reference/scripting#rundotnetscript).

1. In the flow designer, select **Scripting > Run .NET script** and choose **Language**.
2. Add inputs and outputs under **Script parameters**. Use the parameter names in your code.
3. Enter a method body in **.NET code to run**. Leave **.NET script imports** and **References to be loaded** empty for the two starter examples.

To generate the action with MCP, search for `C#` or `VB.NET` with `desktop_action_search`. Describe `scripting.run_dot_net_script` with `desktop_action_describe`, then pass a request below to [desktop_action_serialize](serialization.md). Both languages use the Robin signature `Scripting.RunDotNetScript`. You can generate the action in headless mode. Power Automate for desktop compiles and runs it.

## Choose a task

- [Bind typed parameters and predict Dynamic conversions](dotnet/data-types.md)
- [Work with a data table](dotnet/data-tables.md#datatable) or [pass a single row](dotnet/data-tables.md#datarow)
- [Create binary values with or without an SDK reference](dotnet/binary-data.md)
- [Preserve named fields across scripts and JSON actions](dotnet/custom-objects.md)
- [Return a file](dotnet/files-and-folders.md#fileobject) or [use a folder in a native action](dotnet/files-and-folders.md#folderobject)
- [Choose DLLs and understand assembly resolution](dotnet/assemblies.md)
- [Diagnose serialization, compilation and runtime failures](dotnet/troubleshooting.md)

## C# with separate input and output names

```json
{
  "actions": {
    "action": "scripting.run_dot_net_script",
    "parameters": {
      "description": "Calculate the next count",
      "script": "nextCount = count + 1;",
      "script_parameters": {
        "kind": "dotnet_parameters",
        "items": [
          { "name": "count", "type": "integer", "direction": "in", "input": 7 },
          { "name": "nextCount", "type": "integer", "direction": "out", "output": "Result" }
        ]
      }
    }
  }
}
```

The default language is `csharp`. The script sees `count` and `nextCount`. The flow receives `Result` with value 8. Omit `script_parameters` for code without parameters. For records and tables, see the complete [Dynamic Out](dotnet/custom-objects.md#serialize-the-same-action) and [Datatable In-Out](dotnet/data-tables.md#fill-an-empty-table-with-in-out) requests.

## VB.NET with In-Out

```json
{
  "actions": {
    "action": "scripting.run_dot_net_script",
    "parameters": {
      "language": "vb_net",
      "script": "amount += 2",
      "script_parameters": {
        "kind": "dotnet_parameters",
        "items": [
          { "name": "amount", "type": "integer", "direction": "in_out", "input": 7, "output": "Result" }
        ]
      }
    }
  }
}
```

This returns 9. To update an existing variable, supply `"input": { "var": "Result" }` and `"output": "Result"`. The serializer reads all inputs before recording any outputs. Each row expands into ordered name, type and direction arguments. Output bindings follow the last row. Leave the action's ordinary `outputs` map empty.

## Source and references

Use [one namespace per line](dotnet/assemblies.md#compiler-references) in `imports`. C# 5 and VB.NET 11 don't support language-level string interpolation. Power Automate can substitute flow variables before compilation.

The script, imports and reference root accept three forms. Choose the form according to what the flow variable contains.

| Input for `script`                                 | Robin operand     | Meaning                                       |
| -------------------------------------------------- | ----------------- | --------------------------------------------- |
| `"%Code%"`                                         | `$'''%%Code%%'''` | Literal percent signs and text                |
| `{"var":"Code"}`                                   | `Code`            | Read the entire source from the flow variable |
| `{"kind":"interpolated","parts":[{"var":"Code"}]}` | `$'''%Code%'''`   | Substitute the variable into a string         |

Use a direct reference for a complete multiline script. For partial substitution, combine literals and references, as in `{"kind":"interpolated","parts":[{"var":"Root"},"\\DLL folder"]}`. Use trusted sources for code and DLLs. Pass data through typed parameters to keep it out of executable text.

- Escape quotes, backslashes and line breaks as JSON. Enter a single percent sign for modulo. The designer displays doubled percent signs for literal percentages.
- Keep each text literal within 32,768 characters. Script source preserves spaces, tabs, blank lines, LF and CRLF. Only script source accepts tabs.
- MCP normalizes literal import separators to CRLF. Use CRLF inside variables that contain multiple namespaces.

## Description and action note

This example reads the source and namespaces from two flow variables. Set `Code` to `answer = Regex.IsMatch("A2", @"\d") ? 41 : 0;` and `Namespaces` to `System.Text.RegularExpressions`.

```json
{
  "actions": {
    "action": "scripting.run_dot_net_script",
    "parameters": {
      "script": { "var": "Code" },
      "imports": { "var": "Namespaces" },
      "description": "Check the sample ID",
      "script_parameters": {
        "kind": "dotnet_parameters",
        "items": [{ "name": "answer", "type": "integer", "direction": "out", "output": "Result" }]
      }
    },
    "metadata": { "note": "Uses the team's sample IDs.\nExamples in C:\\Samples" }
  }
}
```

This C# example returns `41` in `Result`. **Script description** maps to `parameters.description` (`@@CustomSummary`). **Action note** maps to `metadata.note` (`@@CustomNote`). The summary precedes the note. Both are literal text. A token such as `%Part%` stays visible. Quotes, apostrophes, Windows paths, Unicode and line breaks are supported. Empty values omit the corresponding directive. The designer preserves a spaces-only summary and omits a whitespace-only note. Notes are limited to 1,024 characters. The action accepts no other occurrence properties.
