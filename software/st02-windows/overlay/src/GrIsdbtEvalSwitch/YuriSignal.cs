using System.Diagnostics;
using System.Globalization;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Text.Json;

namespace GrIsdbtEvalSwitch;

internal sealed partial class SchedulerForm
{
    private Process? _signalRelay;
    private TcpClient? _signalOwner;
    private StreamReader? _signalOwnerReader;
    private int _signalPort;
    private uint _signalSession;
    private uint? _previousYuriSession;

    private bool OwnSignal => _yuriOperation == "signal" && _signalOwner is not null;

    private void InvalidateYuriPicture()
    {
        ++_selectionSequence;
        _previousYuriSession = _yuriTelemetry?.GetProperty("session").GetUInt32() ?? _previousYuriSession;
        _observationTime = null;
        _yuriTelemetry = null;
    }

    private bool TargetMatches(JsonElement value, uint? session = null) =>
        _yuriLastRequestedChannel is { } requested &&
        value.GetProperty("session").GetUInt32() is > 0 &&
        (session is null || value.GetProperty("session").GetUInt32() == session) &&
        value.GetProperty("sid").GetInt32() == requested.Sid &&
        value.GetProperty("tsid").GetInt32() == requested.Tsid &&
        requested.MatchesStandard(value) &&
        value.GetProperty("requested_if_hz").GetInt64() == requested.IfHz;

    private static bool SignalError(Exception ex) => ex is IOException or SocketException or TimeoutException
        or OperationCanceledException or InvalidOperationException or ArgumentException or
        KeyNotFoundException or JsonException or System.ComponentModel.Win32Exception;

    private static async Task<JsonElement> SignalRequest(TcpClient socket, StreamReader reader, string command, CancellationToken token)
    {
        await socket.GetStream().WriteAsync(Encoding.ASCII.GetBytes(command + "\n"), token);
        var line = await reader.ReadLineAsync(token);
        if (line is null || line.Length > 131072) throw new IOException("Invalid tuner response.");
        using var doc = JsonDocument.Parse(line);
        var row = doc.RootElement;
        if (!row.GetProperty("ok").GetBoolean())
            throw new IOException(row.TryGetProperty("error", out var e) ? e.GetString() : "Tuner request failed.");
        return row.Clone();
    }

    private static void RequireB2(JsonElement row)
    {
        if (row.GetProperty("project").GetString() != "LibreYuriTuner" ||
            row.GetProperty("version").GetInt32() != 1 || row.GetProperty("backend").GetString() != "b2")
            throw new IOException("Not the paired B2 receiver.");
    }

    private async Task StartSignalRelayAsync(CancellationToken token)
    {
        _signalRelay = _yuriB2!.StartSignalRelay(_yuriHost);
        // Consume stderr so a failed SSH child cannot block on its error pipe.
        _signalRelay.ErrorDataReceived += (_, _) => { };
        _signalRelay.BeginErrorReadLine();
        while (await _signalRelay.StandardOutput.ReadLineAsync(token) is { } line)
        {
            if (!line.StartsWith("YURI_SIGNAL_PORT=", StringComparison.Ordinal)) continue;
            if (int.TryParse(line.AsSpan("YURI_SIGNAL_PORT=".Length), NumberStyles.None,
                             CultureInfo.InvariantCulture, out int port) && port is >=1024 and <=65535)
            { _signalPort = port; break; }
            throw new IOException("Invalid monitor relay port.");
        }
        if (_signalPort == 0) throw new IOException("Could not open the paired tuner (receiver may be busy).");
        _signalOwner = new TcpClient(AddressFamily.InterNetwork);
        await _signalOwner.ConnectAsync(IPAddress.Loopback, _signalPort, token);
        _signalOwnerReader = new StreamReader(_signalOwner.GetStream(), Encoding.UTF8, false, 4096, leaveOpen:true);
        var status = await SignalRequest(_signalOwner, _signalOwnerReader, "STATUS", token);
        RequireB2(status);
        if (status.GetProperty("state").GetString() != "idle" || status.GetProperty("session").GetUInt32() != 0)
            throw new IOException("The receiver is already in use.");
    }

    private async Task TuneSignalAsync(YuriChannel target, bool start)
    {
        _yuriOperation = "signal";
        _yuriSwitching = true;
        InvalidateYuriPicture();
        _yuriPlaybackError = null;
        _yuriLastRequestedChannel = target;
        Publish();
        try
        {
            if (start)
            {
                using var relayTimeout = CancellationTokenSource.CreateLinkedTokenSource(_yuriClosing.Token);
                relayTimeout.CancelAfter(TimeSpan.FromSeconds(22));
                await StartSignalRelayAsync(relayTimeout.Token);
            }
            using var timeout = CancellationTokenSource.CreateLinkedTokenSource(_yuriClosing.Token);
            timeout.CancelAfter(TimeSpan.FromSeconds(24));
            var ack = await SignalRequest(_signalOwner!, _signalOwnerReader!,
                target.TuneCommand, timeout.Token);
            _signalSession = ack.GetProperty("session").GetUInt32();
            if (_signalSession == 0 || !target.MatchesStandard(ack)) throw new IOException("Tuner did not open a session.");
            if (start) _ = ObserveSignalAsync(_signalOwner!);
        }
        catch (Exception ex) when (SignalError(ex))
        {
            // The control socket owns TUNE. Closing it requests release, never
            // a global STOP after an uncertain response.
            _yuriPlaybackError = ex.Message;
            ReleaseSignalRelay();
            _yuriOperation = null;
        }
        finally { _yuriSwitching = false; if (!_closing) Publish(); }
    }

    private async Task ObserveSignalAsync(TcpClient owner)
    {
        TcpClient? tcp = null;
        StreamReader? reader = null;
        try {
        while (!_closing && owner == _signalOwner)
        {
            await Task.Delay(220);
            if (_closing || !OwnSignal || _yuriSwitching || owner != _signalOwner) continue;
            var sequence = _selectionSequence;
            try
            {
                using var timeout = CancellationTokenSource.CreateLinkedTokenSource(_yuriClosing.Token);
                timeout.CancelAfter(1300);
                if (tcp is null)
                {
                    tcp = new TcpClient(AddressFamily.InterNetwork);
                    await tcp.ConnectAsync(IPAddress.Loopback, _signalPort, timeout.Token);
                    reader = new StreamReader(tcp.GetStream());
                }
                var response = await SignalRequest(tcp, reader!, "OBSERVE", timeout.Token);
                if (_closing || _yuriSwitching || sequence != _selectionSequence || owner != _signalOwner) continue;
                RequireB2(response);
                if (TargetMatches(response, _signalSession))
                {
                    _yuriTelemetry = response;
                    _observationTime = DateTimeOffset.UtcNow;
                }
                else
                {
                    _yuriTelemetry = null;
                    _observationTime = null;
                }
            }
            catch (Exception ex) when (SignalError(ex))
            {
                reader?.Dispose(); reader = null;
                tcp?.Dispose(); tcp = null;
                if (_closing || _yuriSwitching || sequence != _selectionSequence || owner != _signalOwner) continue;
                _yuriTelemetry = null;
                _observationTime = null;
            }
            if (!_closing && owner == _signalOwner) Publish();
        }
        } finally { reader?.Dispose(); tcp?.Dispose(); }
    }

    private async Task StopSignalAsync()
    {
        _yuriSwitching = true;
        InvalidateYuriPicture();
        Publish();
        try
        {
            using var timeout = CancellationTokenSource.CreateLinkedTokenSource(_yuriClosing.Token);
            timeout.CancelAfter(TimeSpan.FromSeconds(22));
            await SignalRequest(_signalOwner!, _signalOwnerReader!, "STOP", timeout.Token);
            var status = await SignalRequest(_signalOwner!, _signalOwnerReader!, "STATUS", timeout.Token);
            if (status.GetProperty("state").GetString() != "idle" || !status.GetProperty("drained").GetBoolean())
                throw new IOException("Receiver drain was not confirmed.");
        }
        catch (Exception ex) when (SignalError(ex)) { _yuriPlaybackError = ex.Message; }
        finally
        {
            ReleaseSignalRelay();
            _yuriOperation = null;
            _yuriSwitching = false;
            if (!_closing) Publish();
        }
    }

    private void ReleaseSignalRelay()
    {
        _signalOwner?.Dispose();
        _signalOwnerReader?.Dispose();
        _signalOwner = null;
        _signalOwnerReader = null;
        _signalPort = 0;
        _signalSession = 0;
        if (_signalRelay is { } relay)
        {
            try { relay.StandardInput.Close(); }
            catch (Exception ex) when (SignalError(ex)) { }
            relay.Dispose();
        }
        _signalRelay = null;
    }
}
