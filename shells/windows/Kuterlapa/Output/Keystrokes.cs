namespace Kuterlapa;

/// A key with modifiers, for example "ctrl+shift+d" or "Return". The names
/// are the macOS shell's (shells/macos/Sources/Kuterlapa/Output/Keystrokes.swift), so
/// that one mapping.json works on both systems.
sealed record KeyCombo(ushort Key, bool Extended, ushort[] Modifiers)
{
    const ushort Ctrl = 0x11, Alt = 0x12, Shift = 0x10, Win = 0x5B;

    /// The modifier keys, in the order a hand presses them. "cmd" is Ctrl:
    /// the Mac's cmd+c, cmd+v and cmd+t are ctrl+c, ctrl+v and ctrl+t here.
    static readonly Dictionary<string, ushort> ModifierKeys = new()
    {
        ["ctrl"] = Ctrl, ["control"] = Ctrl, ["cmd"] = Ctrl, ["command"] = Ctrl,
        ["alt"] = Alt, ["option"] = Alt, ["opt"] = Alt,
        ["shift"] = Shift,
        ["win"] = Win, ["super"] = Win, ["meta"] = Win,
    };

    static readonly ushort[] ModifierOrder = [Ctrl, Alt, Shift, Win];

    /// Virtual key codes. "delete" is Backspace, as the Mac names it; the
    /// key that deletes forward is "forwarddelete".
    static readonly Dictionary<string, ushort> Keys = BuildKeys();

    /// Keys whose events need the extended flag, or Windows takes them for
    /// the numeric pad.
    static readonly HashSet<ushort> ExtendedKeys = [0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E];

    static Dictionary<string, ushort> BuildKeys()
    {
        var keys = new Dictionary<string, ushort>
        {
            ["return"] = 0x0D, ["enter"] = 0x0D, ["tab"] = 0x09, ["space"] = 0x20,
            ["delete"] = 0x08, ["backspace"] = 0x08, ["forwarddelete"] = 0x2E, ["del"] = 0x2E,
            ["escape"] = 0x1B, ["esc"] = 0x1B, ["insert"] = 0x2D,
            ["left"] = 0x25, ["up"] = 0x26, ["right"] = 0x27, ["down"] = 0x28,
            ["pageup"] = 0x21, ["pagedown"] = 0x22, ["end"] = 0x23, ["home"] = 0x24,
            // "+" separates the parts, so the plus key is "=" (ctrl+= zooms in).
            ["="] = 0xBB, ["equal"] = 0xBB, ["-"] = 0xBD, ["minus"] = 0xBD,
            ["["] = 0xDB, ["]"] = 0xDD, [";"] = 0xBA, ["'"] = 0xDE, [","] = 0xBC, ["."] = 0xBE,
            ["/"] = 0xBF, ["\\"] = 0xDC, ["`"] = 0xC0,
            ["volumeup"] = 0xAF, ["volumedown"] = 0xAE, ["mute"] = 0xAD, ["playpause"] = 0xB3,
        };
        for (var i = 0; i < 24; i++)
        {
            keys[$"f{i + 1}"] = (ushort)(0x70 + i);
        }
        for (var c = 'a'; c <= 'z'; c++)
        {
            keys[c.ToString()] = char.ToUpperInvariant(c);
        }
        for (var c = '0'; c <= '9'; c++)
        {
            keys[c.ToString()] = c;
        }
        return keys;
    }

    public static KeyCombo? Parse(string spec)
    {
        var modifiers = new HashSet<ushort>();
        ushort? key = null;
        foreach (var part in spec.ToLowerInvariant().Split('+'))
        {
            if (ModifierKeys.TryGetValue(part, out var modifier))
            {
                modifiers.Add(modifier);
            }
            else if (key is null && Keys.TryGetValue(part, out var code))
            {
                key = code;
            }
            else
            {
                return null;
            }
        }
        if (key is not ushort k)
        {
            return null;
        }
        return new KeyCombo(k, ExtendedKeys.Contains(k), [.. ModifierOrder.Where(modifiers.Contains)]);
    }
}

/// Sends keystrokes and text to the window in front.
///
/// Windows keeps input from a program like this one out of windows of
/// programs that run as administrator (UIPI), unless this app runs as
/// administrator too.
static class Keystrokes
{
    /// Presses a combination as a keyboard does: each modifier down, the
    /// key down and up, the modifiers up, in one unit.
    public static void Press(KeyCombo combo)
    {
        var inputs = new List<Native.INPUT>();
        foreach (var modifier in combo.Modifiers)
        {
            inputs.Add(Native.Key(modifier, 0, 0));
        }
        var extended = combo.Extended ? Native.KEYEVENTF_EXTENDEDKEY : 0;
        inputs.Add(Native.Key(combo.Key, 0, extended));
        inputs.Add(Native.Key(combo.Key, 0, extended | Native.KEYEVENTF_KEYUP));
        foreach (var modifier in combo.Modifiers.Reverse())
        {
            inputs.Add(Native.Key(modifier, 0, Native.KEYEVENTF_KEYUP));
        }
        Native.Send([.. inputs]);
    }

    /// Types text as Unicode, so it does not depend on the keyboard layout.
    /// A new line is the Enter key and a tab the Tab key: many programs
    /// ignore those two as Unicode characters.
    public static void Type(string text)
    {
        var inputs = new List<Native.INPUT>();
        foreach (var c in text)
        {
            switch (c)
            {
                case '\r':
                    continue;
                case '\n':
                    inputs.Add(Native.Key(0x0D, 0, 0));
                    inputs.Add(Native.Key(0x0D, 0, Native.KEYEVENTF_KEYUP));
                    break;
                case '\t':
                    inputs.Add(Native.Key(0x09, 0, 0));
                    inputs.Add(Native.Key(0x09, 0, Native.KEYEVENTF_KEYUP));
                    break;
                default:
                    inputs.Add(Native.Key(0, c, Native.KEYEVENTF_UNICODE));
                    inputs.Add(Native.Key(0, c, Native.KEYEVENTF_UNICODE | Native.KEYEVENTF_KEYUP));
                    break;
            }
            // Pieces of 20 characters with a short pause, as on macOS: a
            // program that reads its input slowly loses nothing.
            if (inputs.Count >= 40)
            {
                Native.Send([.. inputs]);
                inputs.Clear();
                Thread.Sleep(2);
            }
        }
        Native.Send([.. inputs]);
    }

    public static void Erase(int count)
    {
        var backspace = KeyCombo.Parse("Backspace")!;
        for (var i = 0; i < count; i++)
        {
            Press(backspace);
            Thread.Sleep(2);
        }
    }
}
