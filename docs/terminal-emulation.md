# Terminal emulation actions

## Connect to an emulator

Use `terminal_emulation.open_terminal_session` with a compatible provider. For Reflection, supply the installation path and choose an existing profile or specify connection details for the host. For HLLAPI, supply the DLL path and session name. Check the provider interface before choosing a DLL. [Microsoft Learn](https://learn.microsoft.com/en-us/power-automate/desktop-flows/actions-reference/terminalemulation) describes supported providers and the WinHLLAPI restriction.

Reuse the session variable for cursor movement, field access, key input, waits and searches. Choose a field selector for a label or index, or use the position variant for row and column inputs. For `terminal_emulation.set_text_on_terminal_session`, pass the text through a direct variable reference. Use `treat_at_character_as_literal` when the at sign belongs to the value. Bound waits with a timeout. A text read produces text. A search produces a data table. Inspect the returned columns before selecting a field by name. Close the session when finished.

The following request searches an existing session for literal text.

<!-- serialize:terminal-emulation -->

```json
{
  "actions": [
    {
      "action": "terminal_emulation.find_text_from_terminal_session",
      "parameters": {
        "session": {
          "var": "Session"
        },
        "text": "Total"
      },
      "outputs": {
        "results": "Result"
      }
    }
  ],
  "separator": "lf"
}
```

<!-- serialize:terminal-emulation -->

```text
TerminalEmulation.FindTextFromTerminalSession Session: Session Text: $'''Total''' IsRegEx: False ColumnSize: 80 Results=> Result
```
