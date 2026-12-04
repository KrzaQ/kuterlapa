using System.Collections.Concurrent;
using System.Drawing.Drawing2D;

namespace Kuterlapa;

/// The Windows shell of Kuterlapa. It does only what needs the system: it
/// reads controller buttons, types text and presses keys, and shows the
/// overlay. The core (Rust, shared by all systems) decides what each
/// button does.
sealed class KuterlapaApp : ApplicationContext
{
    readonly CoreProcess core = new();
    readonly Gamepad gamepad;
    readonly OverlayPanel overlay = new();
    readonly ChatView chatView = new();
    readonly Toast toast;
    readonly NotifyIcon tray;

    /// Buttons go to the core in order, from one thread: the core may type
    /// or press keys in answer, through this app's socket, so the gamepad
    /// must not wait for it.
    readonly BlockingCollection<string> toCore = [];

    public KuterlapaApp()
    {
        Log.Write("Kuterlapa started");
        toast = new Toast(overlay);
        overlay.Prepare();
        toast.Prepare();
        chatView.Prepare();
        gamepad = new Gamepad((name, pressed) => toCore.Add($"{(pressed ? "press" : "release")} {name}"));
        Action<Action> onUi = action => overlay.BeginInvoke(action);
        var sticks = new Sticks(gamepad, chatView, onUi);
        var commands = new ShellCommands(overlay, toast, chatView, sticks, onUi, ExitThread);
        LocalSocket.Serve(Paths.ShellSocket, commands.Handle);
        new Thread(SendButtons) { IsBackground = true, Name = "buttons" }.Start();
        core.Start();
        gamepad.Start();
        tray = new NotifyIcon { Icon = MakeIcon(), Text = "Kuterlapa", Visible = true, ContextMenuStrip = new ContextMenuStrip() };
        tray.ContextMenuStrip.Opening += (_, _) => FillMenu(tray.ContextMenuStrip);
        FillMenu(tray.ContextMenuStrip);
    }

    void SendButtons()
    {
        foreach (var request in toCore.GetConsumingEnumerable())
        {
            var answer = LocalSocket.Request(Paths.CoreSocket, request) ?? "no answer from core";
            if (answer != "ok")
            {
                Log.Write($"{request}: {answer}");
            }
        }
    }

    void FillMenu(ContextMenuStrip menu)
    {
        menu.Items.Clear();
        var pads = gamepad.ConnectedNames;
        var tr = Language.Tr;
        string[] lines =
        [
            tr("Rdzeń: ", "Core: ") + (core.IsRunning ? tr("działa", "running") : tr("nie działa", "not running")),
            tr("Pad: ", "Controller: ") + (pads.Length == 0 ? tr("brak", "none") : string.Join(", ", pads)),
        ];
        foreach (var line in lines)
        {
            menu.Items.Add(new ToolStripMenuItem(line) { Enabled = false });
        }
        menu.Items.Add(new ToolStripSeparator());
        menu.Items.Add(tr("Pokaż log", "Show log"), null, (_, _) => OpenLog());
        menu.Items.Add(tr("Zakończ", "Quit"), null, (_, _) => ExitThread());
    }

    static void OpenLog()
    {
        try
        {
            System.Diagnostics.Process.Start(new System.Diagnostics.ProcessStartInfo(Paths.LogFile) { UseShellExecute = true });
        }
        catch (Exception e)
        {
            Log.Write($"cannot open the log: {e.Message}");
        }
    }

    protected override void ExitThreadCore()
    {
        Log.Write("Kuterlapa quits");
        tray.Visible = false;
        core.Stop();
        base.ExitThreadCore();
    }

    /// An orange circle with a K: the app has no icon file yet.
    static Icon MakeIcon()
    {
        using var bitmap = new Bitmap(32, 32);
        using (var g = Graphics.FromImage(bitmap))
        {
            g.SmoothingMode = SmoothingMode.AntiAlias;
            g.TextRenderingHint = System.Drawing.Text.TextRenderingHint.AntiAliasGridFit;
            using var brush = new SolidBrush(Color.FromArgb(255, 149, 0));
            g.FillEllipse(brush, 1, 1, 30, 30);
            using var font = new Font("Segoe UI", 15, FontStyle.Bold, GraphicsUnit.Pixel);
            var format = new StringFormat { Alignment = StringAlignment.Center, LineAlignment = StringAlignment.Center };
            g.DrawString("K", font, Brushes.White, new RectangleF(0, 0, 32, 32), format);
        }
        return Icon.FromHandle(bitmap.GetHicon());
    }
}
