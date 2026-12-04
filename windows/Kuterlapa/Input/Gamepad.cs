using SDL;
using static SDL.SDL3;

namespace Kuterlapa;

/// Reads game controller buttons and sticks through SDL, also while
/// another program is in front.
///
/// SDL, not Windows' own APIs: XInput knows only Xbox controllers, and a
/// Nintendo Switch Pro Controller (or an 8BitDo in Switch mode) needs a
/// handshake before it reports anything. SDL does that, and its button
/// labels give the names printed on the controller.
///
/// Button names are the macOS shell's: A B X Y L R ZL ZR + - Share, Up Down
/// Left Right for the d-pad, and L3 R3 for pressing the sticks. Each
/// button reports its press and its release; the core turns them into
/// single presses, double presses and holds.
sealed unsafe class Gamepad(Action<string, bool> onButton)
{
    /// The sticks' positions, from -1 to 1 on each axis, up is +y.
    public (double X, double Y) LeftStick { get; private set; }
    public (double X, double Y) RightStick { get; private set; }

    readonly Dictionary<SDL_JoystickID, nint> open = [];
    readonly HashSet<string> down = [];
    volatile string[] names = [];

    public string[] ConnectedNames => names;

    public void Start()
    {
        new Thread(Run) { IsBackground = true, Name = "gamepad" }.Start();
    }

    /// Polls the controllers 250 times a second. Polling, not SDL's events:
    /// they need a window of this app in front.
    void Run()
    {
        SDL_SetHint(SDL_HINT_JOYSTICK_ALLOW_BACKGROUND_EVENTS, "1"u8);
        if (!SDL_Init(SDL_InitFlags.SDL_INIT_GAMEPAD))
        {
            Log.Write($"controller: SDL did not start: {SDL_GetError()}");
            return;
        }
        var lastScan = DateTime.MinValue;
        while (true)
        {
            SDL_UpdateGamepads();
            if (DateTime.UtcNow - lastScan > TimeSpan.FromSeconds(1))
            {
                lastScan = DateTime.UtcNow;
                Scan();
            }
            Read();
            Thread.Sleep(4);
        }
    }

    /// Opens controllers that came, closes those that went.
    void Scan()
    {
        using var ids = SDL_GetGamepads();
        var present = new HashSet<SDL_JoystickID>();
        if (ids is not null)
        {
            for (var i = 0; i < ids.Count; i++)
            {
                present.Add(ids[i]);
            }
        }
        foreach (var id in present.Where(id => !open.ContainsKey(id)))
        {
            var pad = SDL_OpenGamepad(id);
            if (pad is null)
            {
                Log.Write($"controller: cannot open: {SDL_GetError()}");
                continue;
            }
            open[id] = (nint)pad;
            Log.Write($"controller connected: {SDL_GetGamepadName(pad)}");
        }
        foreach (var id in open.Keys.Where(id => !present.Contains(id)).ToList())
        {
            var pad = (SDL_Gamepad*)open[id];
            Log.Write($"controller disconnected: {SDL_GetGamepadName(pad)}");
            SDL_CloseGamepad(pad);
            open.Remove(id);
        }
        names = [.. open.Values.Select(p => SDL_GetGamepadName((SDL_Gamepad*)p) ?? "?")];
    }

    static readonly (SDL_GamepadButton Button, string Name)[] Fixed =
    [
        (SDL_GamepadButton.SDL_GAMEPAD_BUTTON_LEFT_SHOULDER, "L"),
        (SDL_GamepadButton.SDL_GAMEPAD_BUTTON_RIGHT_SHOULDER, "R"),
        (SDL_GamepadButton.SDL_GAMEPAD_BUTTON_BACK, "-"),
        (SDL_GamepadButton.SDL_GAMEPAD_BUTTON_START, "+"),
        // The Switch controllers' Capture button.
        (SDL_GamepadButton.SDL_GAMEPAD_BUTTON_MISC1, "Share"),
        (SDL_GamepadButton.SDL_GAMEPAD_BUTTON_LEFT_STICK, "L3"),
        (SDL_GamepadButton.SDL_GAMEPAD_BUTTON_RIGHT_STICK, "R3"),
        (SDL_GamepadButton.SDL_GAMEPAD_BUTTON_DPAD_UP, "Up"),
        (SDL_GamepadButton.SDL_GAMEPAD_BUTTON_DPAD_DOWN, "Down"),
        (SDL_GamepadButton.SDL_GAMEPAD_BUTTON_DPAD_LEFT, "Left"),
        (SDL_GamepadButton.SDL_GAMEPAD_BUTTON_DPAD_RIGHT, "Right"),
    ];

    /// The four face buttons, by place. SDL names them by place (south,
    /// east…); the label says which letter the controller prints there.
    static readonly (SDL_GamepadButton Button, string Nintendo)[] Face =
    [
        (SDL_GamepadButton.SDL_GAMEPAD_BUTTON_SOUTH, "B"),
        (SDL_GamepadButton.SDL_GAMEPAD_BUTTON_EAST, "A"),
        (SDL_GamepadButton.SDL_GAMEPAD_BUTTON_WEST, "Y"),
        (SDL_GamepadButton.SDL_GAMEPAD_BUTTON_NORTH, "X"),
    ];

    /// A trigger counts as pressed past this, and as released below the
    /// lower value, so that a trigger held half way does not flicker.
    const short TriggerOn = 16000, TriggerOff = 8000;

    void Read()
    {
        var now = new HashSet<string>();
        (double, double)? left = null, right = null;
        foreach (var handle in open.Values)
        {
            var pad = (SDL_Gamepad*)handle;
            foreach (var (button, name) in Fixed)
            {
                if (SDL_GetGamepadButton(pad, button))
                {
                    now.Add(name);
                }
            }
            foreach (var (button, nintendo) in Face)
            {
                if (SDL_GetGamepadButton(pad, button))
                {
                    now.Add(SDL_GetGamepadButtonLabel(pad, button) switch
                    {
                        SDL_GamepadButtonLabel.SDL_GAMEPAD_BUTTON_LABEL_A => "A",
                        SDL_GamepadButtonLabel.SDL_GAMEPAD_BUTTON_LABEL_B => "B",
                        SDL_GamepadButtonLabel.SDL_GAMEPAD_BUTTON_LABEL_X => "X",
                        SDL_GamepadButtonLabel.SDL_GAMEPAD_BUTTON_LABEL_Y => "Y",
                        // PlayStation symbols: the letter of the same place
                        // on a Nintendo controller.
                        _ => nintendo,
                    });
                }
            }
            Trigger(pad, SDL_GamepadAxis.SDL_GAMEPAD_AXIS_LEFT_TRIGGER, "ZL", now);
            Trigger(pad, SDL_GamepadAxis.SDL_GAMEPAD_AXIS_RIGHT_TRIGGER, "ZR", now);
            left ??= Stick(pad, SDL_GamepadAxis.SDL_GAMEPAD_AXIS_LEFTX, SDL_GamepadAxis.SDL_GAMEPAD_AXIS_LEFTY);
            right ??= Stick(pad, SDL_GamepadAxis.SDL_GAMEPAD_AXIS_RIGHTX, SDL_GamepadAxis.SDL_GAMEPAD_AXIS_RIGHTY);
        }
        LeftStick = left ?? (0, 0);
        RightStick = right ?? (0, 0);
        if (Debug)
        {
            LogSticks();
        }
        // Reports only changes, so a held button does not repeat.
        foreach (var name in now.Where(n => !down.Contains(n)).ToList())
        {
            down.Add(name);
            if (Debug) Log.Write($"pad: {name} down");
            onButton(name, true);
        }
        foreach (var name in down.Where(n => !now.Contains(n)).ToList())
        {
            down.Remove(name);
            if (Debug) Log.Write($"pad: {name} up");
            onButton(name, false);
        }
    }

    /// KUTERLAPA_DEBUG_PAD=1 logs every button and the sticks' moves, to
    /// tell a controller that reports nothing from a core that ignores it.
    static readonly bool Debug = Environment.GetEnvironmentVariable("KUTERLAPA_DEBUG_PAD") == "1";
    DateTime sticksLogged = DateTime.MinValue;

    void LogSticks()
    {
        var (lx, ly) = LeftStick;
        var (rx, ry) = RightStick;
        var moved = Math.Max(Math.Max(Math.Abs(lx), Math.Abs(ly)), Math.Max(Math.Abs(rx), Math.Abs(ry))) > 0.2;
        if (moved && DateTime.UtcNow - sticksLogged > TimeSpan.FromSeconds(0.5))
        {
            sticksLogged = DateTime.UtcNow;
            Log.Write($"pad: sticks left=({lx:F2},{ly:F2}) right=({rx:F2},{ry:F2})");
        }
    }

    void Trigger(SDL_Gamepad* pad, SDL_GamepadAxis axis, string name, HashSet<string> now)
    {
        var value = SDL_GetGamepadAxis(pad, axis);
        if (value > TriggerOn || (down.Contains(name) && value > TriggerOff))
        {
            now.Add(name);
        }
    }

    /// SDL's y grows downwards; the macOS shell's stick up is +y.
    static (double, double) Stick(SDL_Gamepad* pad, SDL_GamepadAxis x, SDL_GamepadAxis y) =>
        (SDL_GetGamepadAxis(pad, x) / 32767.0, -SDL_GetGamepadAxis(pad, y) / 32767.0);
}
