using System.Runtime.InteropServices;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

namespace Kuterlapa;

/// The large chat view: the conversation of the current session, drawn by
/// the web page in view/ (next to this app) with Markdown, formulas and
/// highlighted code, the same page as on macOS.
///
/// Like the overlay, it never takes the keyboard focus: the core drives it
/// with the controller (scrolling, other conversations), so the program
/// below keeps the focus and nothing has to be given back when it closes.
/// Unlike the overlay it is not see-through: WebView2 does not draw in the
/// layered windows that let clicks through.
sealed class ChatView : Form
{
    readonly WebView2 web = new() { Dock = DockStyle.Fill };
    bool loaded;
    string? pending;

    public ChatView()
    {
        FormBorderStyle = FormBorderStyle.None;
        ShowInTaskbar = false;
        StartPosition = FormStartPosition.Manual;
        // The page's own background, so that nothing flashes white while it
        // loads.
        BackColor = Color.FromArgb(24, 24, 27);
        web.DefaultBackgroundColor = BackColor;
        Controls.Add(web);
    }

    protected override bool ShowWithoutActivation => true;

    protected override CreateParams CreateParams
    {
        get
        {
            var p = base.CreateParams;
            p.ExStyle |= Native.WS_EX_NOACTIVATE | Native.WS_EX_TOOLWINDOW | Native.WS_EX_TOPMOST;
            return p;
        }
    }

    public bool IsShown { get; private set; }

    /// Creates the window and starts loading the page, so that the first
    /// request finds it ready.
    public async void Prepare()
    {
        _ = Handle;
        try
        {
            // WebView2 keeps its profile in a folder; by default next to the
            // program, which may not be writable.
            var folder = Path.Combine(Paths.State, "webview2");
            var environment = await CoreWebView2Environment.CreateAsync(null, folder);
            await web.EnsureCoreWebView2Async(environment);
            web.CoreWebView2.Settings.AreDevToolsEnabled = false;
            web.CoreWebView2.Settings.AreDefaultContextMenusEnabled = false;
            web.CoreWebView2.Settings.IsZoomControlEnabled = false;
            web.CoreWebView2.NavigationCompleted += (_, e) =>
            {
                if (!e.IsSuccess)
                {
                    Log.Write($"chat view: the page did not load: {e.WebErrorStatus}");
                }
                loaded = true;
                if (pending is string state)
                {
                    pending = null;
                    Render(state);
                }
            };
            var page = Path.Combine(AppContext.BaseDirectory, "view", "index.html");
            if (!File.Exists(page))
            {
                Log.Write($"chat view: {page} is missing");
                return;
            }
            web.CoreWebView2.Navigate(new Uri(page).AbsoluteUri);
        }
        catch (Exception e) when (e is WebView2RuntimeNotFoundException or COMException or InvalidOperationException)
        {
            Log.Write($"chat view: WebView2 did not start: {e.Message}");
        }
    }

    /// Shows the view with this state (JSON from the core), or hides it
    /// ({"visible": false}).
    public void Update(string json, bool visible)
    {
        if (!visible)
        {
            Hide();
            IsShown = false;
            return;
        }
        // The whole monitor the user looks at: the view is for reading from
        // a distance.
        var front = Native.GetForegroundWindow();
        var bounds = (front != 0 && front != Handle ? Screen.FromHandle(front) : Screen.PrimaryScreen!).Bounds;
        Bounds = bounds;
        // Through WinForms, so that it shows the WebView2 control too;
        // ShowWithoutActivation keeps the focus where it is.
        if (!Visible)
        {
            Show();
        }
        Native.SetWindowPos(Handle, Native.HWND_TOPMOST, bounds.X, bounds.Y, bounds.Width, bounds.Height,
            Native.SWP_NOACTIVATE | Native.SWP_SHOWWINDOW);
        IsShown = true;
        if (loaded)
        {
            Render(json);
        }
        else
        {
            pending = json;
        }
    }

    /// "page-up", "page-down", "top", "bottom" or pixels (positive: down).
    public void ScrollBy(string how)
    {
        if (!loaded || !IsShown)
        {
            return;
        }
        var argument = double.TryParse(how, System.Globalization.NumberStyles.Float,
            System.Globalization.CultureInfo.InvariantCulture, out var pixels)
            ? pixels.ToString(System.Globalization.CultureInfo.InvariantCulture)
            : System.Text.Json.JsonSerializer.Serialize(how);
        _ = web.ExecuteScriptAsync($"window.kuterlapa.scroll({argument})");
    }

    /// The model's work while it answers (JSON from the core, or null).
    public void Work(string json)
    {
        if (loaded && IsShown)
        {
            _ = web.ExecuteScriptAsync($"window.kuterlapa.work({json})");
        }
    }

    async void Render(string json)
    {
        try
        {
            await web.ExecuteScriptAsync($"window.kuterlapa.render({json})");
        }
        catch (Exception e) when (e is InvalidOperationException or COMException)
        {
            Log.Write($"chat view: {e.Message}");
        }
    }
}
