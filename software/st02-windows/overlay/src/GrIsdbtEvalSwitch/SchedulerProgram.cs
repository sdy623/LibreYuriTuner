using System.Diagnostics;
using System.IO.Pipes;
using System.Net.Sockets;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;
using LibreYuriDTV.Runtime;

namespace GrIsdbtEvalSwitch;

internal static class SchedulerProgram
{
    private const string InstanceMutexName = @"Local\LibreYuriDTV.TVTest";
    internal const string TerrestrialWindowTitle = "LibreYuriDTV · ISDB-T Demodulation Console";
    internal const string YuriWindowTitle = "LibreYuriTuner · ISDB-S / ISDB-T DFX";

    [STAThread]
    private static void Main(string[] args)
    {
        if (args.Length == 1 && args[0] == "--probe-bcas")
        {
#if YURI_PORTABLE
            // This legacy option requested active identification, which the
            // portable console does not implement. Leave its presence timer separate.
            Console.WriteLine("{\"available\":false,\"code\":\"active_card_probe_unavailable\"}");
            return;
#else
            // Explicit diagnostic mode: no GUI, receiver, WSL or TVTest startup.
            Console.WriteLine(JsonSerializer.Serialize(PcscPresenceProbe.Probe(DateTimeOffset.UtcNow, identifyBcas: true)));
            return;
#endif
        }
        ApplicationConfiguration.Initialize();
        if ((args.Length == 2 || args is [_, _, "--yuri-b2"]) && args[0] == "--export-ui")
        {
            // Export the exact packaged UI without discovering or opening any receiver.
            var destination = Path.GetFullPath(args[1]);
            Directory.CreateDirectory(Path.GetDirectoryName(destination)!);
            File.WriteAllText(destination, SchedulerForm.LoadHtml(args.Length == 3), new UTF8Encoding(false));
            return;
        }
#if YURI_PORTABLE
        if (args.Length == 0)
            args = ["--yuri-b2", Path.Combine(AppContext.BaseDirectory, "receiver", "Start-YuriTV.ps1")];
#endif
        var options = SchedulerOptions.Parse(args);
        if (options.YuriB2Launcher is null) ReceiverBackend.Initialize();
        if (options.SelfTestReport is not null)
        {
            try
            {
                var selfTestPaths = SchedulerPaths.Discover();
                Environment.ExitCode = SchedulerSelfTest.RunAsync(selfTestPaths, options.SelfTestReport,
                    skipRuntimeCheck: options.SkipRuntimeCheck).GetAwaiter().GetResult();
            }
            catch (Exception ex)
            {
                Directory.CreateDirectory(Path.GetDirectoryName(Path.GetFullPath(options.SelfTestReport))!);
                File.WriteAllText(options.SelfTestReport, JsonSerializer.Serialize(new
                {
                    schema = "gr-isdbt-tvtest-scheduler-self-test/v5",
                    status = "fatal",
                    runtime_check_requested = !options.SkipRuntimeCheck,
                    runtime_import = new
                    {
                        status = options.SkipRuntimeCheck ? "skipped" : "unknown",
                        performed = options.SkipRuntimeCheck ? false : (bool?)null,
                        skip_reason = options.SkipRuntimeCheck ? "explicit --skip-runtime-check" : null
                    },
                    error = ex.ToString(),
                    timestamp = DateTimeOffset.Now
                }, SchedulerJson.Indented));
                Environment.ExitCode = 1;
            }
            return;
        }
        using var instanceMutex = new Mutex(false, options.YuriB2Launcher is null ? InstanceMutexName : InstanceMutexName + ".YuriB2");
        var ownsInstance = false;
        try { ownsInstance = instanceMutex.WaitOne(0); }
        catch (AbandonedMutexException) { ownsInstance = true; }
        if (!ownsInstance)
        {
            var activated = TryActivateExistingInstance(options.YuriB2Launcher is null ? TerrestrialWindowTitle : YuriWindowTitle);
            if (options.Report is not null)
            {
                var full = Path.GetFullPath(options.Report);
                Directory.CreateDirectory(Path.GetDirectoryName(full)!);
                File.WriteAllText(full, JsonSerializer.Serialize(new
                {
                    schema = "gr-isdbt-tvtest-scheduler-run/v4",
                    status = "already_running",
                    existing_window_activated = activated,
                    timestamp = DateTimeOffset.Now
                }, SchedulerJson.Indented));
            }
            Environment.ExitCode = 0;
            return;
        }
        try
        {
            var paths = SchedulerPaths.Discover();
            Application.Run(new SchedulerForm(paths, options));
        }
        catch (Exception ex)
        {
            if (options.Report is not null)
            {
                Directory.CreateDirectory(Path.GetDirectoryName(Path.GetFullPath(options.Report))!);
                File.WriteAllText(options.Report, JsonSerializer.Serialize(new
                {
                    status = "fatal",
                    error = ex.ToString(),
                    timestamp = DateTimeOffset.Now
                }, SchedulerJson.Indented));
            }
            MessageBox.Show(ex.Message, options.YuriB2Launcher is null ? "LibreYuriDTV · ISDB-T Console" : "LibreYuriTuner · ISDB-S FPGA",
                MessageBoxButtons.OK, MessageBoxIcon.Error);
            Environment.ExitCode = 1;
        }
        finally { instanceMutex.ReleaseMutex(); }
    }

    private static bool TryActivateExistingInstance(string title)
    {
        using var current = Process.GetCurrentProcess();
        foreach (var process in Process.GetProcessesByName(current.ProcessName))
        {
            try
            {
                if (process.Id == current.Id || process.HasExited || process.MainWindowHandle == IntPtr.Zero) continue;
                if (!string.Equals(process.MainWindowTitle, title, StringComparison.Ordinal)) continue;
                ShowWindow(process.MainWindowHandle, 9);
                return SetForegroundWindow(process.MainWindowHandle);
            }
            catch (InvalidOperationException) { }
            finally { process.Dispose(); }
        }
        return false;
    }

    [DllImport("user32.dll")]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool SetForegroundWindow(IntPtr window);

    [DllImport("user32.dll")]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool ShowWindow(IntPtr window, int command);
}

internal sealed record SchedulerOptions(bool AutoStart, int AutoStopSeconds, string? Report, string? SelfTestReport, bool DemoMonitor,
    bool SkipRuntimeCheck = false, string? YuriB2Launcher = null)
{
    public static SchedulerOptions Parse(string[] args)
    {
        var autoStart = false;
        var autoStop = 0;
        string? report = null;
        string? selfTest = null;
        var demoMonitor = false;
        var skipRuntimeCheck = false;
        string? yuriB2Launcher = null;
        for (var i = 0; i < args.Length; i++)
        {
            string Next() => ++i < args.Length ? args[i] : throw new ArgumentException($"missing value after {args[i - 1]}");
            switch (args[i])
            {
                case "--auto-start": autoStart = true; break;
                case "--auto-stop-seconds": autoStop = int.Parse(Next()); break;
                case "--report": report = Next(); break;
                case "--self-test-report": selfTest = Next(); break;
                case "--skip-runtime-check": skipRuntimeCheck = true; break;
                case "--demo-monitor": demoMonitor = true; break;
                case "--yuri-b2": yuriB2Launcher = Path.GetFullPath(Next()); break;
            }
        }
        if (skipRuntimeCheck && selfTest is null)
            throw new ArgumentException("--skip-runtime-check requires --self-test-report");
        if (yuriB2Launcher is not null && (autoStart || autoStop != 0 || selfTest is not null || demoMonitor || report is not null))
            throw new ArgumentException("--yuri-b2 cannot be combined with terrestrial automation, preview or report options.");
        return new(autoStart, autoStop, report, selfTest, demoMonitor, skipRuntimeCheck, yuriB2Launcher);
    }
}

internal sealed record SchedulerPaths(
    string Workspace,
    string TvTest,
    string TvTestDirectory,
    string InstalledDriver,
    string InstalledDriverIni,
    string RunsRoot,
    string StateRoot,
    string ControllerLease,
    string LiveController,
    string LiveDecoder,
    string PackagedDriver,
    string PackagedDriverIni,
    string DriverHarness,
    string ScanScript,
    string ServiceMap,
    string ServiceIndex,
    string PackagedScanPlan,
    string InstalledScanPlan,
    string IioAttr,
    string IioReadDev)
{
    public static SchedulerPaths Discover()
    {
#if YURI_PORTABLE
        return CreatePortable(AppContext.BaseDirectory);
#else
        var configuredRoot = Environment.GetEnvironmentVariable("LIBRESDR_WORKSPACE_ROOT");
        if (!string.IsNullOrWhiteSpace(configuredRoot))
            return CreatePortable(Path.GetFullPath(configuredRoot));

        var cursor = new DirectoryInfo(AppContext.BaseDirectory);
        for (var i = 0; i < 14 && cursor is not null; i++, cursor = cursor.Parent)
        {
            if (File.Exists(Path.Combine(cursor.FullName, "DEPENDENCIES.lock.json")))
                return CreatePortable(cursor.FullName);
            if (!File.Exists(Path.Combine(cursor.FullName, "AGENTS.md"))) continue;
            var workspace = cursor.FullName;
            var tvDirectory = Path.Combine(workspace, "deploy", "tvtest-20260907", "active", "TVTest");
            return new(
                workspace,
                Path.Combine(tvDirectory, "TVTest.exe"),
                tvDirectory,
                Path.Combine(tvDirectory, "BonDriver_LibreSDR.dll"),
                Path.Combine(tvDirectory, "BonDriver_LibreSDR.ini"),
                Path.Combine(workspace, "deploy", "gr-isdbt-eval-switch", "runs"),
                Path.Combine(workspace, "deploy", "gr-isdbt-eval-switch", "state"),
                Path.Combine(workspace, "deploy", "gr-isdbt-eval-switch", "state", "live-controller-lease.json"),
                Path.Combine(AppContext.BaseDirectory, "Start-LiveChain.ps1"),
                Path.Combine(AppContext.BaseDirectory, "live_isdbt_udp.py"),
                Path.Combine(AppContext.BaseDirectory, "BonDriver_LibreSDR.dll"),
                Path.Combine(AppContext.BaseDirectory, "BonDriver_LibreSDR.ini"),
                Path.Combine(AppContext.BaseDirectory, "BonDriver_LibreSDR_Test.exe"),
                Path.Combine(AppContext.BaseDirectory, "Scan-LibreSDR-TVTest.ps1"),
                Path.Combine(AppContext.BaseDirectory, "LibreSDR-terrestrial-services.tsv"),
                Path.Combine(AppContext.BaseDirectory, "LibreYuriDTV-terrestrial-service-index.tsv"),
                Path.Combine(AppContext.BaseDirectory, "BonDriver_LibreSDR.scan.tsv"),
                Path.Combine(tvDirectory, "BonDriver_LibreSDR.scan.tsv"),
                Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Windows), "System32", "iio_attr.exe"),
                Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Windows), "System32", "iio_readdev.exe"));
        }
        return CreatePortable(AppContext.BaseDirectory);
#endif
    }

    private static SchedulerPaths CreatePortable(string workspace)
    {
        var baseDirectory = AppContext.BaseDirectory;
#if YURI_PORTABLE
        var localData = Environment.GetEnvironmentVariable("YURITUNER_DFX_ST02_DATA_ROOT");
        var dataRoot = string.IsNullOrWhiteSpace(localData)
            ? Path.Combine(baseDirectory, "dfx-st-state")
            : Path.GetFullPath(localData);
        var tvDirectory = Path.Combine(baseDirectory, "receiver", "TVTest");
#else
        var localData = Environment.GetEnvironmentVariable("LIBRESDR_DATA_ROOT");
        var dataRoot = string.IsNullOrWhiteSpace(localData)
            ? Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "LibreSDR-ISDBT")
            : Path.GetFullPath(localData);
        var configuredTvTest = Environment.GetEnvironmentVariable("LIBRESDR_TVTEST_DIR");
        var tvDirectory = string.IsNullOrWhiteSpace(configuredTvTest)
            ? Path.Combine(baseDirectory, "TVTest")
            : Path.GetFullPath(configuredTvTest);
#endif
        var iioAttr = Environment.GetEnvironmentVariable("LIBRESDR_IIO_ATTR");
        var iioReadDev = Environment.GetEnvironmentVariable("LIBRESDR_IIO_READDEV");
        iioAttr = string.IsNullOrWhiteSpace(iioAttr)
            ? Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Windows), "System32", "iio_attr.exe")
            : Path.GetFullPath(iioAttr);
        iioReadDev = string.IsNullOrWhiteSpace(iioReadDev)
            ? Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Windows), "System32", "iio_readdev.exe")
            : Path.GetFullPath(iioReadDev);
        var stateRoot = Path.Combine(dataRoot, "tvtest", "state");
        return new(
            workspace,
            Path.Combine(tvDirectory, "TVTest.exe"),
            tvDirectory,
            Path.Combine(tvDirectory, "BonDriver_LibreSDR.dll"),
            Path.Combine(tvDirectory, "BonDriver_LibreSDR.ini"),
            Path.Combine(dataRoot, "tvtest", "runs"),
            stateRoot,
            Path.Combine(stateRoot, "live-controller-lease.json"),
            Path.Combine(baseDirectory, "Start-LiveChain.ps1"),
            Path.Combine(baseDirectory, "live_isdbt_udp.py"),
            Path.Combine(baseDirectory, "BonDriver_LibreSDR.dll"),
            Path.Combine(baseDirectory, "BonDriver_LibreSDR.ini"),
            Path.Combine(baseDirectory, "BonDriver_LibreSDR_Test.exe"),
            Path.Combine(baseDirectory, "Scan-LibreSDR-TVTest.ps1"),
            Path.Combine(baseDirectory, "LibreSDR-terrestrial-services.tsv"),
            Path.Combine(baseDirectory, "LibreYuriDTV-terrestrial-service-index.tsv"),
            Path.Combine(baseDirectory, "BonDriver_LibreSDR.scan.tsv"),
            Path.Combine(tvDirectory, "BonDriver_LibreSDR.scan.tsv"),
            iioAttr,
            iioReadDev);
    }

    public IEnumerable<string> RequiredFiles()
    {
        foreach (var path in ReceiverBackend.Current.RequiredLiveHostFiles(LiveController, LiveDecoder, IioAttr, IioReadDev))
            yield return path;
        yield return TvTest;
        yield return InstalledDriver;
        yield return InstalledDriverIni;
        yield return PackagedDriver;
        yield return PackagedDriverIni;
        yield return ScanScript;
        yield return ServiceIndex;
    }
}

internal sealed record TuneRequest(int Space, int ChannelIndex, long FrequencyHz, int TargetOffsetHz, int UdpPort);
internal sealed record ControllerLease(int Pid, long StartTimeUtcTicks, string RunDirectory, string StopFile);
internal sealed record SchedulerScanProgress(
    string Stage,
    int Current,
    int Total,
    long? CenterHz,
    int Found,
    int Weak,
    string Message,
    double? OverallPercent = null);

internal static class SchedulerScanProtocol
{
    internal static readonly TimeSpan TerminalVisibility = TimeSpan.FromSeconds(30);

    public static bool TryParseProgress(string line, out SchedulerScanProgress? progress)
    {
        progress = null;
        try
        {
            using var json = JsonDocument.Parse(line);
            var root = json.RootElement;
            if (!TryGet(root, "event_name", out var eventName) || eventName.ValueKind != JsonValueKind.String ||
                !string.Equals(eventName.GetString(), "scan_progress", StringComparison.Ordinal) ||
                !TryGet(root, "progress", out var value) || value.ValueKind != JsonValueKind.Object)
                return false;
            var stage = ReadString(value, "Stage") ?? "preparing";
            var current = Math.Max(0, ReadInt(value, "Current"));
            var total = Math.Max(0, ReadInt(value, "Total"));
            var centerHz = ReadInt64(value, "CenterHz");
            var found = Math.Max(0, ReadInt(value, "Found"));
            var weak = Math.Max(0, ReadInt(value, "Weak"));
            var message = ReadString(value, "Message") ?? "Scan in progress";
            var overallPercent = ReadDouble(value, "OverallPercent");
            progress = new(stage, current, total, centerHz, found, weak, message, overallPercent);
            return true;
        }
        catch (JsonException) { return false; }
    }

    public static double AdvanceOverallPercent(double previous, SchedulerScanProgress progress, bool allowComplete)
    {
        var safePrevious = double.IsFinite(previous) ? Math.Clamp(previous, 0, 100) : 0;
        var candidate = progress.OverallPercent is double reported && double.IsFinite(reported)
            ? reported
            : FallbackOverallPercent(progress);
        var maximum = allowComplete ? 100.0 : 99.0;
        return Math.Max(Math.Min(safePrevious, maximum), Math.Clamp(candidate, 0, maximum));
    }

    public static string DescribeFailure(string detail)
    {
        const string unchanged = "previous TVTest scan data was not changed";
        return detail.Contains(unchanged, StringComparison.OrdinalIgnoreCase)
            ? "Scan incomplete; previous channel list preserved. " + detail
            : "Scan failed; check the channel list and rollback report. " + detail;
    }

    private static double FallbackOverallPercent(SchedulerScanProgress progress)
    {
        if (progress.Stage.Equals("spectrum", StringComparison.OrdinalIgnoreCase))
            return progress.Total > 0 ? 10.0 * progress.Current / progress.Total : 0;
        if (progress.Stage.Equals("demod", StringComparison.OrdinalIgnoreCase))
            return progress.Total > 0
                ? 10.0 + 88.0 * Math.Max(0, progress.Current - 1) / progress.Total
                : 10.0;
        if (progress.Stage.Equals("import", StringComparison.OrdinalIgnoreCase) ||
            progress.Stage.Equals("finalizing", StringComparison.OrdinalIgnoreCase))
            return 99.0;
        if (progress.Stage.Equals("complete", StringComparison.OrdinalIgnoreCase))
            return 100.0;
        return 0;
    }

    public static bool TryParseLogMessage(string line, out string? message)
    {
        message = null;
        try
        {
            using var json = JsonDocument.Parse(line);
            var root = json.RootElement;
            if (!TryGet(root, "event_name", out var eventName) || eventName.ValueKind != JsonValueKind.String ||
                !string.Equals(eventName.GetString(), "scan_log", StringComparison.Ordinal) ||
                !TryGet(root, "message", out var value) || value.ValueKind != JsonValueKind.String)
                return false;
            message = value.GetString();
            return !string.IsNullOrWhiteSpace(message);
        }
        catch (JsonException) { return false; }
    }

    private static string? ReadString(JsonElement root, string name) =>
        TryGet(root, name, out var value) && value.ValueKind == JsonValueKind.String ? value.GetString() : null;

    private static int ReadInt(JsonElement root, string name) =>
        TryGet(root, name, out var value) && value.ValueKind == JsonValueKind.Number && value.TryGetInt32(out var result) ? result : 0;

    private static long? ReadInt64(JsonElement root, string name) =>
        TryGet(root, name, out var value) && value.ValueKind == JsonValueKind.Number && value.TryGetInt64(out var result) ? result : null;

    private static double? ReadDouble(JsonElement root, string name) =>
        TryGet(root, name, out var value) && value.ValueKind == JsonValueKind.Number && value.TryGetDouble(out var result) && double.IsFinite(result)
            ? result
            : null;

    private static bool TryGet(JsonElement root, string name, out JsonElement value)
    {
        if (root.ValueKind == JsonValueKind.Object)
        {
            foreach (var property in root.EnumerateObject())
            {
                if (!string.Equals(property.Name, name, StringComparison.OrdinalIgnoreCase)) continue;
                value = property.Value;
                return true;
            }
        }
        value = default;
        return false;
    }
}

internal sealed partial class SchedulerForm : Form
{
    private const string PipeName = "LibreSDRGrIsdbtControl";
    private const int SampleRateHz = 8_126_983;
    private const int RfBandwidthHz = 6_500_000;
    private const double GainDb = 25.0;
    private static string IiodHost => LibreSdrEnvironment.IiodHost;
    private static int IiodPort => LibreSdrEnvironment.IiodPort;

    private readonly SchedulerPaths _paths;
    private readonly SchedulerOptions _options;
    private readonly WebView2 _web = new() { Dock = DockStyle.Fill };
    private readonly List<object> _events = [];
    private readonly QualityEventTracker _qualityEventTracker = new();
    private readonly SustainedTransportMonitor _sustainedTransportMonitor = new();
    private readonly TunerTransportAccumulator _tunerTransportAccumulator = new();
    private readonly List<RecordingQualityMarker> _recordingMarkers = [];
    private readonly SemaphoreSlim _tuneGate = new(1, 1);
    private readonly System.Windows.Forms.Timer _recoveryTimer = new() { Interval = 1000 };
    private readonly object _recoveryLock = new();
    private CancellationTokenSource? _serviceCts;
    private Task? _pipeTask;
    private Process? _tvtest;
    private Process? _liveController;
    private Process? _scanProcess;
    private string? _stopFile;
    private string? _runDir;
    private string _phase = "off";
    private string _message = "Ready";
    private string _currentChannel = "Waiting for TVTest channel selection";
    private string? _channelDisplayName;
    private bool _closing;
    private bool _serviceStopping;
    private bool _scanRunning;
    private SchedulerScanProgress? _scanProgress;
    private double _scanOverallPercent;
    private DateTimeOffset _scanProgressUpdatedAt = DateTimeOffset.MinValue;
    private DateTimeOffset? _scanProgressVisibleUntil;
    private bool _rxRestoreConfirmed;
    private long _tuneRevision;
    private TuneRequest? _activeTuneRequest;
    private long _activeTuneRevision;
    private DateTimeOffset _demodStartedAt = DateTimeOffset.MinValue;
    private DateTimeOffset _lastLiveStatusAt = DateTimeOffset.MinValue;
    private DateTimeOffset _lastPacketProgressAt = DateTimeOffset.MinValue;
    private DateTimeOffset _nextRecoveryAt = DateTimeOffset.MinValue;
    private long _lastRecoveryPacketCount;
    private bool _transportEverFlowed;
    private int _recoveryAttempt;
    private int _automaticRecoveries;
    private int _recoveryRunning;
    private string? _lastRecoveryReason;
    private bool _waitingForDevice;
    private int _deviceProbeCount;
    private DateTimeOffset _lastDeviceProbeAt = DateTimeOffset.MinValue;
    private string _faultDomain = "none";
    private string _faultCode = "OK";
    private string _faultDetail = "IIOD not probed";
    private string _deviceEvidence = "not_checked";
    private DateTimeOffset? _faultObservedAt;
    private bool _rxWasConfigured;
    private long _liveInputSamples;
    private long _layerAPackets;
    private long _layerBPackets;
    private double? _measuredInputRate;
    private double? _layerBRs;
    private double? _layerBViterbi;
    private double? _adcRmsDbfs;
    private double? _adcPeakDbfs;
    private double? _adcClipPercent;
    private double? _merDb;
    private double? _evmPercent;
    private double? _frequencyErrorHz;
    private double? _sampleErrorPpm;
    private double? _channelRippleDb;
    private double? _delaySpreadUs;
    private double _demodUptimeSeconds;
    private DateTimeOffset _lastQualityStatusAtUtc = DateTimeOffset.MinValue;
    private bool _signalPresent;
    private string _acquisitionState = "waiting";
    private double? _inputRateRatio;
    private double? _outputRateRatio;
    private int _intervalCcBreaks;
    private int _intervalSyncErrors;
    private int _intervalTeiPackets;
    private string _deliveryState = "waiting";
    private bool _realtimeCapable;
    private TunerTransportSnapshot? _tunerTransport;
    private TunerTransportInterval _tunerTransportInterval = TunerTransportInterval.Empty;
    private string? _tunerTransportReadError;
    private string _effectiveTransportBasis = "source_pre_udp";
    private long _qualityTimelineSamples;
    private int _qualityBadEvents;
    private long _lastQualityLayerBPackets;
    private SustainedTransportSnapshot _sustainedTransport = SustainedTransportSnapshot.Empty;
    private bool _qualityRecoveryPending;
    private string _lastQualityEvent = "No adverse events";
    private bool _recordingActive;
    private string? _recordingPath;
    private string? _recordingSessionPath;
    private string? _recordingEventPath;
    private DateTimeOffset? _recordingRequestedAtUtc;
    private DateTimeOffset? _recordingEpochUtc;
    private DateTimeOffset? _recordingFileCreatedAtUtc;
    private DateTimeOffset? _recordingStoppedAtUtc;
    private bool _recordingFileObserved;
    private int _qualityScore;
    private string _qualityLabel = "Waiting for live data";
    private string _lockState = "Waiting";
    private bool _ofdmLock;
    private bool _tsFlowing;
    private IReadOnlyList<double[]> _constellationPoints = Array.Empty<double[]>();
    private string _planSummary = "";

    public SchedulerForm(SchedulerPaths paths, SchedulerOptions options)
    {
        _paths = paths;
        _options = options;
        if (options.YuriB2Launcher is null)
        {
            InitializeRegionControl();
            _planSummary = ReadPlanSummary(paths.InstalledScanPlan);
        }
        else
        {
            _yuriB2 = new YuriB2Receiver(options.YuriB2Launcher);
            _yuriHostPath = Path.Combine(paths.StateRoot, "yuri-host.txt");
            if (File.Exists(_yuriHostPath)) _yuriHost = YuriB2Receiver.NormalizeHost(File.ReadAllText(_yuriHostPath));
            _yuriChannelLibrary = new YuriChannelLibrary(paths.StateRoot);
#if YURI_PORTABLE
            // The optional local seed is imported through the same cache validation as saved scans.
            var seed = new YuriChannelLibrary(Path.Combine(AppContext.BaseDirectory, "initial-channels"));
            try
            {
                if (_yuriChannelLibrary.Load(_yuriHost).Length == 0)
                    _yuriChannelLibrary.Merge(_yuriHost, seed.Load(_yuriHost));
            }
            catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or JsonException)
            {
                // A bad seed cannot block startup; the library reports a bad destination on load.
            }
#endif
            LoadYuriChannelLibrary();
        }
#if !YURI_PORTABLE
        _casMonitor = new ConditionalAccessTelemetryMonitor(Path.Combine(paths.TvTestDirectory, "LibreSDR-scan-state", "receiver-status.json"));
#endif
        _casTimer.Tick += async (_, _) => await RefreshConditionalAccessAsync();
        Text = _yuriB2 is null ? SchedulerProgram.TerrestrialWindowTitle : SchedulerProgram.YuriWindowTitle;
        using var iconStream = Assembly.GetExecutingAssembly().GetManifestResourceStream("LibreYuriDTV.AppIcon")!;
        using var applicationIcon = new Icon(iconStream);
        Icon = (Icon)applicationIcon.Clone();
        var workArea = Screen.FromPoint(Cursor.Position).WorkingArea;
        ClientSize = new Size(Math.Min(1160, workArea.Width - 80), Math.Min(940, workArea.Height - 100));
        MinimumSize = new Size(680, 600);
        StartPosition = FormStartPosition.CenterScreen;
        BackColor = Color.FromArgb(2, 4, 8);
        Controls.Add(_web);
        FormClosing += OnFormClosing;
        Shown += async (_, _) => await InitializeWebAsync();
        _recoveryTimer.Tick += async (_, _) => await RecoveryTimerTickAsync();
    }

    private async Task InitializeWebAsync()
    {
        Directory.CreateDirectory(_paths.StateRoot);
        var environment = await CoreWebView2Environment.CreateAsync(null, Path.Combine(_paths.StateRoot, _options.DemoMonitor ? "WebView2-preview" : "WebView2"));
        await _web.EnsureCoreWebView2Async(environment);
        _web.CoreWebView2.Settings.AreDevToolsEnabled = false;
        _web.CoreWebView2.Settings.AreDefaultContextMenusEnabled = false;
        _web.CoreWebView2.Settings.AreBrowserAcceleratorKeysEnabled = false;
        _web.CoreWebView2.WebMessageReceived += OnWebMessage;
        _web.CoreWebView2.NavigationCompleted += async (_, _) =>
        {
            if (_options.DemoMonitor) LoadDemoMonitor();
            Publish();
            if (!_options.DemoMonitor)
            {
                _casTimer.Start();
                await RefreshConditionalAccessAsync();
            }
            if (_yuriB2 is not null) return;
            if (_options.AutoStart && !_options.DemoMonitor && _regionController?.Current is not null)
            {
                await Task.Delay(250);
                await StartServiceAsync();
            }
        };
        var localePath = Path.Combine(_paths.StateRoot, "console-locale.txt");
        var locale = "en";
        try { if (File.Exists(localePath)) locale = File.ReadAllText(localePath).Trim(); }
        catch (IOException) { }
        if (locale is not ("en" or "ja" or "zh")) locale = "en";
        _web.NavigateToString(LoadHtml(_yuriB2 is not null).Replace("<html lang=\"en\">", $"<html lang=\"en\" data-preferred-locale=\"{locale}\">", StringComparison.Ordinal));
    }

    internal static string LoadHtml(bool yuriB2 = false)
    {
        var assembly = Assembly.GetExecutingAssembly();
        var names = assembly.GetManifestResourceNames();
        string ReadText(string suffix)
        {
            var name = names.Single(n => n.EndsWith(suffix, StringComparison.Ordinal));
            using var stream = assembly.GetManifestResourceStream(name)!;
            using var reader = new StreamReader(stream, Encoding.UTF8);
            return reader.ReadToEnd();
        }
        var html = ReadText("ui.scheduler.html");
        if (yuriB2)
            html = html.Replace("<body data-phase=\"off\">", "<body data-phase=\"off\" data-receiver=\"b2\">", StringComparison.Ordinal)
                .Replace("<title>" + SchedulerProgram.TerrestrialWindowTitle + "</title>",
                    "<title>" + SchedulerProgram.YuriWindowTitle + "</title>", StringComparison.Ordinal);
        var css = ReadText("ui.console.css");
        var setupCss = ReadText("ui.receiver-setup.css");
        foreach (var fontName in names.Where(n => n.Contains(".ui.fonts.", StringComparison.Ordinal) && n.EndsWith(".woff2", StringComparison.Ordinal)))
        {
            using var stream = assembly.GetManifestResourceStream(fontName)!;
            using var bytes = new MemoryStream();
            stream.CopyTo(bytes);
            var relativeName = fontName[(fontName.IndexOf(".ui.fonts.", StringComparison.Ordinal) + ".ui.fonts.".Length)..];
            css = css.Replace("fonts/" + relativeName, "data:font/woff2;base64," + Convert.ToBase64String(bytes.ToArray()), StringComparison.Ordinal);
        }
        html = html.Replace("<link rel=\"stylesheet\" href=\"console.css\">", "<style>" + css + "</style>", StringComparison.Ordinal);
        html = html.Replace("<link rel=\"stylesheet\" href=\"receiver-setup.css\">", "<style>" + setupCss + "</style>", StringComparison.Ordinal);
        var architecture = Convert.ToBase64String(Encoding.UTF8.GetBytes(ReadText("ui.assets.opentv-architecture.svg")));
        html = html.Replace("assets/opentv-architecture.svg", "data:image/svg+xml;base64," + architecture, StringComparison.Ordinal);
        foreach (var script in new[] { "i18n.js", "constellation.js", "transport-metrics.js", "history-metrics.js", "scan-progress-state.js", "receiver-setup.js", "satellite.js", "console.js" })
            html = html.Replace("<script src=\"" + script + "\"></script>", "<script>" + ReadText("ui." + script) + "</script>", StringComparison.Ordinal);
        return html;
    }

    private void LoadDemoMonitor()
    {
        var levels = new[] { -7, -5, -3, -1, 1, 3, 5, 7 }.Select(value => value / Math.Sqrt(42.0)).ToArray();
        var random = new Random(20260908);
        _constellationPoints = Enumerable.Range(0, 320).Select(index => new[]
        {
            levels[index % levels.Length] + (random.NextDouble() - 0.5) * 0.055,
            levels[(index / levels.Length) % levels.Length] + (random.NextDouble() - 0.5) * 0.055
        }).ToArray();
        _phase = "running";
        _message = "Offline display preview · RX not connected";
        _currentChannel = "Display preview · Layer B 64QAM";
        _measuredInputRate = SampleRateHz;
        _layerAPackets = 1280;
        _layerBPackets = 43760;
        _layerBRs = 0.00012;
        _layerBViterbi = 0.0043;
        _adcRmsDbfs = -12.8;
        _adcPeakDbfs = -3.1;
        _adcClipPercent = 0.0003;
        _merDb = 25.4;
        _evmPercent = 5.37;
        _frequencyErrorHz = 37.2;
        _sampleErrorPpm = -0.84;
        _channelRippleDb = 4.2;
        _delaySpreadUs = 0.73;
        _qualityScore = 82;
        _qualityLabel = "Good";
        _lockState = "OK";
        _ofdmLock = _tsFlowing = true;
        _signalPresent = true;
        _acquisitionState = "stable";
        _inputRateRatio = 1.0;
        _outputRateRatio = 0.998;
        _deliveryState = "stable";
        _realtimeCapable = true;
        _faultDetail = "Offline display preview; endpoint probe not run";
        _deviceEvidence = "demo_only";
    }

    private async void OnWebMessage(object? sender, CoreWebView2WebMessageReceivedEventArgs e)
    {
        // Display preview is passive even if a command is sent directly to the bridge.
        if (_options.DemoMonitor) return;
        try
        {
            using var json = JsonDocument.Parse(e.WebMessageAsJson);
            var action = json.RootElement.GetProperty("action").GetString();
            if (action == "setLocale")
            {
                var locale = json.RootElement.GetProperty("locale").GetString();
                if (locale is not ("en" or "ja" or "zh")) return;
                Directory.CreateDirectory(_paths.StateRoot);
                var localePath = Path.Combine(_paths.StateRoot, "console-locale.txt");
                File.WriteAllText(localePath + ".tmp", locale, new UTF8Encoding(false));
                File.Move(localePath + ".tmp", localePath, true);
                return;
            }
            if (_yuriB2 is not null) { await HandleYuriB2Async(action, json.RootElement); return; }
            if (TryHandleRegionMessage(json.RootElement)) return;
            if (action == "toggle")
            {
                if (_scanRunning) return;
                if (_serviceCts is null) await StartServiceAsync();
                else await StopServiceAsync();
            }
            else if (action == "openOutput") OpenOutput();
            else if (action == "focusTv") FocusTvTest();
            else if (action == "scanChannels") await ScanChannelsAsync();
            else if (action == "discoverDevices") await DiscoverDevicesAsync();
            else if (action == "setDeviceUri") SaveDeviceUri(json.RootElement.GetProperty("uri").GetString() ?? "");
            else if (action == "toggleRecording")
            {
                if (_recordingActive) await StopQualityRecordingAsync();
                else await StartQualityRecordingAsync();
            }
        }
        catch (Exception ex)
        {
            if (_yuriB2 is not null)
            {
                _yuriStatus = "b2Error";
                _yuriDetail = ex.Message;
                Publish();
                return;
            }
            Log("UI: " + ex.Message);
            SetState("error", ex.Message);
        }
    }

    private async Task ScanChannelsAsync()
    {
        if (_scanRunning) return;
        if (_regionController?.Current is null)
        {
            PostRegionMessage(new { type = "regionSetupRequired", region = BuildRegionView() });
            Publish();
            return;
        }
        if (_serviceCts is not null || _serviceStopping ||
            Process.GetProcessesByName("TVTest").Any(process => !process.HasExited))
        {
            RejectScan("Close TV playback before scanning");
            return;
        }
        if (!ReceiverBackend.Current.HasDeviceUri)
        {
            RejectScan("Set an IIO device address or use Scan IIO devices first");
            return;
        }

        var deviceUri = ReceiverBackend.Current.Configuration.DeviceUri;
        if (!File.Exists(_paths.PackagedDriver) || !File.Exists(_paths.InstalledDriver) ||
            !HashesEqual(_paths.PackagedDriver, _paths.InstalledDriver))
        {
            RejectScan("TVTest integration is missing or outdated. Install the matching BonDriver before scanning; existing channels were not changed.");
            return;
        }
        _scanRunning = true;
        _scanOverallPercent = 0;
        _scanProgress = new("preparing", 0, 0, null, 0, 0, "Checking existing channel files", 0);
        _scanProgressUpdatedAt = DateTimeOffset.UtcNow;
        _scanProgressVisibleUntil = null;
        SetState("scanning", "Checking existing channel files");
        try
        {
            var channelFiles = await InspectScanChannelFilesAsync();
            if (channelFiles.Files.Length > 0 && !ConfirmScanChannelReset(channelFiles))
            {
                _scanProgress = new("cancelled", 0, 0, null, 0, 0, "Scan cancelled; existing channel files were kept.", 0);
                _scanProgressUpdatedAt = DateTimeOffset.UtcNow;
                _scanProgressVisibleUntil = null;
                SetState("off", _scanProgress.Message);
                return;
            }
            _scanProgress = new("preparing", 0, 0, null, 0, 0, "Preparing stage 1 spectrum scan", 0);
            SetState("scanning", "Scanning spectrum and verifying TMCC/TS; confirmed services will be imported into TVTest");
            var powerShell = Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.Windows),
                "System32", "WindowsPowerShell", "v1.0", "powershell.exe");
            var info = new ProcessStartInfo(powerShell)
            {
                WorkingDirectory = AppContext.BaseDirectory,
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                StandardOutputEncoding = Encoding.UTF8,
                StandardErrorEncoding = Encoding.UTF8
            };
            foreach (var argument in new[]
            {
                "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                "-File", _paths.ScanScript,
                "-TargetDirectory", _paths.TvTestDirectory,
                "-ServiceMapPath", _paths.ServiceMap,
                "-ServiceIndexPath", _paths.ServiceIndex,
                "-WorkspaceRoot", _paths.Workspace,
                "-DeviceUri", deviceUri,
                "-ClearChannelsFingerprint", channelFiles.Fingerprint,
                "-ControllerPid", Environment.ProcessId.ToString(System.Globalization.CultureInfo.InvariantCulture)
            }) info.ArgumentList.Add(argument);

            // NHK is an explicit user opt-in. The scanner enforces the same
            // policy, so a stale or hand-crafted UI message cannot enable it.
            if (_regionController.Current?.IncludeNhk == true)
                info.ArgumentList.Add("-AllowNhk");

            ApplyRegionScanEnvironment(info);
            await using var progressRpc = new ScanProgressRpcServer();
            progressRpc.ApplyEnvironment(info);
            using var progressRpcCts = new CancellationTokenSource();
            var progressRpcTask = progressRpc.RunAsync(ApplyScanRpcFrameAsync, progressRpcCts.Token);
            try
            {
                _scanProcess = Process.Start(info) ?? throw new InvalidOperationException("Could not start the two-stage scanner");
                var streamedOutput = new List<string>();
                string? scannerReportPath = null;
                var standardError = _scanProcess.StandardError.ReadToEndAsync();
                while (await _scanProcess.StandardOutput.ReadLineAsync() is { } line)
                {
                    streamedOutput.Add(line);
                    const string scanSessionPrefix = "LIBRESDR_SCAN_SESSION|";
                    if (line.StartsWith(scanSessionPrefix, StringComparison.Ordinal))
                        scannerReportPath = line[scanSessionPrefix.Length..].Trim();
                    const string resetPrefix = "LIBRESDR_CHANNEL_RESET|";
                    if (line.StartsWith(resetPrefix, StringComparison.Ordinal))
                    {
                        _planSummary = ReadPlanSummary(_paths.InstalledScanPlan);
                        Log("SCAN: old channel files cleared; backup: " + line[resetPrefix.Length..]);
                        Publish();
                    }
                    if (SchedulerScanProtocol.TryParseLogMessage(line, out var scanMessage) && scanMessage is not null)
                    {
                        Log("SCAN: " + scanMessage);
                    }
                }
                await _scanProcess.WaitForExitAsync();
                var output = string.Join(Environment.NewLine, streamedOutput);
                var error = await standardError;
                if (_scanProcess.ExitCode != 0)
                {
                    var errorLines = error.Split('\n', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries);
                    var outputLines = output.Split('\n', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries);
                    const string failureMarker = "LIBRESDR_SCAN_FAILURE|";
                    var markedFailure = outputLines.FirstOrDefault(line => line.StartsWith(failureMarker, StringComparison.Ordinal));
                    var detail = markedFailure is not null
                        ? markedFailure[failureMarker.Length..]
                        : errorLines.FirstOrDefault(line =>
                            line.Contains("Two-stage scanner failed", StringComparison.OrdinalIgnoreCase) ||
                            line.Contains("previous TVTest scan data was not changed", StringComparison.OrdinalIgnoreCase))
                        ?? errorLines.FirstOrDefault()
                        ?? outputLines.FirstOrDefault()
                        ?? $"exit {_scanProcess.ExitCode}";
                    throw new InvalidOperationException(SchedulerScanProtocol.DescribeFailure(detail));
                }
                bool IsCompletedScanReport()
                {
                    if (string.IsNullOrWhiteSpace(scannerReportPath) || !File.Exists(scannerReportPath)) return false;
                    try
                    {
                        using var document = JsonDocument.Parse(File.ReadAllText(scannerReportPath, Encoding.UTF8));
                        var root = document.RootElement;
                        if (root.TryGetProperty("report", out var embedded)) root = embedded;
                        if (!root.TryGetProperty("Status", out var status) &&
                            !root.TryGetProperty("status", out status)) return false;
                        return string.Equals(status.GetString(), "complete", StringComparison.OrdinalIgnoreCase);
                    }
                    catch (JsonException) { return false; }
                    catch (IOException) { return false; }
                }

                ScanProgressRpcResult rpcResult;
                try
                {
                    rpcResult = await progressRpcTask.WaitAsync(TimeSpan.FromSeconds(3));
                }
                catch (Exception ex) when (IsCompletedScanReport())
                {
                    // A Docker interruption can take down the UI progress
                    // socket while the scanner still finishes and writes the
                    // authoritative report.  Do not make the next scan depend
                    // on a stale WebSocket acknowledgement.
                    Log($"SCAN: progress channel unavailable; using completed scanner report ({ex.Message})");
                    rpcResult = new ScanProgressRpcResult(0, 0, true);
                }
                catch (Exception ex)
                {
                    throw new InvalidOperationException("Scanner exited without progress completion acknowledgement; check the import report.", ex);
                }
                if (!rpcResult.Completed || rpcResult.ProgressCount == 0)
                    throw new InvalidOperationException("Scan completion was not acknowledged; check the import report.");

                File.Copy(_paths.InstalledScanPlan, _paths.PackagedScanPlan, true);
            _planSummary = ReadPlanSummary(_paths.InstalledScanPlan);
                var reportPath = Path.Combine(_paths.TvTestDirectory, "LibreSDR-scan-state", "scan-backport-report.json");
                var importedServices = 0;
                var provisionalServices = 0;
                var excludedNhkServices = 0;
                if (File.Exists(reportPath))
                {
                    using var report = JsonDocument.Parse(File.ReadAllText(reportPath, Encoding.UTF8));
                    if (report.RootElement.TryGetProperty("imported_services", out var imported))
                        importedServices = imported.GetInt32();
                    if (report.RootElement.TryGetProperty("provisional_services", out var provisional))
                        provisionalServices = provisional.GetInt32();
                    if (report.RootElement.TryGetProperty("excluded_nhk_count", out var excludedNhk) &&
                        excludedNhk.ValueKind == JsonValueKind.Number)
                        excludedNhkServices = excludedNhk.GetInt32();
                }
                Log($"Scan imported: {_planSummary}");
                var completed = _scanProgress;
                _scanOverallPercent = 100;
                _scanProgress = new(
                    "complete",
                    completed?.Total ?? 0,
                    completed?.Total ?? 0,
                    null,
                    importedServices,
                    completed?.Weak ?? 0,
                    provisionalServices > 0
                        ? $"Scan complete: imported {importedServices} services; {provisionalServices} provisional SID names (SDT name missing)" +
                          (excludedNhkServices > 0 ? $"; skipped {excludedNhkServices} unselected NHK services" : "")
                        : $"Scan complete: imported {importedServices} primary services" +
                          (excludedNhkServices > 0 ? $"; skipped {excludedNhkServices} unselected NHK services" : ""),
                    100);
                _scanProgressUpdatedAt = DateTimeOffset.UtcNow;
                _scanProgressVisibleUntil = _scanProgressUpdatedAt + SchedulerScanProtocol.TerminalVisibility;
                _message = _scanProgress.Message;
                Publish();
                await Task.Delay(1200);
                SetState("off", provisionalServices > 0
                    ? $"Scan complete: imported {importedServices} services; {provisionalServices} provisional SID names" +
                      (excludedNhkServices > 0 ? $"; skipped {excludedNhkServices} unselected NHK services" : "") +
                      "; open TVTest to select a channel"
                    : $"Scan complete: imported {importedServices} primary services" +
                      (excludedNhkServices > 0 ? $"; skipped {excludedNhkServices} unselected NHK services" : "") +
                      "; open TVTest to select a channel");
            }
            finally
            {
                progressRpcCts.Cancel();
                try { await progressRpcTask.WaitAsync(TimeSpan.FromSeconds(1)); }
                catch { }
            }
        }
        catch (Exception ex)
        {
            var interrupted = _scanProgress;
            _scanOverallPercent = Math.Min(_scanOverallPercent, 99);
            _scanProgress = new(
                "failed",
                interrupted?.Current ?? 0,
                interrupted?.Total ?? 0,
                interrupted?.CenterHz,
                interrupted?.Found ?? 0,
                interrupted?.Weak ?? 0,
                ex.Message,
                _scanOverallPercent);
            _scanProgressUpdatedAt = DateTimeOffset.UtcNow;
            _scanProgressVisibleUntil = _scanProgressUpdatedAt + SchedulerScanProtocol.TerminalVisibility;
            Log("SCAN: " + ex.Message);
            SetState("off", ex.Message);
        }
        finally
        {
            _scanProcess?.Dispose();
            _scanProcess = null;
            _scanRunning = false;
            Publish();
        }
    }

    private void RejectScan(string message)
    {
        _scanOverallPercent = 0;
        _scanProgress = new("failed", 0, 0, null, 0, 0, message, 0);
        _scanProgressUpdatedAt = DateTimeOffset.UtcNow;
        _scanProgressVisibleUntil = _scanProgressUpdatedAt + SchedulerScanProtocol.TerminalVisibility;
        SetState("off", message);
    }

    private Task ApplyScanRpcFrameAsync(ScanProgressRpcFrame frame, CancellationToken cancellationToken)
    {
        if (!InvokeRequired)
        {
            ApplyScanRpcFrame(frame);
            return Task.CompletedTask;
        }
        var completion = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        BeginInvoke((Action)(() =>
        {
            try
            {
                ApplyScanRpcFrame(frame);
                completion.TrySetResult();
            }
            catch (Exception ex) { completion.TrySetException(ex); }
        }));
        return completion.Task.WaitAsync(cancellationToken);
    }

    private void ApplyScanRpcFrame(ScanProgressRpcFrame frame)
    {
        if (frame.Type == "heartbeat")
        {
            Publish();
            return;
        }
        var update = frame.Progress ?? throw new InvalidDataException("Scan progress RPC is missing scan state");
        var progress = new SchedulerScanProgress(
            update.Stage,
            update.Current,
            update.Total,
            update.CenterHz,
            update.Found,
            update.Weak,
            update.Message,
            update.Percent);
        _scanOverallPercent = SchedulerScanProtocol.AdvanceOverallPercent(_scanOverallPercent, progress, false);
        var displayProgress = progress.Stage.Equals("complete", StringComparison.OrdinalIgnoreCase)
            ? progress with { Stage = "import", Message = "Scan finished; importing the TVTest channel list…" }
            : progress;
        _scanProgress = displayProgress with { OverallPercent = _scanOverallPercent };
        _scanProgressUpdatedAt = DateTimeOffset.UtcNow;
        _message = _scanProgress.Message;
        Publish();
    }

    private async Task StartServiceAsync()
    {
        if (_serviceCts is not null || _serviceStopping || _scanRunning) return;
        try
        {
            if (!ReceiverBackend.Current.HasDeviceUri) throw new InvalidOperationException("Set an IIO device address or use Scan IIO devices first.");
            foreach (var file in _paths.RequiredFiles())
                if (!File.Exists(file)) throw new FileNotFoundException("Required receiver component is missing", file);
            if (!HashesEqual(_paths.PackagedDriver, _paths.InstalledDriver))
                throw new InvalidDataException("TVTest BonDriver_LibreSDR.dll does not match this controller. Install the matching TVTest integration before starting reception.");

            Directory.CreateDirectory(_paths.RunsRoot);
            await CleanupStaleControllerLeaseAsync();
            _serviceCts = new CancellationTokenSource();
            lock (_recoveryLock)
            {
                _activeTuneRequest = null;
                _activeTuneRevision = 0;
                _automaticRecoveries = 0;
                _lastRecoveryReason = null;
                _waitingForDevice = false;
                _deviceProbeCount = 0;
                _lastDeviceProbeAt = DateTimeOffset.MinValue;
                _faultDomain = "none";
                _faultCode = "OK";
                _faultDetail = "Tuning service started; waiting for endpoint probe";
                _deviceEvidence = "not_checked";
                _faultObservedAt = null;
            }
            var ready = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
            _pipeTask = Task.Run(() => PipeServerLoopAsync(_serviceCts.Token, ready));
            await ready.Task.WaitAsync(TimeSpan.FromSeconds(3));
            _recoveryTimer.Start();

            var info = new ProcessStartInfo(_paths.TvTest)
            {
                WorkingDirectory = _paths.TvTestDirectory,
                UseShellExecute = false
            };
            info.Environment["LIBRESDR_TVTEST_TELEMETRY"] = Path.Combine(_paths.TvTestDirectory, "LibreSDR-scan-state", "receiver-status.json");
            foreach (var arg in new[] { "/d", "BonDriver_LibreSDR.dll", "/log" }) info.ArgumentList.Add(arg);
            _tvtest = Process.Start(info) ?? throw new InvalidOperationException("TVTest process did not start");
            _tvtest.EnableRaisingEvents = true;
            _tvtest.Exited += (_, _) =>
            {
                if (!_serviceStopping && !IsDisposed)
                    BeginInvoke((Action)(async () => await StopServiceAsync(false)));
            };
            SetState("running", "TVTest opened; choose channel and service in TVTest");
            Log($"Tuning service ready: {PipeName} · {_planSummary}");
            if (_options.AutoStopSeconds > 0) _ = AutoStopAsync();
        }
        catch (Exception ex)
        {
            Log("ERROR: " + ex.Message);
            await StopServiceAsync();
            SetState("error", ex.Message);
            WriteReport("error", ex.ToString());
            if (_options.AutoStart) { Environment.ExitCode = 2; BeginInvoke(Close); }
        }
    }

    private async Task PipeServerLoopAsync(CancellationToken cancellationToken, TaskCompletionSource ready)
    {
        var first = true;
        while (!cancellationToken.IsCancellationRequested)
        {
            try
            {
                await using var pipe = new NamedPipeServerStream(PipeName, PipeDirection.InOut, 1,
                    PipeTransmissionMode.Byte, PipeOptions.Asynchronous, 4096, 4096);
                if (first) { first = false; ready.TrySetResult(); }
                await pipe.WaitForConnectionAsync(cancellationToken);
                using var reader = new StreamReader(pipe, new UTF8Encoding(false), false, 4096, true);
                using var writer = new StreamWriter(pipe, new UTF8Encoding(false), 4096, true) { AutoFlush = true };
                var line = await reader.ReadLineAsync(cancellationToken);
                if (line is null) continue;
                TuneRequest request;
                long revision;
                try
                {
                    request = ParseTuneRequest(line);
                    revision = Interlocked.Increment(ref _tuneRevision);
                    var reportDirectory = AllocateRunDirectory(request, revision);
                    await writer.WriteLineAsync(JsonSerializer.Serialize(new
                    {
                        ok = true,
                        accepted = true,
                        revision,
                        reportDirectory
                    }).AsMemory(), cancellationToken);
                    _ = Task.Run(() => HandleTuneAsync(request, revision, reportDirectory), cancellationToken);
                }
                catch (Exception ex)
                {
                    await writer.WriteLineAsync(JsonSerializer.Serialize(new { ok = false, error = ex.Message }).AsMemory(), cancellationToken);
                    continue;
                }
            }
            catch (OperationCanceledException) { break; }
            catch (Exception ex)
            {
                LogThreadSafe("Tuning pipe: " + ex.Message);
                await Task.Delay(100, cancellationToken);
            }
        }
        ready.TrySetCanceled(cancellationToken);
    }

    private string AllocateRunDirectory(TuneRequest request, long revision)
    {
        var stem = $"{DateTime.Now:yyyyMMdd-HHmmss-fff}-s{request.Space}-c{request.ChannelIndex}-{request.FrequencyHz}";
        for (var suffix = 0; suffix < 100; suffix++)
        {
            var name = suffix == 0 ? stem : $"{stem}-r{revision}-{suffix}";
            var candidate = Path.Combine(_paths.RunsRoot, name);
            if (Directory.Exists(candidate)) continue;
            Directory.CreateDirectory(candidate);
            return candidate;
        }
        throw new IOException("Unable to allocate a unique tuning report directory");
    }

    private static TuneRequest ParseTuneRequest(string line)
    {
        using var json = JsonDocument.Parse(line);
        var root = json.RootElement;
        if (root.GetProperty("command").GetString() != "tune") throw new InvalidDataException("Unknown tuning command");
        var request = new TuneRequest(
            root.GetProperty("space").GetInt32(),
            root.GetProperty("channelIndex").GetInt32(),
            root.GetProperty("frequencyHz").GetInt64(),
            root.GetProperty("targetOffsetHz").GetInt32(),
            root.GetProperty("udpPort").GetInt32());
        if (request.Space is < 0 or > 1 || request.ChannelIndex < 0) throw new InvalidDataException("Invalid tuning table index");
        if (request.FrequencyHz is < 70_000_000 or > 6_000_000_000) throw new InvalidDataException("Frequency is outside the receiver range");
        if (Math.Abs(request.TargetOffsetHz) > 1_000_000) throw new InvalidDataException("Digital frequency offset exceeds the limit");
        if (request.UdpPort is < 1024 or > 65535) throw new InvalidDataException("UDP port is invalid");
        return request;
    }

    private async Task HandleTuneAsync(TuneRequest request, long revision, string runDirectory)
    {
        await _tuneGate.WaitAsync();
        try
        {
            if (_serviceCts is null || _serviceCts.IsCancellationRequested || revision != Volatile.Read(ref _tuneRevision)) return;
            BeginTuneTracking(request, revision, runDirectory);
            SetStateThreadSafe("tuning", $"Tuning TVTest to {request.FrequencyHz / 1e6:F6} MHz…");
            LogThreadSafe($"TVTest channel change: space {request.Space}, index {request.ChannelIndex}, {request.FrequencyHz / 1e6:F6} MHz");
            if (!await StopDemodulatorAsync(tolerateFailedExit: true)) return;
            if (_serviceCts is null || _serviceCts.IsCancellationRequested || revision != Volatile.Read(ref _tuneRevision)) return;
            await StartDemodulatorAsync(request, revision, recovery: false, runDirectory);
        }
        catch (Exception ex)
        {
            LogThreadSafe("ERROR: " + ex.Message);
            SetStateThreadSafe("error", ex.Message);
        }
        finally { _tuneGate.Release(); }
    }

    private async Task<bool> StartDemodulatorAsync(TuneRequest request, long revision, bool recovery, string? preparedRunDirectory = null)
    {
        var startedAt = DateTimeOffset.Now;
        lock (_recoveryLock)
        {
            _demodStartedAt = startedAt;
            _lastLiveStatusAt = startedAt;
            _lastPacketProgressAt = startedAt;
            _lastRecoveryPacketCount = 0;
            if (!recovery)
            {
                _transportEverFlowed = false;
                _recoveryAttempt = 0;
                _nextRecoveryAt = DateTimeOffset.MinValue;
            }
        }
        _rxRestoreConfirmed = false;
        _rxWasConfigured = false;
        _liveInputSamples = _layerAPackets = _layerBPackets = 0;
        _lastQualityLayerBPackets = 0;
        _measuredInputRate = _layerBRs = _layerBViterbi = null;
        _adcRmsDbfs = _adcPeakDbfs = _adcClipPercent = null;
        _merDb = _evmPercent = _frequencyErrorHz = _sampleErrorPpm = null;
        _channelRippleDb = _delaySpreadUs = null;
        _demodUptimeSeconds = 0;
        _lastQualityStatusAtUtc = DateTimeOffset.MinValue;
        _signalPresent = false;
        _acquisitionState = "waiting";
        _inputRateRatio = _outputRateRatio = null;
        _intervalCcBreaks = _intervalSyncErrors = _intervalTeiPackets = 0;
        _deliveryState = "waiting";
        _realtimeCapable = false;
        _qualityScore = 0;
        _qualityLabel = "Waiting for synchronization";
        _lockState = "Waiting for IQ";
        _ofdmLock = _tsFlowing = false;
        _constellationPoints = Array.Empty<double[]>();
        if (!recovery)
            _runDir = preparedRunDirectory ?? _runDir ?? AllocateRunDirectory(request, revision);
        else
            // A stop.request is a one-shot cancellation marker.  Recovery
            // must never reuse the previous session directory, otherwise the
            // new controller observes the old marker and exits before it can
            // touch RX.  Keep each recovery attempt as its own evidence run.
            _runDir = preparedRunDirectory ?? AllocateRunDirectory(request, revision);
        Directory.CreateDirectory(_runDir);
        _channelDisplayName = ScannedChannelDisplay.Read(_paths.InstalledScanPlan, request.ChannelIndex, request.FrequencyHz);
        _currentChannel = $"{_channelDisplayName} · {request.FrequencyHz / 1e6:F6} MHz";
        var cancellationToken = _serviceCts?.Token ?? CancellationToken.None;
        var endpoint = await ProbeIiodEndpointAsync(cancellationToken);
        if (!endpoint.Ready)
        {
            ApplyEndpointFaultThreadSafe(endpoint.Attribution);
            return false;
        }
        ClearFaultThreadSafe(endpoint.Attribution);
        SetStateThreadSafe("tuning", "IIOD endpoint responded; saving RX baseline…");
        _stopFile = Path.Combine(_runDir, "stop.request");

        var startInfo = ReceiverBackend.Current.CreateLiveControllerStartInfo(new ReceiverLiveRequest(
            _paths.LiveController, _paths.Workspace, _runDir, _stopFile,
            request.FrequencyHz, SampleRateHz, RfBandwidthHz, GainDb, request.UdpPort, 1235,
            TargetOffsetHz: request.TargetOffsetHz, IioAttrPath: _paths.IioAttr, IioReadDevPath: _paths.IioReadDev));
        _liveController = StartCaptured(startInfo, line => HandleLiveLine(line, revision));
        WriteControllerLease(_liveController, _runDir, _stopFile);
        await Task.Delay(300);
        if (_liveController.HasExited)
        {
            var code = _liveController.ExitCode;
            _liveController.Dispose();
            _liveController = null;
            ClearControllerLease();
            throw new InvalidOperationException($"Live demodulator exited early: {code}");
        }
        return true;
    }

    private async Task<bool> StopDemodulatorAsync(bool tolerateFailedExit = false)
    {
        var process = _liveController;
        if (process is null) return true;
        if (!process.HasExited && _stopFile is not null)
        {
            await ReceiverBackend.Current.RequestStopAsync(_stopFile);
            using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(30));
            try { await process.WaitForExitAsync(timeout.Token); }
            catch (OperationCanceledException)
            {
                SetStateThreadSafe("error", "Demodulator stop timed out; process retained while waiting for RX recovery; see this run's record");
                return false;
            }
        }
        var code = process.ExitCode;
        var processId = process.Id;
        process.Dispose();
        if (_liveController == process)
        {
            _liveController = null;
            _stopFile = null;
        }
        ClearControllerLease(processId);
        if (code != 0)
        {
            if (tolerateFailedExit)
            {
                LogThreadSafe($"Previous demodulator exited unexpectedly ({code}); cleaned up and continued this tune");
                return true;
            }
            SetStateThreadSafe("error", $"Demodulator exit code {code}; see the RX recovery record");
            return false;
        }
        return true;
    }

    private void HandleLiveLine(string line, long revision)
    {
        if (revision != Volatile.Read(ref _tuneRevision)) return;
        if (InvokeRequired) { BeginInvoke((Action)(() => HandleLiveLine(line, revision))); return; }
        try
        {
            using var json = JsonDocument.Parse(line);
            var root = json.RootElement;
            var kind = root.TryGetProperty("event", out var item) ? item.GetString() : null;
            ObserveControllerLine(revision);
            switch (kind)
            {
                case "preflight": SetState("tuning", "Checking the IIOD endpoint; RX unchanged…"); break;
                case "iio_wait":
                    ApplyFault(FaultAttributionPolicy.Classify("IIOD endpoint not ready"), "controller");
                    SetDeviceWaiting("IIOD endpoint is not responding; distinguishing the network path from the board service (RX unchanged)");
                    break;
                case "iio_ready":
                    ClearFault(FaultAttributionPolicy.Reachable);
                    SetState("tuning", "IIOD endpoint connected; saving the baseline and configuring RX…");
                    break;
                case "configured":
                    _rxWasConfigured = true;
                    _deviceEvidence = "rx_configured_and_readback";
                    SetState("tuning", "RX readback matches; starting gr-isdb-t…");
                    break;
                case "ready": SetState("tuning", "gr-isdb-t ready; attaching live IQ…"); break;
                case "running": SetState("running", $"Live demodulation · {_currentChannel}"); break;
                case "status":
                    _demodUptimeSeconds = ReadDouble(root, "uptime_s") ?? 0;
                    _liveInputSamples = ReadInt64(root, "input_complex_samples");
                    _layerAPackets = ReadInt64(root, "layer_a_packets");
                    _layerBPackets = ReadInt64(root, "layer_b_packets");
                    ObservePacketProgress(revision, _layerAPackets + _layerBPackets);
                    _measuredInputRate = ReadDouble(root, "input_rate_measured_sps");
                    _layerBRs = ReadNestedDouble(root, "layer_b_rs", "latest");
                    _layerBViterbi = ReadNestedDouble(root, "layer_b_viterbi", "latest");
                    _adcRmsDbfs = ReadNestedDouble(root, "signal", "adc_rms_dbfs");
                    _adcPeakDbfs = ReadNestedDouble(root, "signal", "adc_peak_dbfs");
                    _adcClipPercent = ReadNestedDouble(root, "signal", "adc_clip_percent");
                    _signalPresent = ReadNestedBool(root, "signal", "present") ?? false;
                    _merDb = ReadNestedDouble(root, "quality", "mer_db");
                    _evmPercent = ReadNestedDouble(root, "quality", "evm_percent");
                    _qualityScore = ReadNestedInt(root, "quality", "score") ?? 0;
                    _qualityLabel = ReadNestedString(root, "quality", "label") ?? "Waiting for quality assessment";
                    _lockState = ReadNestedString(root, "synchronization", "lock_state") ?? "Searching";
                    _ofdmLock = ReadNestedBool(root, "synchronization", "ofdm_lock") ?? false;
                    _tsFlowing = ReadNestedBool(root, "synchronization", "ts_flowing") ?? false;
                    _acquisitionState = ReadNestedString(root, "synchronization", "acquisition_state") ?? "unknown";
                    _frequencyErrorHz = ReadNestedDouble(root, "synchronization", "frequency_error_hz");
                    _sampleErrorPpm = ReadNestedDouble(root, "synchronization", "sample_error_ppm");
                    _channelRippleDb = ReadNestedDouble(root, "channel_response", "ripple_db_p90_p10");
                    _delaySpreadUs = ReadNestedDouble(root, "channel_response", "rms_delay_spread_us");
                    _inputRateRatio = ReadNestedDouble(root, "realtime", "input_rate_ratio");
                    _outputRateRatio = ReadNestedDouble(root, "realtime", "output_rate_ratio");
                    _intervalCcBreaks = ReadNestedInt(root, "realtime", "candidate_cc_breaks_interval") ?? 0;
                    _intervalSyncErrors = ReadNestedInt(root, "realtime", "sync_errors_interval") ?? 0;
                    _intervalTeiPackets = ReadNestedInt(root, "realtime", "tei_packets_interval") ?? 0;
                    _deliveryState = ReadNestedString(root, "realtime", "delivery_state") ?? "unknown";
                    _realtimeCapable = ReadNestedBool(root, "realtime", "realtime_capable") ?? false;
                    _constellationPoints = ReadConstellationPoints(root);
                    RefreshTunerTransportStatus();
                    CaptureQualityStatus();
                    _phase = ReceptionPhasePolicy.Observe(_phase, _ofdmLock, _tsFlowing);
                    _message = "controllerLive";
                    Publish();
                    break;
                case "error":
                    var errorText = root.TryGetProperty("message", out var error) ? error.GetString() ?? "Live pipeline error" : "Live pipeline error";
                    var fault = FaultAttributionPolicy.Classify(errorText);
                    ApplyFault(fault, "controller");
                    if (fault.RetryEndpoint)
                        SetDeviceWaiting(fault.UserMessage);
                    else
                    {
                        lock (_recoveryLock)
                        {
                            _waitingForDevice = false;
                            _nextRecoveryAt = DateTimeOffset.Now.AddSeconds(fault.Domain == "network_policy" ? 10 : 4);
                        }
                        SetState("error", fault.UserMessage);
                    }
                    break;
                case "restored":
                    var restoreSucceeded = root.TryGetProperty("restore_errors", out var restoreErrors) &&
                                           restoreErrors.ValueKind == JsonValueKind.Array && restoreErrors.GetArrayLength() == 0 &&
                                           root.TryGetProperty("state_after", out var stateAfter) && stateAfter.ValueKind == JsonValueKind.Object;
                    _rxRestoreConfirmed = _rxWasConfigured && restoreSucceeded;
                    Log(!_rxWasConfigured ? "RX configuration was not completed; no restore was needed" :
                        _rxRestoreConfirmed ? "RX parameters were restored and read back before startup" : "RX restore was not fully confirmed; see this run's record");
                    break;
                case "log": if (root.TryGetProperty("message", out var message)) Log(message.GetString() ?? line); break;
            }
        }
        catch (JsonException) { Log(line); }
        catch (Exception ex) { Log($"State data ignored · {ex.GetType().Name}: {ex.Message}"); }
    }

    private void BeginTuneTracking(TuneRequest request, long revision, string runDirectory)
    {
        var now = DateTimeOffset.Now;
        _runDir = runDirectory;
        _qualityEventTracker.Reset();
        _sustainedTransportMonitor.Reset();
        _sustainedTransport = SustainedTransportSnapshot.Empty;
        _tunerTransportAccumulator.Reset();
        ResetConditionalAccess();
        _tunerTransport = null;
        _tunerTransportInterval = TunerTransportInterval.Empty;
        _tunerTransportReadError = null;
        _effectiveTransportBasis = "source_pre_udp";
        _qualityTimelineSamples = 0;
        _qualityBadEvents = 0;
        _lastQualityLayerBPackets = 0;
        _qualityRecoveryPending = false;
        _lastQualityEvent = "No adverse events";
        lock (_recoveryLock)
        {
            _activeTuneRequest = request;
            _activeTuneRevision = revision;
            _demodStartedAt = now;
            _lastLiveStatusAt = now;
            _lastPacketProgressAt = now;
            _lastRecoveryPacketCount = 0;
            _transportEverFlowed = false;
            _recoveryAttempt = 0;
            _nextRecoveryAt = DateTimeOffset.MinValue;
        }
    }

    private void ObserveControllerLine(long revision)
    {
        lock (_recoveryLock)
        {
            if (_activeTuneRevision == revision)
                _lastLiveStatusAt = DateTimeOffset.Now;
        }
    }

    private void ObservePacketProgress(long revision, long packets)
    {
        lock (_recoveryLock)
        {
            if (_activeTuneRevision != revision) return;
            if (packets > _lastRecoveryPacketCount)
            {
                _lastPacketProgressAt = DateTimeOffset.Now;
                _transportEverFlowed = true;
                _recoveryAttempt = 0;
                _nextRecoveryAt = DateTimeOffset.MinValue;
            }
            _lastRecoveryPacketCount = packets;
        }
    }

    private void RefreshTunerTransportStatus()
    {
        if (_runDir is null) return;
        var summaryPath = Path.Combine(_runDir, "tuner-transport-summary.json");
        if (!TunerTransportReportReader.TryRead(summaryPath, out var snapshot, out var error) || snapshot is null)
        {
            _tunerTransportReadError = error;
            return;
        }
        _tunerTransport = snapshot;
        _tunerTransportInterval = _tunerTransportAccumulator.Observe(snapshot);
        _tunerTransportReadError = null;
    }

    private static int SaturatingInt(long value) => value <= 0 ? 0 : value >= int.MaxValue ? int.MaxValue : (int)value;

    private void CaptureQualityStatus()
    {
        if (_runDir is null) return;
        var now = DateTimeOffset.UtcNow;
        var windowStart = _lastQualityStatusAtUtc == DateTimeOffset.MinValue
            ? now.AddSeconds(-Math.Min(1.0, _demodUptimeSeconds))
            : _lastQualityStatusAtUtc;
        _lastQualityStatusAtUtc = now;
        var tunerCc = SaturatingInt(Math.Max(
            _tunerTransportInterval.InputContinuityErrors,
            _tunerTransportInterval.OutputContinuityErrors));
        var tunerErrors = SaturatingInt(Math.Max(
            Math.Max(_tunerTransportInterval.InputErrorPackets, _tunerTransportInterval.OutputErrorPackets),
            Math.Max(_tunerTransportInterval.InputSyncLossEvents, _tunerTransportInterval.OutputSyncLossEvents)));
        var tunerTei = SaturatingInt(Math.Max(
            _tunerTransportInterval.InputTeiPackets,
            _tunerTransportInterval.OutputTeiPackets));
        var tunerAuthoritative = _tunerTransport is { } tunerSnapshot &&
            _tunerTransportReadError is null &&
            _tunerTransportInterval.Generation == tunerSnapshot.Generation &&
            (tunerSnapshot.UpdatedUtc is null || now - tunerSnapshot.UpdatedUtc.Value <= TimeSpan.FromSeconds(3));
        var effective = TransportCounterPolicy.Select(
            tunerAuthoritative,
            _intervalCcBreaks, _intervalSyncErrors, _intervalTeiPackets,
            tunerCc, tunerErrors, tunerTei);
        var effectiveCc = effective.Cc;
        var effectiveErrors = effective.Errors;
        var effectiveTei = effective.Tei;
        _effectiveTransportBasis = effective.Basis;
        var layerBPacketDelta = Math.Max(0, _layerBPackets - _lastQualityLayerBPackets);
        _lastQualityLayerBPackets = _layerBPackets;
        var sustainedEligible = _demodUptimeSeconds >= 4.0 && _ofdmLock && _tsFlowing &&
                                string.Equals(_acquisitionState, "stable", StringComparison.OrdinalIgnoreCase);
        _sustainedTransport = _sustainedTransportMonitor.Observe(
            sustainedEligible,
            layerBPacketDelta,
            effectiveCc,
            effectiveErrors,
            effectiveTei,
            now);
        if (_sustainedTransport.ReacquireRecommended)
        {
            lock (_recoveryLock) _qualityRecoveryPending = true;
        }
        var assessment = _demodUptimeSeconds < 4.0
            ? new QualityAssessment("acquisition", "STARTUP_GRACE", "info", "Demodulator startup grace window", false, false)
            : _tunerTransportInterval.QueueDroppedDatagrams > 0
                ? new QualityAssessment("tuner_transport", "BONDRIVER_QUEUE_DROP", "critical",
                    $"BonDriver dropped {_tunerTransportInterval.QueueDroppedDatagrams} UDP datagrams", true, false, true)
            : _tunerTransportInterval.InvalidDatagrams > 0
                ? new QualityAssessment("tuner_transport", "UDP_DATAGRAM_INVALID", "critical",
                    $"BonDriver received {_tunerTransportInterval.InvalidDatagrams} invalid TS datagrams", true, false, true)
            : _tunerTransportInterval.SocketErrors > 0
                ? new QualityAssessment("tuner_transport", "UDP_SOCKET_ERROR", "critical",
                    $"BonDriver UDP receiver reported {_tunerTransportInterval.SocketErrors} socket errors", true, false, true)
            : QualityEventPolicy.Evaluate(
                _signalPresent, _adcClipPercent, _ofdmLock, _tsFlowing, _acquisitionState,
                _merDb, _evmPercent, _inputRateRatio, _outputRateRatio,
                effectiveCc, effectiveErrors, effectiveTei);
        if (_sustainedTransport.Degraded)
        {
            _qualityScore = Math.Min(_qualityScore, 25);
            _qualityLabel = "Persistent TS errors";
        }
        else if (tunerCc > 0 || tunerErrors > 0 || tunerTei > 0 ||
            _tunerTransportInterval.QueueDroppedDatagrams > 0 ||
            _tunerTransportInterval.InvalidDatagrams > 0 || _tunerTransportInterval.SocketErrors > 0)
        {
            _qualityScore = Math.Min(_qualityScore, 35);
            _qualityLabel = "Tuner TS errors";
        }
        else if (assessment.IsBad && assessment.Domain is "transport" or "tuner_transport")
        {
            _qualityScore = Math.Min(_qualityScore, 35);
            _qualityLabel = "TS window errors";
        }
        AppendQualityTimeline(now, windowStart, assessment, effectiveCc, effectiveErrors, effectiveTei);
        var transition = _qualityEventTracker.Observe(assessment, now);
        if (transition is not null) AppendQualityEvent(transition, windowStart, effectiveCc, effectiveErrors, effectiveTei);
    }

    private void AppendQualityTimeline(
        DateTimeOffset timestampUtc,
        DateTimeOffset windowStartUtc,
        QualityAssessment assessment,
        int effectiveCc,
        int effectiveErrors,
        int effectiveTei)
    {
        if (_runDir is null) return;
        TuneRequest? tune;
        lock (_recoveryLock) tune = _activeTuneRequest;
        var recordingSeconds = RecordingSeconds(timestampUtc);
        var item = new
        {
            schema = "gr-isdbt-quality-sample/v1",
            sequence = ++_qualityTimelineSamples,
            timestamp_utc = timestampUtc,
            timestamp_local = timestampUtc.ToLocalTime(),
            interval_start_utc = windowStartUtc,
            interval_duration_seconds = Math.Max(0, (timestampUtc - windowStartUtc).TotalSeconds),
            demod_seconds = _demodUptimeSeconds,
            demod_timecode = TimecodeFormatter.Display(_demodUptimeSeconds),
            recording_seconds = recordingSeconds,
            recording_timecode = recordingSeconds is null ? null : TimecodeFormatter.Display(recordingSeconds.Value),
            tune = tune is null ? null : new { space = tune.Space, channel_index = tune.ChannelIndex, frequency_hz = tune.FrequencyHz },
            signal = new { present = _signalPresent, adc_rms_dbfs = _adcRmsDbfs, adc_peak_dbfs = _adcPeakDbfs, adc_clip_percent = _adcClipPercent },
            synchronization = new { ofdm_lock = _ofdmLock, ts_flowing = _tsFlowing, acquisition_state = _acquisitionState, lock_state = _lockState },
            quality = new { score = _qualityScore, label = _qualityLabel, mer_db = _merDb, evm_percent = _evmPercent },
            realtime = new
            {
                input_rate_ratio = _inputRateRatio,
                output_rate_ratio = _outputRateRatio,
                cc_breaks_interval = _intervalCcBreaks,
                sync_errors_interval = _intervalSyncErrors,
                tei_packets_interval = _intervalTeiPackets,
                effective_cc_breaks_interval = effectiveCc,
                effective_error_packets_interval = effectiveErrors,
                effective_tei_packets_interval = effectiveTei,
                transport_counter_basis = _effectiveTransportBasis,
                delivery_state = _deliveryState,
                realtime_capable = _realtimeCapable
            },
            sustained_transport = new
            {
                state = _sustainedTransport.State,
                eligible_windows = _sustainedTransport.EligibleWindows,
                rolling_windows = _sustainedTransport.RollingWindows,
                rolling_bad_windows = _sustainedTransport.RollingBadWindows,
                rolling_damage = _sustainedTransport.RollingDamage,
                post_warmup_packets = _sustainedTransport.PostWarmupPackets,
                post_warmup_cc_breaks = _sustainedTransport.PostWarmupCcBreaks,
                post_warmup_error_packets = _sustainedTransport.PostWarmupErrorPackets,
                post_warmup_tei_packets = _sustainedTransport.PostWarmupTeiPackets,
                cc_per_million_packets = _sustainedTransport.CcPerMillionPackets,
                degraded = _sustainedTransport.Degraded,
                reacquire_recommended = _sustainedTransport.ReacquireRecommended,
                reacquire_attempts = _sustainedTransport.ReacquireAttempts,
                maximum_reacquire_attempts = _sustainedTransport.MaximumReacquireAttempts,
                cooldown_until_utc = _sustainedTransport.CooldownUntilUtc
            },
            tuner_transport = BuildTunerTransportView(),
            decoder = new { layer_b_rs_latest = _layerBRs, layer_b_viterbi_latest = _layerBViterbi },
            assessment = new { assessment.Domain, assessment.Code, assessment.Severity, assessment.Message, assessment.IsBad },
            fault = new { domain = _faultDomain, code = _faultCode, device_evidence = _deviceEvidence }
        };
        AppendJsonLine(Path.Combine(_runDir, "quality-timeline.jsonl"), item);

        var csv = Path.Combine(_runDir, "quality-timeline.csv");
        if (!File.Exists(csv))
            File.AppendAllText(csv,
                "timestamp_utc,timestamp_local,interval_start_utc,interval_duration_seconds,demod_timecode,recording_timecode,recording_active,space,channel_index,frequency_hz,input_rate_ratio,output_rate_ratio,signal_present,adc_rms_dbfs,adc_peak_dbfs,adc_clip_percent,ofdm_lock,ts_flowing,acquisition_state,mer_db,evm_percent,quality_score,source_cc_breaks_interval,source_sync_errors_interval,source_tei_packets_interval,effective_cc_breaks_interval,effective_error_packets_interval,effective_tei_packets_interval,effective_transport_basis,post_warmup_packets,post_warmup_cc_breaks,cc_per_million,rolling_bad_windows,rolling_windows,sustained_state,reacquire_attempts,tuner_input_d,tuner_input_e,tuner_input_s,tuner_output_d,tuner_output_e,tuner_output_s,tuner_queue_dropped_datagrams,tuner_invalid_datagrams,tuner_socket_errors,layer_b_rs_latest,layer_b_viterbi_latest,assessment_domain,assessment_code,severity,is_bad,fault_domain,fault_code\r\n",
                new UTF8Encoding(false));
        var cells = new object?[]
        {
            timestampUtc.ToString("O"), timestampUtc.ToLocalTime().ToString("O"),
            windowStartUtc.ToString("O"), Math.Max(0, (timestampUtc - windowStartUtc).TotalSeconds),
            TimecodeFormatter.Display(_demodUptimeSeconds), recordingSeconds is null ? null : TimecodeFormatter.Display(recordingSeconds.Value),
            _recordingActive, tune?.Space, tune?.ChannelIndex, tune?.FrequencyHz,
            _inputRateRatio, _outputRateRatio, _signalPresent, _adcRmsDbfs, _adcPeakDbfs, _adcClipPercent,
            _ofdmLock, _tsFlowing, _acquisitionState, _merDb, _evmPercent, _qualityScore,
            _intervalCcBreaks, _intervalSyncErrors, _intervalTeiPackets,
            effectiveCc, effectiveErrors, effectiveTei, _effectiveTransportBasis,
            _sustainedTransport.PostWarmupPackets, _sustainedTransport.PostWarmupCcBreaks,
            _sustainedTransport.CcPerMillionPackets, _sustainedTransport.RollingBadWindows,
            _sustainedTransport.RollingWindows, _sustainedTransport.State, _sustainedTransport.ReacquireAttempts,
            _tunerTransportInterval.InputContinuityErrors, _tunerTransportInterval.InputErrorPackets, _tunerTransportInterval.InputScrambledPackets,
            _tunerTransportInterval.OutputContinuityErrors, _tunerTransportInterval.OutputErrorPackets, _tunerTransportInterval.OutputScrambledPackets,
            _tunerTransportInterval.QueueDroppedDatagrams, _tunerTransportInterval.InvalidDatagrams, _tunerTransportInterval.SocketErrors,
            _layerBRs, _layerBViterbi,
            assessment.Domain, assessment.Code, assessment.Severity, assessment.IsBad, _faultDomain, _faultCode
        };
        File.AppendAllText(csv, string.Join(',', cells.Select(CsvCell)) + "\r\n", new UTF8Encoding(false));
    }

    private void AppendQualityEvent(
        QualityTransition transition,
        DateTimeOffset windowStartUtc,
        int effectiveCc,
        int effectiveErrors,
        int effectiveTei)
    {
        TuneRequest? tune;
        lock (_recoveryLock) tune = _activeTuneRequest;
        var recordingSeconds = RecordingSeconds(transition.TimestampUtc);
        var recordingWindowStart = RecordingSeconds(windowStartUtc);
        var demodWindowSeconds = Math.Max(0, _demodUptimeSeconds - (transition.TimestampUtc - windowStartUtc).TotalSeconds);
        var item = new
        {
            schema = "gr-isdbt-quality-event/v1",
            timestamp_utc = transition.TimestampUtc,
            timestamp_local = transition.TimestampUtc.ToLocalTime(),
            interval_start_utc = windowStartUtc,
            interval_end_utc = transition.TimestampUtc,
            demod_seconds = _demodUptimeSeconds,
            demod_timecode = TimecodeFormatter.Display(_demodUptimeSeconds),
            recording_seconds = recordingSeconds,
            recording_timecode = recordingSeconds is null ? null : TimecodeFormatter.Display(recordingSeconds.Value),
            recording_interval_start_seconds = recordingWindowStart,
            recording_interval_start_timecode = recordingWindowStart is null ? null : TimecodeFormatter.Display(recordingWindowStart.Value),
            transition = transition.Transition,
            domain = transition.Assessment.Domain,
            code = transition.Assessment.Code,
            severity = transition.Assessment.Severity,
            message = transition.Assessment.Message,
            is_bad = transition.Assessment.IsBad,
            tune = tune is null ? null : new { space = tune.Space, channel_index = tune.ChannelIndex, frequency_hz = tune.FrequencyHz },
            metrics = new
            {
                mer_db = _merDb, evm_percent = _evmPercent,
                source = new
                {
                    cc_breaks_interval = _intervalCcBreaks,
                    sync_errors_interval = _intervalSyncErrors,
                    tei_packets_interval = _intervalTeiPackets
                },
                effective = new
                {
                    cc_breaks_interval = effectiveCc,
                    error_packets_interval = effectiveErrors,
                    tei_packets_interval = effectiveTei,
                    transport_counter_basis = _effectiveTransportBasis
                },
                input_rate_ratio = _inputRateRatio, output_rate_ratio = _outputRateRatio
            },
            sustained_transport = new
            {
                state = _sustainedTransport.State,
                rolling_windows = _sustainedTransport.RollingWindows,
                rolling_bad_windows = _sustainedTransport.RollingBadWindows,
                post_warmup_packets = _sustainedTransport.PostWarmupPackets,
                post_warmup_cc_breaks = _sustainedTransport.PostWarmupCcBreaks,
                cc_per_million_packets = _sustainedTransport.CcPerMillionPackets,
                degraded = _sustainedTransport.Degraded,
                reacquire_attempts = _sustainedTransport.ReacquireAttempts
            },
            tuner_transport = BuildTunerTransportView()
        };
        if (_runDir is not null) AppendJsonLine(Path.Combine(_runDir, "quality-events.jsonl"), item);
        if (transition.Assessment.IsBad) _qualityBadEvents++;
        _lastQualityEvent = $"{TimecodeFormatter.Display(_demodUptimeSeconds)} · {transition.Assessment.Code} · {transition.Assessment.Message}";
        if (_recordingActive && recordingSeconds is not null && recordingWindowStart is not null && tune is not null)
        {
            var marker = new RecordingQualityMarker(
                transition.TimestampUtc, recordingWindowStart.Value, recordingSeconds.Value, demodWindowSeconds, _demodUptimeSeconds,
                transition.Assessment.Domain, transition.Assessment.Code, transition.Assessment.Severity,
                transition.Transition, transition.Assessment.Message, transition.Assessment.IsBad,
                tune.Space, tune.ChannelIndex, tune.FrequencyHz, _merDb, _evmPercent,
                effectiveCc, effectiveErrors, effectiveTei);
            _recordingMarkers.Add(marker);
            if (_recordingEventPath is not null) AppendJsonLine(_recordingEventPath, marker);
            WriteRecordingSession(_recordingFileObserved ? "recording" : "recording_unconfirmed");
        }
    }

    private object BuildTunerTransportView()
    {
        var snapshot = _tunerTransport;
        return new
        {
            available = snapshot is not null,
            algorithm = "ts-transport-monitor/v1",
            status = snapshot?.Status ?? "waiting",
            updatedAt = snapshot?.UpdatedUtc,
            elapsedMilliseconds = snapshot?.ElapsedMilliseconds ?? 0,
            readError = _tunerTransportReadError,
            input = snapshot is null ? null : new
            {
                packets = snapshot.Input.Packets,
                d = snapshot.Input.ContinuityErrors,
                e = snapshot.Input.ErrorPackets,
                s = snapshot.Input.ScrambledPackets,
                estimatedMissingPackets = snapshot.Input.EstimatedMissingPackets,
                teiPackets = snapshot.Input.TeiPackets,
                syncLossEvents = snapshot.Input.SyncLossEvents,
                duplicatePackets = snapshot.Input.DuplicatePackets
            },
            output = snapshot is null ? null : new
            {
                packets = snapshot.TVTestOutput.Packets,
                d = snapshot.TVTestOutput.ContinuityErrors,
                e = snapshot.TVTestOutput.ErrorPackets,
                s = snapshot.TVTestOutput.ScrambledPackets,
                estimatedMissingPackets = snapshot.TVTestOutput.EstimatedMissingPackets,
                teiPackets = snapshot.TVTestOutput.TeiPackets,
                syncLossEvents = snapshot.TVTestOutput.SyncLossEvents,
                duplicatePackets = snapshot.TVTestOutput.DuplicatePackets
            },
            interval = new
            {
                generation = _tunerTransportInterval.Generation,
                durationSeconds = _tunerTransportInterval.DurationSeconds,
                inputD = _tunerTransportInterval.InputContinuityErrors,
                inputE = _tunerTransportInterval.InputErrorPackets,
                inputS = _tunerTransportInterval.InputScrambledPackets,
                outputD = _tunerTransportInterval.OutputContinuityErrors,
                outputE = _tunerTransportInterval.OutputErrorPackets,
                outputS = _tunerTransportInterval.OutputScrambledPackets,
                queueDroppedDatagrams = _tunerTransportInterval.QueueDroppedDatagrams,
                queueDroppedBytes = _tunerTransportInterval.QueueDroppedBytes,
                invalidDatagrams = _tunerTransportInterval.InvalidDatagrams,
                socketErrors = _tunerTransportInterval.SocketErrors,
                socketDatagrams = _tunerTransportInterval.SocketDatagrams,
                socketBytes = _tunerTransportInterval.SocketBytes
            },
            queue = snapshot is null ? null : new
            {
                acceptedDatagrams = snapshot.Queue.AcceptedDatagrams,
                deliveredDatagrams = snapshot.Queue.DeliveredDatagrams,
                droppedDatagrams = snapshot.Queue.DroppedDatagrams,
                droppedBytes = snapshot.Queue.DroppedBytes,
                purgedDatagrams = snapshot.Queue.PurgedDatagrams,
                highWaterDatagrams = snapshot.Queue.HighWaterDatagrams
            },
            socket = snapshot is null ? null : new
            {
                datagrams = snapshot.SocketDatagrams,
                bytes = snapshot.SocketBytes,
                settleDiscardedDatagrams = snapshot.SettleDiscardedDatagrams,
                invalidDatagrams = snapshot.InvalidDatagrams,
                errors = snapshot.SocketErrors
            },
            telemetry = snapshot is null ? null : new
            {
                eventRecordsDropped = snapshot.EventRecordsDropped,
                reportWriteFailures = snapshot.ReportWriteFailures
            },
            reports = _runDir is null ? null : new
            {
                summary = Path.Combine(_runDir, "tuner-transport-summary.json"),
                eventsJsonl = Path.Combine(_runDir, "tuner-transport-events.jsonl"),
                eventsCsv = Path.Combine(_runDir, "tuner-transport-events.csv")
            }
        };
    }

    private void ApplyEndpointFaultThreadSafe(FaultAttribution fault)
    {
        if (IsDisposed) return;
        if (InvokeRequired) BeginInvoke((Action)(() => ApplyEndpointFault(fault)));
        else ApplyEndpointFault(fault);
    }

    private void ApplyEndpointFault(FaultAttribution fault)
    {
        ApplyFault(fault, "tcp_probe");
        if (fault.RetryEndpoint) SetDeviceWaiting(fault.UserMessage);
        else
        {
            lock (_recoveryLock)
            {
                _waitingForDevice = false;
                _nextRecoveryAt = DateTimeOffset.Now.AddSeconds(10);
            }
            SetState("error", fault.UserMessage);
        }
    }

    private void ClearFaultThreadSafe(FaultAttribution reachable)
    {
        if (IsDisposed) return;
        if (InvokeRequired) BeginInvoke((Action)(() => ClearFault(reachable)));
        else ClearFault(reachable);
    }

    private void ClearFault(FaultAttribution reachable)
    {
        lock (_recoveryLock) _waitingForDevice = false;
        _faultDomain = reachable.Domain;
        _faultCode = reachable.Code;
        _faultDetail = reachable.UserMessage;
        _deviceEvidence = reachable.DeviceState;
        _faultObservedAt = null;
    }

    private void ApplyFault(FaultAttribution fault, string source)
    {
        _faultDomain = fault.Domain;
        _faultCode = fault.Code;
        _faultDetail = fault.UserMessage;
        _deviceEvidence = _rxWasConfigured && fault.DeviceState == "not_determined"
            ? "rx_previously_configured_current_state_not_determined"
            : fault.DeviceState;
        _faultObservedAt = DateTimeOffset.UtcNow;
        if (_runDir is null) return;
        var item = new
        {
            schema = "gr-isdbt-fault-event/v1",
            timestamp_utc = _faultObservedAt,
            timestamp_local = _faultObservedAt.Value.ToLocalTime(),
            source,
            fault.Domain,
            fault.Code,
            message = fault.UserMessage,
            retry_endpoint = fault.RetryEndpoint,
            device_evidence = _deviceEvidence,
            demod_seconds = _demodUptimeSeconds,
            demod_timecode = TimecodeFormatter.Display(_demodUptimeSeconds),
            recording_seconds = RecordingSeconds(_faultObservedAt.Value)
        };
        AppendJsonLine(Path.Combine(_runDir, "fault-events.jsonl"), item);
    }

    private static void AppendJsonLine(string path, object value)
    {
        Directory.CreateDirectory(Path.GetDirectoryName(path)!);
        File.AppendAllText(path, JsonSerializer.Serialize(value) + Environment.NewLine, new UTF8Encoding(false));
    }

    private static string CsvCell(object? value)
    {
        if (value is null) return "";
        var text = value switch
        {
            bool flag => flag ? "true" : "false",
            IFormattable formatted => formatted.ToString(null, System.Globalization.CultureInfo.InvariantCulture),
            _ => value.ToString() ?? ""
        };
        return text.IndexOfAny([',', '"', '\r', '\n']) < 0 ? text : '"' + text.Replace("\"", "\"\"") + '"';
    }

    private double? RecordingSeconds(DateTimeOffset timestampUtc)
    {
        if (!_recordingActive || _recordingEpochUtc is null) return null;
        return Math.Max(0, (timestampUtc - _recordingEpochUtc.Value).TotalSeconds);
    }

    private async Task<EndpointProbeResult> ProbeIiodEndpointAsync(CancellationToken cancellationToken)
    {
        lock (_recoveryLock)
        {
            _deviceProbeCount++;
            _lastDeviceProbeAt = DateTimeOffset.Now;
        }
        if (ReceiverBackend.Current.IsDocker)
        {
            try
            {
                var probe = await ReceiverBackend.RunAsync(ReceiverBackend.Current.CreateProbeStartInfo(),
                    TimeSpan.FromSeconds(5), cancellationToken);
                if (probe.ExitCode == 0 && !probe.TimedOut) return new(true, FaultAttributionPolicy.Reachable);
                return new(false, new FaultAttribution("network_path", probe.TimedOut ? "CONTAINER_PROBE_TIMEOUT" : "CONTAINER_PROBE_FAILED",
                    "The demodulator container cannot reach the configured IIOD endpoint. Check the device address and container network.", true));
            }
            catch (System.ComponentModel.Win32Exception)
            {
                return new(false, new FaultAttribution("network_path", "DOCKER_UNAVAILABLE", "Docker is unavailable. Start the configured demodulator container.", true));
            }
        }
        using var client = new TcpClient();
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
        timeout.CancelAfter(TimeSpan.FromMilliseconds(900));
        try
        {
            await client.ConnectAsync(IiodHost, IiodPort, timeout.Token);
            return client.Connected
                ? new(true, FaultAttributionPolicy.Reachable)
                : new(false, new FaultAttribution("network_path", "TCP_NOT_CONNECTED",
                    "TCP probe did not establish a connection; device state is not determined", true));
        }
        catch (OperationCanceledException) when (!cancellationToken.IsCancellationRequested)
        {
            return new(false, FaultAttributionPolicy.Timeout());
        }
        catch (SocketException ex)
        {
            return new(false, FaultAttributionPolicy.FromSocket(ex));
        }
    }

    private void SetDeviceWaiting(string message)
    {
        var firstObservation = false;
        lock (_recoveryLock)
        {
            firstObservation = !_waitingForDevice;
            _waitingForDevice = true;
            _nextRecoveryAt = DateTimeOffset.Now.AddSeconds(3);
        }
        if (firstObservation) Log("IIOD not ready; automatic recovery is endpoint-gated and will not restart the demodulator repeatedly");
        if (firstObservation || _phase != "waiting" || !string.Equals(_message, message, StringComparison.Ordinal))
            SetState("waiting", message);
    }

    private void SetDeviceWaitingThreadSafe(string message)
    {
        if (IsDisposed) return;
        if (InvokeRequired) BeginInvoke((Action)(() => SetDeviceWaiting(message)));
        else SetDeviceWaiting(message);
    }

    private string CurrentDeviceWaitMessage() => _rxWasConfigured
        ? "IIOD endpoint not ready; demodulator restart paused (network/service/device attribution pending; RX restore result is in the record)"
        : "IIOD endpoint not ready; demodulator restart paused (network/service/device attribution pending; RX unchanged)";

    private async Task RecoveryTimerTickAsync()
    {
        if (_serviceStopping || _serviceCts is null || _serviceCts.IsCancellationRequested || _tuneGate.CurrentCount == 0) return;
        if (Interlocked.CompareExchange(ref _recoveryRunning, 1, 0) != 0) return;
        try
        {
            TuneRequest? request;
            long revision;
            DateTimeOffset startedAt;
            DateTimeOffset lastStatusAt;
            DateTimeOffset lastProgressAt;
            DateTimeOffset nextRecoveryAt;
            bool everHadTransport;
            bool qualityRecoveryPending;
            lock (_recoveryLock)
            {
                request = _activeTuneRequest;
                revision = _activeTuneRevision;
                startedAt = _demodStartedAt;
                lastStatusAt = _lastLiveStatusAt;
                lastProgressAt = _lastPacketProgressAt;
                nextRecoveryAt = _nextRecoveryAt;
                everHadTransport = _transportEverFlowed;
                qualityRecoveryPending = _qualityRecoveryPending;
            }
            if (request is null || revision != Volatile.Read(ref _tuneRevision)) return;

            var now = DateTimeOffset.Now;
            if (now < nextRecoveryAt) return;
            var process = _liveController;
            var processPresent = process is not null;
            var processExited = false;
            int? exitCode = null;
            if (process is not null)
            {
                try
                {
                    processExited = process.HasExited;
                    if (processExited) exitCode = process.ExitCode;
                }
                catch (ObjectDisposedException) { processExited = true; }
                catch (InvalidOperationException) { processExited = true; }
            }
            var reason = DemodRecoveryPolicy.Decide(processPresent, processExited, everHadTransport,
                now - startedAt, now - lastStatusAt, now - lastProgressAt);
            reason ??= qualityRecoveryPending ? "sustained_transport_errors" : null;
            if (reason is null) return;
            if (exitCode is not null) reason += $"_{exitCode.Value}";
            var endpoint = await ProbeIiodEndpointAsync(_serviceCts.Token);
            if (!endpoint.Ready)
            {
                ApplyEndpointFault(endpoint.Attribution);
                return;
            }
            ClearFault(endpoint.Attribution);
            if (!await _tuneGate.WaitAsync(0)) return;
            try
            {
                if (_serviceStopping || _serviceCts is null || _serviceCts.IsCancellationRequested ||
                    revision != Volatile.Read(ref _tuneRevision)) return;
                int attempt;
                lock (_recoveryLock)
                {
                    if (_qualityRecoveryPending)
                    {
                        _sustainedTransport = _sustainedTransportMonitor.MarkReacquire(now.ToUniversalTime());
                        _qualityRecoveryPending = false;
                    }
                    attempt = ++_recoveryAttempt;
                    _automaticRecoveries++;
                    _lastRecoveryReason = reason;
                    var backoffSeconds = Math.Min(30, 4 * (1 << Math.Min(attempt - 1, 3)));
                    _nextRecoveryAt = DateTimeOffset.Now.AddSeconds(backoffSeconds);
                }
                SetState("recovering", $"Reception interrupted; automatically recovering the current channel (attempt {attempt})…");
                Log($"Automatic recovery: {reason} · {request.FrequencyHz / 1e6:F6} MHz");
                if (!await StopDemodulatorAsync(tolerateFailedExit: true)) return;
                if (_serviceCts is null || _serviceCts.IsCancellationRequested || revision != Volatile.Read(ref _tuneRevision)) return;
                // StartDemodulatorAsync and its current-revision events own the
                // phase. Do not overwrite an already received running event.
                await StartDemodulatorAsync(request, revision, recovery: true);
            }
            catch (Exception ex)
            {
                Log("Automatic recovery failed: " + ex.Message);
                SetState("error", "Automatic recovery has not succeeded; retrying with backoff");
            }
            finally { _tuneGate.Release(); }
        }
        finally { Interlocked.Exchange(ref _recoveryRunning, 0); }
    }

    private async Task StartQualityRecordingAsync()
    {
        if (_recordingActive) return;
        if (_serviceCts is null || _tvtest is null || _tvtest.HasExited)
        {
            _message = "Open TVTest first, then start QA recording";
            Log("Recording not started: TVTest is not running");
            return;
        }
        if (_runDir is null)
        {
            _message = "Select a channel in TVTest, then start QA recording";
            Log("Recording not started: no tuning session directory");
            return;
        }

        var recordingDir = Path.Combine(_runDir, "recording");
        Directory.CreateDirectory(recordingDir);
        var requestedAt = DateTimeOffset.UtcNow;
        var path = Path.Combine(recordingDir, $"quality-recording-{requestedAt.ToLocalTime():yyyyMMdd-HHmmss}.ts");
        if (!IsPathInside(_paths.RunsRoot, path)) throw new InvalidOperationException("Recording path escapes the runs directory");

        _recordingPath = path;
        _recordingSessionPath = Path.ChangeExtension(path, ".recording-session.json");
        _recordingEventPath = Path.ChangeExtension(path, ".quality-events.jsonl");
        _recordingRequestedAtUtc = requestedAt;
        _recordingEpochUtc = requestedAt;
        _recordingFileCreatedAtUtc = null;
        _recordingStoppedAtUtc = null;
        _recordingFileObserved = false;
        _recordingMarkers.Clear();

        try
        {
            LaunchTvTestCommand("/s", "/rec", "/recfile", path);
            _recordingActive = true;
            WriteRecordingSession("recording_command_sent");
            for (var attempt = 0; attempt < 25 && !_recordingFileObserved; attempt++)
            {
                if (File.Exists(path))
                {
                    _recordingFileObserved = true;
                    _recordingFileCreatedAtUtc = new DateTimeOffset(File.GetCreationTimeUtc(path));
                    break;
                }
                await Task.Delay(100);
            }
            WriteRecordingSession(_recordingFileObserved ? "recording" : "recording_unconfirmed");
            _message = _recordingFileObserved
                ? "QA recording in progress; aligning all bad events to recording timecode"
                : "TVTest recording command sent, but no file observed; check TVTest recording status";
            Log(_recordingFileObserved ? $"QA recording started: {path}" : $"Recording command sent but file not confirmed: {path}");
            Publish();
        }
        catch
        {
            _recordingActive = false;
            _recordingStoppedAtUtc = DateTimeOffset.UtcNow;
            WriteRecordingSession("start_failed");
            throw;
        }
    }

    private async Task StopQualityRecordingAsync(bool announce = true)
    {
        if (!_recordingActive) return;
        var stopRequestedAt = DateTimeOffset.UtcNow;
        string commandStatus;
        try
        {
            if (_tvtest is not null && !_tvtest.HasExited)
            {
                LaunchTvTestCommand("/s", "/recstop");
                commandStatus = "stop_command_sent";
            }
            else commandStatus = "tvtest_not_running";
        }
        catch (Exception ex)
        {
            commandStatus = "stop_command_failed: " + ex.Message;
            Log("Recording stop command failed: " + ex.Message);
        }
        _recordingActive = false;
        _recordingStoppedAtUtc = stopRequestedAt;
        await Task.Delay(400);
        WriteRecordingSrt();
        WriteRecordingSession(commandStatus);
        if (announce)
        {
            _message = "QA recording stopped; timecode event table and SRT written to the recording directory";
            Log($"QA recording stopped: {_recordingPath}");
            Publish();
        }
    }

    private void LaunchTvTestCommand(params string[] arguments)
    {
        var info = new ProcessStartInfo(_paths.TvTest)
        {
            WorkingDirectory = _paths.TvTestDirectory,
            UseShellExecute = true
        };
        foreach (var argument in arguments) info.ArgumentList.Add(argument);
        using var process = Process.Start(info) ?? throw new InvalidOperationException("Unable to send a control command to TVTest");
    }

    private void WriteRecordingSession(string status)
    {
        if (_recordingSessionPath is null || _recordingPath is null) return;
        var file = new FileInfo(_recordingPath);
        var dispatchToCreationMs = _recordingRequestedAtUtc is not null && _recordingFileCreatedAtUtc is not null
            ? (_recordingFileCreatedAtUtc.Value - _recordingRequestedAtUtc.Value).TotalMilliseconds
            : (double?)null;
        var report = new
        {
            schema = "gr-isdbt-quality-recording-session/v1",
            status,
            recording_file = _recordingPath,
            recording_file_observed = _recordingFileObserved,
            recording_file_bytes = file.Exists ? file.Length : 0,
            tvtest_record_requested_at_utc = _recordingRequestedAtUtc,
            recording_timecode_epoch_utc = _recordingEpochUtc,
            recording_file_created_at_utc = _recordingFileCreatedAtUtc,
            stopped_at_utc = _recordingStoppedAtUtc,
            alignment_basis = "TVTest /rec command dispatch; file creation time retained as independent evidence",
            dispatch_to_file_creation_ms = dispatchToCreationMs,
            alignment_note = "Timecode 00:00:00.000 is the local command-dispatch epoch; exact first encoded frame requires live acceptance measurement.",
            bad_event_count = _recordingMarkers.Count(marker => marker.IsBad),
            event_count = _recordingMarkers.Count,
            events_jsonl = _recordingEventPath,
            events_srt = Path.ChangeExtension(_recordingPath, ".quality-events.srt"),
            markers = _recordingMarkers,
            updated_at_utc = DateTimeOffset.UtcNow
        };
        File.WriteAllText(_recordingSessionPath, JsonSerializer.Serialize(report, SchedulerJson.Indented), new UTF8Encoding(false));
    }

    private void WriteRecordingSrt()
    {
        if (_recordingPath is null) return;
        var markers = _recordingMarkers.OrderBy(marker => marker.RecordingSeconds).ToArray();
        var text = new StringBuilder();
        for (var index = 0; index < markers.Length; index++)
        {
            var marker = markers[index];
            var start = Math.Max(0, marker.RecordingSeconds);
            var end = Math.Max(start + 0.8, marker.RecordingEndSeconds + 0.35);
            text.AppendLine((index + 1).ToString(System.Globalization.CultureInfo.InvariantCulture));
            text.Append(TimecodeFormatter.Srt(start)).Append(" --> ").AppendLine(TimecodeFormatter.Srt(end));
            text.Append('[').Append(marker.Domain.ToUpperInvariant()).Append('/').Append(marker.Code).Append("] ").AppendLine(marker.Message);
            text.Append("RF ").Append((marker.FrequencyHz / 1e6).ToString("F6", System.Globalization.CultureInfo.InvariantCulture))
                .Append(" MHz · MER ").Append(marker.MerDb?.ToString("F2", System.Globalization.CultureInfo.InvariantCulture) ?? "—")
                .Append(" dB · EVM ").Append(marker.EvmPercent?.ToString("F2", System.Globalization.CultureInfo.InvariantCulture) ?? "—")
                .AppendLine(" %");
            text.Append("CC ").Append(marker.CcBreaks).Append(" · SYNC ").Append(marker.SyncErrors).Append(" · TEI ").AppendLine(marker.TeiPackets.ToString());
            text.AppendLine();
        }
        File.WriteAllText(Path.ChangeExtension(_recordingPath, ".quality-events.srt"), text.ToString(), new UTF8Encoding(true));
    }

    private async Task StopServiceAsync(bool closeTvTest = true)
    {
        if (_serviceStopping) return;
        _serviceStopping = true;
        try
        {
            _recoveryTimer.Stop();
            var hadService = _serviceCts is not null || _tvtest is not null || _recordingActive;
            var hadDemodulator = _liveController is not null || _runDir is not null;
            if (!hadService && !hadDemodulator)
            {
                _currentChannel = "Waiting for TVTest channel selection";
                SetState("off", "Closed; reception was not started and RX was not changed");
                WriteReport("closed");
                return;
            }
            SetState("stopping", hadDemodulator ? "Stopping the decoder and restoring RX…" : "Closing TVTest and the tuner service…");
            if (_recordingActive) await StopQualityRecordingAsync(announce: false);
            Interlocked.Increment(ref _tuneRevision);
            lock (_recoveryLock)
            {
                _activeTuneRequest = null;
                _activeTuneRevision = 0;
                _waitingForDevice = false;
            }
            _serviceCts?.Cancel();
            await _tuneGate.WaitAsync();
            try { await StopDemodulatorAsync(); }
            finally { _tuneGate.Release(); }
            if (_pipeTask is not null)
            {
                try { await _pipeTask; } catch (OperationCanceledException) { }
                _pipeTask = null;
            }
            _serviceCts?.Dispose();
            _serviceCts = null;
            if (closeTvTest && _tvtest is not null)
            {
                try
                {
                    if (!_tvtest.HasExited)
                    {
                        _tvtest.CloseMainWindow();
                        using var timeout = new CancellationTokenSource(3000);
                        try { await _tvtest.WaitForExitAsync(timeout.Token); }
                        catch (OperationCanceledException) { _tvtest.Kill(true); }
                    }
                }
                catch { }
            }
            _tvtest?.Dispose();
            _tvtest = null;
            RefreshTunerTransportStatus();
            if (_liveController is null) ClearControllerLease();
            _currentChannel = "Waiting for TVTest channel selection";
            if (hadDemodulator)
            {
                SetState("off", !_rxWasConfigured ? "Stopped; RX configuration was not completed" :
                    _rxRestoreConfirmed ? "Stopped; original RX settings restored" : "Stopped; check the RX restoration report");
                WriteReport(!_rxWasConfigured ? "closed" : _rxRestoreConfirmed ? "verified" : "stopped");
            }
            else
            {
                SetState("off", "Tuner service closed; RX was not changed");
                WriteReport("closed");
            }
        }
        finally { _serviceStopping = false; }
    }

    private async Task AutoStopAsync()
    {
        await Task.Delay(TimeSpan.FromSeconds(_options.AutoStopSeconds));
        if (!IsDisposed) await StopServiceAsync();
        if (!IsDisposed) BeginInvoke(Close);
    }

    private Process StartCaptured(ProcessStartInfo info, Action<string> lineHandler)
    {
        info.UseShellExecute = false;
        info.CreateNoWindow = true;
        info.RedirectStandardOutput = info.RedirectStandardError = true;
        var process = new Process { StartInfo = info, EnableRaisingEvents = true };
        process.OutputDataReceived += (_, e) => { if (!string.IsNullOrWhiteSpace(e.Data)) lineHandler(e.Data); };
        process.ErrorDataReceived += (_, e) => { if (!string.IsNullOrWhiteSpace(e.Data)) LogThreadSafe("LIVE: " + e.Data); };
        if (!process.Start()) throw new InvalidOperationException($"failed to start {info.FileName}");
        process.BeginOutputReadLine();
        process.BeginErrorReadLine();
        return process;
    }

    private void WriteControllerLease(Process process, string runDirectory, string stopFile)
    {
        Directory.CreateDirectory(_paths.StateRoot);
        var lease = new ControllerLease(process.Id, process.StartTime.ToUniversalTime().Ticks, runDirectory, stopFile);
        var temporary = _paths.ControllerLease + ".tmp";
        File.WriteAllText(temporary, JsonSerializer.Serialize(lease, SchedulerJson.Indented));
        File.Move(temporary, _paths.ControllerLease, true);
    }

    private void ClearControllerLease(int? expectedPid = null)
    {
        try
        {
            if (!File.Exists(_paths.ControllerLease)) return;
            if (expectedPid is not null)
            {
                var lease = JsonSerializer.Deserialize<ControllerLease>(File.ReadAllText(_paths.ControllerLease));
                if (lease is not null && lease.Pid != expectedPid.Value) return;
            }
            File.Delete(_paths.ControllerLease);
        }
        catch (Exception ex) { LogThreadSafe("Controller lease cleanup: " + ex.Message); }
    }

    private async Task CleanupStaleControllerLeaseAsync()
    {
        if (!File.Exists(_paths.ControllerLease)) return;
        ControllerLease? lease;
        try { lease = JsonSerializer.Deserialize<ControllerLease>(File.ReadAllText(_paths.ControllerLease)); }
        catch (Exception ex) { throw new InvalidDataException("Legacy controller record is corrupt; record retained", ex); }
        if (lease is null || !IsPathInside(_paths.RunsRoot, lease.RunDirectory) || !IsPathInside(_paths.RunsRoot, lease.StopFile))
            throw new InvalidDataException("Legacy controller record path is invalid; no process was terminated");

        Process process;
        try { process = Process.GetProcessById(lease.Pid); }
        catch (ArgumentException) { File.Delete(_paths.ControllerLease); return; }
        using (process)
        {
            try
            {
                if (process.HasExited) { File.Delete(_paths.ControllerLease); return; }
            }
            catch (InvalidOperationException) { File.Delete(_paths.ControllerLease); return; }
            var nameMatches = process.ProcessName.Equals("pwsh", StringComparison.OrdinalIgnoreCase) ||
                              process.ProcessName.Equals("powershell", StringComparison.OrdinalIgnoreCase);
            var startMatches = Math.Abs(process.StartTime.ToUniversalTime().Ticks - lease.StartTimeUtcTicks) <= TimeSpan.FromSeconds(2).Ticks;
            if (!nameMatches || !startMatches)
            {
                File.Delete(_paths.ControllerLease);
                Log("Legacy controller PID was reused; only the lease was cleared; process not terminated");
                return;
            }

            Directory.CreateDirectory(Path.GetDirectoryName(lease.StopFile)!);
            File.WriteAllText(lease.StopFile, DateTimeOffset.Now.ToString("o"));
            using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(35));
            try { await process.WaitForExitAsync(timeout.Token); }
            catch (OperationCanceledException)
            {
                if (File.Exists(Path.Combine(lease.RunDirectory, "rx-state-before.json")))
                    throw new InvalidOperationException("The previous controller is still restoring RX; no second demodulator was started");
                process.Kill(true);
                await process.WaitForExitAsync();
                Log("Terminated the legacy controller process tree without touching RX");
            }
        }
        File.Delete(_paths.ControllerLease);
        Log("The previous demodulator controller has exited");
    }

    private static bool IsPathInside(string root, string candidate)
    {
        var fullRoot = Path.GetFullPath(root).TrimEnd(Path.DirectorySeparatorChar) + Path.DirectorySeparatorChar;
        var fullCandidate = Path.GetFullPath(candidate);
        return fullCandidate.StartsWith(fullRoot, StringComparison.OrdinalIgnoreCase);
    }

    private void FocusTvTest()
    {
        if (_tvtest is null || _tvtest.HasExited) return;
        SchedulerNative.ShowWindow(_tvtest.MainWindowHandle, 9);
        SchedulerNative.SetForegroundWindow(_tvtest.MainWindowHandle);
    }

    private void OpenOutput()
    {
        var target = _runDir is not null && Directory.Exists(_runDir) ? _runDir : _paths.RunsRoot;
        Directory.CreateDirectory(target);
        Process.Start(new ProcessStartInfo("explorer.exe", target) { UseShellExecute = true });
    }

    private static bool HashesEqual(string first, string second) =>
        File.Exists(first) && File.Exists(second) && SHA256.HashData(File.ReadAllBytes(first)).SequenceEqual(SHA256.HashData(File.ReadAllBytes(second)));

    internal static long ReadInt64(JsonElement root, string name) => root.TryGetProperty(name, out var value) && value.ValueKind == JsonValueKind.Number && value.TryGetInt64(out var result) ? result : 0;
    internal static double? ReadDouble(JsonElement root, string name) => root.TryGetProperty(name, out var value) && value.ValueKind == JsonValueKind.Number && value.TryGetDouble(out var result) ? result : null;
    internal static double? ReadNestedDouble(JsonElement root, string parent, string name) => root.TryGetProperty(parent, out var item) && item.ValueKind == JsonValueKind.Object ? ReadDouble(item, name) : null;
    internal static int? ReadNestedInt(JsonElement root, string parent, string name) =>
        root.TryGetProperty(parent, out var item) && item.ValueKind == JsonValueKind.Object && item.TryGetProperty(name, out var value) && value.ValueKind == JsonValueKind.Number && value.TryGetInt32(out var result) ? result : null;
    internal static string? ReadNestedString(JsonElement root, string parent, string name) =>
        root.TryGetProperty(parent, out var item) && item.ValueKind == JsonValueKind.Object && item.TryGetProperty(name, out var value) && value.ValueKind == JsonValueKind.String ? value.GetString() : null;
    internal static bool? ReadNestedBool(JsonElement root, string parent, string name) =>
        root.TryGetProperty(parent, out var item) && item.ValueKind == JsonValueKind.Object && item.TryGetProperty(name, out var value) && value.ValueKind is JsonValueKind.True or JsonValueKind.False ? value.GetBoolean() : null;

    internal static IReadOnlyList<double[]> ReadConstellationPoints(JsonElement root)
    {
        if (!root.TryGetProperty("constellation", out var constellation) || constellation.ValueKind != JsonValueKind.Object ||
            !constellation.TryGetProperty("points", out var points) || points.ValueKind != JsonValueKind.Array)
            return Array.Empty<double[]>();
        var result = new List<double[]>(384);
        foreach (var point in points.EnumerateArray().Take(384))
        {
            if (point.ValueKind != JsonValueKind.Array || point.GetArrayLength() < 2) continue;
            var values = point.EnumerateArray().Take(2).ToArray();
            if (values.Length == 2 && values[0].ValueKind == JsonValueKind.Number && values[1].ValueKind == JsonValueKind.Number &&
                values[0].TryGetDouble(out var real) && values[1].TryGetDouble(out var imaginary))
                result.Add(new[] { real, imaginary });
        }
        return result;
    }

    private void SetState(string phase, string message)
    {
        _phase = phase;
        _message = message;
        _events.Add(new { at = DateTimeOffset.Now, phase, message });
        if (_events.Count > 250) _events.RemoveRange(0, _events.Count - 250);
        Publish();
    }

    private void SetStateThreadSafe(string phase, string message)
    {
        if (IsDisposed) return;
        if (InvokeRequired) BeginInvoke((Action)(() => SetState(phase, message)));
        else SetState(phase, message);
    }

    private void Log(string line)
    {
        _events.Add(new { at = DateTimeOffset.Now, phase = "log", message = line });
        if (_events.Count > 250) _events.RemoveRange(0, _events.Count - 250);
        Publish();
    }

    private void LogThreadSafe(string line)
    {
        if (IsDisposed) return;
        if (InvokeRequired) BeginInvoke((Action)(() => Log(line)));
        else Log(line);
    }

    private void Publish()
    {
        if (IsDisposed || _web.CoreWebView2 is null) return;
        if (_yuriB2 is not null) { PublishYuriB2(); return; }
        var recordingEnd = (_recordingActive ? DateTimeOffset.UtcNow : _recordingStoppedAtUtc) ?? DateTimeOffset.UtcNow;
        var recordingElapsed = _recordingEpochUtc is null
            ? 0.0
            : Math.Max(0.0, (recordingEnd - _recordingEpochUtc.Value).TotalSeconds);
        void Send()
        {
            if (IsDisposed || _web.CoreWebView2 is null) return;
            _web.CoreWebView2.PostWebMessageAsJson(JsonSerializer.Serialize(new
            {
                phase = _phase,
                demo = _options.DemoMonitor,
                serviceActive = _serviceCts is not null,
                telemetryUpdatedAt = _lastQualityStatusAtUtc == DateTimeOffset.MinValue ? (DateTimeOffset?)null : _lastQualityStatusAtUtc,
                targetSampleRateHz = SampleRateHz,
                channelFrequencyHz = _activeTuneRequest?.FrequencyHz,
                channelSpace = _activeTuneRequest?.Space,
                channelIndex = _activeTuneRequest?.ChannelIndex,
                channelDisplayName = _activeTuneRequest is null ? null : _channelDisplayName,
                message = _message,
                currentChannel = _currentChannel,
                planSummary = _planSummary,
                region = BuildRegionView(),
                runDir = _runDir,
                liveInputSamples = _liveInputSamples,
                measuredInputRate = _measuredInputRate,
                layerAPackets = _layerAPackets,
                layerBPackets = _layerBPackets,
                layerBRs = _layerBRs,
                layerBViterbi = _layerBViterbi,
                signal = new { adcRmsDbfs = _adcRmsDbfs, adcPeakDbfs = _adcPeakDbfs, adcClipPercent = _adcClipPercent },
                synchronization = new { lockState = _lockState, ofdmLock = _ofdmLock, tsFlowing = _tsFlowing, frequencyErrorHz = _frequencyErrorHz, sampleErrorPpm = _sampleErrorPpm },
                quality = new { score = _qualityScore, label = _qualityLabel, merDb = _merDb, evmPercent = _evmPercent },
                channelResponse = new { rippleDb = _channelRippleDb, delaySpreadUs = _delaySpreadUs },
                constellation = new { layer = "B", modulation = "64QAM", points = _constellationPoints },
                realtime = new
                {
                    inputRateRatio = _inputRateRatio,
                    outputRateRatio = _outputRateRatio,
                    ccBreaksInterval = _intervalCcBreaks,
                    syncErrorsInterval = _intervalSyncErrors,
                    teiPacketsInterval = _intervalTeiPackets,
                    deliveryState = _deliveryState,
                    capable = _realtimeCapable
                },
                tunerTransport = BuildTunerTransportView(),
                conditionalAccess = BuildConditionalAccessView(),
                tvtestTransport = BuildTvTestTransportView(),
                fault = new
                {
                    domain = _faultDomain,
                    code = _faultCode,
                    detail = _faultDetail,
                    observedAt = _faultObservedAt,
                    deviceEvidence = _deviceEvidence
                },
                qualityTimeline = new
                {
                    samples = _qualityTimelineSamples,
                    badEvents = _qualityBadEvents,
                    lastEvent = _lastQualityEvent
                },
                sustainedTransport = new
                {
                    state = _sustainedTransport.State,
                    eligibleWindows = _sustainedTransport.EligibleWindows,
                    rollingWindows = _sustainedTransport.RollingWindows,
                    rollingBadWindows = _sustainedTransport.RollingBadWindows,
                    rollingDamage = _sustainedTransport.RollingDamage,
                    postWarmupPackets = _sustainedTransport.PostWarmupPackets,
                    postWarmupCcBreaks = _sustainedTransport.PostWarmupCcBreaks,
                    postWarmupErrorPackets = _sustainedTransport.PostWarmupErrorPackets,
                    postWarmupTeiPackets = _sustainedTransport.PostWarmupTeiPackets,
                    ccPerMillionPackets = _sustainedTransport.CcPerMillionPackets,
                    degraded = _sustainedTransport.Degraded,
                    reacquireRecommended = _sustainedTransport.ReacquireRecommended,
                    reacquireAttempts = _sustainedTransport.ReacquireAttempts,
                    maximumReacquireAttempts = _sustainedTransport.MaximumReacquireAttempts,
                    cooldownUntilUtc = _sustainedTransport.CooldownUntilUtc
                },
                recording = new
                {
                    active = _recordingActive,
                    canStart = _serviceCts is not null && _runDir is not null &&
                               _tvtest is not null && !_tvtest.HasExited,
                    canStartReason = _serviceCts is null
                        ? "Start the receiver first."
                        : _tvtest is null || _tvtest.HasExited
                            ? "Open TVTest and select a channel first."
                            : _runDir is null
                                ? "Select a channel and wait for the receiver session."
                                : null,
                    fileObserved = _recordingFileObserved,
                    path = _recordingPath,
                    elapsedSeconds = recordingElapsed,
                    timecode = TimecodeFormatter.Display(recordingElapsed),
                    badEvents = _recordingMarkers.Count(marker => marker.IsBad)
                },
                recovery = new
                {
                    automaticRestarts = _automaticRecoveries,
                    lastReason = _lastRecoveryReason,
                    qualityReacquireAttempts = _sustainedTransport.ReacquireAttempts,
                    maximumQualityReacquireAttempts = _sustainedTransport.MaximumReacquireAttempts
                },
                scanRunning = _scanRunning,
                scan = _scanProgress is null ? null : new
                {
                    stage = _scanProgress.Stage,
                    current = _scanProgress.Current,
                    total = _scanProgress.Total,
                    centerHz = _scanProgress.CenterHz,
                    found = _scanProgress.Found,
                    weak = _scanProgress.Weak,
                    message = _scanProgress.Message,
                    percent = _scanProgress.OverallPercent ?? _scanOverallPercent,
                    updatedAt = _scanProgressUpdatedAt == DateTimeOffset.MinValue ? (DateTimeOffset?)null : _scanProgressUpdatedAt,
                    visibleUntil = _scanProgressVisibleUntil
                },
                device = BuildDeviceView(),
                log = _events.TakeLast(16).Select(x => JsonSerializer.Serialize(x)).ToArray()
            }));
        }
        if (InvokeRequired) BeginInvoke((Action)Send); else Send();
    }

    private void WriteReport(string status, string? error = null)
    {
        if (_options.Report is null) return;
        var full = Path.GetFullPath(_options.Report);
        Directory.CreateDirectory(Path.GetDirectoryName(full)!);
        File.WriteAllText(full, JsonSerializer.Serialize(new
        {
            schema = "gr-isdbt-tvtest-scheduler-run/v4",
            status,
            error,
            phase = _phase,
            current_channel = _currentChannel,
            frequency_plan = _planSummary,
            run_directory = _runDir,
            measured_input_rate_sps = _measuredInputRate,
            layer_a_packets = _layerAPackets,
            layer_b_packets = _layerBPackets,
            layer_b_rs_latest = _layerBRs,
            layer_b_viterbi_latest = _layerBViterbi,
            signal = new { adc_rms_dbfs = _adcRmsDbfs, adc_peak_dbfs = _adcPeakDbfs, adc_clip_percent = _adcClipPercent },
            synchronization = new { lock_state = _lockState, ofdm_lock = _ofdmLock, ts_flowing = _tsFlowing, frequency_error_hz = _frequencyErrorHz, sample_error_ppm = _sampleErrorPpm },
            quality = new { score = _qualityScore, label = _qualityLabel, mer_db = _merDb, evm_percent = _evmPercent },
            channel_response = new { ripple_db_p90_p10 = _channelRippleDb, rms_delay_spread_us = _delaySpreadUs },
            constellation = new { layer = "B", modulation = "64QAM", point_count = _constellationPoints.Count },
            realtime = new
            {
                input_rate_ratio = _inputRateRatio, output_rate_ratio = _outputRateRatio,
                cc_breaks_interval = _intervalCcBreaks, sync_errors_interval = _intervalSyncErrors, tei_packets_interval = _intervalTeiPackets,
                delivery_state = _deliveryState, realtime_capable = _realtimeCapable
            },
            tuner_transport = BuildTunerTransportView(),
            sustained_transport = new
            {
                state = _sustainedTransport.State,
                eligible_windows = _sustainedTransport.EligibleWindows,
                rolling_windows = _sustainedTransport.RollingWindows,
                rolling_bad_windows = _sustainedTransport.RollingBadWindows,
                rolling_damage = _sustainedTransport.RollingDamage,
                post_warmup_packets = _sustainedTransport.PostWarmupPackets,
                post_warmup_cc_breaks = _sustainedTransport.PostWarmupCcBreaks,
                post_warmup_error_packets = _sustainedTransport.PostWarmupErrorPackets,
                post_warmup_tei_packets = _sustainedTransport.PostWarmupTeiPackets,
                cc_per_million_packets = _sustainedTransport.CcPerMillionPackets,
                degraded = _sustainedTransport.Degraded,
                reacquire_recommended = _sustainedTransport.ReacquireRecommended,
                reacquire_attempts = _sustainedTransport.ReacquireAttempts,
                maximum_reacquire_attempts = _sustainedTransport.MaximumReacquireAttempts,
                cooldown_until_utc = _sustainedTransport.CooldownUntilUtc
            },
            fault = new { domain = _faultDomain, code = _faultCode, detail = _faultDetail, observed_at = _faultObservedAt, device_evidence = _deviceEvidence },
            quality_timeline = new { samples = _qualityTimelineSamples, bad_events = _qualityBadEvents, last_event = _lastQualityEvent },
            recording = new
            {
                active = _recordingActive, file_observed = _recordingFileObserved, path = _recordingPath,
                requested_at_utc = _recordingRequestedAtUtc, epoch_utc = _recordingEpochUtc, stopped_at_utc = _recordingStoppedAtUtc,
                bad_events = _recordingMarkers.Count(marker => marker.IsBad)
            },
            recovery = new
            {
                automatic_restarts = _automaticRecoveries,
                last_reason = _lastRecoveryReason,
                quality_reacquire_attempts = _sustainedTransport.ReacquireAttempts,
                maximum_quality_reacquire_attempts = _sustainedTransport.MaximumReacquireAttempts
            },
            device = new { waiting = _waitingForDevice, probe_count = _deviceProbeCount, last_probe_at = _lastDeviceProbeAt },
            events = _events,
            timestamp = DateTimeOffset.Now
        }, SchedulerJson.Indented));
    }

    private async void OnFormClosing(object? sender, FormClosingEventArgs e)
    {
        if (_yuriB2 is not null)
        {
            if (_yuriOperation == "scan") { e.Cancel = true; return; }
            _closing = true;
            _yuriClosing.Cancel(); // cancel short probes; never kill a viewer or scan
            ReleaseSignalRelay(); // owner EOF releases only our diagnostics session
            _casTimer.Dispose();
            return;
        }
        if (_scanRunning)
        {
            e.Cancel = true;
            SetState("scanning", "The second scan stage is using RX; finish it before closing the window");
            return;
        }
        if (_closing) return;
        _closing = true;
        _casTimer.Stop();
        _casTimer.Dispose();
        e.Cancel = true;
        await StopServiceAsync();
        if (_options.Report is not null && !File.Exists(_options.Report)) WriteReport(_phase == "error" ? "error" : "closed");
        e.Cancel = false;
        BeginInvoke(Close);
    }
}

internal static class DemodRecoveryPolicy
{
    internal static string? Decide(bool processPresent, bool processExited, bool everHadTransport,
        TimeSpan sinceStart, TimeSpan sinceLastStatus, TimeSpan sinceLastProgress)
    {
        if (processExited) return "controller_exited";
        if (!processPresent && sinceStart >= TimeSpan.FromSeconds(2)) return "controller_missing";
        if (sinceStart >= TimeSpan.FromSeconds(6) && sinceLastStatus >= TimeSpan.FromSeconds(6)) return "telemetry_stalled";
        if (everHadTransport && sinceLastProgress >= TimeSpan.FromSeconds(8)) return "transport_stalled";
        return null;
    }
}

internal static class DeviceAvailabilityPolicy
{
    internal static bool IsUnavailableError(string? message)
    {
        return FaultAttributionPolicy.Classify(message).RetryEndpoint;
    }
}

internal static class LibreSdrEnvironment
{
    internal static string DeviceUri => ReceiverBackend.Current.RequireDeviceUri();
    internal static string WslDistribution => ReceiverBackend.Current.Configuration.WslDistribution;
    internal static string GrIsdbtPrefix => ReceiverBackend.Current.Configuration.GrIsdbtPrefix;
    internal static int IiodPort => ReceiverBackend.Current.Configuration.IiodPort;
    internal static string IiodHost
    {
        get
        {
            var uri = DeviceUri;
            if (!uri.StartsWith("ip:", StringComparison.OrdinalIgnoreCase))
                throw new InvalidOperationException("The current readiness probe requires an ip: libiio URI.");
            return uri[3..].Trim().Trim('[', ']');
        }
    }

}

internal sealed record EffectiveTransportSelection(int Cc, int Errors, int Tei, string Basis);

internal static class TransportCounterPolicy
{
    internal static EffectiveTransportSelection Select(
        bool tunerAuthoritative,
        int sourceCc,
        int sourceErrors,
        int sourceTei,
        int tunerCc,
        int tunerErrors,
        int tunerTei) => tunerAuthoritative
            ? new(Math.Max(0, tunerCc), Math.Max(0, tunerErrors), Math.Max(0, tunerTei), "bondriver_udp_input")
            : new(Math.Max(0, sourceCc), Math.Max(0, sourceErrors), Math.Max(0, sourceTei), "source_pre_udp");
}

internal static class SchedulerSelfTest
{
    public static async Task<int> RunAsync(SchedulerPaths paths, string reportPath, bool skipRuntimeCheck = false,
        Func<Task<ReceiverCommandResult>>? runtimeCheck = null)
    {
        var full = Path.GetFullPath(reportPath);
        var selfTestArtifactRoot = Path.Combine(
            Path.GetDirectoryName(full)!,
            Path.GetFileNameWithoutExtension(full) + "-artifacts");
        var nativeReportRoot = Path.Combine(selfTestArtifactRoot, "native-transport");
        Directory.CreateDirectory(nativeReportRoot);
        var checks = paths.RequiredFiles().Append(paths.DriverHarness).Select(path => new
        {
            path,
            exists = File.Exists(path),
            bytes = File.Exists(path) ? new FileInfo(path).Length : 0,
            sha256 = File.Exists(path) ? Convert.ToHexString(SHA256.HashData(File.ReadAllBytes(path))).ToLowerInvariant() : null
        }).ToArray();
        string? webViewVersion = null;
        string? webViewError = null;
        try { webViewVersion = CoreWebView2Environment.GetAvailableBrowserVersionString(); }
        catch (Exception ex) { webViewError = ex.Message; }

        // The portable development gate must not start WSL or any receiver runtime.
        // Keep the doctor invocation inside this branch, including command creation.
        var runtime = skipRuntimeCheck ? null : await (runtimeCheck?.Invoke() ??
            ReceiverBackend.RunAsync(ReceiverBackend.Current.CreateRuntimeDoctorStartInfo(), TimeSpan.FromSeconds(45)));
        var telemetryNullSafe = false;
        string? telemetryError = null;
        try
        {
            using var telemetry = JsonDocument.Parse("""{"input_complex_samples":null,"input_rate_measured_sps":null,"layer_b_rs":{"latest":null},"quality":{"score":null},"constellation":{"points":[[null,1.0],[2.0,3.0]]}}""");
            var root = telemetry.RootElement;
            telemetryNullSafe = SchedulerForm.ReadInt64(root, "input_complex_samples") == 0 &&
                                SchedulerForm.ReadDouble(root, "input_rate_measured_sps") is null &&
                                SchedulerForm.ReadNestedDouble(root, "layer_b_rs", "latest") is null &&
                                SchedulerForm.ReadNestedInt(root, "quality", "score") is null &&
                                SchedulerForm.ReadConstellationPoints(root).Count == 1;
        }
        catch (Exception ex) { telemetryError = ex.ToString(); }
        var scanProgressProtocolSafe = false;
        var scanProgressMonotonicSafe = false;
        var scanFailureMessageSafe = false;
        string? scanProgressProtocolError = null;
        try
        {
            const string progressLine = """{"event_name":"scan_progress","progress":{"Stage":"demod","Current":3,"Total":8,"CenterHz":503153500,"Found":1,"Weak":2,"Message":"第二轮 3/8","OverallPercent":34.5}}""";
            const string logLine = """{"event_name":"scan_log","message":"第一轮完成"}""";
            scanProgressProtocolSafe =
                SchedulerScanProtocol.TryParseProgress(progressLine, out var parsedProgress) &&
                parsedProgress is { Stage: "demod", Current: 3, Total: 8, CenterHz: 503153500, Found: 1, Weak: 2, OverallPercent: 34.5 } &&
                SchedulerScanProtocol.TryParseLogMessage(logLine, out var parsedLog) && parsedLog == "第一轮完成" &&
                !SchedulerScanProtocol.TryParseProgress("not-json", out _);

            var simulated = new[]
            {
                new SchedulerScanProgress("spectrum", 15, 15, 616_000_000, 0, 0, "第一轮完成", 10),
                new SchedulerScanProgress("demod", 1, 25, 473_220_000, 0, 0, "第二轮开始", 10),
                new SchedulerScanProgress("demod", 1, 25, 473_220_000, 0, 0, "候选内部进度", 12.5),
                new SchedulerScanProgress("demod", 1, 25, 473_220_000, 0, 0, "迟到的旧进度", 4),
                new SchedulerScanProgress("import", 25, 25, null, 6, 18, "正在导入", 99),
                new SchedulerScanProgress("complete", 25, 25, null, 6, 18, "扫描器完成", 100)
            };
            var observed = new List<double>();
            var previous = 0.0;
            foreach (var item in simulated)
            {
                previous = SchedulerScanProtocol.AdvanceOverallPercent(previous, item, false);
                observed.Add(previous);
            }
            var publishedComplete = SchedulerScanProtocol.AdvanceOverallPercent(previous, simulated[^1], true);
            scanProgressMonotonicSafe = observed.Zip(observed.Skip(1), (left, right) => right >= left).All(value => value) &&
                                        observed[^1] == 99 && publishedComplete == 100;
            scanFailureMessageSafe =
                SchedulerScanProtocol.DescribeFailure("previous TVTest scan data was not changed").StartsWith("Scan incomplete; previous channel list preserved. ", StringComparison.Ordinal) &&
                SchedulerScanProtocol.DescribeFailure("Scan artifact rollback failed after commit error").StartsWith("Scan failed; check the channel list and rollback report. ", StringComparison.Ordinal);
        }
        catch (Exception ex) { scanProgressProtocolError = ex.ToString(); }
        var recoveryPolicy = new
        {
            healthy = DemodRecoveryPolicy.Decide(true, false, true, TimeSpan.FromSeconds(30), TimeSpan.FromSeconds(1), TimeSpan.FromSeconds(1)) is null,
            startup_grace = DemodRecoveryPolicy.Decide(false, false, false, TimeSpan.FromSeconds(1), TimeSpan.FromSeconds(1), TimeSpan.FromSeconds(1)) is null,
            process_exit = DemodRecoveryPolicy.Decide(true, true, true, TimeSpan.FromSeconds(5), TimeSpan.Zero, TimeSpan.Zero) == "controller_exited",
            missing_process = DemodRecoveryPolicy.Decide(false, false, false, TimeSpan.FromSeconds(3), TimeSpan.FromSeconds(1), TimeSpan.FromSeconds(1)) == "controller_missing",
            telemetry_stall = DemodRecoveryPolicy.Decide(true, false, false, TimeSpan.FromSeconds(10), TimeSpan.FromSeconds(7), TimeSpan.FromSeconds(7)) == "telemetry_stalled",
            transport_stall = DemodRecoveryPolicy.Decide(true, false, true, TimeSpan.FromSeconds(20), TimeSpan.FromSeconds(1), TimeSpan.FromSeconds(9)) == "transport_stalled",
            no_initial_signal_loop = DemodRecoveryPolicy.Decide(true, false, false, TimeSpan.FromSeconds(60), TimeSpan.FromSeconds(1), TimeSpan.FromSeconds(60)) is null
        };
        var recoveryPolicySafe = recoveryPolicy.healthy && recoveryPolicy.startup_grace && recoveryPolicy.process_exit &&
                                  recoveryPolicy.missing_process && recoveryPolicy.telemetry_stall && recoveryPolicy.transport_stall &&
                                  recoveryPolicy.no_initial_signal_loop;
        var deviceGatePolicy = new
        {
            endpoint_not_ready = DeviceAvailabilityPolicy.IsUnavailableError("IIOD endpoint not ready: ip:HOST port 30431"),
            context_timeout = DeviceAvailabilityPolicy.IsUnavailableError("Unable to create IIO context ip:HOST: Unknown error (10060)"),
            stream_disconnect = DeviceAvailabilityPolicy.IsUnavailableError("iio_readdev stopped: 1"),
            vpn_access_denied_is_not_device = !DeviceAvailabilityPolicy.IsUnavailableError("Unable to create IIO context ip:HOST: Unknown error (10013)"),
            decoder_crash_is_not_device = !DeviceAvailabilityPolicy.IsUnavailableError("live decoder stopped: 139")
        };
        var deviceGatePolicySafe = deviceGatePolicy.endpoint_not_ready && deviceGatePolicy.context_timeout &&
                                   deviceGatePolicy.stream_disconnect && deviceGatePolicy.vpn_access_denied_is_not_device &&
                                   deviceGatePolicy.decoder_crash_is_not_device;
        var faultAttribution = new
        {
            vpn_10013 = FaultAttributionPolicy.Classify("Unable to create IIO context: Unknown error (10013)"),
            timeout_10060 = FaultAttributionPolicy.Classify("Unable to create IIO context: Unknown error (10060)"),
            refused_10061 = FaultAttributionPolicy.Classify("Unable to create IIO context: Unknown error (10061)"),
            decoder_139 = FaultAttributionPolicy.Classify("live decoder stopped: 139")
        };
        var faultAttributionSafe = faultAttribution.vpn_10013.Domain == "network_policy" &&
                                   !faultAttribution.vpn_10013.RetryEndpoint &&
                                   faultAttribution.timeout_10060.Domain == "network_path" &&
                                   faultAttribution.refused_10061.Domain == "iiod_service" &&
                                   faultAttribution.decoder_139.Domain == "decoder_process";
        var transportBad = QualityEventPolicy.Evaluate(true, 0, true, true, "stable", 27, 4.5, 1, 1, 1, 0, 0);
        var qamBad = QualityEventPolicy.Evaluate(true, 0, true, true, "stable", 16, 15, 1, 1, 0, 0, 0);
        var healthyQuality = QualityEventPolicy.Evaluate(true, 0, true, true, "stable", 27, 4.5, 1, 1, 0, 0, 0);
        var tracker = new QualityEventTracker();
        var trackerStart = DateTimeOffset.Parse("2026-09-09T00:00:00Z");
        var firstBad = tracker.Observe(qamBad, trackerStart);
        var duplicateSuppressed = tracker.Observe(qamBad, trackerStart.AddSeconds(1)) is null;
        var repeated = tracker.Observe(qamBad, trackerStart.AddSeconds(5));
        var recovery1 = tracker.Observe(healthyQuality, trackerStart.AddSeconds(6));
        var recovery2 = tracker.Observe(healthyQuality, trackerStart.AddSeconds(7));
        var recovery3 = tracker.Observe(healthyQuality, trackerStart.AddSeconds(8));
        var qualityEventPolicySafe = transportBad.IsBad && transportBad.AlwaysEmit && transportBad.Domain == "transport" &&
                                     qamBad.IsBad && qamBad.Domain == "demod_quality" && healthyQuality.IsHealthy &&
                                     firstBad?.Transition == "start" && duplicateSuppressed && repeated?.Transition == "repeat" &&
                                     recovery1 is null && recovery2 is null && recovery3?.Assessment.Code == "QUALITY_RECOVERED" &&
                                     TimecodeFormatter.Display(3661.234) == "01:01:01.234" && TimecodeFormatter.Srt(3661.234) == "01:01:01,234";
        var tunerEffective = TransportCounterPolicy.Select(true, 7, 8, 9, 2, 3, 4);
        var sourceFallback = TransportCounterPolicy.Select(false, 7, 8, 9, 2, 3, 4);
        var transportCounterPolicySafe = tunerEffective is { Cc: 2, Errors: 3, Tei: 4, Basis: "bondriver_udp_input" } &&
                                         sourceFallback is { Cc: 7, Errors: 8, Tei: 9, Basis: "source_pre_udp" };
        var sustainedStart = DateTimeOffset.Parse("2026-09-09T00:00:00Z");
        var sustainedMonitor = new SustainedTransportMonitor();
        var singleSpike = sustainedMonitor.Observe(true, 10_000, 5, 0, 0, sustainedStart);
        sustainedMonitor.Reset();
        _ = sustainedMonitor.Observe(true, 10_000, 2, 0, 0, sustainedStart);
        _ = sustainedMonitor.Observe(true, 10_000, 0, 0, 0, sustainedStart.AddSeconds(1));
        _ = sustainedMonitor.Observe(true, 10_000, 2, 0, 0, sustainedStart.AddSeconds(2));
        _ = sustainedMonitor.Observe(true, 10_000, 0, 0, 0, sustainedStart.AddSeconds(3));
        var sustainedTrip = sustainedMonitor.Observe(true, 10_000, 1, 0, 0, sustainedStart.AddSeconds(4));
        var sustainedMarked1 = sustainedMonitor.MarkReacquire(sustainedStart.AddSeconds(4));
        _ = sustainedMonitor.Observe(true, 10_000, 2, 0, 0, sustainedStart.AddSeconds(5));
        _ = sustainedMonitor.Observe(true, 10_000, 2, 0, 0, sustainedStart.AddSeconds(6));
        var sustainedCooldown = sustainedMonitor.Observe(true, 10_000, 1, 0, 0, sustainedStart.AddSeconds(7));
        var sustainedAfterCooldown = sustainedMonitor.Current(sustainedStart.AddSeconds(35));
        var sustainedMarked2 = sustainedMonitor.MarkReacquire(sustainedStart.AddSeconds(35));
        _ = sustainedMonitor.Observe(true, 10_000, 2, 0, 0, sustainedStart.AddSeconds(66));
        _ = sustainedMonitor.Observe(true, 10_000, 2, 0, 0, sustainedStart.AddSeconds(67));
        var sustainedRetryLimit = sustainedMonitor.Observe(true, 10_000, 1, 0, 0, sustainedStart.AddSeconds(68));
        SustainedTransportSnapshot sustainedRecovered = sustainedRetryLimit;
        for (var second = 69; second <= 73; second++)
            sustainedRecovered = sustainedMonitor.Observe(true, 10_000, 0, 0, 0, sustainedStart.AddSeconds(second));
        var sustainedTransportPolicySafe = !singleSpike.Degraded && !singleSpike.ReacquireRecommended &&
                                           sustainedTrip.Degraded && sustainedTrip.ReacquireRecommended &&
                                           sustainedTrip.RollingBadWindows == 3 && sustainedTrip.RollingDamage == 5 &&
                                           sustainedMarked1.ReacquireAttempts == 1 && !sustainedCooldown.ReacquireRecommended &&
                                           sustainedAfterCooldown.ReacquireRecommended && sustainedMarked2.ReacquireAttempts == 2 &&
                                           sustainedRetryLimit.Degraded && !sustainedRetryLimit.ReacquireRecommended &&
                                           sustainedRetryLimit.State == "degraded_retry_limit" && !sustainedRecovered.Degraded;
        var native = File.Exists(paths.DriverHarness) && File.Exists(paths.PackagedDriver)
            ? await CaptureAsync(paths.DriverHarness, new[] { paths.PackagedDriver, nativeReportRoot })
            : (-1, "", "native harness or driver missing");
        var tunerReportReaderSafe = false;
        string? tunerReportReaderError = null;
        TunerTransportSnapshot? tunerSnapshot = null;
        TunerTransportInterval? tunerDelta = null;
        try
        {
            var tunerSummaryPath = Path.Combine(nativeReportRoot, "session-1", "tuner-transport-summary.json");
            if (!TunerTransportReportReader.TryRead(tunerSummaryPath, out tunerSnapshot, out tunerReportReaderError) || tunerSnapshot is null)
                throw new InvalidDataException(tunerReportReaderError ?? "Tuner report was not generated");
            var accumulator = new TunerTransportAccumulator();
            var baseline = accumulator.Observe(tunerSnapshot);
            var advanced = tunerSnapshot with
            {
                InvalidDatagrams = tunerSnapshot.InvalidDatagrams + 1,
                SocketErrors = tunerSnapshot.SocketErrors + 1,
                SocketDatagrams = tunerSnapshot.SocketDatagrams + 4,
                Input = tunerSnapshot.Input with { ContinuityErrors = tunerSnapshot.Input.ContinuityErrors + 2 },
                TVTestOutput = tunerSnapshot.TVTestOutput with { ErrorPackets = tunerSnapshot.TVTestOutput.ErrorPackets + 3 },
                Queue = tunerSnapshot.Queue with { DroppedDatagrams = tunerSnapshot.Queue.DroppedDatagrams + 1 }
            };
            tunerDelta = accumulator.Observe(advanced);
            tunerReportReaderSafe =
                baseline.InputContinuityErrors == 1 && baseline.OutputContinuityErrors == 1 &&
                baseline.InputErrorPackets == 1 && baseline.OutputErrorPackets == 1 &&
                tunerSnapshot.Status == "switched" &&
                tunerSnapshot.Input.ContinuityErrors == 1 && tunerSnapshot.Input.ErrorPackets == 1 &&
                tunerSnapshot.TVTestOutput.ContinuityErrors == 1 && tunerSnapshot.TVTestOutput.ErrorPackets == 1 &&
                tunerDelta.InputContinuityErrors == 2 && tunerDelta.OutputErrorPackets == 3 &&
                tunerDelta.QueueDroppedDatagrams == 1 && tunerDelta.InvalidDatagrams == 1 &&
                tunerDelta.SocketErrors == 1 && tunerDelta.SocketDatagrams == 4;
        }
        catch (Exception ex) { tunerReportReaderError = ex.ToString(); }
        ReceiverRegionVerification regionalPresets;
        try
        {
            var assembly = Assembly.GetExecutingAssembly();
            var catalogResource = assembly.GetManifestResourceNames().Single(name => name.EndsWith("japan-regions.json", StringComparison.Ordinal));
            using var catalogStream = assembly.GetManifestResourceStream(catalogResource)!;
            var catalog = ReceiverRegionCatalog.Load(catalogStream);
            regionalPresets = ReceiverRegionVerifier.Verify(catalog, Path.Combine(selfTestArtifactRoot, "region-preset"));
        }
        catch (Exception error)
        {
            regionalPresets = new(false, 0, 0, 0, false, false, false, false, false, false, error.ToString());
        }
        var confirmedPlanCount = ReceiverRegionController.CountConfirmedChannels(paths.PackagedScanPlan);
        // Validate the same fully embedded page shown by WebView2. Its scan
        // behavior lives in console.js and translated copy lives in i18n.js.
        var schedulerHtml = SchedulerForm.LoadHtml();
        var scanScript = File.Exists(paths.ScanScript) ? File.ReadAllText(paths.ScanScript, Encoding.UTF8) : "";
        var serviceMap = File.Exists(paths.ServiceMap) ? File.ReadAllText(paths.ServiceMap, Encoding.UTF8) : "";
        var serviceIndex = File.Exists(paths.ServiceIndex) ? File.ReadAllText(paths.ServiceIndex, Encoding.UTF8) : "";
        var runtimePlan = File.Exists(paths.PackagedScanPlan) ? File.ReadAllText(paths.PackagedScanPlan, Encoding.UTF8) : "";
        // A clean release intentionally has no runtime scan plan. Validate a
        // present plan, but never require a placeholder or personal channels
        // just to make installation self-tests pass before the first scan.
        var scanPlanStateValid = !File.Exists(paths.PackagedScanPlan) ||
                                 runtimePlan.Contains("# libresdr-bondriver-scan-plan/v2", StringComparison.Ordinal);
        var scanBackportSafe = schedulerHtml.Contains("['scan','scanChannels']", StringComparison.Ordinal) &&
                               schedulerHtml.Contains("id=\"scanProgress\"", StringComparison.Ordinal) &&
                               schedulerHtml.Contains("id=\"scanBar\"", StringComparison.Ordinal) &&
                               schedulerHtml.Contains("import:'scanImport'", StringComparison.Ordinal) &&
                               schedulerHtml.Contains("finalizing:'scanImport'", StringComparison.Ordinal) &&
                               schedulerHtml.Contains("$('scanBar').value=percent", StringComparison.Ordinal) &&
                               scanScript.Contains("scanner-stdout.log", StringComparison.Ordinal) &&
                               scanScript.Contains("Read-TvTestChannelFile", StringComparison.Ordinal) &&
                               scanScript.Contains("Write-TvTestChannelFile", StringComparison.Ordinal) &&
                               scanScript.Contains("last-good-tuner-scan.json", StringComparison.Ordinal) &&
                               scanScript.Contains("SdtServices", StringComparison.Ordinal) &&
                               scanScript.Contains("AllowNhk", StringComparison.Ordinal) &&
                               schedulerHtml.Contains("receiverIncludeNhk", StringComparison.Ordinal) &&
                               scanScript.Contains("previous TVTest scan data was not changed", StringComparison.Ordinal) &&
                                serviceIndex.Contains("network_id\ttransport_stream_id\tservice_id\tservice_name", StringComparison.Ordinal) &&
                                scanPlanStateValid;
        var ok = checks.All(x => x.exists) && webViewVersion is not null && telemetryNullSafe && scanProgressProtocolSafe && scanProgressMonotonicSafe && scanFailureMessageSafe && tunerReportReaderSafe && recoveryPolicySafe && deviceGatePolicySafe &&
                  faultAttributionSafe && qualityEventPolicySafe && transportCounterPolicySafe && sustainedTransportPolicySafe &&
                  (skipRuntimeCheck || runtime is { ExitCode: 0, TimedOut: false }) &&
                  native.Item1 == 0 && native.Item2.Contains("\"status\":\"pass\"") &&
                   native.Item2.Contains("\"transportReportValid\":true") &&
                   regionalPresets.Passed && scanBackportSafe;
        var report = new
        {
            schema = "gr-isdbt-tvtest-scheduler-self-test/v5",
            status = ok ? "pass" : "fail",
            runtime_check_requested = !skipRuntimeCheck,
            webview2_runtime = webViewVersion,
            webview2_error = webViewError,
            telemetry_null_safe = telemetryNullSafe,
            telemetry_error = telemetryError,
            scan_progress_protocol_safe = scanProgressProtocolSafe,
            scan_progress_monotonic_safe = scanProgressMonotonicSafe,
            scan_failure_message_safe = scanFailureMessageSafe,
            scan_progress_protocol_error = scanProgressProtocolError,
            tuner_transport_report_reader_safe = tunerReportReaderSafe,
            tuner_transport_report_reader_error = tunerReportReaderError,
            tuner_transport_snapshot = tunerSnapshot,
            tuner_transport_delta = tunerDelta,
            recovery_policy_safe = recoveryPolicySafe,
            recovery_policy = recoveryPolicy,
            device_gate_policy_safe = deviceGatePolicySafe,
            device_gate_policy = deviceGatePolicy,
            fault_attribution_safe = faultAttributionSafe,
            fault_attribution = faultAttribution,
            quality_event_policy_safe = qualityEventPolicySafe,
            quality_event_policy = new { transport_bad = transportBad, qam_bad = qamBad, healthy = healthyQuality },
            transport_counter_policy_safe = transportCounterPolicySafe,
            transport_counter_policy = new { tuner_authoritative = tunerEffective, source_fallback = sourceFallback },
            sustained_transport_policy_safe = sustainedTransportPolicySafe,
            sustained_transport_policy = new
            {
                single_spike = singleSpike,
                trip = sustainedTrip,
                first_reacquire = sustainedMarked1,
                cooldown = sustainedCooldown,
                after_cooldown = sustainedAfterCooldown,
                second_reacquire = sustainedMarked2,
                retry_limit = sustainedRetryLimit,
                recovered = sustainedRecovered
            },
            required_files = checks,
            frequency_plan = new { confirmed_isdbt = confirmedPlanCount },
            regional_presets = regionalPresets,
            scan_backport_safe = scanBackportSafe,
            scan_plan_state_valid = scanPlanStateValid,
            scan_plan_required = false,
            runtime_import = new
            {
                backend = ReceiverBackend.Current.Configuration.Backend.ToString(),
                status = skipRuntimeCheck ? "skipped" : runtime is { ExitCode: 0, TimedOut: false } ? "pass" : "fail",
                performed = runtime is not null,
                skip_reason = skipRuntimeCheck ? "explicit --skip-runtime-check" : null,
                exit_code = runtime?.ExitCode,
                timed_out = runtime?.TimedOut,
                stdout = runtime?.Stdout.Trim(),
                stderr = runtime?.Stderr.Trim()
            },
            bondriver_harness = new { exit_code = native.Item1, stdout = native.Item2.Trim(), stderr = native.Item3.Trim() },
            timestamp = DateTimeOffset.Now
        };
        Directory.CreateDirectory(Path.GetDirectoryName(full)!);
        File.WriteAllText(full, JsonSerializer.Serialize(report, SchedulerJson.Indented));
        return ok ? 0 : 1;
    }

    private static async Task<(int ExitCode, string Stdout, string Stderr)> CaptureAsync(string file, IEnumerable<string> args)
    {
        var info = new ProcessStartInfo(file)
        {
            UseShellExecute = false,
            CreateNoWindow = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            StandardOutputEncoding = Encoding.UTF8,
            StandardErrorEncoding = Encoding.UTF8
        };
        foreach (var arg in args) info.ArgumentList.Add(arg);
        using var process = Process.Start(info) ?? throw new InvalidOperationException($"failed to start {file}");
        var stdout = process.StandardOutput.ReadToEndAsync();
        var stderr = process.StandardError.ReadToEndAsync();
        await process.WaitForExitAsync();
        return (process.ExitCode, await stdout, await stderr);
    }
}

internal static class SchedulerNative
{
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    internal static extern bool SetForegroundWindow(IntPtr hWnd);
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    internal static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);
}

internal static class SchedulerJson
{
    public static readonly JsonSerializerOptions Indented = new() { WriteIndented = true };
}
