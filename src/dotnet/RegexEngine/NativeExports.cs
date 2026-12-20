using System.Runtime.CompilerServices;
using System.Runtime.InteropServices;
using System.Text.Json;

namespace PowerAutomateMcp.Native.RegularExpressions;

internal static class NativeExports
{
    private const int MaxInputBytes = 512 * 1024;
    private const int MaxOutputBytes = 2 * 1024 * 1024;

    /// <summary>Return the cdecl ABI revision independently of JSON contract revisions.</summary>
    [UnmanagedCallersOnly(EntryPoint = "pad_regex_abi", CallConvs = [typeof(CallConvCdecl)])]
    internal static int Abi() => 1;

    /// <summary>Run once. All buffers must be valid, disjoint and owned by the caller until return.</summary>
    /// <param name="input">UTF-8 JSON request without terminator.</param>
    /// <param name="length">Input length in bytes, at most 512 KiB.</param>
    /// <param name="output">Writable storage. No pointers are retained.</param>
    /// <param name="capacity">Available bytes, including space for JSON escape expansion.</param>
    /// <param name="written">Writable int32 receiving the number of output bytes on success.</param>
    /// <returns>Zero for a JSON reply, 1 for invalid arguments, 2 for insufficient space,
    /// 3 for an unexpected failure. Managed exceptions never cross this boundary.</returns>
    [UnmanagedCallersOnly(EntryPoint = "pad_regex_run", CallConvs = [typeof(CallConvCdecl)])]
    internal static unsafe int Run(
        byte* input,
        int length,
        byte* output,
        int capacity,
        int* written
    )
    {
        if (written == null)
        {
            return 1;
        }

        *written = 0;

        if (
            input == null
            || output == null
            || length is <= 0 or > MaxInputBytes
            || capacity is <= 0 or > MaxOutputBytes
        )
        {
            return 1;
        }

        try
        {
            var request = JsonSerializer.Deserialize(
                new ReadOnlySpan<byte>(input, length),
                WireJson.Default.Request
            );

            if (request is null || !request.IsValid())
            {
                return 1;
            }

            var reply = RegexEngine.Run(request);
            var bytes = JsonSerializer.SerializeToUtf8Bytes(
                new Envelope(reply),
                WireJson.Default.Envelope
            );

            if (!bytes.AsSpan().TryCopyTo(new Span<byte>(output, capacity)))
            {
                return 2;
            }

            *written = bytes.Length;
            return 0;
        }
        catch (JsonException)
        {
            return 1;
        }
        catch (Exception)
        {
            return 3;
        }
    }
}
