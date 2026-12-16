using System.Globalization;
using System.Text;
using System.Text.Json;
using System.Text.Json.Serialization;
using System.Text.RegularExpressions;

namespace GrIsdbtEvalSwitch;

internal sealed record YuriChannel(
    [property: JsonPropertyName("if_hz")] long IfHz,
    [property: JsonPropertyName("tsid")] int Tsid,
    [property: JsonPropertyName("sid")] int Sid,
    [property: JsonPropertyName("onid")] int? Onid,
    [property: JsonPropertyName("name")] string Name,
    [property: JsonPropertyName("received_at")] DateTimeOffset ReceivedAt,
    [property: JsonPropertyName("source")] string Source,
    [property: JsonPropertyName("standard")] string Standard = "ISDB-S",
    [property: JsonPropertyName("enabled")] bool Enabled = true,
    [property: JsonPropertyName("remote_no")] int? RemoteNo = null)
{
    internal (string, long, int, int) TransportService => (Standard, IfHz, Tsid, Sid);
    internal bool Terrestrial => Standard == "ISDB-T";
    internal int Space => Terrestrial ? 1 : 0;
    internal string TuneCommand => FormattableString.Invariant($"TUNE {(Terrestrial ? "T " : "")}{IfHz} {Tsid} {Sid}{(Terrestrial ? " TS188" : "")}");
    internal bool MatchesStandard(JsonElement value) =>
        value.TryGetProperty("standard", out var mode) && mode.ValueKind == JsonValueKind.String
            ? mode.GetString() == Standard : !Terrestrial;
    internal bool Nhk
    {
        get
        {
            if (!Terrestrial && Tsid == 0x40f1 && Sid is >= 101 and <= 103) return true;
            if (Terrestrial && Tsid == 0x7fe0 && Sid is 1024 or 1025) return true;
            var name = Name.Normalize(NormalizationForm.FormKC).Trim().ToUpperInvariant();
            return name is "NHK" || new[] { "NHK ", "NHKBS", "NHK総合", "NHK教育", "NHKEテレ" }.Any(name.StartsWith);
        }
    }
    internal bool HasName => !string.IsNullOrWhiteSpace(Name) &&
        !Regex.IsMatch(Name.Trim(), @"^(?:SID|Service)\s+\d+$", RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);
    internal bool Valid => IfHz is >= 70_000_000 and <= 6_000_000_000 && Tsid is >= 1 and <= 65535 &&
        Sid is >= 1 and <= 65535 && (Onid is null or >= 1 and <= 65535) && Name is { Length: <= 160 } &&
        ReceivedAt != default && Standard is "ISDB-S" or "ISDB-T" && (RemoteNo is null or >= 0 and <= 255) &&
        (Source is "scan" or "receipt" or "yuri_list" || Terrestrial && Source == "historical_t");
}

internal sealed class YuriChannelLibrary(string stateRoot)
{
    private sealed record Cache(int Version, string Host, YuriChannel[] Channels);
    private string FileFor(string host) => Path.Combine(stateRoot, "channels-" + YuriB2Receiver.NormalizeHost(host) + ".json");

    internal YuriChannel[] Load(string host)
    {
        var file = FileFor(host);
        if (!File.Exists(file)) return [];
        using var source = File.OpenRead(file);
        var cache = JsonSerializer.Deserialize<Cache>(source);
        if (cache is not { Version: 1 } || cache.Host != host || cache.Channels is null || cache.Channels.Any(row => row is null || !row.Valid))
            throw new InvalidDataException("The saved Yuri channel list is invalid.");
        return cache.Channels;
    }

    internal YuriChannel[] HistoricalTerrestrial()
    {
        // Read the candidate-local imported table, never rewrite an existing TVTest catalogue.
        var path = Path.Combine(AppContext.BaseDirectory, "initial-channels", "terrestrial-history.json");
        if (!File.Exists(path)) return [];
        using var input = File.OpenRead(path);
        var rows = JsonSerializer.Deserialize<YuriChannel[]>(input);
        if (rows is null || rows.Any(row => row is null || !row.Valid || !row.Terrestrial || row.Source != "historical_t"))
            throw new InvalidDataException("The imported terrestrial channel list is invalid.");
        return rows;
    }

    internal YuriChannel[] Merge(string host, IEnumerable<YuriChannel> incoming)
    {
        var current = Load(host);
        var channels = current.ToList();
        foreach (var row in incoming.Where(r => r.Valid))
        {
            var group = channels.Where(old => old.TransportService == row.TransportService).ToArray();
            var same = group.FirstOrDefault(old => old.Onid == row.Onid);
            if (row.Onid is null && same is null && group.Length != 0) continue;

            if (same is not null)
            {
                var latest = (same.Source, row.Source) switch
                {
                    (not "yuri_list", "yuri_list") => same, // A LIST read time isn't a new observation.
                    ("yuri_list", not "yuri_list") => row,
                    _ => row.ReceivedAt > same.ReceivedAt ? row : same
                };
                var other = latest == same ? row : same;
                channels[channels.IndexOf(same)] = !latest.HasName && other.HasName ? latest with { Name = other.Name } : latest;
            }
            else
            {
                // Replace an unconfirmed network with an identified one; never combine two different confirmed ONIDs.
                var unknown = group.FirstOrDefault(old => old.Onid is null);
                if (unknown is not null && row.Onid is not null) channels.Remove(unknown);
                channels.Add(row);
            }
        }
        var sorted = channels.OrderBy(x => x.IfHz).ThenBy(x => x.Tsid).ThenBy(x => x.Sid).ThenBy(x => x.Onid).ToArray();
        if (current.SequenceEqual(sorted)) return current;

        Directory.CreateDirectory(stateRoot);
        var target = FileFor(host);
        var temp = target + "." + Guid.NewGuid().ToString("N") + ".tmp";
        try
        {
            using (var stream = new FileStream(temp, FileMode.CreateNew, FileAccess.Write, FileShare.None))
                JsonSerializer.Serialize(stream, new Cache(1, host, sorted));
            File.Move(temp, target, overwrite: true);
        }
        finally { File.Delete(temp); }
        return sorted;
    }

    internal static YuriChannel[] ReadChannels(JsonElement rows, DateTimeOffset at, string source, bool allowNhk)
    {
        if (rows.ValueKind != JsonValueKind.Array) throw new InvalidDataException("The device did not return a channel list.");
        var channels = new List<YuriChannel>();
        foreach (var row in rows.EnumerateArray())
        {
            if (row.ValueKind != JsonValueKind.Object) continue;
            var standard = row.TryGetProperty("standard", out var mode)
                ? (mode.ValueKind == JsonValueKind.String ? mode.GetString() : null) : "ISDB-S";
            if (standard is not ("ISDB-S" or "ISDB-T")) continue;
            if (!(row.TryGetProperty(standard == "ISDB-T" ? "rf_hz" : "if_hz", out var hz) ||
                  standard == "ISDB-T" && row.TryGetProperty("if_hz", out hz)) ||
                hz.ValueKind != JsonValueKind.Number || !hz.TryGetInt64(out var ifHz) ||
                !TryNumber(row, "sid", out var sid) || !TryNumber(row, "tsid", out var tsid)) continue;
            int? onid = null;
            if (row.TryGetProperty("onid", out var network) && network.ValueKind != JsonValueKind.Null)
            {
                if (!TryNumber(row, "onid", out var id)) continue;
                if (id != 0) onid = id; // Existing API's zero is also unconfirmed.
            }
            var name = row.TryGetProperty("name", out var label) && label.ValueKind == JsonValueKind.String
                ? label.GetString()!.Trim() : "";
            if (name.Length > 160 || name.Any(char.IsControl)) name = "";
            var rowValue = new YuriChannel(ifHz, tsid, sid, onid, name.Length == 0 ? $"SID {sid}" : name, at, source, standard);
            if (rowValue.Valid && (allowNhk || !rowValue.Nhk)) channels.Add(rowValue);
        }
        return channels.DistinctBy(row => (row.TransportService, row.Onid)).ToArray();
    }

    private static bool TryNumber(JsonElement row, string property, out int value)
    {
        value = 0;
        return row.TryGetProperty(property, out var raw) && raw.ValueKind == JsonValueKind.Number && raw.TryGetInt32(out value);
    }
}

internal sealed class YuriChannelReference
{
    private readonly Dictionary<(long, int, int), (int Onid, string Name)[]> _labels;

    private YuriChannelReference(Dictionary<(long, int, int), (int Onid, string Name)[]> labels) => _labels = labels;

    internal static YuriChannelReference Load(IReadOnlyList<YuriB2Receiver.Carrier> plan)
    {
        using var input = typeof(YuriChannelReference).Assembly.GetManifestResourceStream("LibreYuriDTV.YuriB2.Catalog");
        if (input is null) return new([]);
        using var reader = new StreamReader(input, Encoding.UTF8);
        var id = plan.ToDictionary(x => x.carrier, x => x.ifHz, StringComparer.Ordinal);
        var entries = new List<((long, int, int) Key, (int, string) Value)>();
        if (reader.ReadLine() is not "system\tonid\ttsid\tsid\tname\tcarrier\tsource\tlocator\tnumber_source\tnumber_locator\tvalid_from\tvalid_until\tevidence") return new([]);
        while (reader.ReadLine() is { } line)
        {
            var cols = line.Split('\t');
            if (cols.Length != 13 || cols[0] != "ISDB-S" || !id.TryGetValue(cols[5], out var ifHz) ||
                !int.TryParse(cols[1], NumberStyles.None, CultureInfo.InvariantCulture, out var onid) ||
                !int.TryParse(cols[2], NumberStyles.None, CultureInfo.InvariantCulture, out var tsid) ||
                !int.TryParse(cols[3], NumberStyles.None, CultureInfo.InvariantCulture, out var sid) || cols[4].Length == 0)
                continue;
            entries.Add(((ifHz, tsid, sid), (onid, cols[4])));
        }
        return new(entries.GroupBy(x => x.Key).ToDictionary(g => g.Key, g => g.Select(x => x.Value).Distinct().ToArray()));
    }

    internal string? NameFor(YuriChannel row)
    {
        if (row.Terrestrial || row.HasName || !_labels.TryGetValue((row.IfHz, row.Tsid, row.Sid), out var entries)) return null;
        var matches = entries.Where(e => row.Onid is null || row.Onid == e.Onid).Take(2).ToArray();
        return matches.Length == 1 ? matches[0].Name : null;
    }
}
