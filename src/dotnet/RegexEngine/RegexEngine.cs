using System.Text;
using System.Text.RegularExpressions;

namespace PowerAutomateMcp.Native.RegularExpressions;

internal static class RegexEngine
{
    private const int MaxGroups = 64;
    private const int MaxCaptureSlots = 1024;
    private const int MaxOutputUtf16Units = 65536;

    private sealed class LimitException : Exception;

    private static RegexOptions Options(Request request) =>
        (request.IgnoreCase ? RegexOptions.IgnoreCase : 0)
        | (request.Multiline ? RegexOptions.Multiline : 0)
        | (request.Singleline ? RegexOptions.Singleline : 0)
        | (request.ExplicitCapture ? RegexOptions.ExplicitCapture : 0)
        | (request.IgnorePatternWhitespace ? RegexOptions.IgnorePatternWhitespace : 0)
        | (request.CultureInvariant ? RegexOptions.CultureInvariant : 0);

    /// <summary>Execute one validated request. Parse offsets and lengths are UTF-16 units.</summary>
    internal static Reply Run(Request request)
    {
        bool compiled = false;

        try
        {
            var regex = new Regex(
                request.Pattern,
                Options(request),
                TimeSpan.FromMilliseconds(request.TimeoutMs)
            );
            compiled = true;

            var numbers = regex.GetGroupNumbers();

            if (numbers.Length - 1 > MaxGroups)
            {
                throw new LimitException();
            }

            if (request.Text is not null && request.Replacement is not null)
            {
                return Replace(regex, request, request.Text, request.Replacement);
            }

            var groups = numbers
                .Skip(1)
                .Select(n => new GroupInfo(n, regex.GroupNameFromNumber(n)))
                .ToArray();

            return request.Text is null
                ? new Reply("OK", true, Groups: groups)
                : Find(regex.Match(request.Text, request.StartAt), groups, request.Limit);
        }
        catch (RegexParseException error)
        {
            try
            {
                CheckUnicode(error.Message);
            }
            catch (EncoderFallbackException)
            {
                return InvalidUnicode();
            }

            return new Reply(
                compiled ? "INVALID_REPLACEMENT" : "INVALID_PATTERN",
                compiled,
                new Diagnostic(
                    nameof(RegexParseException),
                    error.Message,
                    error.Offset,
                    error.Error.ToString()
                )
            );
        }
        catch (RegexMatchTimeoutException)
        {
            return new Reply(
                "TIMEOUT",
                true,
                new Diagnostic(nameof(RegexMatchTimeoutException), "Native regex search timed out.")
            );
        }
        catch (LimitException)
        {
            return new Reply(
                "LIMIT",
                true,
                new Diagnostic("ResultLimit", "Group, capture or output budget exceeded.")
            );
        }
        catch (EncoderFallbackException)
        {
            return InvalidUnicode();
        }
    }

    private static Reply InvalidUnicode() =>
        new Reply(
            "INVALID_UNICODE",
            true,
            new Diagnostic("UnicodeError", "A result contains an unpaired UTF-16 surrogate.")
        );

    private static readonly UTF8Encoding StrictUtf8 = new(false, true);

    private static string CheckUnicode(string value)
    {
        _ = StrictUtf8.GetByteCount(value);

        return value;
    }

    private static Reply Find(Match current, GroupInfo[] groups, int limit)
    {
        var hits = new List<Hit>();
        int remaining = MaxOutputUtf16Units;
        int slots = MaxCaptureSlots;

        string Read(Capture capture)
        {
            remaining -= capture.Length;

            if (remaining < 0)
            {
                throw new LimitException();
            }

            return CheckUnicode(capture.Value);
        }

        while (current.Success)
        {
            var values = new GroupValue[groups.Length];

            for (int i = 0; i < groups.Length; i++)
            {
                var info = groups[i];
                var group = current.Groups[info.Number];
                slots -= Math.Max(1, group.Captures.Count);

                if (slots < 0)
                {
                    throw new LimitException();
                }

                var captures = group
                    .Captures.Select(c => new SpanValue(Read(c), c.Index, c.Length))
                    .ToArray();

                values[i] = new GroupValue(
                    info.Number,
                    info.Name,
                    group.Success,
                    Read(group),
                    group.Index,
                    group.Length,
                    captures
                );
            }

            hits.Add(new Hit(Read(current), current.Index, current.Length, values));

            if (hits.Count == limit)
            {
                break;
            }

            current = current.NextMatch();
        }

        return new Reply(
            "OK",
            true,
            Matched: hits.Count > 0,
            MatchCount: hits.Count,
            Matches: hits,
            LimitReached: hits.Count == limit
        );
    }

    private static Reply Replace(Regex regex, Request request, string text, string template)
    {
        if (request.ActivateEscapeSequences)
        {
            template = ReplacementProcessor.Prepare(template);
        }

        // Count zero parses even on a miss, without searching the input.
        regex.Replace("", template, 0, 0);

        var output = new StringBuilder();
        int offset = 0;
        int count = 0;
        var current = regex.Match(text, request.StartAt);

        void Append(ReadOnlySpan<char> value)
        {
            if (value.Length > MaxOutputUtf16Units - output.Length)
            {
                throw new LimitException();
            }

            output.Append(value);
        }

        while (current.Success)
        {
            Append(text.AsSpan(offset, current.Index - offset));
            Append(current.Result(template));
            offset = current.Index + current.Length;
            count++;

            if (count == request.Limit)
            {
                break;
            }

            current = current.NextMatch();
        }

        // Adjacent expansions or the untouched suffix can complete a surrogate pair.
        Append(text.AsSpan(offset));

        return new Reply(
            "OK",
            true,
            Matched: count > 0,
            ReplacementCount: count,
            Result: CheckUnicode(output.ToString()),
            LimitReached: count == request.Limit
        );
    }
}
