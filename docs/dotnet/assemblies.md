# Resolve assemblies in Run .NET script

[Run .NET script guide](../dotnet-script.md) · [Troubleshoot a missing type or DLL](troubleshooting.md#compile-the-script)

Use **.NET script imports** to resolve short type names. Use **References to be loaded** to specify the [folder that contains DLLs](https://learn.microsoft.com/en-us/power-automate/desktop-flows/actions-reference/scripting#rundotnetscript) for the compiler.

| Stage              | What to configure                                                                                                |
| ------------------ | ---------------------------------------------------------------------------------------------------------------- |
| Resolve a name     | Enter one namespace per line or use the fully qualified type name. Several assemblies can share a namespace.     |
| Compile the script | Supply the assembly that defines each type the script names, unless the compiler already references it.          |
| Run the script     | Make compatible dependencies available to the .NET runtime. The runtime can reuse an assembly it already loaded. |

## Compiler references

Use this table to configure common types in classic flows that run on .NET Framework. **Automatic** means you can use the fully qualified type without a reference folder. For **Explicit reference**, include the defining DLL in the folder for each action that uses the type. A library already loaded by Power Automate or another action may still need a compiler reference.

| Assembly or group                                                                                       | C#                 | VB.NET             |
| ------------------------------------------------------------------------------------------------------- | ------------------ | ------------------ |
| `mscorlib` fundamentals, `System` (`Uri`), `System.Core` (`Enumerable`), `System.Data` (`DataTable`)    | Automatic          | Automatic          |
| `Microsoft.CSharp` (`RuntimeBinder.Binder`)                                                             | Automatic          | Explicit reference |
| `Microsoft.VisualBasic` (`Constants`)                                                                   | Explicit reference | Automatic          |
| `System.Xml`, `System.Xml.Linq`, `System.Drawing`, `System.Net.Http`                                    | Explicit reference | Explicit reference |
| `System.IO.Compression`, `System.Runtime.Serialization`, `System.Numerics`, `WindowsBase`, `System.Web` | Explicit reference | Explicit reference |
| Actions SDK (`BinaryObject`), `Newtonsoft.Json` (`JObject`)                                             | Explicit reference | Explicit reference |

### Set imports

In VB.NET, omit `System`, `System.Data`, `System.Linq` and `System.IO` when the compiler imports them implicitly. A duplicate import can prevent compilation. If in doubt, start with fully qualified names and leave imports empty.

MCP converts line breaks between literal namespaces to CRLF. When a variable supplies multiple namespaces, use CRLF in the variable itself.

## Prepare the root

1. Create a dedicated folder that the account running the flow can read.
2. Place the implementation DLLs and all required transitive dependencies directly in that folder. The compiler can miss a type in a subfolder, and the runtime can fail to load a dependency stored there.
3. Remove unrelated DLLs from the reference set. The compiler can read metadata from every DLL in the root, including unused files. An invalid DLL can block compilation even if the runtime never loads it.
4. Select the folder in **References to be loaded** on each action that needs it. Keep one compatible version of each library in the folder.

In MCP, `reference_root_path` maps to the Robin argument `ReferenceRootPath`. Supply a literal path, a direct reference such as `{"var":"SdkFolder"}` or interpolated text such as `{"kind":"interpolated","parts":[{"var":"Root"},"\\DLL folder"]}`. Paths can include spaces and Unicode.

## Locate the SDK and netstandard facade

Import `Microsoft.PowerPlatform.PowerAutomate.Desktop.Actions.SDK.Types` to use the short type names in these recipes.

| Recipe                                                                                                   | Files to include in the root                                          |
| -------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------- |
| [Construct a binary value](binary-data.md#create-a-binary-value-with-the-sdk)                            | `Microsoft.PowerPlatform.PowerAutomate.Desktop.Actions.SDK.dll`       |
| [Create a customer record](custom-objects.md#return-a-record-with-nested-values)                         | SDK DLL and `netstandard.dll` for calls such as `AddOrUpdateProperty` |
| [Return a file](files-and-folders.md#fileobject) or [return a folder](files-and-folders.md#folderobject) | Use the same SDK and facade pair as for a customer record.            |

### Find the SDK

Choose one source for the SDK DLL. Use a trusted copy under its license and keep the original installation intact.

- **NuGet.** Open the [Actions SDK package](https://www.nuget.org/packages/Microsoft.PowerPlatform.PowerAutomate.Desktop.Actions.SDK). For a .NET Standard 2.0 build, look for `lib/netstandard2.0/Microsoft.PowerPlatform.PowerAutomate.Desktop.Actions.SDK.dll`.
- **Microsoft Store (MSIX).** Check [how Power Automate is installed](https://learn.microsoft.com/en-us/power-automate/desktop-flows/install). In Windows PowerShell, use `(Get-AppxPackage -Name Microsoft.PowerAutomateDesktop).InstallLocation` to locate the registered package for the current user. Look for the SDK DLL in the package root.
- **MSI or another layout.** [Get-AppxPackage](https://learn.microsoft.com/en-us/powershell/module/appx/get-appxpackage?view=windowsserver2025-ps) only lists registered app packages. To find the assembly that runs your script, [read its location](troubleshooting.md#identify-the-implementation-in-use). You can supply the public SDK as the initial compiler reference.

If the installed file is inaccessible, use a compatible public package. Leave package permissions unchanged and keep the reference folder separate from the Power Automate installation.

### Find the Framework facade

If the compiler requests `netstandard, Version=2.0.0.0`, look for `netstandard.dll` in the .NET Framework runtime directory on the machine that runs the flow.

1. Open Windows PowerShell 5.1 with the same process architecture as the flow runtime.
2. Evaluate `[System.Runtime.InteropServices.RuntimeEnvironment]::GetRuntimeDirectory()`. The [runtime directory](https://learn.microsoft.com/en-us/dotnet/api/system.runtime.interopservices.runtimeenvironment.getruntimedirectory?view=netframework-4.8) belongs to the calling process. A shell running on modern .NET can point to a different runtime.
3. Check the assembly identity against the compiler message and copy the compatible facade into the reference root. The Windows file version can differ from the assembly version.

The `netstandard2.0` folder in a package identifies its target framework. You may still need to supply the facade separately.

## Choose third-party assets

Choose assets for the framework and architecture of the process running the flow. The C# or VB.NET language version alone can't tell you which packages will load. For example, a flow process targeting .NET Framework 4.7.2 needs compatible assets even when .NET Framework 4.8 is installed.

1. Inspect [target frameworks](https://learn.microsoft.com/en-us/dotnet/standard/frameworks), [.NET Standard compatibility](https://learn.microsoft.com/en-us/dotnet/standard/net-standard) and [NuGet asset selection](https://learn.microsoft.com/en-us/nuget/reference/target-frameworks). Restore a separate project targeting the same framework as the flow process (`net472` for .NET Framework 4.7.2). In the [NuGet restore graph](https://learn.microsoft.com/en-us/nuget/concepts/dependency-resolution) at `obj/project.assets.json`, find the matching entry under `targets`. Follow `dependencies` and check the `runtime` assets of each resolved package. Combine the `packageFolders` root, the package path under `libraries` and the selected asset path to locate the file.
2. Check publisher, signatures, advisories, architecture and [assembly metadata](https://learn.microsoft.com/en-us/dotnet/standard/assembly/inspect-contents-using-metadataloadcontext). Copy the selected implementation DLLs into the root. Packages often place them under `lib/<tfm>/`. Files under `ref/` are for compilation only. Do not mix target folders or modify the GAC or PAD installation.
3. Test a real operation on the machine that runs the flow. Compare package version, assembly identity, file version and location. The [Framework loader](https://learn.microsoft.com/en-us/dotnet/framework/deployment/how-the-runtime-locates-assemblies) can reuse an existing assembly.

### Check library requirements

- **Open XML SDK.** For packages that split the SDK across `DocumentFormat.OpenXml` and `DocumentFormat.OpenXml.Framework`, include both implementations. Check whether the selected Framework asset needs `WindowsBase` for packaging.
- **Newtonsoft.Json.** The Framework and .NET Standard assets can require different references. If the compiler requests `netstandard`, [add the matching facade](#find-the-framework-facade).
- **Image processing.** Use an explicit `System.Drawing` reference for its image types. For third-party packages, check the target framework and current security advisories before choosing a release. Return the encoded bytes as a [BinaryObject](binary-data.md).

## Check the loaded version

A reference folder supplies compilation candidates. It doesn't isolate the runtime. The public SDK package and the SDK loaded by Power Automate can differ. The compiler can only use members available in its reference. At runtime, the loader may select a different build with the same assembly version.

[Read the assembly identity, file version and location](troubleshooting.md#identify-the-implementation-in-use) in the flow that uses the library. Compare all three with the intended implementation. If the location differs, check for a copy already loaded by the host or another action. Repeat in a new run after changing the reference set.
