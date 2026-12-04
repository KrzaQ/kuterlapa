using System.Diagnostics;
using System.Text.Json;

namespace Kuterlapa;

/// Turns analog stick positions into pointer movement and scrolling, 60
/// times a second. The core says which stick does what (the "sticks"
/// request); the movement itself stays here, because a round trip to the
/// core for every frame would lag.
///
/// Roles: "mouse" moves the pointer, "scroll" scrolls (stick up shows what
/// is above), "scroll-inverted" scrolls the other way, anything else does
/// nothing. Speed grows with the square of the tilt, so a small tilt gives
/// fine control and a full tilt moves fast.
sealed class Sticks(Gamepad gamepad, ChatView chatView, Action<Action> onUi)
{
    volatile string left = "", right = "";
    Thread? thread;
    double scrollRestX, scrollRestY;
    DateTime reported = DateTime.MinValue;

    const double DeadZone = 0.15;
    const double PointerSpeed = 1400; // pixels per second at full tilt
    /// Wheel units per second at full tilt: 120 is one notch, three lines
    /// in most programs.
    const double ScrollSpeed = 1500;
    /// Pixels per second at full tilt in the chat view, as on macOS.
    const double ChatScrollSpeed = 1200;

    /// Roles from the core: {"leftstick": "scroll", "rightstick": "mouse"}.
    public void Configure(string json)
    {
        using var roles = JsonDocument.Parse(json);
        left = Role(roles.RootElement, "leftstick");
        right = Role(roles.RootElement, "rightstick");
        Mouse.WheelReversed = left == "scroll-inverted" || right == "scroll-inverted";
        Log.Write($"sticks: left={(left == "" ? "-" : left)} right={(right == "" ? "-" : right)}");
        if (thread is null && !(left == "" && right == ""))
        {
            thread = new Thread(Run) { IsBackground = true, Name = "sticks" };
            thread.Start();
        }
    }

    static string Role(JsonElement roles, string name) =>
        roles.TryGetProperty(name, out var value) && value.ValueKind == JsonValueKind.String ? value.GetString()! : "";

    void Run()
    {
        var clock = Stopwatch.StartNew();
        var last = clock.Elapsed;
        while (true)
        {
            Thread.Sleep(16);
            var now = clock.Elapsed;
            // The real time since the last frame: Windows' timer often
            // sleeps longer than asked.
            var frame = Math.Min((now - last).TotalSeconds, 0.1);
            last = now;
            Apply(left, gamepad.LeftStick, frame);
            Apply(right, gamepad.RightStick, frame);
        }
    }

    void Apply(string role, (double X, double Y) stick, double frame)
    {
        var (x, y) = (Shape(stick.X), Shape(stick.Y));
        if (x == 0 && y == 0)
        {
            return;
        }
        // The core locks an idle controller; moving a stick is use too.
        if (role != "" && DateTime.UtcNow - reported > TimeSpan.FromSeconds(10))
        {
            reported = DateTime.UtcNow;
            ThreadPool.QueueUserWorkItem(_ => LocalSocket.Request(Paths.CoreSocket, "active"));
        }
        switch (role)
        {
            case "mouse":
                // Stick up is +y; screen coordinates grow downwards.
                Mouse.MoveBy(x * PointerSpeed * frame, -y * PointerSpeed * frame);
                break;
            case "scroll" or "scroll-inverted" when chatView.IsShown:
            {
                // While the chat view is open, the scroll stick scrolls it,
                // wherever the pointer is. Stick up shows what is above.
                var pixels = -y * ChatScrollSpeed * frame;
                if (Math.Abs(pixels) >= 1)
                {
                    var how = pixels.ToString(System.Globalization.CultureInfo.InvariantCulture);
                    onUi(() => chatView.ScrollBy(how));
                }
                break;
            }
            case "scroll":
            case "scroll-inverted":
                var sign = role == "scroll" ? 1 : -1;
                scrollRestX += sign * x * ScrollSpeed * frame;
                scrollRestY += sign * y * ScrollSpeed * frame;
                var dx = (int)scrollRestX;
                var dy = (int)scrollRestY;
                scrollRestX -= dx;
                scrollRestY -= dy;
                // Stick up scrolls up, stick right shows what is further
                // right: the signs of Windows' wheel.
                Mouse.Scroll(dx, dy);
                break;
        }
    }

    /// Dead zone, then a square curve, keeping the sign.
    static double Shape(double value)
    {
        var magnitude = Math.Abs(value);
        if (magnitude <= DeadZone)
        {
            return 0;
        }
        var t = (magnitude - DeadZone) / (1 - DeadZone);
        return Math.Sign(value) * t * t;
    }
}
