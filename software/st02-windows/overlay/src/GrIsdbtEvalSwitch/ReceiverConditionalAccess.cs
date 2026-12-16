using System.Diagnostics;

namespace GrIsdbtEvalSwitch;

internal sealed partial class SchedulerForm
{
#if !YURI_PORTABLE
    private readonly ConditionalAccessTelemetryMonitor _casMonitor;
    private readonly BcasCardVerification _bcasVerification = new();
    private readonly object _casSync = new();
#endif
    private readonly System.Windows.Forms.Timer _casTimer = new() { Interval = 1000 };
    private ConditionalAccessStatus? _conditionalAccessStatus;
    private bool _casProbeRunning;
    private long _casRevision;
    private void ResetConditionalAccess()
    {
        Interlocked.Increment(ref _casRevision);
#if !YURI_PORTABLE
        lock (_casSync) _casMonitor.Reset();
#endif
        _conditionalAccessStatus = null;
    }

#if !YURI_PORTABLE
    private int CurrentTvTestPid()
    {
        try { if (_tvtest is not null && !_tvtest.HasExited) return _tvtest.Id; }
        catch (InvalidOperationException) { }
        foreach (var process in Process.GetProcessesByName("TVTest"))
        {
            using (process)
            {
                try
                {
                    if (!process.HasExited && string.Equals(process.MainModule?.FileName, _paths.TvTest, StringComparison.OrdinalIgnoreCase)) return process.Id;
                }
                catch (Exception error) when (error is InvalidOperationException or System.ComponentModel.Win32Exception) { }
            }
        }
        return 0;
    }
#endif

    private async Task RefreshConditionalAccessAsync()
    {
        if (_casProbeRunning || _closing || IsDisposed || _options.DemoMonitor) return;
        _casProbeRunning = true;
        try
        {
            var revision = Interlocked.Read(ref _casRevision);
            var presence = await Task.Run(() => PcscPresenceProbe.Probe(DateTimeOffset.UtcNow));
#if YURI_PORTABLE
            // The console reports the Windows reader event only. TVTest owns
            // conditional access; pre-descramble TS cannot certify its outcome.
            var report = EvaluatePresence(presence);
#else
            var pid = CurrentTvTestPid();
            var source = _tunerTransport;
            var interval = _tunerTransportInterval;
            InputScrambleInterval? input = source?.UpdatedUtc is { } updated && interval.DurationSeconds is > 0 &&
                _tunerTransportReadError is null && _phase == "running"
                ? new(interval.InputScrambledPackets, updated, source.ElapsedMilliseconds) : null;
            ConditionalAccessStatus report;
            if (_yuriB2 is not null) report = EvaluatePresence(presence);
            else
            {
                presence = await _bcasVerification.ObserveAsync(presence);
                report = await Task.Run(() => { lock (_casSync) return _casMonitor.Observe(pid, input, presence, DateTimeOffset.UtcNow); });
            }
#endif
            if (_closing || IsDisposed || revision != Interlocked.Read(ref _casRevision)) return;
            _conditionalAccessStatus = report;
            Publish();
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException or System.ComponentModel.Win32Exception)
        {
            _conditionalAccessStatus = null;
            if (!_closing && !IsDisposed) { Log("Card status unavailable: " + error.GetType().Name); Publish(); }
        }
        finally { _casProbeRunning = false; }
    }

    private static ConditionalAccessStatus EvaluatePresence(PcscPresenceObservation presence)
    {
        var unavailable = new TvTestConditionalAccessInterval(false, false, null, null, false, null, null, null, null, null, null);
        return new ConditionalAccessStatus(presence.ReaderConnected.HasValue, false, presence.ObservedAtUtc,
            presence.ReaderConnected, presence.CardPresent, null, null, "not_checked",
            presence.CardPresent == true ? "yellow" : "gray", presence.State, presence.SanitizedError, unavailable);
    }

    private object BuildConditionalAccessView()
    {
        var status = _conditionalAccessStatus;
        return new
        {
            available = _options.DemoMonitor || status?.Available == true,
            synthetic = _options.DemoMonitor,
#if YURI_PORTABLE
            presenceOnly = true,
#else
            presenceOnly = _yuriB2 is not null,
#endif
            updatedAt = _options.DemoMonitor ? (DateTimeOffset?)DateTimeOffset.UtcNow : status?.UpdatedAtUtc,
            readerConnected = _options.DemoMonitor ? (bool?)true : status?.ReaderConnected,
            cardPresent = _options.DemoMonitor ? (bool?)true : status?.CardPresent,
            cardType = status?.CardType,
            cardInitialized = status?.CardInitialized,
            descrambling = status?.Descrambling,
            code = status?.Code,
            error = status?.SanitizedError
        };
    }

    private object BuildTvTestTransportView()
    {
        var interval = _conditionalAccessStatus?.Interval;
        return new
        {
            available = _options.DemoMonitor || interval?.Available == true,
            fresh = _options.DemoMonitor || interval?.Fresh == true,
            synthetic = _options.DemoMonitor,
            updatedAt = _options.DemoMonitor ? (DateTimeOffset?)DateTimeOffset.UtcNow : interval?.UpdatedAtUtc,
            durationSeconds = _options.DemoMonitor ? (double?)1 : interval?.DurationSeconds,
            d = _options.DemoMonitor ? (ulong?)0 : interval?.DropDelta,
            e = _options.DemoMonitor ? (ulong?)0 : interval?.ErrorDelta,
            s = _options.DemoMonitor ? (ulong?)0 : interval?.ScrambleDelta,
            viewerPackets = interval?.ViewerPacketsDelta,
            viewerScrambled = interval?.ViewerScrambledDelta,
            reset = interval?.ResetDetected,
            error = interval?.SanitizedError
        };
    }
}
