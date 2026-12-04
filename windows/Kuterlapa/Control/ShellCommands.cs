using System.Diagnostics;
using System.Text.Json;

namespace Kuterlapa;

/// Requests on this app's socket (~/.local/state/kuterlapa/shell.sock).
/// The core sends them; docs/protocol.md describes them.
///
/// Done here: status, frontmost, window, type, key, erase, mouse, sticks,
/// overlay, overlay-scale, toast. The rest (the chat view and the models'
/// computer tools) answers with an error until it exists on Windows.
///
/// The identifier of an application is its process name without ".exe"
/// (chrome, WindowsTerminal): Windows has no bundle ids.
///
/// The answer is "ok", a status line, or "error: ...".
sealed class ShellCommands(OverlayPanel overlay, Toast toast, Sticks sticks, Action<Action> onUi)
{
    public string Handle(string line)
    {
        var space = line.IndexOf(' ');
        var verb = space < 0 ? line : line[..space];
        var argument = space < 0 ? "" : line[(space + 1)..];
        switch (verb)
        {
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
            case "view":
            case "view-scroll":
            case "view-work":
            case "panel-windows":
            case "screen":
            case "ui":
            case "press":
            case "focus-element":
            case "fill":
            case "click":
            case "click-points":
            case "scroll":
            case "apps":
            case "activate":
            case "windows":
            case "focus":
            case "desktop":
                return $"error: {verb} is not on Windows yet";
            default:
                return $"error: unknown request {verb}";
        }
    }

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
