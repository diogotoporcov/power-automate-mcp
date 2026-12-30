"""Public contracts for classic Robin fragments."""

from typing import Annotated, Literal, get_args

from pydantic import (
    AfterValidator,
    Discriminator,
    Field,
    JsonValue,
    Tag,
    WithJsonSchema,
    field_validator,
)

from .models import ActionId, Contract

MAX_ACTIONS = 500
MAX_TEXT = 32768
MAX_DEPTH = 12
MAX_BYTES = 512 * 1024

type Name = Annotated[str, Field(pattern=r"^[A-Za-z][A-Za-z0-9_]*$", max_length=128)]
type ScopedName = Annotated[
    str, Field(pattern=r"^(?:[Gg][Ll][Oo][Bb][Aa][Ll]\.)?[A-Za-z][A-Za-z0-9_]{0,127}$")
]
type Text = Annotated[str, Field(max_length=MAX_TEXT)]
_INT_MIN = -(2**31)
_INT_MAX = 2**31 - 1
type Integer = Annotated[int, Field(ge=_INT_MIN, le=_INT_MAX)]
type Index = Annotated[Integer, Field(ge=0)]


def _check_integral_float(value: float) -> float:
    # JSON Schema classifies 1 and 1.0 as the same mathematical integer.
    if value.is_integer() and not _INT_MIN <= value <= _INT_MAX:
        raise ValueError("Integral number outside the signed 32-bit range")

    return value


class Variable(Contract):
    """Read a variable by identifier."""

    var: ScopedName


type ExpressionBody = Annotated[str, Field(min_length=1, max_length=512)]


class Expression(Contract):
    """Supply a Classic expression body without outer percent signs."""

    expr: ExpressionBody


class LongExpression(Expression):
    """Spell the expression key in full."""

    expr: ExpressionBody = Field(alias="expression")


def _value_tag(value: object) -> str:
    if isinstance(value, dict):
        if "expression" in value:
            return "long_expression"

        if "var" not in value and "expr" not in value:
            return "unsupported"

        return "reference" if "var" in value else "short_expression"

    if isinstance(value, LongExpression):
        return "long_expression"

    if isinstance(value, Variable | Expression):
        return "reference" if isinstance(value, Variable) else "short_expression"

    return type(value).__name__


type Value = Annotated[
    Annotated[Text, Tag("str")]
    | Annotated[LongExpression, Tag("long_expression")]
    | Annotated[Integer, Tag("int")]
    | Annotated[
        float,
        Field(allow_inf_nan=False),
        AfterValidator(_check_integral_float),
        WithJsonSchema({"type": "number", "not": {"type": "integer"}}),
        Tag("float"),
    ]
    | Annotated[bool, Tag("bool")]
    | Annotated[Variable, Tag("reference")]
    | Annotated[Expression, Tag("short_expression")],
    Discriminator(_value_tag),
]


type Segment = Annotated[
    Annotated[Text, Tag("str")]
    | Annotated[Expression, Tag("short_expression")]
    | Annotated[LongExpression, Tag("long_expression")],
    Discriminator(_value_tag),
]
type TextComposition = Annotated[
    list[Segment],
    Field(
        min_length=1,
        max_length=MAX_ACTIONS,
        description="Join literal strings and expr objects as text, even with one segment.",
    ),
]


def _input_tag(value: object) -> str:
    return "composition" if isinstance(value, list) else "standalone"


type InputValue = Annotated[
    Annotated[Value, Tag("standalone")] | Annotated[TextComposition, Tag("composition")],
    Discriminator(_input_tag),
]


class Metadata(Contract):
    """Apply occurrence properties only to supported assignments."""

    enabled: bool = True
    logging: bool | None = None
    name: str | None = Field(None, max_length=128)
    note: str | None = Field(None, max_length=1024)


class Assignment(Contract):
    """Assign a value, a Classic expression or an ordered text composition."""

    action: Literal["set"]
    variable: ScopedName
    value: InputValue
    metadata: Metadata = Field(default_factory=Metadata)


class Comment(Contract):
    """Choose comment delimiters from the text."""

    action: Literal["comment"]
    text: Text


class Wait(Contract):
    """Wait a positive whole or fractional number of seconds."""

    action: Literal["wait"]
    seconds: (
        Annotated[int, Field(gt=0, le=2147483647)]
        | Annotated[float, Field(gt=0, le=2147483647, allow_inf_nan=False)]
    )


class DesktopFlow(Contract):
    """Use the exact flow name and FlowId from a Designer copy."""

    id: str = Field(pattern=r"^[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}$")
    name: str = Field(min_length=1, max_length=512, pattern=r"^[^\r\n]+$")


class FlowFields(Contract):
    """Use the argument names after @ in the copied action."""

    desktop_flow: DesktopFlow
    inputs: dict[Name, InputValue] = Field(default_factory=dict, max_length=64)


class RunFields(FlowFields):
    """Choose whether to wait for output bindings."""

    wait_for_flow_to_complete: bool = True


class TestFlow(Contract):
    """Test a desktop flow and bind enabled outputs."""

    action: Literal["language_constructs.run_test_flow"]
    parameters: FlowFields
    outputs: dict[Name, ScopedName] = Field(default_factory=dict, max_length=64)


class RunFlow(Contract):
    """Bind enabled outputs only when waiting for completion."""

    action: Literal["language_constructs.run_flow"]
    parameters: RunFields
    outputs: dict[Name, ScopedName] = Field(default_factory=dict, max_length=64)


class Call(Contract):
    """Call a subflow with named input values and output bindings."""

    action: Literal["run_subflow"]
    subflow: Name
    inputs: dict[Name, InputValue] = Field(default_factory=dict, max_length=64)
    outputs: dict[Name, ScopedName] = Field(default_factory=dict, max_length=64)


class Region(Contract):
    """Group actions without adding indentation."""

    action: Literal["region"]
    name: str = Field(min_length=1, max_length=128)
    body: "Body"


type Comparison = Literal["=", "<>", "<", ">", "<=", ">="]
type Predicate = Literal[
    "contains", "not_contains", "starts_with", "not_starts_with", "ends_with", "not_ends_with"
]
type Unary = Literal["is_empty", "is_not_empty", "is_blank", "is_not_blank"]


class Condition(Contract):
    """Test a value or compare two operands."""

    left: Value
    operator: Comparison | Predicate | Unary
    right: Value | None = None
    ignore_case: bool = False


class Branch(Contract):
    """Guard a nonempty branch."""

    condition: Condition
    then: "Body"


class Conditional(Branch):
    """Emit a complete IF with ordered alternatives."""

    action: Literal["if"]
    else_if: list[Branch] = Field(default_factory=list, max_length=MAX_ACTIONS)
    otherwise: "Body" = Field(default_factory=list, alias="else")


class Case(Contract):
    """Match one ordered alternative against the switch operand."""

    operator: Comparison | Predicate | Unary
    value: Value | None = None
    ignore_case: bool = False
    body: "Body"


class Switch(Contract):
    """Select a branch with an optional fallback."""

    action: Literal["switch"]
    value: Value
    cases: list[Case] = Field(min_length=1, max_length=MAX_ACTIONS)
    default: "Body" = Field(default_factory=list)


class While(Contract):
    """Test a condition before each iteration."""

    action: Literal["loop_condition"]
    condition: Condition
    body: "Body"


class LoopControl(Contract):
    """Transfer control to the nearest enclosing loop."""

    action: Literal["exit_loop", "next_loop"]


class Process(Contract):
    """Guard a body with a native catalog predicate."""

    action: Literal[
        "if_system.if_process",
        "if_file.if_file",
        "if_folder.if_folder_exists",
        "if_services.if_service",
        "if_flow_control.if_safe_stop",
    ]
    parameters: dict[str, InputValue] = Field(max_length=64)
    then: "Body"
    otherwise: "Body" = Field(default_factory=list, alias="else")


class Loop(Contract):
    """Count in either direction with a nonzero step."""

    action: Literal["loop"]
    index: Name
    start: Integer | Variable = Field(alias="from")
    to: Integer | Variable
    step: Integer | Variable
    body: "Body"


def _collection_tag(value: object) -> str:
    return "items" if isinstance(value, list) else "reference"


class Each(Contract):
    """Iterate over a literal list or a named collection."""

    action: Literal["for_each"]
    item: Name
    values: Annotated[
        Annotated[list[Integer | Text], Field(min_length=1, max_length=500), Tag("items")]
        | Annotated[Variable, Tag("reference")],
        Discriminator(_collection_tag),
    ]
    body: "Body"


class Jump(Contract):
    """Select a label in the current fragment as the recovery target."""

    go_to: Name


class Retry(Contract):
    """Configure the retry limit and optional exponential backoff."""

    count: Annotated[int, Field(gt=0, le=_INT_MAX)]
    wait: Annotated[int, Field(ge=0, le=_INT_MAX)]
    exponential: bool = False
    minimum: Annotated[int, Field(ge=0, le=_INT_MAX)] | None = None
    maximum: Annotated[int, Field(ge=0, le=_INT_MAX)] | None = None


class Block(Contract):
    """Handle errors in a complete block."""

    action: Literal["block"]
    name: Name
    handler: (
        Literal["throw_error", "next_action", "repeat_action", "repeat_block", "end_block"] | Jump
    )
    retry: Retry | None = None
    body: "Body"


class Label(Contract):
    """Declare a unique local destination."""

    action: Literal["label"]
    name: Name


class Goto(Contract):
    """Jump to a local label in this body or an enclosing body."""

    action: Literal["go_to"]
    label: Name


class Return(Contract):
    """Leave the current subflow."""

    action: Literal["exit_subflow"]


class Stop(Contract):
    """Finish the flow, optionally reporting an error."""

    action: Literal["stop_flow"]
    message: Text | Variable | None = None


class LastError(Contract):
    """Bind the most recent flow error, optionally clearing it."""

    action: Literal["get_last_error"]
    variable: Name
    reset: bool = False


class EventWait(Contract):
    """Wait for a file or service event with an optional timeout in seconds."""

    action: Literal["wait_file.wait_for_file", "wait_services.wait_for_service"]
    parameters: dict[str, InputValue] = Field(max_length=64)
    timeout_seconds: Annotated[int, Field(gt=0, le=_INT_MAX)] | Variable | None = None


class FilterRule(Contract):
    """Compare each item and join subsequent tests with an explicit connective."""

    operator: Comparison | Predicate | Unary
    value: Value | None = None
    join: Literal["and", "or"] | None = None


class FilterFields(Contract):
    """Filter a list using ordered conditions."""

    list_to_filter: Variable
    filter_parameters: Annotated[list[FilterRule], Field(min_length=1, max_length=MAX_ACTIONS)]
    ignore_case: bool = False


class FilterOutput(Contract):
    """Bind a fresh list."""

    filtered_list: Name


class Filter(Contract):
    """Apply a bounded rule table to the source collection."""

    action: Literal["variables.filter_list"]
    parameters: FilterFields
    outputs: FilterOutput


type CardText = Text | Variable | LongExpression | Expression | TextComposition


class Card(Contract):
    """Supply a PAD Adaptive Card with ordered components and unique IDs."""

    type: Literal["AdaptiveCard"]
    version: Literal["1.4"]
    id: Literal["AdaptiveCard"] = "AdaptiveCard"
    background: CardText | dict[str, JsonValue] | None = Field(
        None,
        alias="backgroundImage",
        description="Image URL or object with url and literal layout options.",
    )
    body: list[dict[str, JsonValue]] = Field(
        max_length=MAX_ACTIONS,
        description=(
            "TextBlock, Image or Input.Text, Number, Date, Time, Toggle, ChoiceSet or File. "
            "Each needs type and id."
        ),
    )
    actions: list[dict[str, JsonValue]] = Field(
        min_length=1,
        max_length=MAX_ACTIONS,
        description="Action.Submit or Action.OpenUrl with type and id.",
    )
    form_title: CardText | None = Field(None, alias="FormTitle")
    min_height: Text | None = Field(None, alias="minHeight")
    alignment: Literal["top", "center", "bottom"] | None = Field(
        None, alias="verticalContentAlignment"
    )


class CardFields(Contract):
    """Supply a structured card without accepting a raw template."""

    card_template_json: Card


class CardOutput(Contract):
    """Bind the submitted object and button ID."""

    custom_form_data: ScopedName | None = None
    button_pressed: ScopedName | None = None


class CustomDialog(Contract):
    """Collect form data and a submit button ID using a PAD Adaptive Card."""

    action: Literal["display.show_custom_dialog"]
    parameters: CardFields
    outputs: CardOutput = Field(default_factory=CardOutput)


class TableLiteral(Contract):
    """Create a table with ordered headers and rows of equal width."""

    kind: Literal["table"]
    columns: list[Text]
    rows: list[list[Value]]


class TableRow(Contract):
    """Supply cells for a single inserted row."""

    kind: Literal["row"]
    cells: list[Value]


type ColumnSelector = Annotated[Text, Field(min_length=1)] | Index | Variable


class TableFilterRule(Contract):
    """Compare one column and connect subsequent rules with AND or OR."""

    column: ColumnSelector
    operator: (
        Comparison
        | Literal[
            "contains",
            "not_contains",
            "starts_with",
            "not_starts_with",
            "ends_with",
            "not_ends_with",
            "is_empty",
            "is_not_empty",
            "is_blank",
            "is_not_blank",
        ]
    )
    value: Value | None = None
    join: Literal["and", "or"] | None = None


class TableFilters(Contract):
    """Supply the ordered rules for filtering a data table."""

    kind: Literal["table_filters"]
    rules: Annotated[list[TableFilterRule], Field(min_length=1)]


class TableJoinRule(Contract):
    """Compare one column from each input table."""

    left: ColumnSelector
    operator: Comparison
    right: ColumnSelector


class TableJoin(Contract):
    """Supply the ordered column comparisons for joining two data tables."""

    kind: Literal["table_join"]
    rules: Annotated[list[TableJoinRule], Field(min_length=1)]


class DotNetParameter(Contract):
    """Declare a script identifier and its Designer type."""

    name: Name
    type: Literal[
        "string",
        "boolean",
        "datatable",
        "datetime",
        "decimal",
        "double",
        "dynamic",
        "integer",
        "list",
        "long",
    ]


class DotNetInput(DotNetParameter):
    """Pass a value into the script."""

    direction: Literal["in"]
    input: Value


class DotNetOutput(DotNetParameter):
    """Bind a script result to a PAD variable."""

    direction: Literal["out"]
    output: Name


class DotNetInOut(DotNetParameter):
    """Pass a value and bind its updated result."""

    direction: Literal["in_out"]
    input: Value
    output: Name


class DotNetParameters(Contract):
    """Expand ordered script parameters into dynamic Robin arguments."""

    kind: Literal["dotnet_parameters"]
    items: list[
        Annotated[DotNetInput | DotNetOutput | DotNetInOut, Field(discriminator="direction")]
    ]


type Compound = Annotated[
    TableLiteral | TableRow | TableFilters | TableJoin | DotNetParameters,
    Field(discriminator="kind"),
]


class ElementReference(Contract):
    """One complete native control operand, supplied verbatim without a repository."""

    element_ref: str = Field(
        max_length=MAX_TEXT,
        json_schema_extra={"not": {"pattern": r"[\r\n]|^[iI][mM][gG][rR][eE][pP][oO]\["}},
        pattern=r"^[^\W\d]\w*(?:\['(?:[^'\\\x00-\x1f\x7f-\x9f\u2028\u2029]|\\['\\])+'\])+$",
        repr=False,
    )

    @field_validator("element_ref")
    @classmethod
    def control_symbol(cls, value: str) -> str:
        """Reserve the native image repository without rewriting other symbols."""
        if value.partition("[")[0].lower() == "imgrepo":
            raise ValueError("Expected a native control operand")

        return value


class ImageReferences(Contract):
    """Reference images already stored in the destination flow, in search order."""

    image_refs: list[
        Annotated[
            str,
            Field(
                max_length=MAX_TEXT,
                pattern=r"^imgrepo\['(?:[^'\\\x00-\x1f\x7f-\x9f\u2028\u2029]|\\['\\])+'\]$",
                json_schema_extra={"not": {"pattern": r"[\r\n]"}},
            ),
        ]
    ] = Field(min_length=1, max_length=MAX_ACTIONS, repr=False)


def _argument_tag(value: object) -> str:
    if isinstance(value, ImageReferences) or (isinstance(value, dict) and "image_refs" in value):
        return "image_operands"

    if isinstance(value, ElementReference) or (isinstance(value, dict) and "element_ref" in value):
        return "control_operand"

    if isinstance(value, dict) and "kind" in value:
        return "compound_argument"

    if isinstance(value, TableLiteral | TableRow | TableFilters | TableJoin | DotNetParameters):
        return "compound_argument"

    return "scalar_argument"


type Argument = Annotated[
    Annotated[InputValue, Tag("scalar_argument")]
    | Annotated[Compound, Tag("compound_argument")]
    | Annotated[ElementReference, Tag("control_operand")]
    | Annotated[ImageReferences, Tag("image_operands")],
    Discriminator(_argument_tag),
]


_Predicate = Literal[
    "if_ocr.if_text_on_screen",
    "if_ui_automation.if_image",
    "if_ui_automation.if_remote_desktop_is_available",
    "if_ui_automation.if_window",
    "if_ui_automation.if_window_contains",
    "if_web_automation.if_web_page_contains",
]
_Wait = Literal[
    "wait_ocr.wait_for_text_on_screen",
    "wait_ui_automation.wait_for_image",
    "wait_ui_automation.wait_for_remote_desktop",
    "wait_ui_automation.wait_for_window",
    "wait_ui_automation.wait_for_window_content",
    "wait_web_automation.wait_for_web_page_content",
]


class Conventional(Contract):
    """Bind canonical parameter and output IDs using a reviewed catalog variant."""

    action: ActionId = Field(
        max_length=501,
        json_schema_extra={
            "not": {
                "enum": [
                    *get_args(_Predicate),
                    *get_args(_Wait),
                    "if_system.if_process",
                    "if_file.if_file",
                    "if_folder.if_folder_exists",
                    "if_services.if_service",
                    "if_flow_control.if_safe_stop",
                    "wait_file.wait_for_file",
                    "wait_services.wait_for_service",
                    "variables.filter_list",
                    "display.show_custom_dialog",
                    "language_constructs.run_test_flow",
                    "language_constructs.run_flow",
                    "scripting.run_dot_net_script",
                ]
            }
        },
    )
    parameters: dict[str, Argument] = Field(default_factory=dict, max_length=64)
    outputs: dict[str, Name] = Field(default_factory=dict, max_length=64)


class CatalogCondition(Conventional):
    """Run a branch using a native predicate and its optional output bindings."""

    action: _Predicate
    then: "Body"
    otherwise: "Body" = Field(default_factory=list, alias="else")


class CatalogWait(Conventional):
    """Wait for a native condition and bind any results on success."""

    action: _Wait
    timeout_seconds: Annotated[int, Field(gt=0, le=_INT_MAX)] | Variable | None = None


class ScriptMetadata(Contract):
    """Attach an action note independently of the script description."""

    note: Annotated[str, Field(max_length=1024)] = ""


class DotNetScript(Conventional):
    """Use the catalog bindings and the reviewed occurrence properties for Run .NET script."""

    action: Literal["scripting.run_dot_net_script"]
    metadata: ScriptMetadata = Field(default_factory=ScriptMetadata)


def _action_tag(value: object) -> str:
    key = value.get("action") if isinstance(value, dict) else getattr(value, "action", None)

    if isinstance(key, str) and key in ("next_loop", "exit_loop"):
        return "loop_control"

    if key in (
        "if_file.if_file",
        "if_folder.if_folder_exists",
        "if_services.if_service",
        "if_flow_control.if_safe_stop",
    ):
        return "node_if_system.if_process"

    if key in ("wait_file.wait_for_file", "wait_services.wait_for_service"):
        return "event_wait"

    if key in get_args(_Predicate):
        return "catalog_predicate"

    if key in get_args(_Wait):
        return "catalog_wait"

    special = (
        "label",
        "go_to",
        "exit_subflow",
        "stop_flow",
        "get_last_error",
        "variables.filter_list",
        "display.show_custom_dialog",
        "language_constructs.run_test_flow",
        "language_constructs.run_flow",
        "scripting.run_dot_net_script",
        "set",
        "comment",
        "wait",
        "run_subflow",
        "region",
        "if",
        "loop",
        "for_each",
        "block",
        "switch",
        "loop_condition",
        "if_system.if_process",
    )

    return "node_" + key if isinstance(key, str) and key in special else "conventional"


type Node = Annotated[
    Annotated[Assignment, Tag("node_set")]
    | Annotated[Comment, Tag("node_comment")]
    | Annotated[Wait, Tag("node_wait")]
    | Annotated[Call, Tag("node_run_subflow")]
    | Annotated[RunFlow, Tag("node_language_constructs.run_flow")]
    | Annotated[TestFlow, Tag("node_language_constructs.run_test_flow")]
    | Annotated[Region, Tag("node_region")]
    | Annotated[Conditional, Tag("node_if")]
    | Annotated[Loop, Tag("node_loop")]
    | Annotated[Each, Tag("node_for_each")]
    | Annotated[Switch, Tag("node_switch")]
    | Annotated[While, Tag("node_loop_condition")]
    | Annotated[LoopControl, Tag("loop_control")]
    | Annotated[Process, Tag("node_if_system.if_process")]
    | Annotated[CatalogCondition, Tag("catalog_predicate")]
    | Annotated[CatalogWait, Tag("catalog_wait")]
    | Annotated[Label, Tag("node_label")]
    | Annotated[Goto, Tag("node_go_to")]
    | Annotated[Return, Tag("node_exit_subflow")]
    | Annotated[Stop, Tag("node_stop_flow")]
    | Annotated[LastError, Tag("node_get_last_error")]
    | Annotated[EventWait, Tag("event_wait")]
    | Annotated[Filter, Tag("node_variables.filter_list")]
    | Annotated[CustomDialog, Tag("node_display.show_custom_dialog")]
    | Annotated[Block, Tag("node_block")]
    | Annotated[DotNetScript, Tag("node_scripting.run_dot_net_script")]
    | Annotated[Conventional, Tag("conventional")],
    Discriminator(_action_tag),
]
type Body = Annotated[list[Node], Field(min_length=1, max_length=MAX_ACTIONS)]


class Context(Contract):
    """Treat undeclared dependencies as external unless complete is true."""

    variables: list[ScopedName] = Field(default_factory=list, max_length=500)
    subflows: list[Name] = Field(default_factory=list, max_length=500)
    complete: bool = False


def _shape(value: object) -> str:
    return "batch" if isinstance(value, list) else "single"


class Request(Contract):
    """Serialize one action or a batch without accessing the Designer."""

    actions: Annotated[
        Annotated[Body, Tag("batch")] | Annotated[Node, Tag("single")], Discriminator(_shape)
    ] = Field(
        description="One action or a nonempty batch. "
        "Use strings for literal text, expr for values and lists of strings "
        "and expr objects for mixed text.",
        examples=[{"action": "set", "variable": "Customer", "value": "João"}],
    )
    context: Context = Field(
        default_factory=Context, description="Known names and optional closed-world checking."
    )
    separator: Literal["crlf", "lf"] = Field(
        "crlf", description="Generated line separator, without a trailing newline."
    )


class Dependencies(Contract):
    """List names in first-use order, preserving exact spelling."""

    variables: list[str] = Field(default_factory=list)
    subflows: list[str] = Field(default_factory=list)
    used: list[str] = Field(default_factory=list)
    produced: list[str] = Field(default_factory=list)
    unresolved_variables: list[str] = Field(default_factory=list)
    unresolved_subflows: list[str] = Field(default_factory=list)


class Diagnostic(Contract):
    """Report a safe failure at the nearest disclosable JSON Pointer."""

    code: str
    path: str
    message: str


class CompatibilityWarning(Diagnostic):
    """Report a possible runtime incompatibility without blocking authoring."""


class Result(Contract):
    """Return a complete Robin fragment or one blocking diagnostic."""

    status: Literal["complete", "invalid"] = Field(description="Serialization outcome.")
    robin: str | None = Field(description="Complete classic Robin fragment, null on failure.")
    action_count: int = Field(
        0, description="Number of JSON action nodes including nested bodies on success."
    )
    logical_count: int = Field(
        0, description="Logical positions including generated block margins."
    )
    line_count: int = Field(
        0, description="Physical lines including handlers, directives and literal breaks."
    )
    dependencies: Dependencies = Field(
        default_factory=Dependencies, description="Reads, writes and external requirements."
    )
    diagnostics: list[Diagnostic] = Field(
        default_factory=list, description="First blocking issue, empty on success."
    )
    warnings: list[CompatibilityWarning] = Field(
        default_factory=list, description="Nonblocking compatibility notices, empty on failure."
    )


Request.model_rebuild()
