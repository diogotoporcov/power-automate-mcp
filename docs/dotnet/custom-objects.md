# Custom objects and JSON in Run .NET script

[Run .NET script guide](../dotnet-script.md) · [Type conversions](data-types.md)

Use the SDK’s `CustomObject` for records that PAD actions read by name.

## Return a record with nested values

Choose C#. In **.NET script imports**, enter `Microsoft.PowerPlatform.PowerAutomate.Desktop.Actions.SDK.Types`. Set **References to be loaded** to a [prepared folder](assemblies.md#locate-the-sdk-and-netstandard-facade) containing the SDK DLL and the .NET Framework `netstandard.dll` facade. Bind `outputRecord` as Dynamic Out to `Record`. No input is required.

```csharp
var item = new CustomObject();
item.AddOrUpdateProperty("Name", "Sample text");
item.AddOrUpdateProperty("Count", 29);
item.AddOrUpdateProperty("Active", true);
item.AddOrUpdateProperty("Count", 30);
var details = new CustomObject();
details.AddOrUpdateProperty("Label", "Item A");
item.AddOrUpdateProperty("Details", details);
item.AddOrUpdateProperty("Values", new System.Collections.Generic.List<object>{1, 2, 3});
item.AddOrUpdateProperty("Missing", null);
outputRecord = item;
```

### Serialize the same action

Set the flow variable `SdkFolder` to that folder. This `desktop_action_serialize` request uses the same script and output binding.

```json
{
  "actions": {
    "action": "scripting.run_dot_net_script",
    "parameters": {
      "language": "csharp",
      "imports": "Microsoft.PowerPlatform.PowerAutomate.Desktop.Actions.SDK.Types",
      "reference_root_path": {
        "var": "SdkFolder"
      },
      "script": "var item = new CustomObject();\nitem.AddOrUpdateProperty(\"Name\", \"Sample text\");\nitem.AddOrUpdateProperty(\"Count\", 29);\nitem.AddOrUpdateProperty(\"Active\", true);\nitem.AddOrUpdateProperty(\"Count\", 30);\nvar details = new CustomObject();\ndetails.AddOrUpdateProperty(\"Label\", \"Item A\");\nitem.AddOrUpdateProperty(\"Details\", details);\nitem.AddOrUpdateProperty(\"Values\", new System.Collections.Generic.List<object>{1, 2, 3});\nitem.AddOrUpdateProperty(\"Missing\", null);\noutputRecord = item;",
      "script_parameters": {
        "kind": "dotnet_parameters",
        "items": [
          {
            "name": "outputRecord",
            "type": "dynamic",
            "direction": "out",
            "output": "Record"
          }
        ]
      }
    }
  }
}
```

### Check the result in PAD

Use **Set variable** to read these expressions in a classic flow.

| Expression                     | Expected value |
| ------------------------------ | -------------- |
| `%Record['Name']%`             | Sample text    |
| `%Record['Count']%`            | 30             |
| `%Record['Active']%`           | True           |
| `%Record['Details']['Label']%` | Item A         |
| `%Record['Values'][1]%`        | 2              |

Use **Convert custom object to JSON** on `%Record%`, then pass the text to **Convert JSON to custom object**. The resulting record retains the nested keys, boolean and null field. JSON conversion can change numeric formatting (`30` to `30.0`) and represent dates as ISO strings.

## Receive and update a record

Use **Convert JSON to custom object** to turn `{"Name":"Sample text"}` into `Record`. Select **C#** and use the [same imports and reference folder](#return-a-record-with-nested-values) as in the first example.

| Parameter      | Type    | Direction | Input value | Output variable |
| -------------- | ------- | --------- | ----------- | --------------- |
| `inputRecord`  | Dynamic | In        | `%Record%`  | —               |
| `outputRecord` | Dynamic | Out       | —           | `UpdatedRecord` |

```csharp
var item = (CustomObject)inputRecord;
item.AddOrUpdateProperty("Active", true);
outputRecord = item;
```

Read `%UpdatedRecord['Active']%` in Power Automate. The value is `True`. Use this pattern with a writable record. Check `ReadOnly` before editing a record from another source.

The [CustomObject API](https://learn.microsoft.com/en-us/dotnet/api/microsoft.powerplatform.powerautomate.desktop.actions.sdk.types.customobject?view=pad-actions-sdk-latest) provides a parameterless constructor. Use `HasProperty` before `GetProperty` to distinguish a missing key from a null value. `Properties` exposes an ordered dictionary. Updating a key keeps its position.

## Choose the representation

| Representation                                                                                                                          | When to use it                                                                                                                                                |
| --------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `CustomObject`                                                                                                                          | Use Dynamic to exchange named properties with PAD. Keys can include spaces and Unicode. For a list of records, select the item before accessing the property. |
| Newtonsoft.Json `JObject` or `JArray`                                                                                                   | Keep these inside a script that uses Newtonsoft.Json. Dynamic can convert a JObject to nested lists and a JArray to `List<object>`.                           |
| [`Dictionary<string, int>`](https://learn.microsoft.com/en-us/dotnet/api/system.collections.generic.dictionary-2?view=netframework-4.8) | Use a dictionary for key lookups between .NET scripts. Check that the receiving script gets the expected dictionary type.                                     |
| JSON text                                                                                                                               | Use String In and String Out when the next step needs a JSON document. Preserve the original text if formatting matters.                                      |

`CustomObject.ToString()` can produce JSON. Use **Convert custom object to JSON** when a flow action owns the conversion.
