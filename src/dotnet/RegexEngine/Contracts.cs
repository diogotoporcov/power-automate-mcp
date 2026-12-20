using System.Text.Json.Serialization;

namespace PowerAutomateMcp.Native.RegularExpressions;

internal sealed record Request(
    int Version,
    string Operation,
    string Pattern,
    bool IgnoreCase,
    bool Multiline,
    bool Singleline,
    bool ExplicitCapture,
    bool IgnorePatternWhitespace,
    bool CultureInvariant,
    string? Text = null,
    int StartAt = 0,
    int Limit = 100,
    int TimeoutMs = 250,
    string? Replacement = null,
    bool ActivateEscapeSequences = false
)
{
    internal const int ContractVersion = 1;

    // Python counts scalar values. The native start index addresses UTF-16 units.
    internal bool IsValid() =>
        Version == ContractVersion
        && Pattern is not null
        && Pattern.EnumerateRunes().Count() <= 2048
        && Limit is >= 1 and <= 256
        && TimeoutMs is >= 1 and <= 1000
        && StartAt >= 0
        && StartAt <= (Text?.Length ?? 0)
        && (Text is null || Text.EnumerateRunes().Count() <= 32768)
        && Operation switch
        {
            "validate" => Text is null && Replacement is null && !ActivateEscapeSequences,
            "match" => Text is not null && Replacement is null && !ActivateEscapeSequences,
            "replace" => Text is not null
                && Replacement is not null
                && Replacement.EnumerateRunes().Count() <= 512,
            _ => false,
        };
}

internal sealed record GroupInfo(int Number, string Name);

internal sealed record SpanValue(string Value, int Index, int Length);

internal sealed record GroupValue(
    int Number,
    string Name,
    bool Success,
    string Value,
    int Index,
    int Length,
    SpanValue[] Captures
);

internal sealed record Hit(string Value, int Index, int Length, GroupValue[] Groups);

internal sealed record Diagnostic(
    string Type,
    string Message,
    int? Position = null,
    string? Code = null
);

internal sealed record Reply(
    string Status,
    bool Valid,
    Diagnostic? Error = null,
    GroupInfo[]? Groups = null,
    bool? Matched = null,
    int? MatchCount = null,
    List<Hit>? Matches = null,
    bool? LimitReached = null,
    int? ReplacementCount = null,
    string? Result = null
);

internal sealed record Envelope(Reply Response, int Version = Request.ContractVersion);

[JsonSourceGenerationOptions(
    PropertyNamingPolicy = JsonKnownNamingPolicy.SnakeCaseLower,
    DefaultIgnoreCondition = JsonIgnoreCondition.WhenWritingNull,
    UnmappedMemberHandling = JsonUnmappedMemberHandling.Disallow,
    RespectRequiredConstructorParameters = true,
    RespectNullableAnnotations = true,
    AllowDuplicateProperties = false
)]
[JsonSerializable(typeof(Request))]
[JsonSerializable(typeof(Envelope))]
internal sealed partial class WireJson : JsonSerializerContext;
