using System.Diagnostics;
using System.Globalization;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Text.Json;
using LibreYuriDTV.Runtime;
using Microsoft.Win32;

namespace GrIsdbtEvalSwitch;

internal sealed class YuriB2Receiver
{
    internal const string DefaultHost = "libresdr-yuri.local";
    internal sealed record Carrier(string carrier, long ifHz);
    internal static IReadOnlyList<Carrier> LoadBsPlan()
    {
        using var stream = typeof(YuriB2Receiver).Assembly.GetManifestResourceStream("LibreYuriDTV.YuriB2.Carriers");
        if (stream is null) return [];
        using var reader = new StreamReader(stream, Encoding.UTF8);
        if (reader.ReadLine() != "carrier\tband\torbital_east_deg\tpolarization\trf_hz\tlo_hz\tif_hz\tsource\tlocator") return [];
        var plan = new List<Carrier>();
        while (reader.ReadLine() is { } line)
        {
            var row = line.Split('\t');
            if (row.Length != 9 || row[1] != "BS") continue;
            if (row[2] != "110" || row[3] != "RHCP" || !row[0].StartsWith("BS-", StringComparison.Ordinal) ||
                !long.TryParse(row[4], NumberStyles.None, CultureInfo.InvariantCulture, out var rf) ||
                row[5] != "10678000000" ||
                !long.TryParse(row[6], NumberStyles.None, CultureInfo.InvariantCulture, out var hz) ||
                hz != rf - 10_678_000_000 || hz is < 70_000_000 or > 6_000_000_000 ||
                plan.Any(c => c.ifHz == hz || c.carrier == row[0])) return [];
            plan.Add(new(row[0], hz));
        }
        return plan.OrderBy(c => c.ifHz).ToArray();
    }

    private readonly string _launcher;
    private readonly string _directory;
    private string Sessions => Path.Combine(_directory, "sessions");

    internal YuriB2Receiver(string launcher)
    {
        _launcher = Path.GetFullPath(launcher);
        if (!Path.GetExtension(_launcher).Equals(".ps1", StringComparison.OrdinalIgnoreCase) || !File.Exists(_launcher))
            throw new FileNotFoundException("Choose the installed Yuri PowerShell launcher.", _launcher);
        _directory = Path.GetDirectoryName(_launcher)!;
    }

    internal static string NormalizeHost(string value)
    {
        var host = value.Trim();
        if (host.StartsWith("ip:", StringComparison.OrdinalIgnoreCase)) host = host[3..];
        if (host.Equals(DefaultHost, StringComparison.OrdinalIgnoreCase)) return DefaultHost;
        if (IPAddress.TryParse(host, out var ip) && ip.AddressFamily == AddressFamily.InterNetwork &&
            ip.ToString() == host && ip.GetAddressBytes()[0] is > 0 and < 224)
            return host;
        throw new ArgumentException("Use libresdr-yuri.local or the paired tuner's IPv4 address.");
    }

    internal static long ScanIfHz(string value)
    {
        if (!decimal.TryParse(value.Trim(), NumberStyles.AllowDecimalPoint, CultureInfo.InvariantCulture, out var mhz) ||
            mhz is < 70m or > 6000m || decimal.Truncate(mhz * 1_000_000m) != mhz * 1_000_000m)
            throw new ArgumentException("Enter one BS-IF in MHz, between 70 and 6000 MHz, with up to six decimal places.");
        return decimal.ToInt64(mhz * 1_000_000m);
    }

    private static string FindPowerShell()
    {
        // Desktop shortcuts and app hosts do not necessarily inherit the terminal's PATH.
        const string appPath = @"Software\Microsoft\Windows\CurrentVersion\App Paths\pwsh.exe";
        static bool IsPowerShell(string? value) => value is { Length: > 0 } &&
            Path.IsPathFullyQualified(value) &&
            Path.GetFileName(value).Equals("pwsh.exe", StringComparison.OrdinalIgnoreCase) &&
            File.Exists(value);
        foreach (var hive in new[] { Registry.CurrentUser, Registry.LocalMachine })
        {
            try
            {
                using var key = hive.OpenSubKey(appPath);
                if (key?.GetValue(null) is string value && IsPowerShell(value))
                    return value;
            }
            catch (Exception ex) when (ex is System.Security.SecurityException or UnauthorizedAccessException or IOException)
            { /* This registry hive is not readable; check standard installation paths. */ }
        }
        var apps = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                                "Microsoft", "WindowsApps");
        foreach (var path in new[] {
            Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles),"PowerShell","7","pwsh.exe"),
            Path.Combine(apps,"Microsoft.PowerShell_8wekyb3d8bbwe","pwsh.exe"),
            Path.Combine(apps,"pwsh.exe") })
            if (IsPowerShell(path)) return path;
        foreach (var directory in (Environment.GetEnvironmentVariable("PATH") ?? "").Split(Path.PathSeparator))
        {
            if (!Path.IsPathFullyQualified(directory)) continue;
            var path = Path.Combine(directory,"pwsh.exe");
            if (IsPowerShell(path)) return path;
        }
        throw new FileNotFoundException("PowerShell 7 was not found. Install or repair PowerShell 7, then reopen LibreYuriTuner.");
    }

    private ProcessStartInfo Command(string host, bool capture, params string[] arguments)
    {
        var info = new ProcessStartInfo
        {
            FileName = FindPowerShell(), WorkingDirectory = _directory, UseShellExecute = false, CreateNoWindow = true,
            RedirectStandardOutput = capture, RedirectStandardError = capture
        };
        if (capture)
        {
            info.StandardOutputEncoding = Encoding.UTF8;
            info.StandardErrorEncoding = Encoding.UTF8;
        }
        foreach (var value in new[] { "-NoLogo", "-NoProfile", "-NonInteractive", "-File", _launcher, "-YuriHost", NormalizeHost(host) }.Concat(arguments))
            info.ArgumentList.Add(value);
        return info;
    }

    internal static string StatusKey(JsonElement status)
    {
        if (status.ValueKind != JsonValueKind.Object || !status.TryGetProperty("project", out var project) ||
            project.ValueKind != JsonValueKind.String || project.GetString() != "LibreYuriTuner" ||
            !status.TryGetProperty("version", out var version) || version.ValueKind != JsonValueKind.Number ||
            !version.TryGetInt32(out var apiVersion) || apiVersion != 1 ||
            !status.TryGetProperty("backend", out var backend) || backend.ValueKind != JsonValueKind.String || backend.GetString() != "b2" ||
            !status.TryGetProperty("launcher_ready", out var ready) || ready.ValueKind is not (JsonValueKind.True or JsonValueKind.False))
            throw new InvalidDataException("The launcher did not verify a LibreYuriTuner v1 / b2 receiver.");
        return ready.GetBoolean() ? "b2Ready" : "b2Busy";
    }

    internal Process StartSignalRelay(string host)
    {
        var info = Command(host, true, "-SignalRelay");
        info.RedirectStandardInput = true;
        return Process.Start(info) ?? throw new IOException("Could not open the signal monitor.");
    }

    internal async Task<string> PythonAsync(string host, CancellationToken token)
    {
        var reply = await ReceiverBackend.RunAsync(Command(host,true,"-PythonPath"), TimeSpan.FromSeconds(10), token);
        var path = reply.Stdout.Trim();
        if (reply.ExitCode != 0 || reply.TimedOut || !Path.IsPathFullyQualified(path) ||
            !Path.GetFileName(path).Equals("python.exe",StringComparison.OrdinalIgnoreCase) || !File.Exists(path))
            throw new IOException("Could not find a usable Python 3.10+ for local data broadcasting.");
        return path;
    }

    internal async Task<JsonElement> ProbeAsync(string host, CancellationToken cancellationToken)
    {
        var reply = await ReceiverBackend.RunAsync(Command(host, true, "-Probe"), TimeSpan.FromSeconds(22), cancellationToken);
        if (reply.TimedOut) throw new TimeoutException("The Yuri status check timed out.");
        if (reply.ExitCode != 0) throw new IOException(Failed(reply.Stdout, reply.Stderr, "The paired Yuri status check failed."));
        // The paired launcher writes one JSON status between human-readable progress lines.
        var start = reply.Stdout.IndexOf('{');
        var end = reply.Stdout.LastIndexOf('}');
        if (start < 0 || end < start) throw new InvalidDataException("The Yuri launcher returned no status.");
        using var json = JsonDocument.Parse(reply.Stdout[start..(end + 1)]);
        _ = StatusKey(json.RootElement);
        return json.RootElement.Clone();
    }

    internal async Task WatchAsync(string host, bool allowNhk)
    {
        if (!allowNhk) throw new InvalidOperationException("Enable NHK reception before opening the BS-15 preset.");
        // The detached launcher waits for TVTest to exit and owns its own relay/drain.
        // No redirected pipes or cancellation: closing this console will not close TVTest.
        using var process = Process.Start(Command(host, false, "-AllowNhk")) ?? throw new IOException("Could not open TVTest.");
        await process.WaitForExitAsync();
        if (process.ExitCode != 0) throw new IOException("TVTest exited without a verified drain. Check Yuri before trying again.");
    }

    internal YuriPlayback CreatePlayback(string stateRoot, YuriChannel[] channels, YuriChannel first, bool allowNhk) =>
        new(stateRoot, Path.Combine(_directory, "TVTest-dfx-st"), channels, first, allowNhk);

    internal async Task WatchCatalogueAsync(string host, YuriPlayback viewing)
    {
        using var process = Process.Start(Command(host, false, "-ViewingRequest", viewing.Request))
            ?? throw new IOException("Could not open TVTest.");
        await process.WaitForExitAsync();
        if (process.ExitCode != 0)
            throw new IOException(viewing.Failure() ?? "TVTest exited without a verified drain. Check Yuri before trying again.");
    }

    internal async Task<JsonElement> ListChannelsAsync(string host, bool allowNhk, CancellationToken cancellationToken)
    {
        var arguments = allowNhk ? new[] { "-ListServices", "-AllowNhk" } : new[] { "-ListServices" };
        var reply = await ReceiverBackend.RunAsync(Command(host, true, arguments), TimeSpan.FromSeconds(25), cancellationToken);
        if (reply.TimedOut) throw new TimeoutException("The Yuri channel list request timed out.");
        if (reply.ExitCode != 0) throw new IOException(Failed(reply.Stdout, reply.Stderr, "Yuri did not return a channel list."));
        var path = ReceiptPath(reply.Stdout, reply.Stderr, "YURI_CHANNEL_LIST=", "channel-list.json");
        using var json = JsonDocument.Parse(await File.ReadAllTextAsync(path, cancellationToken));
        var value = json.RootElement;
        if (value.GetProperty("version").GetInt32() != 1 || value.GetProperty("backend").GetString() != "b2" ||
            value.GetProperty("source").GetString() != "yuri_list" ||
            value.GetProperty("meaning").GetString() != "last_nonempty_catalog_not_current_scan" ||
            value.GetProperty("allow_nhk").GetBoolean() != allowNhk ||
            value.GetProperty("channels").ValueKind != JsonValueKind.Array)
            throw new InvalidDataException("Yuri returned an incompatible channel list.");
        return value.GetProperty("channels").Clone();
    }

    private static bool At(JsonElement obj, string key, string value) =>
        obj.TryGetProperty(key, out var actual) && actual.ValueKind == JsonValueKind.String && actual.GetString() == value;

    private static bool Flag(JsonElement obj, string key) =>
        obj.TryGetProperty(key, out var value) && value.ValueKind == JsonValueKind.True;

    internal static YuriChannel[] ChannelsFromScan(JsonElement value, DateTimeOffset at, string source)
    {
        if (value.ValueKind != JsonValueKind.Object || !value.TryGetProperty("failure", out var failure) ||
            failure.ValueKind != JsonValueKind.Null ||
            !value.TryGetProperty("performance", out var perf) || !Flag(perf, "drained") ||
            !value.TryGetProperty("attempts", out var attempts) || attempts.ValueKind != JsonValueKind.Array ||
            !perf.TryGetProperty("completed", out var completed) || completed.GetInt32() != attempts.GetArrayLength())
            return [];

        var locked = attempts.EnumerateArray().Where(row => Flag(row, "locked")).Select(row => row.GetProperty("if_hz").GetInt64()).ToHashSet();
        var rows = value.TryGetProperty("channels", out var direct) ? direct : value.GetProperty("scan_response").GetProperty("channels");
        return YuriChannelLibrary.ReadChannels(rows, at, source, Flag(value, "allow_nhk"))
            .Where(ch => locked.Contains(ch.IfHz)).ToArray();
    }

    internal YuriChannel[] ReadLastCompletedScan(string host, DateTimeOffset newerThan)
    {
        if (!Directory.Exists(Sessions)) return [];
        foreach (var directory in Directory.EnumerateDirectories(Sessions).OrderByDescending(x => x, StringComparer.Ordinal))
        {
            // Production receipts use yyyyMMdd-HHmmss-GUID, never fixture names or fallback report scans.
            var name = Path.GetFileName(directory);
            if (name.Length != 22 || !DateTime.TryParseExact(name[..15], "yyyyMMdd-HHmmss", CultureInfo.InvariantCulture,
                    DateTimeStyles.None, out _) || name[15] != '-') continue;
            var receipt = Path.Combine(directory, "result.json");
            if (!File.Exists(receipt)) continue;
            try
            {
                using var result = JsonDocument.Parse(File.ReadAllText(receipt));
                var run = result.RootElement;
                if (!At(run, "state", "SCANNER_EXITED") || !At(run, "yuri_host", host) ||
                    !run.TryGetProperty("scan_exit", out var exit) || exit.GetInt32() != 0 ||
                    !run.GetProperty("started_at").TryGetDateTimeOffset(out var at) || at <= newerThan ||
                    !At(run.GetProperty("before"), "project", "LibreYuriTuner") ||
                    !At(run.GetProperty("before"), "backend", "b2") ||
                    !At(run.GetProperty("after"), "state", "idle") || !Flag(run.GetProperty("after"), "drained"))
                    continue;
                var reportPath = run.GetProperty("scan_report_path").GetString();
                if (string.IsNullOrWhiteSpace(reportPath)) continue;
                var report = Path.GetFullPath(reportPath);
                var expected = Path.GetFullPath(Path.Combine(directory, "scan")) + Path.DirectorySeparatorChar;
                if (!report.StartsWith(expected, StringComparison.OrdinalIgnoreCase) ||
                    Path.GetFileName(report) != "scan.json" || !File.Exists(report)) continue;
                using var json = JsonDocument.Parse(File.ReadAllText(report));
                if (!At(json.RootElement, "backend", "b2")) continue;
                var channels = ChannelsFromScan(json.RootElement, at, "receipt");
                if (channels.Length != 0) return channels;
            }
            catch (Exception error) when (error is IOException or UnauthorizedAccessException or JsonException or InvalidDataException
                or ArgumentException or InvalidOperationException or KeyNotFoundException or FormatException) { /* Older sessions may be incomplete. */ }
        }
        return [];
    }

    private string ReceiptPath(string stdout, string stderr, string prefix, string fileName)
    {
        var receipt = stdout.Split('\n').Select(x => x.Trim()).SingleOrDefault(x => x.StartsWith(prefix, StringComparison.Ordinal))
            ?? throw new IOException(Failed(stdout, stderr, "Yuri returned no receipt."));
        var path = Path.GetFullPath(receipt[prefix.Length..]);
        if (!path.StartsWith(Sessions + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase) ||
            Path.GetFileName(path) != fileName || !File.Exists(path))
            throw new InvalidDataException("The receipt is outside the launcher's sessions directory.");
        return path;
    }

    internal async Task<JsonElement> ScanAsync(string host, long[] plan, bool allowNhk)
    {
        if (plan.Length is < 1 or > 64 || plan.Distinct().Count() != plan.Length || plan.Any(hz => hz is < 70_000_000 or > 6_000_000_000))
            throw new ArgumentException("The B2 scan requires an explicit list of 1 to 64 distinct IFs in Hz.");
        var args = new List<string> { "-ScanIfHz", string.Join(',', plan.Select(hz => hz.ToString(CultureInfo.InvariantCulture))), "-ConfirmScan" };
        if (allowNhk) args.Add("-AllowNhk");
        using var process = Process.Start(Command(host, true, args.ToArray()))
            ?? throw new IOException("Could not open the Yuri scanner.");
        var stdout = process.StandardOutput.ReadToEndAsync();
        var stderr = process.StandardError.ReadToEndAsync();
        await process.WaitForExitAsync();
        var output = await stdout;
        var errors = await stderr;
        var path = ReceiptPath(output, errors, "YURI_SCAN_REPORT=", "scan.json");
        using var json = JsonDocument.Parse(await File.ReadAllTextAsync(path));
        var value = json.RootElement;
        if (value.GetProperty("backend").GetString() != "b2" ||
            !value.GetProperty("requested_if_hz").EnumerateArray().Select(x => x.GetInt64()).SequenceEqual(plan) ||
            value.GetProperty("allow_nhk").GetBoolean() != allowNhk ||
            !value.GetProperty("attempts").EnumerateArray().Select(x => x.GetProperty("if_hz").GetInt64()).SequenceEqual(plan))
            throw new InvalidDataException("The report does not match the confirmed B2 scan.");
        var failure = value.GetProperty("failure").GetString();
        // The file retains raw service diagnostics/EIT; the WebView only needs the sanitized display list.
        return JsonSerializer.SerializeToElement(new
        {
            attempts = value.GetProperty("attempts"), channels = value.GetProperty("channels"),
            excluded_nhk_services = value.GetProperty("excluded_nhk_services"),
            performance = value.GetProperty("performance"), allow_nhk = allowNhk,
            failure = failure ?? (process.ExitCode == 0 ? null : Failed(output, errors, "Yuri scan did not complete."))
        });
    }

    private static string Failed(string output, string errors, string fallback)
    {
        var line = errors.Split('\n').Concat(output.Split('\n').Reverse()).Select(x => x.Trim())
            .FirstOrDefault(x => x.Length != 0 && !x.StartsWith("Session:", StringComparison.Ordinal));
        return line is null ? fallback : line[..Math.Min(line.Length, 300)];
    }
}

internal sealed partial class SchedulerForm
{
    private readonly YuriB2Receiver? _yuriB2;
    private readonly CancellationTokenSource _yuriClosing = new();
    private readonly string? _yuriHostPath;
    private string _yuriHost = YuriB2Receiver.DefaultHost, _yuriStatus = "b2Unchecked";
    private string? _yuriOperation, _yuriDetail;
    private int _yuriConfigurationRevision;
    private JsonElement? _yuriTelemetry, _yuriScanReport;
    private readonly IReadOnlyList<YuriB2Receiver.Carrier> _yuriBsPlan = YuriB2Receiver.LoadBsPlan();
    private readonly YuriChannelLibrary? _yuriChannelLibrary;
    private YuriChannelReference? _yuriChannelReference;
    private IReadOnlyList<YuriChannel> _yuriChannels = [];
    private string? _yuriLibraryStatus, _yuriLibraryError;
    private bool _yuriNhkAllowed;
    private YuriPlayback? _yuriPlayback;
    private YuriChannel? _yuriLastRequestedChannel;
    private string? _yuriPlaybackError;
    private bool _yuriSwitching;
    private bool _yuriTerrestrial;
    private long[] _yuriScanPlan = [];
    private DateTimeOffset? _yuriScanUpdatedAt;
    private IReadOnlyList<IioDiscoveredDevice> _yuriCandidates = [];

    private static string? RequestedStandard(JsonElement request) =>
        !request.TryGetProperty("standard", out var standard) ? "ISDB-S" :
        standard.ValueKind == JsonValueKind.String ? standard.GetString() : null;

    private YuriChannel[] PlayableYuriChannels() =>
        YuriPlayback.Catalogue(_yuriChannels.Where(row => !row.Terrestrial || _yuriTerrestrial), _yuriNhkAllowed);

    private IReadOnlyList<YuriChannel> WithTerrestrialHistory(IEnumerable<YuriChannel> received)
    {
        var rows = received.ToArray();
        var live = rows.Select(row => row.TransportService).ToHashSet();
        return rows.Concat(_yuriChannelLibrary!.HistoricalTerrestrial()
            .Where(row => !live.Contains(row.TransportService))).ToArray();
    }

    private async Task HandleYuriB2Async(string? action, JsonElement request)
    {
        if (_closing || _yuriB2 is null) return;
        if (action == "toggleYuriSignal")
        {
            if (OwnSignal && !_yuriSwitching) { await StopSignalAsync(); return; }
            if (_yuriOperation is not null) return;
            long hz = request.GetProperty("ifHz").GetInt64();
            int ts = request.GetProperty("tsid").GetInt32(), id = request.GetProperty("sid").GetInt32();
            var row = PlayableYuriChannels()
                .FirstOrDefault(ch => ch.TransportService == (RequestedStandard(request), hz, ts, id));
            if (row is { Terrestrial: false }) await TuneSignalAsync(row, start: true);
            return;
        }
        if (action is "viewBml" or "liveBml") { await OpenDataBroadcastAsync(request, action == "liveBml"); return; }
        // LIST uses its own read-only connection; playback need not be stopped to refresh a channel list.
        if (action == "syncYuriChannels")
        {
            if (_yuriOperation is null or "watch") await SyncYuriChannelsAsync();
            return;
        }
        YuriChannel? selected = null;
        if (action is "yuriPlayChannel" or "toggle")
        {
            var visible = PlayableYuriChannels();
            if (action == "yuriPlayChannel")
            {
                long hz = request.GetProperty("ifHz").GetInt64();
                int tsid = request.GetProperty("tsid").GetInt32(), sid = request.GetProperty("sid").GetInt32();
                selected = visible.FirstOrDefault(ch => ch.TransportService == (RequestedStandard(request), hz, tsid, sid));
            }
            else selected = visible.FirstOrDefault(ch => !ch.Terrestrial) ?? visible.FirstOrDefault();
            if (selected is null) return;
            if (OwnSignal && action == "yuriPlayChannel" && !_yuriSwitching)
            {
                if (!selected.Terrestrial) await TuneSignalAsync(selected, start:false);
                return;
            }
            if (_yuriOperation == "watch" && _yuriPlayback is { } playback && action == "yuriPlayChannel" && !_yuriSwitching)
            {
                _yuriSwitching = true;
                InvalidateYuriPicture();
                _yuriPlaybackError = null;
                Publish();
                try
                {
                    await Task.Run(() => playback.Select(selected));
                    if (ReferenceEquals(_yuriPlayback, playback)) _yuriLastRequestedChannel = selected;
                }
                catch (Exception ex) when (ex is IOException or InvalidOperationException or UnauthorizedAccessException)
                { _yuriPlaybackError = ex.Message; }
                finally { _yuriSwitching = false; if (!_closing) Publish(); }
                return;
            }
        }
        if (_yuriOperation is not null || _yuriLibraryStatus == "b2LibrarySyncing") return;
        if (action == "setB2Nhk")
        {
            if (!request.TryGetProperty("allowNhk", out var allow) || allow.ValueKind is not (JsonValueKind.True or JsonValueKind.False)) return;
            _yuriNhkAllowed = allow.GetBoolean();
            if (!_yuriNhkAllowed && _yuriScanReport is { } report && report.GetProperty("allow_nhk").GetBoolean())
            {
                _yuriScanReport = null;
                _yuriScanUpdatedAt = null;
            }
            Publish();
            return;
        }
        if (action is not ("setDeviceUri" or "discoverDevices" or "focusTv" or "toggle" or "yuriPlayChannel" or "scanChannels")) return;
        if (action == "setDeviceUri")
        {
            var next = YuriB2Receiver.NormalizeHost(request.GetProperty("uri").GetString() ?? "");
            Directory.CreateDirectory(_paths.StateRoot);
            File.WriteAllText(_yuriHostPath! + ".tmp", next);
            File.Move(_yuriHostPath! + ".tmp", _yuriHostPath!, overwrite: true);
            SetYuriHost(next);
            Publish();
            return;
        }
        var scan = action == "scanChannels";
        if (scan)
        {
            if (RequestedStandard(request) != "ISDB-S") return;
            if (!request.TryGetProperty("confirmed", out var confirmed) || confirmed.ValueKind != JsonValueKind.True) return;
            var mode = request.TryGetProperty("mode", out var value) ? value.GetString() : "single";
            _yuriScanPlan = mode switch
            {
                "single" => [YuriB2Receiver.ScanIfHz(request.GetProperty("ifMhz").GetString() ?? "")],
                "bs" when _yuriBsPlan.Count > 0 => _yuriBsPlan.Select(c => c.ifHz).ToArray(),
                _ => throw new ArgumentException("The selected B2 scan plan is unavailable.")
            };
            _yuriScanUpdatedAt = null;
            _yuriScanReport = null;
        }
        try
        {
            _yuriOperation = action == "discoverDevices" ? "discover" : "probe";
            _yuriDetail = null;
            _yuriTelemetry = null;
            Publish();
            if (action == "discoverDevices")
            {
                var resolution = await IioDiscovery.ResolveAsync([new("ip:" + YuriB2Receiver.DefaultHost, "LibreYuriTuner")],
                    ResolveYuriAsync, _yuriClosing.Token);
                _yuriCandidates = resolution.Devices;
                if (resolution.AutoSelectedDevice is not { } device)
                {
                    _yuriStatus = "b2NoDiscovery";
                    return;
                }
                // Present the discovered endpoint; only Apply changes the saved preference.
                _yuriStatus = "b2Discovered";
                _yuriDetail = device.Uri;
                return;
            }
            await RefreshYuriAsync();
            if (_yuriStatus != "b2Ready" || _closing) return;
            if (selected is not null)
            {
                if (selected.Terrestrial && !_yuriTerrestrial)
                    throw new InvalidOperationException("The paired receiver has not confirmed DFX ISDB-T.");
                _yuriOperation = "watch";
                _observationTime = null;
                _yuriPlaybackError = null;
                Publish();
                if (_closing) return;
                var playerRows = PlayableYuriChannels()
                    .Select(WithChannelName).ToArray();
                _yuriPlayback = _yuriB2.CreatePlayback(_paths.StateRoot, playerRows, selected, _yuriNhkAllowed);
                _yuriLastRequestedChannel = selected;
                Publish();
                using (var bank = new DataWindow(_yuriPlayback.Request))
                {
                    _dataWindow = bank;
                    try {
                        var player = _yuriB2.WatchCatalogueAsync(_yuriHost, _yuriPlayback);
                        await ObservePlaybackAsync(_yuriPlayback, player);
                        await player;
                    }
                    finally { _dataWindow = null; }
                }
                if (!_closing) await RefreshYuriAsync();
            }
            if (scan)
            {
                _yuriOperation = "scan";
                _yuriScanUpdatedAt = DateTimeOffset.UtcNow;
                Publish();
                _yuriScanReport = await _yuriB2.ScanAsync(_yuriHost, _yuriScanPlan, _yuriNhkAllowed);
                var channels = YuriB2Receiver.ChannelsFromScan(_yuriScanReport.Value, DateTimeOffset.UtcNow, "scan");
                SaveYuriChannels(channels);
                await RefreshYuriAsync();
            }
        }
        catch (OperationCanceledException) when (_closing) { }
        catch (Exception ex)
        {
            _yuriStatus = "b2Error";
            _yuriDetail = ex.Message;
        }
        finally
        {
            if (scan) _yuriScanUpdatedAt = DateTimeOffset.UtcNow;
            if (selected is not null)
            {
                _yuriPlayback = null;
                _observationTime = null;
                _yuriLastRequestedChannel = null;
                _yuriPlaybackError = null;
            }
            _yuriOperation = null;
            if (!_closing) Publish();
        }
    }

    private void SetYuriHost(string host)
    {
        _yuriTerrestrial = false;
        _yuriHost = host;
        _yuriConfigurationRevision++;
        _yuriStatus = "b2Unchecked";
        _yuriDetail = null;
        _yuriTelemetry = _yuriScanReport = null;
        _yuriScanPlan = [];
        _yuriScanUpdatedAt = null;
        LoadYuriChannelLibrary();
    }

    private void LoadYuriChannelLibrary()
    {
        _yuriChannelReference ??= YuriChannelReference.Load(_yuriBsPlan);
        _yuriLibraryStatus = _yuriLibraryError = null;
        _yuriChannels = [];
        try
        {
            _yuriChannels = WithTerrestrialHistory(_yuriChannelLibrary!.Load(_yuriHost));
            var newestScan = _yuriChannels.Where(row => row.Source is "scan" or "receipt")
                .Select(row => row.ReceivedAt).DefaultIfEmpty(DateTimeOffset.MinValue).Max();
            SaveYuriChannels(_yuriB2!.ReadLastCompletedScan(_yuriHost, newestScan));
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException or JsonException or InvalidDataException)
        {
            _yuriLibraryStatus = "b2LibraryReadFailed";
            _yuriLibraryError = error.Message;
        }
    }

    private void SaveYuriChannels(IReadOnlyList<YuriChannel> channels)
    {
        if (channels.Count == 0) return;
        try { _yuriChannels = WithTerrestrialHistory(_yuriChannelLibrary!.Merge(_yuriHost, channels)); }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException or JsonException or InvalidDataException)
        {
            _yuriLibraryStatus = "b2LibrarySaveFailed";
            _yuriLibraryError = error.Message;
        }
    }

    private async Task SyncYuriChannelsAsync()
    {
        if (_yuriLibraryStatus == "b2LibrarySyncing") return;
        var host = _yuriHost;
        var allowNhk = _yuriNhkAllowed;
        var revision = _yuriConfigurationRevision;
        _yuriLibraryStatus = "b2LibrarySyncing";
        _yuriLibraryError = null;
        Publish();
        try
        {
            var data = await _yuriB2!.ListChannelsAsync(host, allowNhk, _yuriClosing.Token);
            if (_closing || revision != _yuriConfigurationRevision) return;
            var channels = YuriChannelLibrary.ReadChannels(data, DateTimeOffset.UtcNow, "yuri_list", allowNhk);
            _yuriLibraryStatus = channels.Length > 0 ? "b2LibrarySynced" : "b2LibraryRemoteEmpty";
            SaveYuriChannels(channels);
        }
        catch (OperationCanceledException) when (_closing) { }
        catch (Exception error)
        {
            if (!_closing && revision == _yuriConfigurationRevision)
            {
                _yuriLibraryStatus = "b2LibrarySyncFailed";
                _yuriLibraryError = error.Message;
            }
        }
        finally { if (!_closing) Publish(); }
    }

    private async Task RefreshYuriAsync()
    {
        _yuriTelemetry = await _yuriB2!.ProbeAsync(_yuriHost, _yuriClosing.Token);
        _yuriStatus = YuriB2Receiver.StatusKey(_yuriTelemetry.Value);
        _yuriTerrestrial = _yuriTelemetry.Value.TryGetProperty("t_transport", out var transport) &&
            transport.ValueKind == JsonValueKind.String && transport.GetString() == "TS188" &&
            _yuriTelemetry.Value.TryGetProperty("standards", out var standards) &&
            standards.ValueKind == JsonValueKind.Array && standards.EnumerateArray()
                .Any(item => item.ValueKind == JsonValueKind.String && item.GetString() == "ISDB-T");
    }

    private static async Task<ReceiverCommandResult> ResolveYuriAsync(string host, int protocol, CancellationToken token)
    {
        if (protocol != 0) return new(1, "", "", false);
        using var deadline = CancellationTokenSource.CreateLinkedTokenSource(token);
        deadline.CancelAfter(TimeSpan.FromSeconds(5));
        try
        {
            var addresses = await Dns.GetHostAddressesAsync(host, AddressFamily.InterNetwork, deadline.Token);
            if (addresses.Length == 1)
                return new(0, JsonSerializer.Serialize(new { type = "iisisu", data = new object[] { -1, 0, host, 0, addresses[0].ToString(), 0 } }), "", false);
        }
        catch (SocketException) { }
        catch (OperationCanceledException) when (!token.IsCancellationRequested) { return new(1, "", "", true); }
        return new(1, "", "", false);
    }

    private YuriChannel WithChannelName(YuriChannel row) =>
        _yuriChannelReference?.NameFor(row) is { } name ? row with { Name = name } : row;

    private void PublishYuriB2()
    {
        var scanning = _yuriOperation == "scan";
        var watchReady = OwnSignal || _yuriPlayback?.Ready() == true;
        var playable = PlayableYuriChannels().Select(ch => ch.TransportService).ToHashSet();
        var complete = _yuriScanReport is { } report && report.GetProperty("failure").ValueKind == JsonValueKind.Null;
        var scanStage = scanning ? "demod" : complete ? "complete" : _yuriScanUpdatedAt is not null ? "failed" : null;
        _web.CoreWebView2.PostWebMessageAsJson(JsonSerializer.Serialize(new
        {
            phase = scanning ? "scanning" : _yuriStatus == "b2Error" ? "error" : "off",
            conditionalAccess = BuildConditionalAccessView(),
            serviceActive = _yuriOperation == "watch",
            scanRunning = scanning,
            scan = new { stage = scanStage, centerHz = _yuriScanPlan.Length == 1 ? (long?)_yuriScanPlan[0] : null, updatedAt = _yuriScanUpdatedAt,
                visibleUntil = _yuriScanUpdatedAt?.AddSeconds(15) },
            device = new
            {
                uri = _yuriHost, configured = true, configurationRevision = _yuriConfigurationRevision,
                discovering = _yuriOperation == "discover", status = _yuriStatus, detail = _yuriDetail,
                candidates = _yuriCandidates.Select(x => new { uri = x.Uri, name = x.Name, discoveredUri = x.DiscoveredUri })
            },
            yuriB2 = new
            {
                operation = _yuriOperation, status = _yuriStatus, detail = _yuriDetail, telemetry = _yuriTelemetry,
                observedAt = _observationTime,
                scanReport = _yuriScanReport, bsPlan = _yuriBsPlan, planCount = _yuriScanPlan.Length, allowNhk = _yuriNhkAllowed,
                watchReady, dataReady = _dataWindow?.Ready == true, canOpenTv = playable.Count > 0, terrestrialAvailable = _yuriTerrestrial,
                switching = _yuriSwitching, playbackError = _yuriPlaybackError,
                requestedChannel = _yuriLastRequestedChannel is { } requested ? WithChannelName(requested) : null,
                libraryStatus = _yuriLibraryStatus, libraryError = _yuriLibraryError,
                channels = _yuriChannels.Where(row => _yuriNhkAllowed || !row.Nhk)
                    .Select(row => new {
                        row, referenceName = _yuriChannelReference?.NameFor(row),
                        playable = playable.Contains(row.TransportService) && (_yuriPlayback is null || _yuriPlayback.Contains(row))
                    })
            }
        }));
    }
}
