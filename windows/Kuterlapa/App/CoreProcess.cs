using System.Diagnostics;

namespace Kuterlapa;

/// Runs the core (`core\kuterlapa.exe daemon`, in this app's folder) as a
/// child process and starts it again if it stops. The core has a folder of
/// its own because Windows ignores case in file names: "kuterlapa.exe"
/// next to "Kuterlapa.exe" would overwrite this app.
///
/// The core's stdin is a pipe: when this app exits, even when it crashes,
/// the pipe closes and the core exits, and its providers with it. The core
/// gets a console without a window, and the providers and engines it
/// starts share it, so that no console window opens for them.
sealed class CoreProcess
{
    readonly string executable = Path.Combine(AppContext.BaseDirectory, "core", "kuterlapa.exe");
    Process? process;
    volatile bool stopping;

    public bool IsRunning => process is { HasExited: false };

    public void Start()
    {
        if (!File.Exists(executable))
        {
            Log.Write($"core not found: {executable}");
            return;
        }
        Launch();
    }

    /// Closes the core's stdin, so that it stops its providers and exits.
    public void Stop()
    {
        stopping = true;
        var p = process;
        if (p is null || p.HasExited)
        {
            return;
        }
        p.StandardInput.Close();
        if (!p.WaitForExit(3000))
        {
            p.Kill(entireProcessTree: true);
        }
    }

    void Launch()
    {
        var start = new ProcessStartInfo(executable, "daemon")
        {
            UseShellExecute = false,
            CreateNoWindow = true,
            RedirectStandardInput = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            // The core and the providers write UTF-8; .NET would read the
            // console's code page and break Polish letters.
            StandardOutputEncoding = System.Text.Encoding.UTF8,
            StandardErrorEncoding = System.Text.Encoding.UTF8,
            WorkingDirectory = Paths.Home,
        };
        var p = new Process { StartInfo = start, EnableRaisingEvents = true };
        p.OutputDataReceived += (_, e) => { if (e.Data is not null) Log.Raw(e.Data); };
        p.ErrorDataReceived += (_, e) => { if (e.Data is not null) Log.Raw(e.Data); };
        p.Exited += (_, _) =>
        {
            Log.Write($"core exited with status {p.ExitCode}");
            if (stopping)
            {
                return;
            }
            Task.Delay(3000).ContinueWith(_ => { if (!stopping) Launch(); });
        };
        try
        {
            p.Start();
            p.BeginOutputReadLine();
            p.BeginErrorReadLine();
            process = p;
            Log.Write($"core started (pid {p.Id})");
        }
        catch (Exception e)
        {
            Log.Write($"cannot start core: {e.Message}");
        }
    }
}
