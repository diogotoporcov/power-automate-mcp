# Binary data in Run .NET script

[Run .NET script guide](../dotnet-script.md) · [Reference folders](assemblies.md)

Use [BinaryObject](https://learn.microsoft.com/en-us/dotnet/api/microsoft.powerplatform.powerautomate.desktop.actions.sdk.types.binaryobject?view=pad-actions-sdk-latest) to pass binary data between .NET and Power Automate. The SDK type `Microsoft.PowerPlatform.PowerAutomate.Desktop.Actions.SDK.Types.BinaryObject` exposes the bytes through its read-only `Data` property.

To use **Convert binary data to file**, wrap the byte array in a BinaryObject and return it through a **Dynamic** output parameter.

| If you have                         | Use                                                                       |
| ----------------------------------- | ------------------------------------------------------------------------- |
| An SDK reference and a byte array   | [The BinaryObject constructor](#create-a-binary-value-with-the-sdk)       |
| No input object or reference folder | [Runtime type resolution](#create-a-binary-value-without-supplying-a-dll) |
| An existing binary value            | [The input object's type](#rebuild-an-existing-binary-value)              |

Choose the C# or VB.NET body that matches **Language**. Bind `outputBinary` as Dynamic Out to `Payload`. In **Convert binary data to file**, set the binary input to `%Payload%` and choose a new writable file path. The first two recipes write the 11 UTF-8 bytes of `Hello World` without a BOM or newline.

## Create a binary value with the SDK

Prefer this when you can supply a compatible SDK assembly. Put `Microsoft.PowerPlatform.PowerAutomate.Desktop.Actions.SDK.dll` directly in a [dedicated folder](assemblies.md#locate-the-sdk-and-netstandard-facade), select that folder in **References to be loaded** and enter `Microsoft.PowerPlatform.PowerAutomate.Desktop.Actions.SDK.Types` in **.NET script imports**. No input parameter is needed.

**C#**

```csharp
byte[] bytes = System.Text.Encoding.UTF8.GetBytes("Hello World");
outputBinary = new BinaryObject(bytes);
```

**VB.NET**

```vb
Dim bytes As Byte() = System.Text.Encoding.UTF8.GetBytes("Hello World")
outputBinary = New BinaryObject(bytes)
```

For MCP authoring, set `SdkFolder` in the flow to the folder above and pass this request to `desktop_action_serialize`.

```json
{
  "actions": {
    "action": "scripting.run_dot_net_script",
    "parameters": {
      "imports": "Microsoft.PowerPlatform.PowerAutomate.Desktop.Actions.SDK.Types",
      "reference_root_path": { "var": "SdkFolder" },
      "script": "byte[] bytes = System.Text.Encoding.UTF8.GetBytes(\"Hello World\");\noutputBinary = new BinaryObject(bytes);",
      "script_parameters": {
        "kind": "dotnet_parameters",
        "items": [
          { "name": "outputBinary", "type": "dynamic", "direction": "out", "output": "Payload" }
        ]
      }
    }
  }
}
```

The constructor accepts a byte array. If you use the fully qualified class name, omit the import and keep the [SDK assembly reference](assemblies.md#find-the-sdk).

## Create a binary value without supplying a DLL

Leave both imports and the reference folder empty. This version needs no input object. The flow runtime must resolve the fixed SDK type name through [Type.GetType](https://learn.microsoft.com/en-us/dotnet/api/system.type.gettype?view=netframework-4.8). The script then calls [ConstructorInfo.Invoke](https://learn.microsoft.com/en-us/dotnet/api/system.reflection.constructorinfo.invoke?view=netframework-4.8) for the byte-array constructor. The compiler cannot check this SDK dependency in advance.

**C#**

```csharp
var kind = System.Type.GetType("Microsoft.PowerPlatform.PowerAutomate.Desktop.Actions.SDK.Types.BinaryObject, Microsoft.PowerPlatform.PowerAutomate.Desktop.Actions.SDK", true);
byte[] bytes = System.Text.Encoding.UTF8.GetBytes("Hello World");
outputBinary = kind.GetConstructor(new System.Type[]{typeof(byte[])}).Invoke(new object[]{bytes});
```

**VB.NET**

```vb
Dim kind As System.Type = System.Type.GetType("Microsoft.PowerPlatform.PowerAutomate.Desktop.Actions.SDK.Types.BinaryObject, Microsoft.PowerPlatform.PowerAutomate.Desktop.Actions.SDK", True)
Dim bytes As Byte() = System.Text.Encoding.UTF8.GetBytes("Hello World")
outputBinary = kind.GetConstructor(New System.Type(){GetType(Byte())}).Invoke(New Object(){bytes})
```

If the runtime can't resolve the SDK type or its byte-array constructor, use the [explicit reference](#create-a-binary-value-with-the-sdk).

## Rebuild an existing binary value

Use **Convert file to binary data** on a sample file and store its result in `Payload`. Leave imports and references empty. [Activator.CreateInstance](https://learn.microsoft.com/en-us/dotnet/api/system.activator.createinstance?view=netframework-4.8) uses the input wrapper’s runtime type. Both bindings can use the same flow variable.

| Parameter      | Type    | Direction | Input value | Output variable |
| -------------- | ------- | --------- | ----------- | --------------- |
| `inputBinary`  | Dynamic | In        | `%Payload%` | —               |
| `outputBinary` | Dynamic | Out       | —           | `Payload`       |

**C#**

```csharp
byte[] bytes = inputBinary.Data;
outputBinary = System.Activator.CreateInstance(inputBinary.GetType(), new object[] { bytes });
```

**VB.NET**

```vb
Dim bytes As Byte() = inputBinary.Data
outputBinary = System.Activator.CreateInstance(inputBinary.GetType(), New Object() { bytes })
```

Write to a different file. The output contains the same bytes as the input. For an image transformation, pass the encoded result in place of `bytes`.

For a single Dynamic In-Out parameter, assign the reconstructed wrapper back to the input parameter. Return a wrapper even for a zero-length array. A binary value can contain embedded zero bytes, UTF-8 text or encoded image data.
