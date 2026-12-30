# Classic expressions and text

Choose the shape according to the value the next action needs. In `desktop_action_describe`, check `authoring` for the selected variant. Use `references` for direct variable inputs and `compositions` for fields that also accept expression bodies and ordered text segments. For fields in `access_only`, use a direct `var` or an `expr` that reads a property or index, such as `Config.Timeout` or `Options[Index]`. A field in `modifies` needs a writable variable. Use the structured [serialization contract](serialization.md) for SET, IF and other blocks.

Inside a locally scoped subflow, use `{"expr":"global.CustomerId"}` to read a global variable alongside a local `CustomerId`. The compiler records `GLOBAL.CustomerId` as a separate dependency. Additional property or index access applies to that variable. Each local caller resolves its own unqualified names, including in forwarded argument expressions. See [local arguments](variables.md#call-a-local-subflow).

## Evaluate a Power Fx formula

Use Variables > Evaluate Power Fx expression inside a Classic flow. Supply the formula as a string. You are responsible for its syntax, references and types. The serializer escapes backslashes and apostrophes for the `$fx` literal and preserves percent signs. It never scans the formula for Classic dependencies. Omit `result` to disable the binding. A bound result has the generic `value` type.

```json
{
  "actions": {
    "action": "language_constructs.evaluate_power_fx",
    "parameters": {
      "expression": "Sum(10, 20)"
    },
    "outputs": {
      "result": "CalculatedValue"
    }
  }
}
```

```text
External.EvaluatePowerFxExpression Expression: $fx'Sum(10, 20)' Result=> CalculatedValue
```

Microsoft Learn lists this action as [Run Power Fx expression](https://learn.microsoft.com/en-us/power-automate/desktop-flows/actions-reference/variables#run-power-fx-expression). The Designer uses Evaluate Power Fx expression. Both names work in catalog search. See the [2612 release notes](https://learn.microsoft.com/en-us/power-platform/released-versions/power-automate-desktop/2612).

## Preserve a value or build text

A JSON string is literal, even when it looks like a variable. Use `var` to pass an existing value directly. Use `expr` for a calculation, property or index. Leave out the outer percent signs.

```json
{
  "actions": [
    {"action":"set","variable":"Greeting","value":"Hello %CustomerName%"},
    {"action":"set","variable":"Copy","value":{"var":"Price"}},
    {"action":"set","variable":"Total","value":{"expr":"Price * Quantity"}},
    {"action":"set","variable":"DisplayPrice","value":[{"expr":"Price"}]}
  ]
}
```

```text
SET Greeting TO $'''Hello %%CustomerName%%'''
SET Copy TO Price
SET Total TO Price * Quantity
SET DisplayPrice TO $'''%Price%'''
```

For a numeric `Price`, `Copy` can stay numeric while `DisplayPrice` contains text. Saving the flow preserves the text form. Opening the action form and choosing **Save** can change the last line to `SET DisplayPrice TO Price` even without edits. Cancel the form to preserve the original representation. After saving a form, check downstream actions that depend on the type.

## Compose a message

Use a flat array of one to 500 strings and expressions. Keep punctuation, line breaks and spaces in literal segments. Adjacent expressions need no separator. Write literal percentages once.

```json
{
  "actions": {
    "action":"set","variable":"Summary",
    "value":["Customer: ",{"expr":"Customer.Name"},"\nTotal: $",{"expr":"Products[Index]['Price'] * Quantity"},"\nDiscount: 10%"]
  }
}
```

```text
SET Summary TO $'''Customer: %Customer.Name%
Total: $%Products[Index]['Price'] * Quantity%
Discount: 10%%'''
```

```json
{
  "actions":{"action":"clipboard.set_text","parameters":{"text":[{"expr":"First"},{"expr":"Last"},"%",{"expr":"Code"}]}}
}
```

```text
Clipboard.SetText Text: $'''%First%%Last%%%%Code%'''
```

Inside a list, write a variable as `{"expr":"Code"}`. Use `var` for a direct input outside the list. `expression` is an alternative spelling of `expr`. Use exactly one key. Keep arrays for data rows and collections in their own documented fields.

## Select values and quote keys

```json
{
  "actions":[
    {"action":"set","variable":"Cost","value":{"expr":"Products[Orders[CurrentIndex]['ProductId']]['Price'] * Quantity"}},
    {"action":"set","variable":"Info","value":["Owner: ",{"expr":"Data['O\\'Brien']"}," ",{"expr":"'10%'"}]}
  ]
}
```

```text
SET Cost TO Products[Orders[CurrentIndex]['ProductId']]['Price'] * Quantity
SET Info TO $'''Owner: %Data['O\'Brien']% %'10%'%'''
```

The first expression reads `Products`, `Orders`, `CurrentIndex` and `Quantity` in that order. A property or quoted key contributes no extra dependency. `Products[Index][ColumnName]` reads three names. For a long key, store the name in a variable and use `Data[Key]`. Use `Data['0']` for a text key and `Data[0]` for a numeric index.

Use single or double quotes inside expressions. Escape an embedded delimiter with a backslash and double the backslash in JSON. Use `\\` in the expression for a literal backslash. SQL-style doubled apostrophes do not escape a Classic delimiter. A percent inside an expression string stays literal. Substituted values are data, even if they contain `%Name%`.

## Supported subset

- Avoid reserved names such as `Label` and `Mod`. Use ASCII variable names, properties, nested and calculated indexes, or integer slices such as `Items[1:3]`. Check the actual column and value types at runtime.
- Use parentheses, unary signs, `*`, `/`, `mod`, `+` and `-`. Use a decimal point. Scientific notation expands to fixed point. Keep unsigned magnitudes at or below 2147483647 with at most 28 fractional places after expansion.
- Compare with `=`, `<>`, `!=`, `<`, `>`, `<=` or `>=`. Combine predicates with `AND`, `OR` and `NOT`. Use `True` and `False`. Group mixed comparisons explicitly, for example `(Price > 100) AND (Active = True)`.
- Use `StartsWith`, `EndsWith` or `Contains` with three arguments, including the case option, or `IsEmpty`, `IsNotEmpty` and `IsBlank` with one. Availability and conversions depend on the receiving action and value type.
- Keep each body within 512 characters, 63 tokens and 16 nested parsing levels. Use ordinary spaces within an expression. The field limit of 32768 characters applies across segments. Use LF or CRLF for line breaks in literal text.
- The serializer checks syntax and reads without running expressions. Unsupported syntax can still be valid in Desktop. Use the [Classic variable guide](https://learn.microsoft.com/en-us/power-automate/desktop-flows/variable-manipulation) for product context.

Use trusted fragments for [SQL](database.md) and [script source](dotnet-script.md). A literal `LIKE '%Product%'` becomes `LIKE \'%%Product%%\'` in the Robin text envelope. SQL quoting and script syntax still belong to their respective languages. Use typed script parameters for data and bound database parameters where available.
