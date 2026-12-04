namespace Kuterlapa;

/// Moves the pointer, scrolls and clicks.
static class Mouse
{
    /// A tool that flips the wheel events it takes for a mouse flips ours
    /// too. The sticks' "scroll-inverted" role says so.
    public static volatile bool WheelReversed;

    /// The part of a pixel that each move leaves over: the sticks move the
    /// pointer by fractions, and whole pixels alone would lose slow moves.
    static double restX, restY;

    public static void MoveBy(double dx, double dy)
    {
        Native.GetCursorPos(out var at);
        restX += dx;
        restY += dy;
        var x = (int)restX;
        var y = (int)restY;
        restX -= x;
        restY -= y;
        if (x == 0 && y == 0)
        {
            return;
        }
        // Keep the pointer on a screen: the union of all displays.
        var bounds = SystemInformation.VirtualScreen;
        var targetX = Math.Clamp(at.X + x, bounds.Left, bounds.Right - 1);
        var targetY = Math.Clamp(at.Y + y, bounds.Top, bounds.Bottom - 1);
        Native.SetCursorPos(targetX, targetY);
    }

    /// Scrolls by wheel units (120 is one notch); positive dy scrolls up,
    /// positive dx scrolls right.
    public static void Scroll(int dx, int dy)
    {
        if (dy != 0)
        {
            Native.Send(Native.MouseEvent(Native.MOUSEEVENTF_WHEEL, dy));
        }
        if (dx != 0)
        {
            Native.Send(Native.MouseEvent(Native.MOUSEEVENTF_HWHEEL, dx));
        }
    }

    /// Clicks like a real mouse: the button stays down for a moment, and
    /// the second click of a double click comes soon, but not at once.
    public static void Click(bool right = false, int count = 1)
    {
        var (down, up) = right
            ? (Native.MOUSEEVENTF_RIGHTDOWN, Native.MOUSEEVENTF_RIGHTUP)
            : (Native.MOUSEEVENTF_LEFTDOWN, Native.MOUSEEVENTF_LEFTUP);
        for (var n = 1; n <= count; n++)
        {
            Native.Send(Native.MouseEvent(down));
            Thread.Sleep(40);
            Native.Send(Native.MouseEvent(up));
            if (n < count)
            {
                Thread.Sleep(60);
            }
        }
    }
}
