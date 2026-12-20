using System.Buffers;
using System.Globalization;
using System.Text;

namespace PowerAutomateMcp.Native.RegularExpressions;

internal static class ReplacementProcessor
{
    private static readonly SearchValues<char> HexDigits = SearchValues.Create(
        "0123456789abcdefABCDEF"
    );

    /// <summary>Apply PAD passes before native group expansion, preserving UTF-16 fragments.</summary>
    internal static string Prepare(string template)
    {
        var controls = template
            .Replace(@"\a", "\a", StringComparison.Ordinal)
            .Replace(@"\b", "\b", StringComparison.Ordinal)
            .Replace(@"\f", "\f", StringComparison.Ordinal)
            .Replace(@"\n", "\n", StringComparison.Ordinal)
            .Replace(@"\r", "\r", StringComparison.Ordinal)
            .Replace(@"\t", "\t", StringComparison.Ordinal)
            .Replace(@"\v", "\v", StringComparison.Ordinal);

        var hexadecimal = Decode(controls, 'x', 2);

        return Decode(hexadecimal, 'u', 4);
    }

    private static string Decode(string template, char marker, int width)
    {
        var output = new StringBuilder(template.Length);

        for (int i = 0; i < template.Length; i++)
        {
            if (
                template[i] == '\\'
                && template.Length - i >= width + 2
                && char.ToLowerInvariant(template[i + 1]) == marker
            )
            {
                var digits = template.AsSpan(i + 2, width);

                // Numeric parsers also accept trailing NUL characters.
                if (!digits.ContainsAnyExcept(HexDigits))
                {
                    int unit = int.Parse(
                        digits,
                        NumberStyles.AllowHexSpecifier,
                        CultureInfo.InvariantCulture
                    );

                    output.Append((char)unit);
                    i += width + 1;
                    continue;
                }
            }

            output.Append(template[i]);
        }

        return output.ToString();
    }
}
