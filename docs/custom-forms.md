# Display a custom form

Find **Display custom form** with `desktop_action_search` and describe `display.show_custom_dialog`. Pass the following request to `desktop_action_serialize`. For [structured insertion](serialization.md), use the same `actions` with a Designer session, subflow and placement.

## Start with a card

Supply an object in `parameters.card_template_json`. Set `type` to `AdaptiveCard` and `version` to `1.4`. The root ID defaults to `AdaptiveCard`. Include an ordered `body` array and at least one action. Use `Action.Submit` to return input values.

```json
{
  "actions": {
    "action": "display.show_custom_dialog",
    "parameters": {
      "card_template_json": {
        "type": "AdaptiveCard",
        "version": "1.4",
        "body": [{"type":"Input.Text","id":"Name","label":"Your name"}],
        "actions": [{"type":"Action.Submit","id":"Accept","title":"OK"}]
      }
    },
    "outputs": {"custom_form_data":"FormData","button_pressed":"SelectedButton"}
  }
}
```

Each component needs a `type` and an `id`. Start the ID with an ASCII letter. Use up to 128 ASCII letters, digits, spaces and underscores. IDs must be unique across both arrays and the root, ignoring case and treating spaces as underscores. For example, `First name` conflicts with `First_name`.

Omit either output to disable that binding. For this example, read `{"expr":"FormData.Name"}`. The `SelectedButton` variable contains `Accept` when the user submits the form with **OK**. See [Read a submitted form](variables.md#read-a-submitted-form).

## Choose a property

The Classic column accepts literal strings, `{"var":"Name"}`, `{"expr":"Customer.Name"}`, the long `expression` spelling or a [text composition](expressions.md). Keep literal options in their native JSON types. The table covers the PAD editor and does not define a complete Adaptive Cards schema.

| Component                 | Classic properties in binding order                              | Literal options and structures                                              |
| ------------------------- | ---------------------------------------------------------------- | --------------------------------------------------------------------------- |
| Form                      | `FormTitle`, `backgroundImage` URL                               | `minHeight`, `verticalContentAlignment`, background fill mode and alignment |
| TextBlock                 | `text`                                                           | `wrap`, `maxLines`, alignment, typography                                   |
| Image                     | `url`, `altText`                                                 | Size, style, height, width and alignment                                    |
| Input.Text                | `label`, `value`, `errorMessage`, `regex`                        | `isMultiline`, `style`, `maxLength`                                         |
| Input.Number              | `label`, `errorMessage`                                          | JSON numbers for `value`, `min` and `max`                                   |
| Input.Date and Input.Time | `label`, `value`, `min`, `max`, `errorMessage`                   | Layout and required flag                                                    |
| Input.Toggle              | `label`, `title`, `value`, `valueOn`, `valueOff`, `errorMessage` | `wrap`, required flag                                                       |
| Input.ChoiceSet           | `label`, `value`, `errorMessage`                                 | `choices`, `style`, `isMultiSelect`, `wrap`                                 |
| Input.File                | `label`, `value`, `errorMessage`                                 | `isRequired`, spacing, separator and height                                 |
| Action.OpenUrl            | `title`, `url`                                                   | ID                                                                          |
| Action.Submit             | `title`                                                          | Submit options and literal JSON in `data`                                   |

Set `isRequired` to a Boolean. Keep layout options such as `spacing` and `separator` literal. For a background, supply the URL directly or use an object such as `{"url":{"var":"Backdrop"},"fillMode":"repeat"}`. Both shapes use the same URL binding.

The editor has no confirmed Classic binding for `placeholder`. Use a literal string if supplied and use `label` for dynamic instructions. Other extensions travel as JSON without a rendering guarantee. For example, `"data":{"var":"Metadata"}` stays a JSON object and introduces no variable read.

## Select a file

Use `value` for the initial path. This form assumes `InitialPath` and `Customer` exist. The first input is required. The second is optional.

```json
{
  "actions": {
    "action":"display.show_custom_dialog",
    "parameters":{"card_template_json":{
      "type":"AdaptiveCard","version":"1.4",
      "body":[
        {"type":"Input.File","id":"Attachment","label":["File for ",{"expr":"Customer.Name"}],"value":{"var":"InitialPath"},"isRequired":true,"errorMessage":"Choose a file"},
        {"type":"Input.File","id":"Extra","label":"Additional file"}
      ],
      "actions":[{"type":"Action.Submit","id":"Send","title":"Continue"}]
    }},
    "outputs":{"custom_form_data":"Files"}
  }
}
```

Read `Files.Attachment` as a single full path string. When left empty, `Files.Extra` is `""`. The picker exposes one file per input. The editor offers no file-type filter or multi-file switch. Use separate fields for separate paths.

The compiler writes JSON placeholders such as `${Attachment_Label}` and `${Attachment_Value}` and emits the corresponding Robin operands after the output bindings.

```text
@Attachment_Label: $'''File for %Customer.Name%''' @Attachment_Value: InitialPath
```

Supply the original strings and typed operands. The serializer handles both JSON and Robin escaping and omits optional component statistics. A string like `"100%"` stays literal.

## Offer choices

Supply a nonempty array of static string pairs in display order. Use `value` on the input for the initial selection. A variable can set the selection. The editor exposes no variable source for the option list. Keep each option's `title` and `value` literal. For a single selection, omit `isMultiSelect` or set it to false.

```json
{
  "actions":{
    "action":"display.show_custom_dialog",
    "parameters":{"card_template_json":{
      "type":"AdaptiveCard","version":"1.4",
      "body":[{"type":"Input.ChoiceSet","id":"Colors","isMultiSelect":true,"style":"expanded","value":"B,R","choices":[{"title":"Blue","value":"B"},{"title":"Red","value":"R"}]}],
      "actions":[{"type":"Action.Submit","id":"Save","title":"Save"}]
    }},
    "outputs":{"custom_form_data":"Selection"}
  }
}
```

A single choice returns its value. Multiple selections return comma-separated values such as `B,R` in `Selection.Colors`.
