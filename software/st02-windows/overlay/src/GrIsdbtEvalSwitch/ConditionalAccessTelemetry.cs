using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;

namespace GrIsdbtEvalSwitch;

internal sealed record InputScrambleInterval(
    long Delta,
    DateTimeOffset UpdatedAtUtc,
    long Sequence);

internal sealed record PcscPresenceObservation(
    DateTimeOffset ObservedAtUtc,
    bool? ReaderConnected,
    bool? CardPresent,
    string State,
    string? SanitizedError,
    string? SessionToken = null,
    bool? BcasRecognized = null,
    string? CardCheckCode = null)
{
    internal static PcscPresenceObservation Unknown(DateTimeOffset observedAtUtc, string error) =>
        new(observedAtUtc, null, null, "unknown", error);
}

internal sealed record TvTestConditionalAccessInterval(
    bool Available,
    bool Fresh,
    DateTimeOffset? UpdatedAtUtc,
    double? DurationSeconds,
    bool ResetDetected,
    ulong? DropDelta,
    ulong? ErrorDelta,
    ulong? ScrambleDelta,
    ulong? ViewerPacketsDelta,
    ulong? ViewerScrambledDelta,
    string? SanitizedError);

internal sealed record ConditionalAccessStatus(
    bool Available,
    bool Synthetic,
    DateTimeOffset UpdatedAtUtc,
    bool? ReaderConnected,
    bool? CardPresent,
    string? CardType,
    bool? CardInitialized,
    string Descrambling,
    string Color,
    string Code,
    string? SanitizedError,
    TvTestConditionalAccessInterval Interval);

internal sealed class ConditionalAccessTelemetryMonitor
{
    internal static readonly TimeSpan DefaultFreshness = TimeSpan.FromSeconds(3);

    private readonly TvTestConditionalAccessIntervalReader _reader;
    private readonly TimeSpan _freshness;
    private readonly object _sync = new();

    internal ConditionalAccessTelemetryMonitor(
        string? telemetryPath = null,
        TimeSpan? freshness = null)
    {
        _freshness = freshness ?? DefaultFreshness;
        if (_freshness <= TimeSpan.Zero)
            throw new ArgumentOutOfRangeException(nameof(freshness));
        _reader = new TvTestConditionalAccessIntervalReader(
            ResolveTelemetryPath(telemetryPath), _freshness);
    }

    internal ConditionalAccessStatus Observe(
        int expectedTvTestProcessId,
        InputScrambleInterval? inputScramble,
        DateTimeOffset nowUtc) =>
        Observe(
            expectedTvTestProcessId,
            inputScramble,
            PcscPresenceProbe.Probe(nowUtc),
            nowUtc);

    internal ConditionalAccessStatus Observe(
        int expectedTvTestProcessId,
        InputScrambleInterval? inputScramble,
        PcscPresenceObservation presence,
        DateTimeOffset nowUtc)
    {
        TvTestConditionalAccessInterval interval;
        lock (_sync)
            interval = _reader.Observe(expectedTvTestProcessId, nowUtc);
        return ConditionalAccessPolicy.Evaluate(interval, inputScramble, presence, nowUtc, _freshness);
    }

    internal void Reset()
    {
        lock (_sync)
            _reader.Reset();
    }

    internal static string ResolveTelemetryPath(string? explicitPath = null)
    {
        if (!string.IsNullOrWhiteSpace(explicitPath))
            return Path.GetFullPath(explicitPath);

        var configured = Environment.GetEnvironmentVariable("LIBRESDR_TVTEST_TELEMETRY");
        return !string.IsNullOrWhiteSpace(configured)
            ? Path.GetFullPath(configured)
            : Path.Combine(AppContext.BaseDirectory, "LibreSDR-scan-state", "receiver-status.json");
    }
}

internal static class ConditionalAccessPolicy
{
    private static readonly TimeSpan FutureTolerance = TimeSpan.FromSeconds(1);

    internal static ConditionalAccessStatus Evaluate(
        TvTestConditionalAccessInterval interval,
        InputScrambleInterval? inputScramble,
        PcscPresenceObservation presence,
        DateTimeOffset nowUtc,
        TimeSpan freshness)
    {
        if (presence.ReaderConnected is false)
            return Status("red", "no_reader", "not_checked", presence, interval);
        if (presence.ReaderConnected is true && presence.CardPresent is false)
            return Status("red", "no_card", "not_checked", presence, interval);
        if (presence.ReaderConnected is not true || presence.CardPresent is not true)
            return Status("gray", "presence_unknown", "not_checked", presence, interval, available: false);
        if (presence.BcasRecognized is false || presence.CardCheckCode == "bcas_protocol_unsupported")
            return Status("red", presence.CardCheckCode ?? "not_bcas", "not_checked", presence, interval);
        if (presence.BcasRecognized is not true && presence.CardCheckCode is not null)
            return Status("yellow", presence.CardCheckCode, "not_checked", presence, interval);

        var inputFresh = inputScramble is not null &&
            inputScramble.Delta >= 0 &&
            IsFresh(inputScramble.UpdatedAtUtc, nowUtc, freshness);
        var hasInterval = interval.Available && interval.Fresh && interval.DurationSeconds is > 0 &&
            interval.ScrambleDelta is not null && interval.ViewerPacketsDelta is not null &&
            interval.ViewerScrambledDelta is not null;

        if (inputFresh && inputScramble!.Delta > 0 && hasInterval &&
            interval.ViewerPacketsDelta > 0 &&
            interval.ScrambleDelta == 0 && interval.ViewerScrambledDelta == 0)
        {
            return Status(presence.BcasRecognized == true ? "green" : "yellow",
                "descrambling_confirmed", "working", presence, interval);
        }

        var code = !inputFresh ? "input_interval_unavailable"
            : !hasInterval ? "tvtest_interval_unavailable"
            : inputScramble!.Delta == 0 ? "inserted_idle_or_fta"
            : interval.ViewerPacketsDelta == 0 ? "viewer_idle"
            : interval.ScrambleDelta > 0 || interval.ViewerScrambledDelta > 0
                ? "post_descramble_scrambled"
                : "inserted_unconfirmed";
        // Card protocol readiness and stream descrambling are different facts.
        // A valid initialization reply is green even while reception is idle;
        // residual scrambling stays visible in the separate transport metrics.
        if (presence.BcasRecognized == true)
            return Status("green", "bcas_ready", "inserted_unconfirmed", presence, interval);
        return Status("yellow", presence.CardCheckCode ?? code, "inserted_unconfirmed", presence, interval);
    }

    private static bool IsFresh(DateTimeOffset timestamp, DateTimeOffset nowUtc, TimeSpan freshness)
    {
        var age = nowUtc - timestamp;
        return age >= -FutureTolerance && age <= freshness;
    }

    private static ConditionalAccessStatus Status(
        string color,
        string code,
        string descrambling,
        PcscPresenceObservation presence,
        TvTestConditionalAccessInterval interval,
        bool available = true) =>
        new(
            available,
            false,
            presence.ObservedAtUtc,
            presence.ReaderConnected,
            presence.CardPresent,
            presence.BcasRecognized == true ? "B-CAS" : null,
            presence.BcasRecognized,
            descrambling,
            color,
            code,
            presence.SanitizedError,
            interval);
}

internal sealed class TvTestConditionalAccessIntervalReader
{
    internal const string Schema = "libresdr.tvtest.receiver-status/v1";
    private static readonly TimeSpan FutureTolerance = TimeSpan.FromSeconds(1);
    private const ulong UInt32Modulus = (ulong)uint.MaxValue + 1UL;
    private const uint WrapHighWater = 0xF0000000U;
    private const uint WrapLowWater = 0x0FFFFFFFU;

    private readonly string _path;
    private readonly TimeSpan _freshness;
    private TvTestConditionalAccessSample? _previous;
    private TvTestConditionalAccessInterval? _lastInterval;

    internal TvTestConditionalAccessIntervalReader(string path, TimeSpan freshness)
    {
        _path = path;
        _freshness = freshness;
    }

    internal TvTestConditionalAccessInterval Observe(int expectedProcessId, DateTimeOffset nowUtc)
    {
        var read = ReadSample(_path);
        if (read.Sample is null)
            return Unavailable(read.Error);

        var current = read.Sample;
        if (expectedProcessId <= 0 || current.ProcessId != expectedProcessId)
            return Unavailable("wrong_process", current.UpdatedAtUtc);

        var fresh = IsFresh(current.UpdatedAtUtc, nowUtc);
        if (current.Equals(_previous) && _lastInterval is not null)
            return _lastInterval with { Fresh = fresh };

        if (!current.Available)
        {
            _previous = current;
            _lastInterval = new(false, fresh, current.UpdatedAtUtc, null, false,
                null, null, null, null, null, "producer_unavailable");
            return _lastInterval;
        }

        var previous = _previous;
        _previous = current;
        if (previous is null || !previous.Available)
            return Cache(Baseline(current, fresh, false));

        var reset = current.InstanceId != previous.InstanceId ||
            current.Generation != previous.Generation ||
            current.ResetSequence != previous.ResetSequence ||
            current.UpdatedAtUtc <= previous.UpdatedAtUtc;
        if (reset)
            return Cache(Baseline(current, fresh, true));

        if (!TryDelta(previous.Drop, current.Drop, out var drop) ||
            !TryDelta(previous.Error, current.Error, out var error) ||
            !TryDelta(previous.Scramble, current.Scramble, out var scramble) ||
            current.ViewerPackets < previous.ViewerPackets ||
            current.ViewerScrambled < previous.ViewerScrambled)
        {
            return Cache(Baseline(current, fresh, true));
        }

        var duration = (current.UpdatedAtUtc - previous.UpdatedAtUtc).TotalSeconds;
        if (!(duration > 0) || !double.IsFinite(duration))
            return Cache(Baseline(current, fresh, true));

        return Cache(new(
            true,
            fresh,
            current.UpdatedAtUtc,
            duration,
            false,
            drop,
            error,
            scramble,
            current.ViewerPackets - previous.ViewerPackets,
            current.ViewerScrambled - previous.ViewerScrambled,
            null));
    }

    internal void Reset()
    {
        _previous = null;
        _lastInterval = null;
    }

    private TvTestConditionalAccessInterval Cache(TvTestConditionalAccessInterval value)
    {
        _lastInterval = value;
        return value;
    }

    private static TvTestConditionalAccessInterval Baseline(
        TvTestConditionalAccessSample current,
        bool fresh,
        bool reset) =>
        new(true, fresh, current.UpdatedAtUtc, null, reset,
            null, null, null, null, null, reset ? "counter_reset" : "baseline");

    private static TvTestConditionalAccessInterval Unavailable(
        string? error,
        DateTimeOffset? updatedAtUtc = null) =>
        new(false, false, updatedAtUtc, null, false,
            null, null, null, null, null, error ?? "read_error");

    private bool IsFresh(DateTimeOffset timestamp, DateTimeOffset nowUtc)
    {
        var age = nowUtc - timestamp;
        return age >= -FutureTolerance && age <= _freshness;
    }

    private static bool TryDelta(uint previous, uint current, out ulong delta)
    {
        if (current >= previous)
        {
            delta = current - previous;
            return true;
        }

        if (previous >= WrapHighWater && current <= WrapLowWater)
        {
            delta = UInt32Modulus - previous + current;
            return true;
        }

        delta = 0;
        return false;
    }

    private static (TvTestConditionalAccessSample? Sample, string? Error) ReadSample(string path)
    {
        try
        {
            using var stream = new FileStream(
                path,
                FileMode.Open,
                FileAccess.Read,
                FileShare.ReadWrite | FileShare.Delete);
            using var document = JsonDocument.Parse(stream);
            var root = document.RootElement;
            if (root.ValueKind != JsonValueKind.Object ||
                ReadString(root, "schema") != Schema)
                return (null, "incompatible_schema");

            if (!TryReadBoolean(root, "available", out var available) ||
                !TryReadInt32(root, "process_id", out var processId) ||
                !TryReadDateTime(root, "updatedAt", out var updatedAt) ||
                !TryReadUInt64(root, "generation", out var generation) ||
                !TryReadObject(root, "reset", out var reset) ||
                !TryReadUInt64(reset, "sequence", out var resetSequence) ||
                !TryReadObject(root, "cumulative", out var cumulative) ||
                !TryReadUInt32(cumulative, "drop", out var drop) ||
                !TryReadUInt32(cumulative, "error", out var error) ||
                !TryReadUInt32(cumulative, "scramble", out var scramble) ||
                !TryReadObject(root, "postDescramble", out var viewer) ||
                !TryReadUInt64(viewer, "packets", out var viewerPackets) ||
                !TryReadUInt64(viewer, "scrambled", out var viewerScrambled))
                return (null, "invalid_payload");

            var instanceId = ReadString(root, "instance_id");
            if (string.IsNullOrWhiteSpace(instanceId))
                return (null, "invalid_payload");

            return (new(
                available,
                processId,
                updatedAt,
                instanceId,
                generation,
                resetSequence,
                drop,
                error,
                scramble,
                viewerPackets,
                viewerScrambled), null);
        }
        catch (FileNotFoundException)
        {
            return (null, "telemetry_missing");
        }
        catch (DirectoryNotFoundException)
        {
            return (null, "telemetry_missing");
        }
        catch (UnauthorizedAccessException)
        {
            return (null, "telemetry_access_denied");
        }
        catch (JsonException)
        {
            return (null, "invalid_json");
        }
        catch (IOException)
        {
            return (null, "telemetry_io_error");
        }
        catch (ArgumentException)
        {
            return (null, "telemetry_path_invalid");
        }
    }

    private static bool TryReadObject(JsonElement parent, string name, out JsonElement value)
    {
        if (parent.TryGetProperty(name, out value) && value.ValueKind == JsonValueKind.Object)
            return true;
        value = default;
        return false;
    }

    private static bool TryReadBoolean(JsonElement parent, string name, out bool value)
    {
        value = false;
        if (!parent.TryGetProperty(name, out var item) ||
            item.ValueKind is not (JsonValueKind.True or JsonValueKind.False))
            return false;
        value = item.GetBoolean();
        return true;
    }

    private static bool TryReadInt32(JsonElement parent, string name, out int value)
    {
        value = 0;
        return parent.TryGetProperty(name, out var item) &&
            item.ValueKind == JsonValueKind.Number && item.TryGetInt32(out value);
    }

    private static bool TryReadUInt32(JsonElement parent, string name, out uint value)
    {
        value = 0;
        return parent.TryGetProperty(name, out var item) &&
            item.ValueKind == JsonValueKind.Number && item.TryGetUInt32(out value);
    }

    private static bool TryReadUInt64(JsonElement parent, string name, out ulong value)
    {
        value = 0;
        return parent.TryGetProperty(name, out var item) &&
            item.ValueKind == JsonValueKind.Number && item.TryGetUInt64(out value);
    }

    private static bool TryReadDateTime(JsonElement parent, string name, out DateTimeOffset value)
    {
        value = default;
        return parent.TryGetProperty(name, out var item) &&
            item.ValueKind == JsonValueKind.String && item.TryGetDateTimeOffset(out value);
    }

    private static string? ReadString(JsonElement parent, string name) =>
        parent.TryGetProperty(name, out var item) && item.ValueKind == JsonValueKind.String
            ? item.GetString()
            : null;

    private sealed record TvTestConditionalAccessSample(
        bool Available,
        int ProcessId,
        DateTimeOffset UpdatedAtUtc,
        string InstanceId,
        ulong Generation,
        ulong ResetSequence,
        uint Drop,
        uint Error,
        uint Scramble,
        ulong ViewerPackets,
        ulong ViewerScrambled);
}

internal static class PcscPresenceProbe
{
    private const uint ScopeUser = 0;
    private const uint StateUnaware = 0;
    private const uint StateUnknown = 0x0004;
    private const uint StateUnavailable = 0x0008;
    private const uint StateEmpty = 0x0010;
    private const uint StatePresent = 0x0020;
    private const int Success = 0;
    private const int NoReadersAvailable = unchecked((int)0x8010002E);

#if YURI_PORTABLE
    internal static PcscPresenceObservation Probe(DateTimeOffset nowUtc)
#else
    internal static PcscPresenceObservation Probe(DateTimeOffset nowUtc, bool identifyBcas = false)
#endif
    {
        IntPtr context = IntPtr.Zero;
        try
        {
            var result = SCardEstablishContext(ScopeUser, IntPtr.Zero, IntPtr.Zero, out context);
            if (result != Success)
                return PcscPresenceObservation.Unknown(nowUtc, SanitizeError(result));

            uint characterCount = 0;
            result = SCardListReaders(context, null, IntPtr.Zero, ref characterCount);
            if (result == NoReadersAvailable)
                return new(nowUtc, false, false, "no_reader", null);
            if (result != Success)
                return PcscPresenceObservation.Unknown(nowUtc, SanitizeError(result));
            if (characterCount <= 1)
                return new(nowUtc, false, false, "no_reader", null);

            var bytes = checked((int)characterCount * sizeof(char));
            var buffer = Marshal.AllocHGlobal(bytes);
            try
            {
                result = SCardListReaders(context, null, buffer, ref characterCount);
                if (result == NoReadersAvailable)
                    return new(nowUtc, false, false, "no_reader", null);
                if (result != Success)
                    return PcscPresenceObservation.Unknown(nowUtc, SanitizeError(result));

                var multiString = Marshal.PtrToStringUni(buffer, checked((int)characterCount)) ?? string.Empty;
                var readers = multiString.Split('\0', StringSplitOptions.RemoveEmptyEntries);
                if (readers.Length == 0)
                    return new(nowUtc, false, false, "no_reader", null);

                var states = readers.Select(reader => new ReaderState
                {
                    Reader = reader,
                    CurrentState = StateUnaware,
                    IgnoredAtrBuffer = new byte[36]
                }).ToArray();
                try
                {
                    result = SCardGetStatusChange(context, 0, states, checked((uint)states.Length));
                    if (result != Success)
                        return PcscPresenceObservation.Unknown(nowUtc, SanitizeError(result));

                    var presence = Classify(states.Select(state => state.EventState).ToArray(), nowUtc);
#if YURI_PORTABLE
                    return presence;
#else
                    var inserted = states.Where(state =>
                        IsConnected(state.EventState) &&
                        (state.EventState & StatePresent) != 0).ToArray();
                    if (inserted.Length > 0)
                    {
                        // Reader event counters invalidate cached identity on a
                        // removal/reinsert, even when it happens between ticks.
                        // No ATR, card number or response payload enters this token.
                        var snapshot = string.Join("\n", states.OrderBy(state => state.Reader, StringComparer.Ordinal)
                            .Select(state => state.Reader + ":" + (state.EventState & 0xffff003cU)));
                        var token = Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(snapshot)));
                        var observation = new PcscPresenceObservation(nowUtc, true, true, "present", null, token);
                        if (!identifyBcas) return observation;
                        if (inserted.Length != 1)
                            return observation with { CardCheckCode = "multiple_cards" };
                        var cardResult = BcasInitializationCommand.Query(context, inserted[0].Reader);
                        return observation with { BcasRecognized = cardResult.Recognized, CardCheckCode = cardResult.Code };
                    }
                    return presence;
#endif
                }
                finally
                {
                    // The native ABI always includes an ATR buffer. The probe never
                    // inspects it and clears it immediately after the presence call.
                    foreach (var state in states)
                        Array.Clear(state.IgnoredAtrBuffer);
                }
            }
            finally
            {
                Marshal.FreeHGlobal(buffer);
            }
        }
        catch (DllNotFoundException)
        {
            return PcscPresenceObservation.Unknown(nowUtc, "pcsc_unavailable");
        }
        catch (EntryPointNotFoundException)
        {
            return PcscPresenceObservation.Unknown(nowUtc, "pcsc_unavailable");
        }
        catch (BadImageFormatException)
        {
            return PcscPresenceObservation.Unknown(nowUtc, "pcsc_unavailable");
        }
        catch (OverflowException)
        {
            return PcscPresenceObservation.Unknown(nowUtc, "pcsc_invalid_response");
        }
        finally
        {
            if (context != IntPtr.Zero)
                _ = SCardReleaseContext(context);
        }
    }

    private static bool IsConnected(uint state) => (state & (StateUnknown | StateUnavailable)) == 0;

    internal static PcscPresenceObservation Classify(uint[] states, DateTimeOffset nowUtc)
    {
        var connected = states.Where(IsConnected).ToArray();
        if (connected.Length == 0)
            return new(nowUtc, false, false, "no_reader", null);
        if (connected.Any(state => (state & StatePresent) != 0 && (state & StateEmpty) == 0))
            return new(nowUtc, true, true, "present", null);
        if (connected.All(state => (state & StateEmpty) != 0 && (state & StatePresent) == 0))
            return new(nowUtc, true, false, "no_card", null);
        // A connected device without an unambiguous event is not an empty one.
        return PcscPresenceObservation.Unknown(nowUtc, "pcsc_state_unknown") with { ReaderConnected = true };
    }

    private static string SanitizeError(int result) => result switch
    {
        unchecked((int)0x8010001D) => "pcsc_service_unavailable",
        unchecked((int)0x8010001E) => "pcsc_service_stopped",
        unchecked((int)0x8010000A) => "pcsc_timeout",
        unchecked((int)0x80100011) => "pcsc_invalid_value",
        unchecked((int)0x80100016) => "pcsc_not_ready",
        unchecked((int)0x8010002E) => "pcsc_no_readers",
        _ => "pcsc_error"
    };

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    private struct ReaderState
    {
        public ReaderState()
        {
            Reader = string.Empty;
            UserData = IntPtr.Zero;
            CurrentState = 0;
            EventState = 0;
            AtrLength = 0;
            IgnoredAtrBuffer = new byte[36];
        }

        [MarshalAs(UnmanagedType.LPWStr)]
        internal string Reader;
        internal IntPtr UserData;
        internal uint CurrentState;
        internal uint EventState;
        internal uint AtrLength;
        [MarshalAs(UnmanagedType.ByValArray, SizeConst = 36)]
        internal byte[] IgnoredAtrBuffer;
    }

    [DllImport("winscard.dll")]
    private static extern int SCardEstablishContext(
        uint scope,
        IntPtr reserved1,
        IntPtr reserved2,
        out IntPtr context);

    [DllImport("winscard.dll")]
    private static extern int SCardReleaseContext(IntPtr context);

    [DllImport("winscard.dll", CharSet = CharSet.Unicode, EntryPoint = "SCardListReadersW")]
    private static extern int SCardListReaders(
        IntPtr context,
        string? groups,
        IntPtr readers,
        ref uint characterCount);

    [DllImport("winscard.dll", CharSet = CharSet.Unicode, EntryPoint = "SCardGetStatusChangeW")]
    private static extern int SCardGetStatusChange(
        IntPtr context,
        uint timeoutMilliseconds,
        [In, Out] ReaderState[] states,
        uint readerCount);
}
