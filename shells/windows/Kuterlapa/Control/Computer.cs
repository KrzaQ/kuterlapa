using System.Drawing.Drawing2D;
using System.Drawing.Imaging;

namespace Kuterlapa;

/// Lets the model see and use the computer: screenshots, clicks and
/// scrolls. The core's MCP server calls these through the shell socket
/// (requests "screen", "click", "scroll"; UiTree.cs has "ui" and the
/// element actions, Desktops.cs the windows).
///
/// The model sees one screen: the monitor with the window in front, in
/// pixels times `Scale`, so that it is at most `ModelWidth` wide, with the
/// origin in its top left corner. A computer may have several monitors; a
/// picture of all of them at that width would be unreadable. Each
/// "screen" and "ui" request picks the monitor again, and clicks use the
/// monitor of the last one, so that they land where the model looked.
static class Computer
{
    const int ModelWidth = 1024;

    static readonly object Gate = new();
    static Rectangle screen = Rectangle.Empty;

    /// The monitor the model sees now, in screen pixels.
    public static Rectangle ModelScreen
    {
        get
        {
            lock (Gate)
            {
                return screen.IsEmpty ? FrontScreen() : screen;
            }
        }
    }

    public static double Scale => Math.Min(1.0, (double)ModelWidth / ModelScreen.Width);

    /// Picks the monitor with the window in front, for the next requests.
    public static Rectangle PickScreen()
    {
        lock (Gate)
        {
            screen = FrontScreen();
            return screen;
        }
    }

    static Rectangle FrontScreen()
    {
        var front = Native.GetForegroundWindow();
        return (front != 0 ? Screen.FromHandle(front) : Screen.PrimaryScreen!).Bounds;
    }

    /// The monitors as the user sees them on the desk: in columns from left
    /// to right, each column from top to bottom; monitor n is the n-th,
    /// from 1. Monitors stacked one above another are seldom aligned to
    /// the pixel, so a column takes every monitor whose middle is within
    /// half a monitor's width of the column's first.
    static List<Rectangle> Ordered()
    {
        var byMiddle = Screen.AllScreens.Select(s => s.Bounds).OrderBy(b => b.X + b.Width / 2).ToList();
        var columns = new List<List<Rectangle>>();
        foreach (var b in byMiddle)
        {
            var first = columns.Count > 0 ? columns[^1][0] : Rectangle.Empty;
            if (columns.Count > 0 && Math.Abs((b.X + b.Width / 2) - (first.X + first.Width / 2)) < first.Width / 2)
            {
                columns[^1].Add(b);
            }
            else
            {
                columns.Add([b]);
            }
        }
        return [.. columns.SelectMany(c => c.OrderBy(b => b.Y))];
    }

    public static int ScreenNumber(Rectangle bounds) => Ordered().IndexOf(bounds) + 1;

    /// From the model's coordinates to screen pixels.
    public static Point ToScreen(double x, double y)
    {
        var s = ModelScreen;
        var k = Scale;
        return new Point(s.X + (int)Math.Round(x / k), s.Y + (int)Math.Round(y / k));
    }

    /// From screen pixels to the model's coordinates.
    public static (int X, int Y) ToModel(double x, double y)
    {
        var s = ModelScreen;
        var k = Scale;
        return ((int)Math.Round((x - s.X) * k), (int)Math.Round((y - s.Y) * k));
    }

    public static string Folder
    {
        get
        {
            var dir = Path.Combine(Paths.State, "computer");
            Directory.CreateDirectory(dir);
            return dir;
        }
    }

    /// Captures a monitor in the model's coordinates, as JPEG: the one with
    /// the window in front, or monitor `number`, which clicks then use.
    /// Answers "<path> <width> <height>".
    public static string Screenshot(int? number = null)
    {
        Rectangle bounds;
        if (number is int n)
        {
            var all = Ordered();
            if (n < 1 || n > all.Count)
            {
                return $"error: no screen {n}; there are {all.Count}";
            }
            lock (Gate)
            {
                screen = all[n - 1];
            }
            bounds = all[n - 1];
        }
        else
        {
            bounds = PickScreen();
        }
        var k = Scale;
        var width = (int)(bounds.Width * k);
        var height = (int)(bounds.Height * k);
        using var raw = new Bitmap(bounds.Width, bounds.Height);
        using (var g = Graphics.FromImage(raw))
        {
            g.CopyFromScreen(bounds.Location, Point.Empty, bounds.Size);
        }
        using var scaled = new Bitmap(width, height);
        using (var g = Graphics.FromImage(scaled))
        {
            g.InterpolationMode = InterpolationMode.HighQualityBicubic;
            g.DrawImage(raw, 0, 0, width, height);
        }
        var path = Path.Combine(Folder, "screen.jpg");
        var jpeg = ImageCodecInfo.GetImageEncoders().First(c => c.FormatID == ImageFormat.Jpeg.Guid);
        using var quality = new EncoderParameters(1);
        quality.Param[0] = new EncoderParameter(Encoder.Quality, 80L);
        scaled.Save(path, jpeg, quality);
        return $"{path} {width} {height}";
    }

    /// Clicks at a point in screen pixels: "click", "double-click" or
    /// "right-click".
    public static string Click(Point at, string how)
    {
        Native.SetCursorPos(at.X, at.Y);
        Thread.Sleep(30);
        switch (how)
        {
            case "click": Mouse.Click(); break;
            case "double-click": Mouse.Click(count: 2); break;
            case "right-click": Mouse.Click(right: true); break;
            default: return $"error: unknown click {how}";
        }
        return "ok";
    }

    /// Scrolls at a point by about `dx`, `dy` pixels; positive dy shows
    /// what is above. Windows scrolls in wheel steps of 120, about three
    /// lines or 100 pixels in most programs.
    public static string Scroll(Point at, int dx, int dy)
    {
        Native.SetCursorPos(at.X, at.Y);
        Thread.Sleep(30);
        var sign = Mouse.WheelReversed ? -1 : 1;
        // The core's dx is positive to show what is on the left; Windows'
        // horizontal wheel is positive to the right.
        Mouse.Scroll(-sign * dx * 120 / 100, sign * dy * 120 / 100);
        return "ok";
    }
}
