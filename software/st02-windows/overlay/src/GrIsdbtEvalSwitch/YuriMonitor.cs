using System.Diagnostics;
using System.Net;
using System.Net.Sockets;
using System.Text.Json;

namespace GrIsdbtEvalSwitch;

internal sealed partial class SchedulerForm
{
    private bool _readingData;
    private long _selectionSequence;
    private DataWindow? _dataWindow;

    // Owned launcher publishes the existing SSH relay's loopback port. Never
    // initiate a TUNE/STREAM/STOP from this observer. Old services use STATUS.
    private async Task ObservePlaybackAsync(YuriPlayback viewer, Task player)
    {
        var ready = Path.Combine(Path.GetDirectoryName(viewer.Request)!, "ready.json");
        string command = "OBSERVE";
        TcpClient? tcp=null;
        try {
        while (!player.IsCompleted && !_closing)
        {
            await Task.WhenAny(player, Task.Delay(450));
            if (player.IsCompleted || _closing) return;
            try
            {
                if (_yuriSwitching || !File.Exists(ready)) continue;
                var selection = _selectionSequence;
                using var record = JsonDocument.Parse(await File.ReadAllTextAsync(ready));
                if (!record.RootElement.TryGetProperty("monitor_port", out var port)) return;
                using var timeout = CancellationTokenSource.CreateLinkedTokenSource(_yuriClosing.Token);
                timeout.CancelAfter(1400);
                var token = timeout.Token;
                if(tcp is null) {
                    tcp = new TcpClient(AddressFamily.InterNetwork);
                    await tcp.ConnectAsync(IPAddress.Loopback, port.GetInt32(), token);
                }
                var stream = tcp.GetStream();
                await stream.WriteAsync(System.Text.Encoding.ASCII.GetBytes(command + "\n"), token);
                var buffer = new byte[131072];
                int count = 0;
                while (count < buffer.Length)
                {
                    var n = await stream.ReadAsync(buffer.AsMemory(count), token);
                    if (n == 0) throw new EndOfStreamException();
                    count += n;
                    if (buffer[count - 1] == 10) break;
                }
                using var json = JsonDocument.Parse(buffer.AsMemory(0, count));
                var value = json.RootElement;
                if (!value.GetProperty("ok").GetBoolean() && command == "OBSERVE")
                {
                    command = "STATUS";
                    continue;
                }
                if (value.GetProperty("project").GetString() != "LibreYuriTuner" ||
                    value.GetProperty("backend").GetString() != "b2" || value.GetProperty("version").GetInt32()!=1)
                    throw new InvalidDataException();
                if (player.IsCompleted || _closing) return;
                if (_yuriSwitching || selection != _selectionSequence) continue;
                if (!TargetMatches(value) || (_previousYuriSession is { } old && value.GetProperty("session").GetUInt32() == old))
                {
                    _yuriTelemetry = null;
                    _observationTime = null;
                    Publish();
                    continue;
                }
                _previousYuriSession = null;
                _yuriTelemetry = value.Clone();
                _observationTime = DateTimeOffset.UtcNow;
            }
            catch (Exception ex) when (ex is IOException or SocketException or JsonException or InvalidDataException
                or OperationCanceledException or KeyNotFoundException or InvalidOperationException or FormatException
                or ArgumentException or UnauthorizedAccessException)
            {
                tcp?.Dispose();
                tcp=null;
                _yuriTelemetry = null;
                _observationTime = null;
            }
            if (!_closing && !player.IsCompleted) Publish();
        }
        } finally {tcp?.Dispose();}
    }

    private DateTimeOffset? _observationTime;

    private async Task OpenDataBroadcastAsync(JsonElement request, bool live)
    {
        if (_readingData || !request.TryGetProperty("sid",out var number) ||
            !number.TryGetInt32(out var sid) || sid is <1 or >65535) return;
        _readingData = true;
        Process? child = null;
        var selection=_selectionSequence;
        try
        {
            byte[]? packets=null;
            var input="-";
            var observed=_yuriTelemetry;
            var bank=_dataWindow;
            var t=live && _yuriLastRequestedChannel is { Terrestrial: true };
            var session=live?observed?.GetProperty("session").GetUInt32():null;
            var epoch=live && !t?observed?.GetProperty("fpga").GetProperty("epoch").GetUInt32():null;
            bool Current()=>!_closing && !_yuriSwitching && bank?.Ready==true && bank==_dataWindow && selection==_selectionSequence &&
                _observationTime is { } at && DateTimeOffset.UtcNow-at<TimeSpan.FromSeconds(2) &&
                _yuriTelemetry is { } r && r.GetProperty("locked").GetBoolean() &&
                (t ? r.TryGetProperty("t_transport",out var transport) && transport.GetString()=="TS188"
                   : r.GetProperty("fpga").GetProperty("epoch").GetUInt32()==epoch) &&
                TargetMatches(r,session) && r.GetProperty("sid").GetInt32()==sid;
            if(live) {
                if(bank is null || observed is null || session is null or 0 || !Current())throw new InvalidDataException();
                _web.CoreWebView2.PostWebMessageAsJson("""{"bmlState":"capturing","live":true}""");
                packets=await bank.CollectAsync(observed.Value.GetProperty("transport"),Current,_yuriClosing.Token);
            } else {
                using var choice = new OpenFileDialog { Filter = "MPEG-TS|*.ts", CheckFileExists = true };
                if (choice.ShowDialog(this) != DialogResult.OK) return;
                var file = new FileInfo(choice.FileName);
                if (file.Extension.ToLowerInvariant()!=".ts" || file.FullName.StartsWith(@"\\") ||
                    (file.Attributes & FileAttributes.ReparsePoint)!=0) throw new InvalidDataException();
                input=file.FullName;
            }
            var parser = Path.Combine(AppContext.BaseDirectory,"data-reader","yurituner","bml.py");
            var python = await _yuriB2!.PythonAsync(_yuriHost, _yuriClosing.Token);
            var start = new ProcessStartInfo(python) {
                UseShellExecute=false,CreateNoWindow=true,RedirectStandardOutput=true,
                RedirectStandardInput=live,
                ArgumentList = { "-I", "-B", parser, input, sid.ToString(System.Globalization.CultureInfo.InvariantCulture) }
            };
            _web.CoreWebView2.PostWebMessageAsJson(JsonSerializer.Serialize(new { bmlState="loading",live }));
            child = Process.Start(start) ?? throw new IOException();
            using var deadline = CancellationTokenSource.CreateLinkedTokenSource(_yuriClosing.Token);
            deadline.CancelAfter(TimeSpan.FromSeconds(45));
            if (packets is not null) {
                await child.StandardInput.BaseStream.WriteAsync(packets,deadline.Token);
                child.StandardInput.Close();
            }
            var data = await child.StandardOutput.ReadToEndAsync(deadline.Token);
            await child.WaitForExitAsync(deadline.Token);
            if (child.ExitCode!=0 || data.Length>16000000) throw new InvalidDataException();
            using var doc = JsonDocument.Parse(data);
            if(live && (!Current() || doc.RootElement.GetProperty("tsid").GetInt32()!=observed!.Value.GetProperty("tsid").GetInt32()))
                throw new InvalidDataException();
            if (!_closing) _web.CoreWebView2.PostWebMessageAsJson(JsonSerializer.Serialize(new { bml=doc.RootElement, session }));
        }
        catch (Exception ex) when (ex is IOException or JsonException or InvalidDataException or OperationCanceledException
            or System.ComponentModel.Win32Exception or UnauthorizedAccessException or InvalidOperationException
            or KeyNotFoundException or FormatException)
        {
            if (!_closing && (!live || selection==_selectionSequence))
                _web.CoreWebView2.PostWebMessageAsJson("""{"bmlState":"failed"}""");
        }
        finally
        {
            if (child is not null) {
                try { if (!child.HasExited) child.Kill(); }
                catch (Exception ex) when (ex is InvalidOperationException or System.ComponentModel.Win32Exception) { }
                child.Dispose();
            }
            _readingData = false;
        }
    }
}
