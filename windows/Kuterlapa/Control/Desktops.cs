using System.Diagnostics;
using Microsoft.Win32;

namespace Kuterlapa;

/// Applications, windows, monitors and virtual desktops: "apps",
/// "activate", "windows", "focus", "desktop".
///
/// Windows' public interface for virtual desktops says only which desktop
/// a window is on. Their order and the current one come from the registry,
/// where Explorer keeps them; moving between desktops uses the normal
/// ctrl+win+arrow keys.
static class Desktops
{
    sealed record Window(nint Handle, string App, string Title, int? Desktop, int Screen, bool Minimized);

    static readonly object Gate = new();
    /// Windows from the last "windows" request, by number.
    static Dictionary<int, Window> listed = [];
    static readonly Lazy<Native.IVirtualDesktopManager?> Manager = new(Native.VirtualDesktops);

    const string Explorer = @"Software\Microsoft\Windows\CurrentVersion\Explorer";

    /// The virtual desktops in order, and the number of the current one.
    static (List<Guid> Ids, int Current) DesktopList()
    {
        var ids = new List<Guid>();
        if (Registry.CurrentUser.OpenSubKey($@"{Explorer}\VirtualDesktops")?.GetValue("VirtualDesktopIDs") is byte[] raw)
        {
            for (var i = 0; i + 16 <= raw.Length; i += 16)
            {
                ids.Add(new Guid(raw.AsSpan(i, 16)));
            }
        }
        // Windows 10 keeps the current desktop per session, Windows 11 next
        // to the list.
        var session = System.Diagnostics.Process.GetCurrentProcess().SessionId;
        var current = Registry.CurrentUser.OpenSubKey($@"{Explorer}\SessionInfo\{session}\VirtualDesktops")
            ?.GetValue("CurrentVirtualDesktop") as byte[]
            ?? Registry.CurrentUser.OpenSubKey($@"{Explorer}\VirtualDesktops")?.GetValue("CurrentVirtualDesktop") as byte[];
        // Without a second desktop, Windows writes no list.
        if (ids.Count == 0)
        {
            return ([Guid.Empty], 1);
        }
        var index = current is { Length: 16 } ? ids.IndexOf(new Guid(current)) : -1;
        return (ids, index + 1 > 0 ? index + 1 : 1);
    }

    /// The application of a window, as a person names it: the program's
    /// description (Google Chrome), else its process name, and the
    /// identifier mapping.json uses (chrome).
    public static string AppName(nint window)
    {
        var (id, name) = Process(window);
        return name == id ? id : $"{name} ({id})";
    }

    static (string Id, string Name) Process(nint window)
    {
        Native.GetWindowThreadProcessId(window, out var pid);
        try
        {
            using var process = System.Diagnostics.Process.GetProcessById((int)pid);
            var id = process.ProcessName;
            // Store apps run in a frame of this host: the window's title
            // names the app (Settings, Media Player).
            if (id == "ApplicationFrameHost")
            {
                return (id, Native.WindowTitle(window));
            }
            try
            {
                var description = process.MainModule?.FileVersionInfo.FileDescription;
                return (id, string.IsNullOrWhiteSpace(description) ? id : description.Trim());
            }
            catch (Exception e) when (e is System.ComponentModel.Win32Exception or InvalidOperationException)
            {
                // A program that runs as administrator hides its file.
                return (id, id);
            }
        }
        catch (ArgumentException)
        {
            return ("?", "?");
        }
    }

    /// The windows a person would call windows: visible, with a title, not
    /// owned by another, not tool palettes, on any desktop.
    static List<Window> AllWindows()
    {
        var (ids, current) = DesktopList();
        var own = Environment.ProcessId;
        var handles = new List<nint>();
        Native.EnumWindows((h, _) =>
        {
            handles.Add(h);
            return true;
        }, 0);
        var result = new List<Window>();
        foreach (var h in handles)
        {
            if (!Native.IsWindowVisible(h) || Native.GetWindow(h, Native.GW_OWNER) != 0)
            {
                continue;
            }
            if ((Native.GetWindowLongPtr(h, Native.GWL_EXSTYLE) & Native.WS_EX_TOOLWINDOW) != 0)
            {
                continue;
            }
            // A window cloaked for another reason than another desktop is
            // not shown at all (a suspended app's frame, for example).
            var cloaked = Native.Cloaked(h);
            if (cloaked != 0 && cloaked != Native.DWM_CLOAKED_SHELL)
            {
                continue;
            }
            var title = Native.WindowTitle(h);
            var cls = Native.ClassName(h);
            // CoreWindow: the inside of a Store app, whose frame is listed
            // already, or a system window such as the text input panel.
            if (title.Length == 0 || cls is "Progman" or "WorkerW" or "Shell_TrayWnd" or "Windows.UI.Core.CoreWindow")
            {
                continue;
            }
            Native.GetWindowThreadProcessId(h, out var pid);
            if (pid == own)
            {
                continue;
            }
            var minimized = Native.IsIconic(h);
            Native.GetWindowRect(h, out var r);
            if (!minimized && (r.Right - r.Left < 50 || r.Bottom - r.Top < 50))
            {
                continue;
            }
            int? desktop = null;
            if (Manager.Value?.GetWindowDesktopId(h, out var id) == 0)
            {
                var index = ids.IndexOf(id);
                desktop = index >= 0 ? index + 1 : ids.Count == 1 ? 1 : null;
            }
            // A window shown on every desktop has an id of no desktop.
            if (desktop is null && Manager.Value?.IsWindowOnCurrentVirtualDesktop(h, out var here) == 0 && here != 0)
            {
                desktop = current;
            }
            var bounds = Screen.FromHandle(h).Bounds;
            result.Add(new Window(h, Process(h).Name, title, desktop, Computer.ScreenNumber(bounds), minimized));
        }
        return [.. result.OrderBy(w => w.Desktop ?? 99).ThenBy(w => w.Screen).ThenBy(w => w.App)];
    }

    /// One line for the socket: the desktops and monitors, then the
    /// windows, joined with " | ".
    public static string List()
    {
        var (ids, current) = DesktopList();
        var lines = new List<string>
        {
            $"Desktops: {ids.Count}, current: {current}. Screens: {Screen.AllScreens.Length}, numbered in columns from the left, each column from the top",
        };
        var numbered = new Dictionary<int, Window>();
        foreach (var window in AllWindows())
        {
            var n = numbered.Count + 1;
            numbered[n] = window;
            var place = window.Desktop is int d ? $"desktop {d}" : "desktop unknown";
            place += $", screen {window.Screen}";
            if (window.Minimized)
            {
                place += ", minimized";
            }
            var title = window.Title.Length > 100 ? window.Title[..100] : window.Title;
            lines.Add($"[{n}] {window.App}: \"{title}\" ({place})");
        }
        lock (Gate)
        {
            listed = numbered;
        }
        return string.Join(" | ", lines);
    }

    /// Goes to a desktop: a number, "left" or "right".
    public static string Go(string target)
    {
        var (ids, current) = DesktopList();
        int wanted;
        switch (target)
        {
            case "left": wanted = current - 1; break;
            case "right": wanted = current + 1; break;
            default:
                if (!int.TryParse(target, out wanted))
                {
                    return $"error: bad desktop {target}";
                }
                break;
        }
        if (wanted < 1 || wanted > ids.Count)
        {
            return $"error: no desktop {wanted} (there are {ids.Count})";
        }
        return Step(current, wanted);
    }

    static string Step(int from, int to)
    {
        if (from == to)
        {
            return "ok";
        }
        var combo = KeyCombo.Parse(to > from ? "ctrl+win+Right" : "ctrl+win+Left")!;
        for (var i = 0; i < Math.Abs(to - from); i++)
        {
            Keystrokes.Press(combo);
            Thread.Sleep(400); // the slide animation
        }
        // The keys may do nothing: say so, instead of letting the model
        // report a change that did not happen.
        for (var i = 0; i < 5; i++)
        {
            if (DesktopList().Current == to)
            {
                return "ok";
            }
            Thread.Sleep(200);
        }
        return $"error: still on desktop {DesktopList().Current}, not {to}";
    }

    /// Brings window `number` from the last list to the front: goes to its
    /// desktop, then raises it.
    public static string Focus(int number)
    {
        Window? window;
        lock (Gate)
        {
            window = listed.GetValueOrDefault(number);
        }
        if (window is null)
        {
            return $"error: no window {number}; ask for windows first";
        }
        return Raise(window);
    }

    static string Raise(Window window)
    {
        if (window.Desktop is int desktop)
        {
            var moved = Step(DesktopList().Current, desktop);
            if (moved != "ok")
            {
                return moved;
            }
        }
        return BringToFront(window.Handle);
    }

    /// Raises a window and gives it the keyboard. Windows lets only the
    /// program in front choose the next one, so this app joins the input
    /// of the window in front for a moment.
    public static string BringToFront(nint window)
    {
        if (Native.IsIconic(window))
        {
            Native.ShowWindow(window, Native.SW_RESTORE);
        }
        var front = Native.GetForegroundWindow();
        var frontThread = Native.GetWindowThreadProcessId(front, out _);
        var own = Native.GetCurrentThreadId();
        var attached = frontThread != own && Native.AttachThreadInput(own, frontThread, true);
        Native.BringWindowToTop(window);
        Native.SetForegroundWindow(window);
        if (attached)
        {
            Native.AttachThreadInput(own, frontThread, false);
        }
        Thread.Sleep(100);
        return Native.GetForegroundWindow() == window
            ? "ok"
            : "ok: the window is raised, but Windows did not give it the keyboard; click it";
    }

    /// The running applications with windows; "*" marks the one in front.
    /// One line for the socket: joined with " | ".
    public static string Apps()
    {
        var front = Native.GetForegroundWindow();
        var frontApp = front != 0 ? Process(front).Name : "";
        var names = AllWindows().Select(w => w.App).Distinct().OrderBy(n => n);
        return string.Join(" | ", names.Select(n => (n == frontApp ? "* " : "") + n));
    }

    /// Brings an application to the front by name (its description or its
    /// process name), or opens it from the Start menu.
    public static string Activate(string name)
    {
        var wanted = name.Trim().ToLowerInvariant();
        var windows = AllWindows();
        var match = windows.FirstOrDefault(w => w.App.ToLowerInvariant() == wanted || ProcessId(w) == wanted)
            ?? windows.FirstOrDefault(w => w.App.ToLowerInvariant().Contains(wanted));
        if (match is not null)
        {
            return Raise(match);
        }
        if (StartMenuShortcut(wanted) is string shortcut)
        {
            return Start(shortcut);
        }
        // Programs that Windows finds by name: notepad, chrome.
        return Start(name);
    }

    static string ProcessId(Window w) => Process(w.Handle).Id.ToLowerInvariant();

    static string Start(string target)
    {
        try
        {
            System.Diagnostics.Process.Start(new ProcessStartInfo(target) { UseShellExecute = true })?.Dispose();
            return "ok";
        }
        catch (Exception e) when (e is System.ComponentModel.Win32Exception or FileNotFoundException)
        {
            return $"error: no application named {target}";
        }
    }

    /// A Start menu shortcut whose name is `wanted`, or else contains it.
    static string? StartMenuShortcut(string wanted)
    {
        var folders = new[]
        {
            Environment.GetFolderPath(Environment.SpecialFolder.StartMenu),
            Environment.GetFolderPath(Environment.SpecialFolder.CommonStartMenu),
        };
        var shortcuts = folders.Where(Directory.Exists)
            .SelectMany(f => Directory.EnumerateFiles(f, "*.lnk", SearchOption.AllDirectories))
            .Select(p => (Path: p, Name: Path.GetFileNameWithoutExtension(p).ToLowerInvariant()))
            .ToList();
        return shortcuts.FirstOrDefault(s => s.Name == wanted).Path
            ?? shortcuts.Where(s => s.Name.Contains(wanted)).OrderBy(s => s.Name.Length).FirstOrDefault().Path;
    }
}
