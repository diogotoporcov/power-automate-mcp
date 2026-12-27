# Files and folders

[Run .NET script guide](../dotnet-script.md) · [Binary data](binary-data.md)

Choose a parameter type based on what the next action needs.

| Value                          | Parameter type | Use                                                                             |
| ------------------------------ | -------------- | ------------------------------------------------------------------------------- |
| Path text                      | String         | Pass a file or folder path to a script.                                         |
| [FileObject](#fileobject)      | Dynamic        | Pass a file to an action such as **Read text from file**.                       |
| [FolderObject](#folderobject)  | Dynamic        | Select a directory for **Get files in folder** or **Get subfolders in folder**. |
| [BinaryObject](binary-data.md) | Dynamic        | Exchange the bytes of a file.                                                   |

## Prepare the example paths

Create a folder that contains only a UTF-8 text file named `file.txt` with the text `Sample text` and an empty subfolder named `Subfolder`. Set `FilePath` to the full path of the file and `FolderPath` to the full path of its parent folder.

For scripts that **construct** an SDK object, use a [reference folder](assemblies.md#locate-the-sdk-and-netstandard-facade) containing `Microsoft.PowerPlatform.PowerAutomate.Desktop.Actions.SDK.dll` and the .NET Framework `netstandard.dll` facade. Creating a path object doesn't create the file or folder on disk.

## FileObject

Use [FileObject](https://learn.microsoft.com/en-us/dotnet/api/microsoft.powerplatform.powerautomate.desktop.actions.sdk.types.fileobject?view=pad-actions-sdk-latest) to exchange a file with [file actions](https://learn.microsoft.com/en-us/power-automate/desktop-flows/actions-reference/file). The SDK provides a parameterless constructor and a constructor that accepts a path string.

### Return a file

Choose **C#**, import `Microsoft.PowerPlatform.PowerAutomate.Desktop.Actions.SDK.Types` and select the [SDK reference folder](#prepare-the-example-paths).

| Parameter    | Type    | Direction | Input value  | Output variable |
| ------------ | ------- | --------- | ------------ | --------------- |
| `filePath`   | String  | In        | `%FilePath%` | —               |
| `outputFile` | Dynamic | Out       | —            | `Document`      |

```csharp
outputFile = new FileObject(filePath);
```

Use **Read text from file** with `%Document%` and UTF-8 encoding. The result is `Sample text`.

### Receive a file

Use **Get files in folder** on `%FolderPath%` with filter `*` and no recursion. Store the list in `Files` and set `NativeFile` to `%Files[0]%`. Choose **C#** and leave imports and references empty. The script reads the existing object through Dynamic.

| Parameter   | Type    | Direction | Input value    | Output variable |
| ----------- | ------- | --------- | -------------- | --------------- |
| `inputFile` | Dynamic | In        | `%NativeFile%` | —               |
| `fileName`  | String  | Out       | —              | `NameFile`      |

```csharp
fileName = inputFile.Name;
```

`NameFile` contains `file.txt`. Use `Directory`, `NameWithoutExtension`, `Extension`, `Size` and `IsReadOnly` for file-specific information. The file size can change between actions. Read `Size` again after writing to the file.

## FolderObject

Use [FolderObject](https://learn.microsoft.com/en-us/dotnet/api/microsoft.powerplatform.powerautomate.desktop.actions.sdk.types.folderobject?view=pad-actions-sdk-latest) to pass a directory to folder actions. The SDK provides a parameterless constructor and a constructor that accepts a path string.

### Return a folder

Choose **C#**, import `Microsoft.PowerPlatform.PowerAutomate.Desktop.Actions.SDK.Types` and select the [SDK reference folder](#prepare-the-example-paths).

| Parameter      | Type    | Direction | Input value    | Output variable |
| -------------- | ------- | --------- | -------------- | --------------- |
| `folderPath`   | String  | In        | `%FolderPath%` | —               |
| `outputFolder` | Dynamic | Out       | —              | `DirectoryRef`  |

```csharp
outputFolder = new FolderObject(folderPath);
```

Use `%DirectoryRef%` in **Get files in folder** and **Get subfolders in folder**. With filter `*` and no recursion, the lists contain `file.txt` and `Subfolder` respectively.

### Receive a folder

Store the result of **Get subfolders in folder** in `Folders` and set `NativeFolder` to `%Folders[0]%`. Choose **C#** and leave imports and references empty.

| Parameter     | Type    | Direction | Input value      | Output variable |
| ------------- | ------- | --------- | ---------------- | --------------- |
| `inputFolder` | Dynamic | In        | `%NativeFolder%` | —               |
| `folderName`  | String  | Out       | —                | `NameFolder`    |

```csharp
folderName = inputFolder.Name;
```

`NameFolder` contains `Subfolder`. Use `Parent` to access the containing folder and `FilesCount` or `FoldersCount` to check its contents.

## Work with paths

Both SDK types expose `FullName`, `Name`, `Exists`, `CreationTime`, `LastModified` and `RootPath`. Check `Exists` before reading a path and check that a list has an item before accessing index zero.

Both types support implicit conversion from a path string, conversion back to string and typed `CompareTo` methods. Use `FullName` when a later step needs text. Keep the object in a Dynamic parameter when a later action needs file or folder properties.
