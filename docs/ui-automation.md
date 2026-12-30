# UI automation

Use `desktop_action_search` with **UI automation** and pass an action ID to `desktop_action_describe`. Supply explicit choices in `inputs` to narrow the available arguments. Omit undecided choices to explore alternatives. See [Desktop and web controls](serialization.md#desktop-and-web-controls) for native references, variables and JSON escaping.

Use `desktop_action_serialize` to generate Robin without a session. To edit a flow, send the same actions to [desktop_action_insert](automation.md). The destination must already contain the referenced elements.

## Reuse a desktop control

Bind the output of **Get UI control** to a variable. For [Send keys](serialization.md#send-keys-to-a-ui-element), select `focus_and_send_keys_by_control` and pass that variable as `control`. Use it in a desktop action that accepts the same kind of control. This example reads a table into a flow variable.

```json
{
  "actions": [
    {
      "action": "ui_automation.get_ui_control",
      "parameters": { "element": { "element_ref": "appmask['Inventory']['Items']" } },
      "outputs": { "ui_control": "Grid" }
    },
    {
      "action": "ui_automation.extract_data_from_table",
      "parameters": { "element": { "var": "Grid" }, "store_extracted_data_in": "variable" },
      "outputs": { "extracted_data": "Items" }
    }
  ]
}
```

```text
UIAutomation.GetUIControl Control: appmask['Inventory']['Items'] UIControl=> Grid
UIAutomation.ExtractDataFromTable.ExtractDataFromTable Control: Grid BringToFront: True ExtractedData=> Items
```

**Extract data from window** and **Extract data from table** also offer `excel_spreadsheet` with the `excel_instance` output. Check the target application's accessible structure before relying on a particular set of rows or headers. For individual properties, use **Get details of window** or **Get details of the UI element in window**.

**Get window** can return a window instance. Choose `find_window_mode` set to `instance_or_handle` to reuse it where offered. With `title_and_class`, use specific criteria to avoid selecting another open window.

## Read a control from a collection

Store a UI Control in a list or object and use an indexed read or a property such as `Record.Submit`. The value must be a desktop control when the action runs. Use `use_timeout` to choose a timed variant and set `timeout` in seconds.

```json
{
  "actions": {
    "action": "ui_automation.press_button",
    "parameters": {
      "element": {
        "expr": "Controls[Index]"
      },
      "simulate": true,
      "use_timeout": true,
      "timeout": 8
    }
  }
}
```

```text
UIAutomation.PressButton.PressButtonWithTimeout Button: Controls[Index] Simulate: True Timeout: 8
```

## Identify a window

Choose a unique title and class when multiple windows are open. Where offered, use a registered window or choose `instance_or_handle` and supply the instance from **Get window** or a valid window handle. A control variable identifies an element. **Get details of window** expects a UI element in `window`. An instance from **Get window** works with `window_instance` in actions such as **Move window**. Passing a child control to a title lookup can return the child's label.

```json
{
  "actions": {
    "action": "wait_ui_automation.wait_for_window",
    "parameters": {
      "find_window_mode": "title_and_class",
      "title": "Orders",
      "class": "*"
    },
    "timeout_seconds": 5
  }
}
```

```text
WAIT (UIAutomation.WaitForWindow.ToOpenByTitleClass Title: $'''Orders''' Class: $'''*''' FocusWindow: False) FOR 5
```

Use **If window** to choose a branch and **Wait for window** to pause until the selected condition holds. Use the content variants to test for text or controls. A wait has its own `timeout_seconds` outside `parameters`.

## Fill forms and find images

Physical clicks and typing depend on focus and visibility. Where offered, use simulation to avoid moving the pointer. Verify the application's response. Choose drop-down items by name or position. Count from 1 and include any placeholder in the list.

For **If image** and **Wait for image**, supply existing images in search order, for example `{"image_refs":["imgrepo['Ready']"]}` in `images`. Check the selected search region and bind the coordinate outputs when offered. A match does not guarantee that a control accepts a click.

See [Browser automation](browser-automation.md) for web controls and Microsoft's [UI automation reference](https://learn.microsoft.com/en-us/power-automate/desktop-flows/actions-reference/uiautomation) for runtime requirements.
