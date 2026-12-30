# Browser automation

Use `desktop_action_search` with **Browser automation** and pass an action ID to `desktop_action_describe`. Supply explicit choices in `inputs` to narrow the available arguments. Omit undecided choices to explore alternatives. See [Desktop and web controls](serialization.md#desktop-and-web-controls) for native references, variables and JSON escaping.

Use `desktop_action_serialize` to generate Robin without a session. To edit a flow, send the same actions to [desktop_action_insert](automation.md). The destination must already contain the referenced elements.

A browser instance identifies the session or tab. A Web Control identifies an element. Bind the browser output and use **Get web control** to reuse a control across actions. Obtaining a control does not guarantee the target is visible.

## Launch or attach to a browser

For a new Chrome, Edge or Firefox session, supply `url` and bind the `browser` output. Choose `communication_mode` according to the installed extension or driver. For a custom user data directory, set `custom_profile` to `true` and supply `profile_path`. Check the selected variant before requesting cookie or cache removal. These options affect the chosen profile.

To reuse a tab, set `launch_mode` to `attach` and select a title, URL or foreground tab. The following program expects an existing date variable named `StartDate`.

```json
{
  "actions": [
    {
      "action": "web_automation.launch_edge",
      "parameters": { "launch_mode": "attach", "tab_title": "Orders" },
      "outputs": { "browser": "Browser" }
    },
    {
      "action": "web_automation.get_web_control",
      "parameters": { "element": { "element_ref": "appmask['Orders']['Year']" } },
      "outputs": { "web_control": "Field" }
    },
    {
      "action": "web_automation.set_drop_down_list_value",
      "parameters": {
        "browser": { "var": "Browser" },
        "element": { "var": "Field" },
        "operation": "select_options_by_name",
        "option_names": [{ "expr": "StartDate.Year" }]
      }
    }
  ]
}
```

```text
WebAutomation.LaunchEdge.AttachToEdgeByTitle MatchMode: WebAutomation.MatchMode.Mixed TabTitle: $'''Orders''' CommunicationMode: WebAutomation.BrowserCommunicationMethod.Extension AttachTimeout: 5 BrowserInstance=> Browser
WebAutomation.GetWebControl Control: appmask['Orders']['Year'] WebControl=> Field
WebAutomation.SetDropDownListValue.SetDropDownListValueByName BrowserInstance: Browser Control: Field OptionNames: $'''%StartDate.Year%''' UseRegularExpression: False WaitForPageToLoadTimeout: 60
```

You can reassign `Field` to another web control. For selection by index, choose `select_options_by_index` and supply `"option_indices": {"expr":"StartDate.Month"}`. A direct numeric read emits `OptionsIndeces: StartDate.Month`. Check the option positions, including any placeholder, before using a calendar month as an index.

Use the new browser instance returned by **Create new tab** for operations on that tab. After closing a browser, obtain a live instance before continuing. Browser support, driver configuration and legacy availability depend on the installed desktop runtime. **Extract data from web page** is outside the catalog.

## Check state and interact

Use `then` and optional `else` on catalog conditions. Select the native absence mode when testing for absence. An element can be present in the document but hidden from the action. A negative test can differ from simply reversing a positive test.

```json
{
  "actions": {
    "action": "if_web_automation.if_web_page_contains",
    "parameters": {
      "browser": { "var": "Browser" },
      "element": { "var": "Target" },
      "contains_mode": "does_not_contain_element"
    },
    "then": [
      {
        "action": "wait_web_automation.wait_for_web_page_content",
        "parameters": { "browser": { "var": "Browser" }, "element": { "var": "Target" } },
        "timeout_seconds": 5
      }
    ]
  }
}
```

```text
IF (WebAutomation.IfWebPageContains.WebPageDoesNotContainElement BrowserInstance: Browser Control: Target) THEN
    WAIT (WebAutomation.WaitForWebPageContent.WebPageToContainElement BrowserInstance: Browser Control: Target) FOR 5
END
```

For a wait, use `timeout_seconds`. Attachment and page-load timeouts belong to the corresponding action. For some hidden elements both presence and absence can return false. A successful wait does not guarantee interaction.

## Fill forms and read results

Use physical input with the intended tab in the foreground. Disable `use_physical_keyboard` to choose emulated typing or direct input. Choose replace or append and check the final value after focus leaves the field. Event handlers can treat input methods differently. When `mouse_click` is false, omit position and offsets. Count drop-down positions from 1, including placeholders.

Read custom attributes such as `data-role` with **Get details of element on web page**. For screenshots, choose the page or element and select a destination appropriate for sensitive content.

## Run a JavaScript function

Supply a complete function using [text composition](serialization.md). Bind the result as text and verify the expected page change. Use `JSON.stringify` for structured results. An empty value or `[object Object]` can be ambiguous. If a script appears to do nothing, check the selected tab and test a simple string return in a browser session without another debugger attached. Firefox can reject script execution even when reading a title succeeds.

```json
{
  "actions": {
    "action": "web_automation.execute_javascript",
    "parameters": {
      "browser": {
        "var": "Browser"
      },
      "javascript": "function ExecuteScript() {\n  return document.title;\n}"
    },
    "outputs": {
      "result": "PageTitle"
    }
  }
}
```

```text
WebAutomation.ExecuteJavascript BrowserInstance: Browser Javascript: $'''function ExecuteScript() {
  return document.title;
}''' Result=> PageTitle
```

Check the [extension or matching WebDriver installation](https://learn.microsoft.com/en-us/power-automate/desktop-flows/install-browser-extensions) and the browser's permissions for the extension. WebDriver support depends on the browser and action.

## Download compatibility

Microsoft documents [Click download link on web page](https://learn.microsoft.com/en-us/power-automate/desktop-flows/actions-reference/webautomation#click-download-link-on-web-page) as a legacy Internet Explorer action. Serialization can succeed even when the browser rejects execution. For direct downloads, consider an HTTP action. The compiler never substitutes a request automatically.

See [UI automation](ui-automation.md) for desktop windows and controls.
