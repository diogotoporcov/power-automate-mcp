# FTP, SFTP and FTPS actions

Use `desktop_action_describe` with `ftp.open_secure_connection` to select the protocol and authentication method. Supply an explicit port for the target service.

## List a directory over SFTP

Submit this request to `desktop_action_serialize`. Define the Password variable securely in the flow before the fragment runs. The serializer records it as an external dependency. Literal passwords and key passphrases are rejected.

<!-- serialize:ftp -->

```json
{
  "actions": [
    {
      "action": "ftp.open_secure_connection",
      "parameters": {
        "host": "example.com",
        "username": "Reader",
        "password": {
          "var": "Password"
        },
        "port": 22
      },
      "outputs": {
        "sftp_connection": "Server"
      }
    },
    {
      "action": "ftp.list_directory",
      "parameters": {
        "connection": {
          "var": "Server"
        },
        "path": "/"
      },
      "outputs": {
        "files": "RemoteFiles",
        "directories": "Folders"
      }
    },
    {
      "action": "ftp.close_connection",
      "parameters": {
        "connection": {
          "var": "Server"
        }
      }
    }
  ],
  "separator": "lf"
}
```

The serializer returns the following Robin source.

<!-- serialize:ftp -->

```text
FTP.OpenSecureConnection.ConnectWithSftpUsernameAndPassword Host: $'''example.com''' Port: 22 Username: $'''Reader''' Password: Password Timeout: 10 SftpConnection=> Server
FTP.ListDirectory Connection: Server Path: $'''/''' Directories=> Folders Files=> RemoteFiles
FTP.CloseConnection Connection: Server
```

## Choose a protocol

The secure action starts with SFTP on port 22. Switching protocols preserves the current port, including a custom value. Enter the port your server uses. Common choices are 21 for explicit FTPS and 990 for implicit FTPS. Explicit FTPS starts with an FTP greeting and upgrades with `AUTH TLS`. Implicit FTPS starts TLS immediately. A mismatch can fail before authentication.

| Action                       | Protocol                           | Connection output | Settings                                                                                                   |
| ---------------------------- | ---------------------------------- | ----------------- | ---------------------------------------------------------------------------------------------------------- |
| `ftp.open_connection`        | FTP                                | `connection`      | Set `active_mode` to false for passive transfers. Plain FTP exposes credentials on the network.            |
| `ftp.open_secure_connection` | `sftp`                             | `sftp_connection` | Choose `username_and_password`, `private_key` or `private_key_and_passphrase` for `authentication_method`. |
| `ftp.open_secure_connection` | `ftps_explicit` or `ftps_implicit` | `sftp_connection` | Set `secure_ftp_protocol`, port and data mode. The serializer requires certificate validation.             |

For key authentication, set `path_to_private_key` and supply `private_key_pass_phrase` as a variable for the encrypted key variant. Active mode applies only to FTP and FTPS. An ECDSA private key can use PEM or OpenSSH format, including a passphrase-protected file. If a key is rejected, check both its format and the signature algorithms allowed by the server.

For FTPS, keep `accept_untrusted_certificates` false. Check the server name, certificate validity and trust chain before troubleshooting passwords. If sign-in succeeds but listing or transferring fails, check the data connection and passive port range.

## Transfer files

Pass the connection output as `connection` to subsequent actions. List returns separate lists of file and directory objects. Use absolute paths when the working directory may change. For example, renaming `/Reports/File.txt` to `Final.txt` while the connection points to `/Archive` can move the file into `/Archive`. Supply `/Reports/Final.txt` as `new_file_name` to keep it in Reports. Select binary transfer for byte-sensitive files over FTP or FTPS. SFTP has no FTP command channel. A shared action signature does not guarantee support for server commands or ASCII conversion.

## Inspect and synchronize folders

The following properties are available on list items. Use `{"expr": "RemoteFiles[0].Name"}` in an input that accepts property access after checking that the list has an item.

| Output                                                            | Item properties                                                                                                                      |
| ----------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------ |
| Listed files and upload synchronization results (`FtpFileObject`) | `Name`, `FullName`, `Directory` (text), `Extension`, `NameWithoutExtension`, `LastModified`, `Size`                                  |
| Listed directories (`FtpFolderObject`)                            | `Name`, `FullName`, `Parent` (text), `LastModified`                                                                                  |
| Download synchronization results (`FileObject`)                   | Local file properties including `Name`, `FullName`, `Directory` and `RootPath` (`FolderObject`), `LastModified`, `Size` and `Exists` |

For synchronization choose `synchronization_direction` and `files_to_sync` first. A filter is active only for include and exclude modes. Start with a single mask such as `*.txt` and leave `delete_if_source_absent` false. Separate multiple masks with commas. Both `*.txt,*.bin` and `*.txt, *.bin` select text and binary files. A semicolon in `*.txt;*.bin` can result in no matches. With deletion enabled, destination files can be removed even when no files are transferred. Check the selected files in a separate destination first. Upload reports remote changes and download reports local changes. Close the connection after the last operation.

See [FTP actions in Microsoft Learn](https://learn.microsoft.com/en-us/power-automate/desktop-flows/actions-reference/ftp) for transfer conflicts and server errors.
