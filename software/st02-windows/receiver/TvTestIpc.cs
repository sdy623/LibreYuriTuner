using System;
using System.ComponentModel;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;

namespace LibreYuriDTV.Runtime;

public static class YuriTvTestIpc
{
    private const string WindowClass = "TVTest Window";

    private static bool MatchesWindow(IntPtr window, int pid)
    {
        _ = GetWindowThreadProcessId(window, out var owner);
        if (owner != pid) return false;
        var name = new StringBuilder(64);
        _ = GetClassName(window, name, name.Capacity);
        return name.ToString() == WindowClass;
    }

    public static IntPtr FindWindow(string executable, int pid, long startedUtcTicks)
    {
        if (pid <= 0) return IntPtr.Zero;
        try
        {
            using var process = Process.GetProcessById(pid);
            if (process.HasExited || process.StartTime.ToUniversalTime().Ticks != startedUtcTicks ||
                !string.Equals(process.MainModule?.FileName, executable, StringComparison.OrdinalIgnoreCase))
                return IntPtr.Zero;
            var match = IntPtr.Zero;
            _ = EnumWindows((window, unused) =>
            {
                if (!MatchesWindow(window, pid)) return true;
                match = window;
                return false;
            }, IntPtr.Zero);
            return match;
        }
        catch (Exception e) when (e is ArgumentException or InvalidOperationException or Win32Exception)
        { return IntPtr.Zero; }
    }

    public static bool SendChannel(IntPtr window, int pid, int index, int sid, int space = 0)
    {
        if (space is < 0 or > 1 || index is < 0 or > 255 || sid is < 1 or > 65535 || !MatchesWindow(window, pid)) return false;
        var command = string.Format(CultureInfo.InvariantCulture, "/chspace {0} /chi {1} /sid {2}", space, index, sid);
        var data = Marshal.StringToHGlobalUni(command);
        try
        {
            // Same connection as TVTest's /s option, but addressed only to
            // the verified native window, never to a global instance.
            var copy = new CopyData { Message = new UIntPtr(0x54565400), Length = (command.Length + 1) * 2, Data = data };
            return SendMessageTimeout(window, 0x004a, IntPtr.Zero, ref copy, 0x0003, 4000, out var result) != IntPtr.Zero &&
                result != UIntPtr.Zero;
        }
        finally { Marshal.FreeHGlobal(data); }
    }

    public static bool SendOwnedChannel(IntPtr window, int pid, int index, int sid, string marker, bool retry, int space = 0)
    {
        using var mutex = new Mutex(false, @"Local\LibreYuriTuner-TVTest-" + pid.ToString(CultureInfo.InvariantCulture));
        try
        {
            if (!mutex.WaitOne(2000)) return false;
        }
        catch (AbandonedMutexException) { /* The previously owning process exited. */ }
        try
        {
            if (retry && File.Exists(marker)) return false;
            if (!retry) { using (File.Create(marker)) { } }
            return SendChannel(window, pid, index, sid, space);
        }
        finally { mutex.ReleaseMutex(); }
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct CopyData { internal UIntPtr Message; internal int Length; internal IntPtr Data; }
    private delegate bool WindowCallback(IntPtr window, IntPtr parameter);
    [DllImport("user32.dll")] private static extern bool EnumWindows(WindowCallback callback, IntPtr parameter);
    [DllImport("user32.dll")] private static extern uint GetWindowThreadProcessId(IntPtr window, out int pid);
    [DllImport("user32.dll", EntryPoint = "GetClassNameW", CharSet = CharSet.Unicode)]
    private static extern int GetClassName(IntPtr window, StringBuilder name, int capacity);
    [DllImport("user32.dll", EntryPoint = "SendMessageTimeoutW", SetLastError = true)]
    private static extern IntPtr SendMessageTimeout(IntPtr window, uint message, IntPtr wParam, ref CopyData data, uint flags, uint timeout, out UIntPtr result);
}
