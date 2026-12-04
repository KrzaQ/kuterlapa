namespace Kuterlapa;

/// Where Kuterlapa keeps its files: the same XDG layout as the core
/// (core/src/paths.rs), under the user's profile folder.
static class Paths
{
    /// HOME first, as the core does: Git Bash sets it, Windows does not.
    public static string Home
    {
        get
        {
            var home = Environment.GetEnvironmentVariable("HOME");
            return string.IsNullOrEmpty(home)
                ? Environment.GetFolderPath(Environment.SpecialFolder.UserProfile)
                : home;
        }
    }

    static string Base(string variable, params string[] fallback)
    {
        var root = Environment.GetEnvironmentVariable(variable);
        if (string.IsNullOrEmpty(root))
        {
            root = Path.Combine([Home, .. fallback]);
        }
        return Path.Combine(root, "kuterlapa");
    }

    public static string Config => Base("XDG_CONFIG_HOME", ".config");
    public static string Data => Base("XDG_DATA_HOME", ".local", "share");
    public static string State => Base("XDG_STATE_HOME", ".local", "state");

    /// The core's socket: this app sends controller buttons there.
    public static string CoreSocket => Path.Combine(State, "core.sock");

    /// This app's socket: the core asks it to type text and press keys.
    public static string ShellSocket => Path.Combine(State, "shell.sock");

    /// The log of this app, the core and the providers. XDG keeps logs in
    /// the state folder.
    public static string LogFile => Path.Combine(State, "kuterlapa.log");

    public static void EnsureDirectories()
    {
        foreach (var dir in new[] { Config, Data, State })
        {
            Directory.CreateDirectory(dir);
        }
    }
}
