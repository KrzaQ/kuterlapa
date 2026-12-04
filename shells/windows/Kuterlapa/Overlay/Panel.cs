using System.Drawing.Drawing2D;
using System.Runtime.InteropServices;

namespace Kuterlapa;

/// A window for the overlay and the toast: always on top, never takes the
/// keyboard focus (keys from the controller still reach the program under
/// it), and lets mouse clicks pass through. It draws itself.
abstract class Panel : Form
{
    protected Panel()
    {
        FormBorderStyle = FormBorderStyle.None;
        ShowInTaskbar = false;
        StartPosition = FormStartPosition.Manual;
        BackColor = Color.FromArgb(30, 30, 32);
        Opacity = 0.95;
        SetStyle(ControlStyles.OptimizedDoubleBuffer | ControlStyles.AllPaintingInWmPaint | ControlStyles.UserPaint, true);
    }

    protected override bool ShowWithoutActivation => true;

    protected override CreateParams CreateParams
    {
        get
        {
            var p = base.CreateParams;
            // Topmost here, not through the TopMost property: setting that
            // property may activate the window.
            p.ExStyle |= Native.WS_EX_NOACTIVATE | Native.WS_EX_TOOLWINDOW | Native.WS_EX_TOPMOST
                | Native.WS_EX_TRANSPARENT | Native.WS_EX_LAYERED;
            return p;
        }
    }

    /// The size of things on this screen: 1 at 96 DPI.
    protected float Dpi => DeviceDpi / 96f;

    /// Shows the window at `bounds` without taking the focus.
    protected void ShowAt(Rectangle bounds, int radius)
    {
        Bounds = bounds;
        using (var path = Rounded(new Rectangle(Point.Empty, bounds.Size), radius))
        {
            Region = new Region(path);
        }
        Native.SetWindowPos(Handle, Native.HWND_TOPMOST, bounds.X, bounds.Y, bounds.Width, bounds.Height,
            Native.SWP_NOACTIVATE | Native.SWP_SHOWWINDOW);
        Invalidate();
    }

    protected void HidePanel() => Native.ShowWindow(Handle, Native.SW_HIDE);

    /// The work area of the screen the user looks at: the one with the
    /// window in front.
    protected static Rectangle WorkArea()
    {
        var front = Native.GetForegroundWindow();
        var screen = front != 0 ? Screen.FromHandle(front) : Screen.PrimaryScreen!;
        return screen.WorkingArea;
    }

    protected static GraphicsPath Rounded(Rectangle r, int radius)
    {
        var path = new GraphicsPath();
        var d = Math.Max(1, radius * 2);
        path.AddArc(r.X, r.Y, d, d, 180, 90);
        path.AddArc(r.Right - d, r.Y, d, d, 270, 90);
        path.AddArc(r.Right - d, r.Bottom - d, d, d, 0, 90);
        path.AddArc(r.X, r.Bottom - d, d, d, 90, 90);
        path.CloseFigure();
        return path;
    }

    /// The window exists from the start, so that a request from another
    /// thread can use it at once.
    public void Prepare() => _ = Handle;
}
