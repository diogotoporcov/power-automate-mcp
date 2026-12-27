# Troubleshoot Run .NET script

[Run .NET script guide](../dotnet-script.md) · [Assembly resolution](assemblies.md)

Start with the message from the failing action. A compilation error can appear when you run the flow, before any script statement executes.

## Generate the action

| Symptom                             | Likely cause                                          | Resolution                                                                                                                        |
| ----------------------------------- | ----------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------- |
| Serialization rejects a parameter   | Duplicate name, invalid type ID or incomplete binding | Follow the diagnostic pointer. Check the [direction fields](data-types.md#bindings-for-mcp-authors) in `script_parameters.items`. |
| The designer shows literal `%Code%` | The request contains plain text                       | Use `{"var":"Code"}` for the whole script or [interpolated text](../dotnet-script.md#source-and-references) to combine values.    |

## Compile the script

| Symptom                                    | Likely cause                                                     | Resolution                                                                                                  |
| ------------------------------------------ | ---------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------- |
| Syntax errors on modern code               | Unsupported language feature or a full program in the code field | Enter a method body compatible with C# 5 or VB.NET 11.                                                      |
| VB reports an existing import              | Duplicate or implicit namespace                                  | Remove the [implicit imports](assemblies.md#compiler-references). Separate additional namespaces with CRLF. |
| Type or namespace missing                  | Missing import or compiler reference                             | Try the fully qualified name. If it fails, put the defining DLL in the reference root.                      |
| Object requires a reference to netstandard | The SDK member needs a Framework facade                          | Add the [matching netstandard.dll](assemblies.md#find-the-framework-facade) to the root.                    |
| Metadata file cannot be opened             | A DLL is invalid or incompatible                                 | Inspect [every DLL in the folder](assemblies.md#prepare-the-root), including unused files.                  |

## Load assemblies and run the script

| Symptom                          | Likely cause                                      | Resolution                                                                                                                   |
| -------------------------------- | ------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------- |
| Could not load file or assembly  | Missing transitive dependency or version conflict | Identify the named dependency, check its target framework and place the compatible implementation in the root.               |
| A replacement DLL has no effect  | The runtime selected another copy                 | [Check the loaded version and location](#identify-the-implementation-in-use). Repeat with a dedicated root in a new run.     |
| The action fails when it returns | A script path leaves an output unassigned or null | Assign every output before the script ends. Check [empty and missing values](data-types.md#handle-empty-and-missing-values). |

## Use the output in another action

| Symptom                                | Likely cause                                  | Resolution                                                                                                       |
| -------------------------------------- | --------------------------------------------- | ---------------------------------------------------------------------------------------------------------------- |
| A file action rejects the bytes        | The script returned a raw array               | Return a [BinaryObject](binary-data.md) through Dynamic Out.                                                     |
| A property or index is unavailable     | Dynamic converted the value                   | [Check its CLR type](#identify-a-value-after-a-handoff). Use [CustomObject](custom-objects.md) for named fields. |
| The table still contains the old value | The script updated an input or a separate row | Bind the [whole table](data-tables.md#datatable) as In-Out to the intended destination.                          |

## Identify the implementation in use

Choose C# and leave imports empty. Set **References to be loaded** to the [folder containing the Actions SDK DLL](assemblies.md#locate-the-sdk-and-netstandard-facade). Bind `details` as String Out to `LibraryInfo`. No input is required.

```csharp
var assembly = typeof(Microsoft.PowerPlatform.PowerAutomate.Desktop.Actions.SDK.Types.BinaryObject).Assembly;
var file = System.Diagnostics.FileVersionInfo.GetVersionInfo(assembly.Location);
details = assembly.FullName + " | " + file.FileVersion + " | " + assembly.Location;
```

Expect the assembly identity, file version and absolute path of the loaded SDK. Compare the path with the supplied folder. For another file-backed assembly, substitute a public type that the compiler can resolve. Keep diagnostic paths private.

## Identify a value after a handoff

After the [customer example](custom-objects.md#return-a-record-with-nested-values), add a second C# action with imports and references empty. Supply a non-null input.

| Parameter  | Type    | Direction | Input value  | Output variable |
| ---------- | ------- | --------- | ------------ | --------------- |
| `incoming` | Dynamic | In        | `%Customer%` | —               |
| `typeName` | String  | Out       | —            | `ValueTypeName` |

```csharp
object value = incoming;
typeName = value.GetType().FullName;
```

Expect `ValueTypeName` to contain `Microsoft.PowerPlatform.PowerAutomate.Desktop.Actions.SDK.Types.CustomObject`. Repeat with a numeric output to see whether it arrived as `System.Decimal`. A variable preview can show the right value even after a type conversion.
