namespace Kuterlapa;

/// One log file for this app and for the core and providers it starts,
/// as `make run` gives on macOS.
static class Log
{
    static readonly object Gate = new();
    static StreamWriter? writer;

    public static void Open(string path)
    {
        lock (Gate)
        {
            var stream = new FileStream(path, FileMode.Append, FileAccess.Write, FileShare.ReadWrite | FileShare.Delete);
            writer = new StreamWriter(stream) { AutoFlush = true };
        }
    }

    /// A line from this app, with the time.
    public static void Write(string message) => Raw($"{DateTime.Now:HH:mm:ss} {message}");

    /// A line as it is: the core and the providers write their own times.
    public static void Raw(string line)
    {
        lock (Gate)
        {
            writer?.WriteLine(line);
        }
    }
}
