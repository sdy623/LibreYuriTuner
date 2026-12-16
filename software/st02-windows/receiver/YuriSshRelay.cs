using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Threading;
using System.Threading.Tasks;

// Exposes a local socket to an unmodified BonDriver. No SSH port-forward
// permission is needed; the board key accepts a single fixed stdio command.
public sealed class YuriSshRelay : IDisposable
{
    readonly TcpListener listener;
    readonly string executable;
    readonly string[] arguments;
    readonly CancellationTokenSource cancellation = new CancellationTokenSource();
    readonly ConcurrentDictionary<int, TcpClient> clients = new ConcurrentDictionary<int, TcpClient>();
    readonly ConcurrentDictionary<int, Task> flows = new ConcurrentDictionary<int, Task>();
    readonly Task serving;
    readonly object warmSync = new object();
    readonly Queue<Task<Process>> spare = new Queue<Task<Process>>();
    string lastError = "";
    int warmHits, freshStarts;
    int serial;
    int disposed;

    public string LastError => Volatile.Read(ref lastError);
    public int Port => ((IPEndPoint)listener.LocalEndpoint).Port;
    public int WarmHits => Volatile.Read(ref warmHits);
    public int FreshStarts => Volatile.Read(ref freshStarts);
    public int WarmReady
    {
        get
        {
            lock (warmSync)
            {
                int n = 0;
                foreach (var task in spare)
                    if (task.IsCompletedSuccessfully && task.Result != null && !task.Result.HasExited) n++;
                return n;
            }
        }
    }

    public YuriSshRelay(int port, string executable, string[] arguments, bool preconnect = false)
    {
        this.executable = executable;
        this.arguments = (string[])arguments.Clone();
        listener = new TcpListener(IPAddress.Loopback, port);
        listener.Server.ExclusiveAddressUse = true;
        listener.Start(8);
        // TVTest opens a new binary STREAM socket after each TUNE. Each spare
        // is already authenticated and attached to a distinct idle PS socket.
        if (preconnect) for (int i = 0; i < 2; i++) spare.Enqueue(Prime());
        serving = Serve();
    }

    async Task Serve()
    {
        try
        {
            while (!cancellation.IsCancellationRequested)
            {
                TcpClient client = await listener.AcceptTcpClientAsync(cancellation.Token).ConfigureAwait(false);
                if (clients.Count >= 8)
                {
                    client.Dispose();
                    continue;
                }
                int id = Interlocked.Increment(ref serial);
                clients.TryAdd(id, client);
                Task flow = Run(id, client);
                flows.TryAdd(id, flow);
                _ = flow.ContinueWith(t => { flows.TryRemove(id, out _); }, TaskScheduler.Default);
            }
        }
        catch (OperationCanceledException) { }
        catch (ObjectDisposedException) { }
        catch (SocketException ex)
        {
            if (!cancellation.IsCancellationRequested) Volatile.Write(ref lastError, ex.Message);
        }
    }

    static async Task ToRemote(Stream source, Process ssh, CancellationToken abort)
    {
        try { await source.CopyToAsync(ssh.StandardInput.BaseStream, 65536, abort).ConfigureAwait(false); }
        finally { ssh.StandardInput.Close(); }
    }

    static async Task<string> ReadError(StreamReader error)
    {
        var buffer = new char[2048];
        int used = 0;
        while (used < buffer.Length)
        {
            int n = await error.ReadAsync(buffer, used, buffer.Length - used).ConfigureAwait(false);
            if (n == 0) break;
            used += n;
        }
        // Drain additional bytes so transport errors cannot block the child.
        if (used == buffer.Length)
        {
            var discard = new char[1024];
            while (await error.ReadAsync(discard, 0, discard.Length).ConfigureAwait(false) != 0) { }
        }
        return new string(buffer, 0, used).Trim();
    }

    Process StartSsh()
    {
        var info = new ProcessStartInfo(executable)
        {
            UseShellExecute = false, CreateNoWindow = true,
            StandardInputEncoding = new UTF8Encoding(false),
            RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true
        };
        foreach (string argument in arguments) info.ArgumentList.Add(argument);
        return Process.Start(info) ?? throw new InvalidOperationException("Unable to start OpenSSH.");
    }

    async Task<Process> Prime()
    {
        Process ssh = null;
        try
        {
            using var abort = CancellationTokenSource.CreateLinkedTokenSource(cancellation.Token);
            abort.CancelAfter(4500);
            ssh = StartSsh();
            var input = ssh.StandardInput.BaseStream;
            await input.WriteAsync(Encoding.ASCII.GetBytes("STATUS\n"), abort.Token).ConfigureAwait(false);
            var output = ssh.StandardOutput.BaseStream;
            var line = new byte[16384];
            int end = -1, length = 0;
            while (length < line.Length)
            {
                int got = await output.ReadAsync(line.AsMemory(length), abort.Token).ConfigureAwait(false);
                if (got == 0) throw new EndOfStreamException();
                end = Array.IndexOf(line, (byte)10, length, got);
                length += got;
                if (end >= 0) break;
            }
            // Idle server has exactly one response and never pushes more frames.
            if (end < 0 || end + 1 != length) throw new InvalidDataException("Invalid warm relay response.");
            using var doc = System.Text.Json.JsonDocument.Parse(line.AsMemory(0, end));
            var status = doc.RootElement;
            if (!status.GetProperty("ok").GetBoolean() ||
                status.GetProperty("project").GetString() != "LibreYuriTuner" ||
                status.GetProperty("version").GetInt32() != 1 ||
                status.GetProperty("backend").GetString() != "b2")
                throw new InvalidDataException("Unexpected warm relay identity.");
            var ready = ssh;
            ssh = null;
            return ready;
        }
        catch (Exception ex) when (ex is OperationCanceledException || ex is IOException ||
            ex is System.ComponentModel.Win32Exception || ex is InvalidOperationException ||
            ex is System.Text.Json.JsonException || ex is KeyNotFoundException)
        {
            return null; // No client request went to this unused socket.
        }
        finally { DisposeSpare(ssh); }
    }

    static void DisposeSpare(Process ssh)
    {
        if (ssh == null) return;
        try { if (!ssh.HasExited) ssh.Kill(); }
        catch (InvalidOperationException) { }
        finally { ssh.Dispose(); }
    }

    async Task<Process> TakeSsh()
    {
        Task<Process> next = null;
        lock (warmSync)
        {
            if (spare.Count > 0 && !cancellation.IsCancellationRequested)
            {
                int count = spare.Count;
                for (int i = 0; i < count; i++)
                {
                    var candidate = spare.Dequeue();
                    if (next == null && candidate.IsCompletedSuccessfully &&
                        candidate.Result != null && !candidate.Result.HasExited)
                        next = candidate;
                    else spare.Enqueue(candidate);
                }
                if (next == null) next = spare.Dequeue();
                spare.Enqueue(Prime());
            }
        }
        if (next != null)
        {
            var warm = await next.ConfigureAwait(false);
            if (warm != null && !warm.HasExited && !cancellation.IsCancellationRequested)
            {
                Interlocked.Increment(ref warmHits);
                return warm;
            }
            DisposeSpare(warm);
        }
        cancellation.Token.ThrowIfCancellationRequested();
        Interlocked.Increment(ref freshStarts);
        return StartSsh();
    }

    async Task Run(int id, TcpClient client)
    {
        Process ssh = null;
        Task<string> error = null;
        try
        {
            ssh = await TakeSsh().ConfigureAwait(false);
            error = ReadError(ssh.StandardError);
            client.NoDelay = true;
            Stream local = client.GetStream();
            using var abort = CancellationTokenSource.CreateLinkedTokenSource(cancellation.Token);
            Task up = ToRemote(local, ssh, abort.Token);
            Task down = ssh.StandardOutput.BaseStream.CopyToAsync(local, 65536, abort.Token);
            try
            {
                Task done = await Task.WhenAny(up, down).ConfigureAwait(false);
                await done.ConfigureAwait(false);
                if (done == up)
                {
                    // Allow the receiver to drain after local write EOF.
                    if (await Task.WhenAny(down, Task.Delay(3000, abort.Token)).ConfigureAwait(false) == down)
                        await down.ConfigureAwait(false);
                }
                else
                {
                    await Task.WhenAny(ssh.WaitForExitAsync(), Task.Delay(300)).ConfigureAwait(false);
                }
            }
            finally
            {
                abort.Cancel();
                client.Dispose();
                try
                {
                    if (!ssh.HasExited) ssh.Kill();
                }
                catch (InvalidOperationException) { }
                try { await Task.WhenAll(up, down).ConfigureAwait(false); }
                catch (Exception ex) when (ex is OperationCanceledException || ex is IOException || ex is ObjectDisposedException) { }
            }
        }
        catch (Exception ex)
        {
            if (!cancellation.IsCancellationRequested) Volatile.Write(ref lastError, ex.Message);
        }
        finally
        {
            client.Dispose();
            clients.TryRemove(id, out _);
            if (ssh != null)
            {
                try { if (!ssh.HasExited) ssh.Kill(); }
                catch (InvalidOperationException) { }
                if (error != null)
                {
                    string message = await error.ConfigureAwait(false);
                    if (!cancellation.IsCancellationRequested && !String.IsNullOrWhiteSpace(message))
                        Volatile.Write(ref lastError, message);
                }
                ssh.Dispose();
            }
        }
    }

    public void Dispose()
    {
        if (Interlocked.Exchange(ref disposed, 1) != 0) return;
        cancellation.Cancel();
        listener.Stop();
        try { serving.Wait(1000); }
        catch (AggregateException) { }
        foreach (TcpClient client in clients.Values) client.Dispose();
        try { Task.WhenAll(flows.Values).Wait(3500); }
        catch (AggregateException) { }
        lock (warmSync)
        {
            while (spare.Count != 0)
            {
                var task = spare.Dequeue();
                _ = task.ContinueWith(t => { if(t.Status==TaskStatus.RanToCompletion) DisposeSpare(t.Result); },
                                      CancellationToken.None, TaskContinuationOptions.ExecuteSynchronously, TaskScheduler.Default);
            }
        }
        cancellation.Dispose();
    }
}
