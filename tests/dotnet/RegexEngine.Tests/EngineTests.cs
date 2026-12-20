using System.Globalization;
using System.Text.Json;
using System.Text.RegularExpressions;

namespace PowerAutomateMcp.Native.RegularExpressions.Tests;

public sealed class EngineTests
{
    private static Request Query(string pattern, string text, string? replacement = null) =>
        new(
            Request.ContractVersion,
            replacement is null ? "match" : "replace",
            pattern,
            IgnoreCase: false,
            Multiline: false,
            Singleline: false,
            ExplicitCapture: false,
            IgnorePatternWhitespace: false,
            CultureInvariant: false,
            Text: text,
            Replacement: replacement
        );

    [Fact]
    public void CompareDesktopCasesWithDirectRegex()
    {
        using var data = JsonDocument.Parse(
            File.ReadAllBytes(Path.Combine(AppContext.BaseDirectory, "regex.json"))
        );
        var cases = data.RootElement.GetProperty("main");
        Assert.Equal(70, cases.GetArrayLength());

        foreach (var row in cases.EnumerateArray())
        {
            var pattern = row[0].GetString()!;
            var text = row[1].GetString()!;
            var template = row[3].GetString()!;
            var options = row[2].GetBoolean() ? RegexOptions.IgnoreCase : RegexOptions.None;

            if (pattern == "i")
            {
                options |= RegexOptions.CultureInvariant;
            }

            var regex = new Regex(pattern, options, TimeSpan.FromMilliseconds(250));
            Assert.Equal(
                row[4].EnumerateArray().Select(x => x.GetInt32()),
                regex.Matches(text).Select(x => x.Index)
            );
            Assert.Equal(row[5].GetString(), regex.Replace(text, template));
            Assert.Equal(
                row[6].GetString(),
                regex.Replace(text, ReplacementProcessor.Prepare(template))
            );
        }
    }

    [Fact]
    public void CompareDesktopReplacementsWithBothEscapeSettings()
    {
        using var data = JsonDocument.Parse(
            File.ReadAllBytes(Path.Combine(AppContext.BaseDirectory, "regex.json"))
        );
        var cases = data.RootElement.GetProperty("extra");
        Assert.Equal(258, cases.GetArrayLength());

        foreach (var row in cases.EnumerateArray())
        {
            var request = Query(row[0].GetString()!, row[1].GetString()!, row[2].GetString()) with
            {
                ActivateEscapeSequences = row[3].GetBoolean(),
            };
            var reply = RegexEngine.Run(request);
            var expected = row[4].GetString();

            Assert.Equal(expected is null ? "INVALID_REPLACEMENT" : "OK", reply.Status);
            Assert.Equal(expected, reply.Result);
        }
    }

    [Theory]
    [InlineData("en-US", 3)]
    [InlineData("pt-BR", 3)]
    [InlineData("tr-TR", 2)]
    [InlineData("", 2)]
    public void RespectCulture(string name, int count)
    {
        var original = CultureInfo.CurrentCulture;

        try
        {
            CultureInfo.CurrentCulture = CultureInfo.GetCultureInfo(name);
            var query = Query("i", "Iiİı") with { IgnoreCase = true };

            Assert.Equal(count, RegexEngine.Run(query).MatchCount);
            Assert.Equal(2, RegexEngine.Run(query with { CultureInvariant = true }).MatchCount);
            Assert.True(RegexEngine.Run(Query("ação", "AÇÃO") with { IgnoreCase = true }).Matched);
        }
        finally
        {
            CultureInfo.CurrentCulture = original;
        }
    }

    [Fact]
    public void CountScalarsAndNativeUnitsSeparately()
    {
        var query = Query("(?<a>a)+", "😀aaa") with { StartAt = 2 };
        Assert.True(query.IsValid());
        Assert.False((query with { StartAt = 6 }).IsValid());
        Assert.False((query with { Version = 0 }).IsValid());
        Assert.False((query with { Text = new string('x', 32769) }).IsValid());

        var hit = Assert.Single(RegexEngine.Run(query).Matches!);
        Assert.Equal(2, hit.Index);
        Assert.Equal(3, Assert.Single(hit.Groups).Captures.Length);

        Assert.Equal("😀", RegexEngine.Run(Query(".", "😀", "$&")).Result);
        Assert.Equal("INVALID_UNICODE", RegexEngine.Run(Query(".", "😀")).Status);
        Assert.Equal(
            "INVALID_UNICODE",
            RegexEngine.Run(Query(".", "😀", "") with { Limit = 1 }).Status
        );
    }

    [Fact]
    public void CheckPrivateJsonBeforeAndAfterExecution()
    {
        var request = Query("(?<value>.)", "a");
        var data = JsonSerializer.SerializeToUtf8Bytes(request, WireJson.Default.Request);
        var parsed = JsonSerializer.Deserialize(data, WireJson.Default.Request);

        Assert.NotNull(parsed);
        Assert.Equal(request, parsed);
        Assert.True(parsed.IsValid());
        Assert.False((request with { Limit = 257 }).IsValid());
        Assert.False((request with { TimeoutMs = 0 }).IsValid());
        Assert.False((request with { Operation = "delete" }).IsValid());
        Assert.False((request with { Pattern = new string('a', 2049) }).IsValid());
        Assert.False(Query("a", "b", new string('x', 513)).IsValid());
        Assert.True(Query("", "", "").IsValid());

        var envelope = new Envelope(RegexEngine.Run(parsed));
        var json = JsonSerializer.SerializeToUtf8Bytes(envelope, WireJson.Default.Envelope);
        using var document = JsonDocument.Parse(json);
        var response = document.RootElement.GetProperty("response");

        Assert.Equal(1, document.RootElement.GetProperty("version").GetInt32());
        Assert.False(response.TryGetProperty("error", out _));
        Assert.Equal(1, response.GetProperty("match_count").GetInt32());
        Assert.Equal(
            "value",
            response
                .GetProperty("matches")[0]
                .GetProperty("groups")[0]
                .GetProperty("name")
                .GetString()
        );
    }

    [Fact]
    public void EnforceGroupAndValueBudgetsIndependently()
    {
        var validate = Query(new string('(', 64) + new string(')', 64), "") with
        {
            Operation = "validate",
            Text = null,
        };

        Assert.True(validate.IsValid());
        Assert.Equal(64, RegexEngine.Run(validate).Groups!.Length);
        Assert.Equal(
            "LIMIT",
            RegexEngine.Run(validate with { Pattern = validate.Pattern + "()" }).Status
        );

        // A single group contributes its capture, its value and the entire hit.
        var match = Query("(a+)", new string('a', 21846));
        Assert.Equal("LIMIT", RegexEngine.Run(match).Status);
        Assert.Equal("OK", RegexEngine.Run(match with { Text = new string('a', 21845) }).Status);
    }

    [Fact]
    public void RejectMalformedUnicodeInNativeDiagnostics()
    {
        var request = Query("a", "b", @"\uD800$999999999999999999") with
        {
            ActivateEscapeSequences = true,
        };

        var reply = RegexEngine.Run(request);

        Assert.Equal("INVALID_UNICODE", reply.Status);
        Assert.Equal("UnicodeError", reply.Error!.Type);
        Assert.DoesNotContain('\uFFFD', reply.Error.Message);
    }

    [Fact]
    public void DistinguishNativeErrorsFromMisses()
    {
        Assert.Equal("INVALID_PATTERN", RegexEngine.Run(Query("(", "a")).Status);
        Assert.False(RegexEngine.Run(Query("a", "b")).Matched);
        Assert.Equal("LIMIT", RegexEngine.Run(Query("(a)+", new string('a', 1025))).Status);
        Assert.Equal("LIMIT", RegexEngine.Run(Query("a", new string('a', 32768), "$_$_$_")).Status);
        Assert.Equal(
            "TIMEOUT",
            RegexEngine
                .Run(Query("^(a+)+$", new string('a', 5000) + "!") with { TimeoutMs = 1 })
                .Status
        );

        var invalid = Query("a", "b", "$999999999999999999");
        var regex = new Regex("a", RegexOptions.None, TimeSpan.FromMilliseconds(250));
        var error = Assert.Throws<RegexParseException>(() =>
            regex.Replace("", invalid.Replacement!, 0, 0)
        );
        var reply = RegexEngine.Run(invalid);

        Assert.Equal("INVALID_REPLACEMENT", reply.Status);
        Assert.Equal(error.Offset, reply.Error!.Position);
        Assert.Equal(error.Error.ToString(), reply.Error.Code);
    }
}
