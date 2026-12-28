# CMD session actions

Open a session once and pass its variable to each command. Use separate sessions for independent working directories and environment variables. Set `change_code_page` to select an encoding. The command and reader must agree on the encoding for non-ASCII text.

## Read command output

Send Enter to submit a command. With `send_enter` false the next write can complete the line. Use `cmd.wait_for_text` with a positive timeout in seconds before reading. A match can come from the echoed command itself. A wait can leave the matched text available for a read. Each read drains available output, so a second read can be empty. Enable `split_output_and_error` for separate `cmd_output` and `cmd_error` variables.

Use a specific result name such as `CommandOutput`. Classic reserves `Input` and `Output` as keywords.

Write a literal percent sign once in JSON. Robin doubles it for Classic. CMD then expands environment references such as `%INPUT%`. For a PAD variable use a text composition instead. Only pass trusted command content. Close the session after use and open another before issuing further commands.

<!-- serialize:cmd -->

```json
{
  "actions": [
    {
      "action": "cmd.open",
      "parameters": {
        "directory": "C:\\Input"
      },
      "outputs": {
        "session": "Session"
      }
    },
    {
      "action": "cmd.write",
      "parameters": {
        "session": {
          "var": "Session"
        },
        "command": "echo 100%"
      }
    },
    {
      "action": "cmd.wait_for_text",
      "parameters": {
        "session": {
          "var": "Session"
        },
        "text": "100%",
        "timeout": 5
      }
    },
    {
      "action": "cmd.read_from_cmd_session",
      "parameters": {
        "session": {
          "var": "Session"
        }
      },
      "outputs": {
        "cmd_output": "CommandOutput"
      }
    },
    {
      "action": "cmd.close",
      "parameters": {
        "session": {
          "var": "Session"
        }
      }
    }
  ],
  "separator": "lf"
}
```

<!-- serialize:cmd -->

```text
Cmd.Open.Open Directory: $'''C:\\Input''' Session=> Session
Cmd.Write Session: Session Command: $'''echo 100%%''' SendEnter: True
Cmd.WaitForText Session: Session Text: $'''100%%''' IsRegEx: False IgnoreCase: True Timeout: 5
Cmd.ReadFromCmdSession.Read Session: Session CmdOutput=> CommandOutput
Cmd.Close Session: Session
```
