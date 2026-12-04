namespace Kuterlapa;

static class Program
{
    [STAThread]
    static void Main()
    {
        // One shell at a time: two would both answer the core and read the
        // controller twice.
        using var single = new Mutex(true, @"Local\Kuterlapa.Shell", out var first);
        if (!first)
        {
            return;
        }
        Paths.EnsureDirectories();
        Log.Open(Paths.LogFile);
        Application.ThreadException += (_, e) => Log.Write($"error: {e.Exception}");
        AppDomain.CurrentDomain.UnhandledException += (_, e) => Log.Write($"fatal: {e.ExceptionObject}");
        ApplicationConfiguration.Initialize();
        Application.Run(new KuterlapaApp());
    }
}
