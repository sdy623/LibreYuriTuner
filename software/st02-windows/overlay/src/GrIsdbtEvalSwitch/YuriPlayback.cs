using System.Text.Json;
using LibreYuriDTV.Runtime;

namespace GrIsdbtEvalSwitch;

internal sealed class YuriPlayback
{
    private readonly string _profile;
    private readonly IReadOnlyDictionary<(string, long, int, int), int> _index;
    internal string Request { get; }

    internal static YuriChannel[] Catalogue(IEnumerable<YuriChannel> rows, bool allowNhk) => rows
        .Where(row => row.Valid && row.Enabled && (allowNhk || !row.Nhk))
        .GroupBy(row => row.TransportService).Where(group => group.Count() == 1).Select(group => group.Single()).ToArray();

    internal YuriPlayback(string stateRoot, string profile, YuriChannel[] rows, YuriChannel first, bool allowNhk)
    {
        _profile = profile;
        _index = rows.GroupBy(row => row.Space).SelectMany(group => group.Select((row, index) => (row.TransportService, index))).ToDictionary(x => x.TransportService, x => x.index);
        if (!_index.ContainsKey(first.TransportService)) throw new InvalidDataException("The selected channel is not in this catalogue.");
        var control = Path.Combine(stateRoot, "viewers", Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(control);
        Request = Path.Combine(control, "request.json");
        File.WriteAllText(Request, JsonSerializer.Serialize(new
        {
            version = 2, allow_nhk = allowNhk, channels = rows,
            start = new object[] { first.Standard, first.IfHz, first.Tsid, first.Sid }
        }));
    }

    internal bool Contains(YuriChannel row) => _index.ContainsKey(row.TransportService);
    private string InControl(string name) => Path.Combine(Path.GetDirectoryName(Request)!, name);

    internal string? Failure()
    {
        try
        {
            using var data = JsonDocument.Parse(File.ReadAllText(InControl("result.json")));
            return data.RootElement.GetProperty("failure").GetString() ?? data.RootElement.GetProperty("state").GetString();
        }
        catch (Exception e) when (e is IOException or JsonException) { return null; }
    }

    internal bool Ready() => BoundWindow().Window != IntPtr.Zero;

    internal void Select(YuriChannel row)
    {
        if (!_index.TryGetValue(row.TransportService, out var index))
            throw new InvalidOperationException("This channel was saved after TVTest opened. Reopen TVTest to load the updated list.");
        var (window, pid) = BoundWindow();
        if (window == IntPtr.Zero)
            throw new InvalidOperationException("The TVTest window for this catalogue is not ready.");
        if (!YuriTvTestIpc.SendOwnedChannel(window, pid, index, row.Sid, InControl("manual-selection"), retry: false, space: row.Space))
            throw new InvalidOperationException("The TVTest window did not accept the channel command.");
    }

    private (IntPtr Window, int Owner) BoundWindow()
    {
        try
        {
            using var ready = JsonDocument.Parse(File.ReadAllText(InControl("ready.json")));
            var record = ready.RootElement;
            int pid = record.GetProperty("pid").GetInt32();
            return (YuriTvTestIpc.FindWindow(Path.Combine(_profile, "TVTest.exe"), pid,
                record.GetProperty("started_utc_ticks").GetInt64()), pid);
        }
        catch (Exception e) when (e is IOException or InvalidOperationException or JsonException)
        { return (IntPtr.Zero, 0); }
    }
}
