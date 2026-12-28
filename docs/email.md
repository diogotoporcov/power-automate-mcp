# Email actions

Use `email.send_email` for SMTP and `email.retrieve_emails` and `email.process_emails` for IMAP. Pass passwords as direct variable references. Enable SMTP authentication before supplying a username and password. Supply a file path or a variable holding files in `attachments`. Set `is_body_html` for HTML.

Specify the server port and check the TLS mode separately. SMTP with `enable_ssl` can negotiate STARTTLS. An implicit TLS endpoint expects a handshake immediately. IMAP can request STARTTLS even when `enable_ssl` is false. Use a trusted server certificate with a matching hostname. The serializer keeps `accept_untrusted_certificates` false.

## Work with messages

Bind `retrieved_emails` to `Messages`. The result is a list of email messages. Set `mark_as_read` to false to preserve unread messages. Check `Messages.Count` before selecting the first message or iterate with **For each**.

Use these expressions in an `expr` field. Classic treats `From` and `To` as keywords, so use quoted keys for those properties. Check each list's count before reading an item.

| Expression                            | Value                                                   |
| ------------------------------------- | ------------------------------------------------------- |
| `Messages[0].Uid`                     | Numeric identifier within the source folder             |
| `Messages[0].MailFolder`              | Source folder name as text                              |
| `Messages[0]['From']`                 | Sender text that can include a display name and address |
| `Messages[0]['To'][0]`                | First recipient in a list of text values                |
| `Messages[0].Cc[0]`                   | First copy recipient in a separate list of text values  |
| `Messages[0].Subject`                 | Subject text, which can be empty                        |
| `Messages[0].Date`                    | Date and time without a guaranteed time zone            |
| `Messages[0].Body`                    | Message content, which can include HTML                 |
| `Messages[0].BodyText`                | Text representation of the message                      |
| `Messages[0].Attachments[0].FullName` | Full local path of the first saved file                 |

Set `save_attachments` to `save` and supply `save_attachments_into` to populate `Attachments` with local file objects. Without saving, the list can be empty even when the message includes attachments. Read each returned file path because duplicate names can acquire a suffix.

Pass the collection, a message variable or an indexed expression such as `{"expr":"Messages[0]"}` as `emails_to_process`. Choose move, delete, mark as unread or mark as unread and move. Only the move operations take a destination folder. Retrieve the message again from its new folder after moving it.

### Pass messages to Run .NET Script

A `Dynamic` input can expose the collection as `System.Collections.Generic.List<System.Object>` with `Microsoft.Flow.RPA.Desktop.Modules.Email.Actions.MailMessageObject` items. At this boundary, `Uid` is `Int32`, `Date` is `DateTime`, `To` and `Cc` are lists of strings, and `Attachments` contains `FileObject` items. The sender, folder, subject and both body properties are strings. The CLR representation describes the script input and can differ from the internal storage of the flow.

### Retrieve messages without changing their read state

The following request retrieves messages without marking them as read.

<!-- serialize:email -->

```json
{
  "actions": [
    {
      "action": "email.retrieve_emails",
      "parameters": {
        "imap_server": "imap.example.com",
        "username": "user@example.com",
        "password": {
          "var": "Password"
        },
        "mail_folder": "INBOX",
        "subject_contains": "Report",
        "mark_as_read": false
      },
      "outputs": {
        "retrieved_emails": "Messages"
      }
    }
  ],
  "separator": "lf"
}
```

<!-- serialize:email -->

```text
Email.RetrieveEmails.Retrieve IMAPServer: $'''imap.example.com''' Port: 993 EnableSSL: True Username: $'''user@example.com''' Password: Password MailFolder: $'''INBOX''' AcceptUntrustedCertificates: False MailsToRetrieve: Email.RetrieveMessagesMode.All MarkAsRead: False SubjectContains: $'''Report''' RetrievedEmails=> Messages
```
