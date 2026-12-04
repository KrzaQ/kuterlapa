using System.Diagnostics;
using System.Text.Json;

namespace Kuterlapa;

/// Requests on this app's socket (~/.local/state/kuterlapa/shell.sock).
/// The core sends them; docs/protocol.md describes them.
///
/// Done here: status, frontmost, window, type, key, erase, mouse, sticks,
/// overlay, overlay-scale, toast, and the models' computer tools (screen,
/// ui, press, focus-element, fill, click, click-points, scroll, apps,
/// activate, windows, focus, desktop), and the chat view (view,
/// view-scroll, view-work). panel-windows, which only the macOS
/// screenshot script uses, answers with an error.
///
/// The identifier of an application is its process name without ".exe"
/// (chrome, WindowsTerminal): Windows has no bundle ids.
///
/// "quit" ends this app, as its menu's Quit does; Windows has no other
/// way to ask a tray app to quit.
///
/// The answer is "ok", a status line, or "error: ...".
sealed class ShellCommands(OverlayPanel overlay, Toast toast, ChatView chatView, Sticks sticks, Action<Action> onUi,
    Action quit)
{
    public string Handle(string line)
    {
        var space = line.IndexOf(' ');
        var verb = space < 0 ? line : line[..space];
        var argument = space < 0 ? "" : line[(space + 1)..];
        switch (verb)
        {
            case "quit":
                // For make stop and make install: the app stops the core and
                // the providers on its way out.
                onUi(quit);
                return "ok";
            case "status":
                // Windows asks for no permission to send input.
                return "accessibility=true";
            case "frontmost":
                return Front().Id;
            case "window":
                var (id, name, title) = Front();
                return string.Join('\t', new[] { id, name, title }.Select(s => s.Replace('\t', ' ').Replace('\n', ' ')));
            case "type":
                Keystrokes.Type(argument);
                return "ok";
            case "key":
                if (KeyCombo.Parse(argument) is not KeyCombo combo)
                {
                    return $"error: bad key {argument}";
                }
                Keystrokes.Press(combo);
                return "ok";
            case "erase":
                if (!int.TryParse(argument, out var count) || count < 0)
                {
                    return $"error: bad count {argument}";
                }
                Keystrokes.Erase(count);
                return "ok";
            case "mouse":
                switch (argument)
                {
                    case "click": Mouse.Click(); break;
                    case "double-click": Mouse.Click(count: 2); break;
                    case "right-click": Mouse.Click(right: true); break;
                    default: return $"error: unknown mouse action {argument}";
                }
                return "ok";
            case "sticks":
                sticks.Configure(argument);
                return "ok";
            case "overlay":
                var state = JsonDocument.Parse(argument).RootElement.Clone();
                onUi(() => overlay.Update(state));
                return "ok";
            case "overlay-scale":
                if (!float.TryParse(argument, System.Globalization.CultureInfo.InvariantCulture, out var scale))
                {
                    return $"error: bad scale {argument}";
                }
                onUi(() => overlay.SetScale(scale));
                return "ok";
            case "toast":
                var notice = JsonDocument.Parse(argument).RootElement;
                var text = notice.TryGetProperty("text", out var t) ? t.GetString() ?? "" : "";
                var seconds = notice.TryGetProperty("seconds", out var s) && s.ValueKind == JsonValueKind.Number ? s.GetDouble() : 2;
                onUi(() => toast.Show(text, seconds));
                return "ok";
            case "screen":
                if (argument.Length == 0)
                {
                    return Computer.Screenshot();
                }
                return int.TryParse(argument, out var monitor) ? Computer.Screenshot(monitor) : $"error: bad screen {argument}";
            case "ui":
                return UiTree.List();
            case "press":
                return int.TryParse(argument, out var pressed) ? UiTree.Press(pressed) : $"error: bad element {argument}";
            case "focus-element":
                return int.TryParse(argument, out var focused) ? UiTree.Focus(focused) : $"error: bad element {argument}";
            case "fill":
            {
                var parts = argument.Split(' ', 2);
                return int.TryParse(parts[0], out var field)
                    ? UiTree.Fill(field, parts.Length > 1 ? parts[1] : "")
                    : "error: usage: fill <n> <text>";
            }
            case "click":
            {
                var words = argument.Split(' ', StringSplitOptions.RemoveEmptyEntries);
                if (words.Length < 2 || !Number(words[0], out var x) || !Number(words[1], out var y))
                {
                    return "error: usage: click <x> <y> [click|double-click|right-click]";
                }
                return Computer.Click(Computer.ToScreen(x, y), words.Length > 2 ? words[2] : "click");
            }
            case "click-points":
            {
                // Screen pixels, for tool scripts that know where an element is.
                var words = argument.Split(' ', StringSplitOptions.RemoveEmptyEntries);
                if (words.Length != 2 || !Number(words[0], out var x) || !Number(words[1], out var y))
                {
                    return "error: usage: click-points <x> <y>";
                }
                return Computer.Click(new Point((int)x, (int)y), "click");
            }
            case "scroll":
            {
                var n = argument.Split(' ', StringSplitOptions.RemoveEmptyEntries)
                    .Select(w => Number(w, out var v) ? v : double.NaN).ToArray();
                if (n.Length != 4 || n.Any(double.IsNaN))
                {
                    return "error: usage: scroll <x> <y> <dx> <dy>";
                }
                return Computer.Scroll(Computer.ToScreen(n[0], n[1]), (int)n[2], (int)n[3]);
            }
            case "apps":
                return Desktops.Apps();
            case "activate":
                return Desktops.Activate(argument);
            case "windows":
                return Desktops.List();
            case "focus":
                return int.TryParse(argument, out var window) ? Desktops.Focus(window) : $"error: bad window {argument}";
            case "desktop":
                return Desktops.Go(argument);
            case "view":
            {
                using var view = JsonDocument.Parse(argument);
                var visible = view.RootElement.TryGetProperty("visible", out var v) && v.ValueKind == JsonValueKind.True;
                onUi(() => chatView.Update(argument, visible));
                return "ok";
            }
            case "view-scroll":
                onUi(() => chatView.ScrollBy(argument));
                return "ok";
            case "view-work":
                onUi(() => chatView.Work(argument));
                return "ok";
            case "panel-windows":
                return $"error: {verb} is not on Windows yet";
            default:
                return $"error: unknown request {verb}";
        }
    }

    static bool Number(string text, out double value) =>
        double.TryParse(text, System.Globalization.NumberStyles.Float, System.Globalization.CultureInfo.InvariantCulture, out value);

    /// The application in front: its identifier, its name and the title of
    /// its window.
    static (string Id, string Name, string Title) Front()
    {
        var window = Native.GetForegroundWindow();
        if (window == 0)
        {
            return ("", "", "");
        }
        Native.GetWindowThreadProcessId(window, out var pid);
        var title = Native.WindowTitle(window);
        try
        {
            using var process = Process.GetProcessById((int)pid);
            var id = process.ProcessName;
            var name = id;
            try
            {
                var description = process.MainModule?.FileVersionInfo.FileDescription;
                if (!string.IsNullOrWhiteSpace(description))
                {
                    name = description;
                }
            }
            catch (Exception e) when (e is System.ComponentModel.Win32Exception or InvalidOperationException)
            {
                // A program that runs as administrator hides its file.
            }
            return (id, name, title);
        }
        catch (ArgumentException)
        {
            return ("", "", title);
        }
    }
}
