# Word actions

Use `desktop_action_describe` with a Word action ID to check the active fields and output names. Submit the following request to `desktop_action_serialize`.

## Write and read a document

The example creates a document, inserts a paragraph, reads the content and closes without saving.

<!-- serialize:word -->

```json
{
  "actions": [
    {
      "action": "word.launch_word",
      "parameters": {},
      "outputs": {
        "instance": "Doc"
      }
    },
    {
      "action": "word.write_to_word",
      "parameters": {
        "instance": {
          "var": "Doc"
        },
        "text": "Report",
        "append_new_line": true
      }
    },
    {
      "action": "word.read_from_word",
      "parameters": {
        "instance": {
          "var": "Doc"
        }
      },
      "outputs": {
        "word_data": "Content"
      }
    },
    {
      "action": "word.close_word",
      "parameters": {
        "instance": {
          "var": "Doc"
        }
      }
    }
  ],
  "separator": "lf"
}
```

The serializer returns the following Robin source.

<!-- serialize:word -->

```text
Word.LaunchWord.Launch Visible: True Instance=> Doc
Word.WriteToWord.WriteStartOfDocument Instance: Doc Text: $'''Report''' AppendNewLine: True
Word.ReadFromWord.Read Instance: Doc WordData=> Content
Word.CloseWord.Close Instance: Doc
```

## Select the document and position

Use `word.launch_word` with `launch_word_mode` set to `stored_document` and a path to Document.docx. Set `read_only` for inspection. Use variable references for protection passwords. To reuse an open document, use `word.attach` and supply `document_name`. Bind the returned `instance` and reuse that variable.

For `word.write_to_word`, choose the beginning or end of a document or bookmark with `write_mode`. Set `append_new_line` explicitly when the paragraph boundary matters. For images, choose a file or the clipboard with `source`. Only the file variant takes a path. Text-relative positions require `text_to_find`.

When writing at the start of a bookmark, the inserted text can become part of the bookmark. Text inserted at the end can fall outside it. Read the bookmark again before using it as the next target. With `append_new_line` enabled at the start of a document, the paragraph mark can precede the inserted text.

## Read and replace text

For `read_mode` set to `page`, pass `pages` as text such as `"1"` or `"1-2"`. For `bookmark`, supply an existing bookmark name. A manual page break can appear as `\f`, a line break as `\u000b` and a table cell boundary as `\r\u0007`.

Use `read_mode` to read the whole document, pages or a bookmark. Preserve control characters when comparing extracted text. A paragraph boundary can affect a literal match. For example, a tab between two words and a final paragraph mark can appear as `"First\tSecond\r"` in JSON. Do not split only on line feed. Reading a missing bookmark can return no value. Check that the bookmark exists before writing to it.

For replacement, pass an empty string as `text_to_replace_with` to remove the first match or all matches. This also works with wildcards. Choose `all_matches` and `match_wild_cards` first. Wildcard variants omit the case and whole-word switches.

## Save changes

Use `word.save_word` with `save_mode` set to `save_as` and a destination in `document_path`. Select an explicit `document_format` for export. If the document is read-only, choose a writable destination. See [Word actions in Microsoft Learn](https://learn.microsoft.com/en-us/power-automate/desktop-flows/actions-reference/word) for format options and application errors.
