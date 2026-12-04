using System.Diagnostics;
using System.Windows.Automation;

namespace Kuterlapa;

/// The usable elements of the window in front, through UI Automation, and
/// what the model does with them: "ui", "press", "focus-element", "fill".
/// The list has the macOS shell's form, in the model's coordinates
/// (Computer.cs).
static class UiTree
{
    const int MaxElements = 400;
    static readonly TimeSpan Patience = TimeSpan.FromSeconds(10);

    static readonly object Gate = new();
    /// Elements from the last "ui" request, by number, and their window.
    static Dictionary<int, AutomationElement> elements = [];
    static nint listedWindow;

    static readonly ControlType[] Usable =
    [
        ControlType.Button, ControlType.Hyperlink, ControlType.Edit, ControlType.Document, ControlType.CheckBox,
        ControlType.RadioButton, ControlType.ComboBox, ControlType.MenuItem, ControlType.TabItem,
        ControlType.Slider, ControlType.Spinner, ControlType.TreeItem, ControlType.ListItem, ControlType.DataItem,
        ControlType.SplitButton, ControlType.HeaderItem, ControlType.Text, ControlType.Image,
    ];

    /// Text and pictures without words say nothing to the model.
    static readonly HashSet<ControlType> NeedLabel =
        [ControlType.Text, ControlType.Image, ControlType.ListItem, ControlType.DataItem, ControlType.Document];

    /// Writes the elements of the window in front to a file, one per line,
    /// numbered for "press". Answers the file's path.
    public static string List()
    {
        var window = Native.GetForegroundWindow();
        if (window == 0)
        {
            return "error: no window in front";
        }
        var screen = Computer.PickScreen();
        var lines = new List<string> { $"Application: {Desktops.AppName(window)}", $"Window: {Native.WindowTitle(window)}" };
        var screens = Screen.AllScreens.Length;
        if (screens > 1)
        {
            var (w, h) = Computer.ToModel(screen.Right, screen.Bottom);
            lines.Add($"Screen {Computer.ScreenNumber(screen)} of {screens} (the one with this window), {w}x{h}");
        }
        AutomationElementCollection found;
        try
        {
            found = Patiently(() => FindUsable(AutomationElement.FromHandle(window)));
        }
        catch (Exception e) when (e is ElementNotAvailableException or TimeoutException or InvalidOperationException)
        {
            return $"error: the window does not answer: {e.Message}";
        }
        var numbered = new Dictionary<int, AutomationElement>();
        foreach (AutomationElement element in found)
        {
            if (numbered.Count >= MaxElements)
            {
                lines.Add("(more elements not listed)");
                break;
            }
            var type = element.Cached.ControlType;
            var label = Label(element);
            var r = element.Cached.BoundingRectangle;
            if (r.IsEmpty || r.Width <= 1 || r.Height <= 1 || (NeedLabel.Contains(type) && label.Length == 0))
            {
                continue;
            }
            var n = numbered.Count + 1;
            numbered[n] = element;
            var (x, y) = Computer.ToModel(r.X + r.Width / 2, r.Y + r.Height / 2);
            var k = Computer.Scale;
            var shown = label.Length == 0 ? "" : $" \"{(label.Length > 120 ? label[..120] : label)}\"";
            lines.Add($"[{n}] {type.ProgrammaticName.Replace("ControlType.", "")}{shown} at {x},{y} "
                + $"size {(int)(r.Width * k)}x{(int)(r.Height * k)}");
        }
        lock (Gate)
        {
            elements = numbered;
            listedWindow = window;
        }
        if (numbered.Count == 0)
        {
            lines.Add("(no usable elements: the window shows no accessible elements; try computer_screen)");
        }
        var path = Path.Combine(Computer.Folder, "ui.txt");
        File.WriteAllText(path, string.Join("\n", lines));
        return path;
    }

    /// All the usable, visible elements under `root` with their properties,
    /// in one request: asking for each property of each element would cross
    /// into the other process thousands of times in a browser.
    static AutomationElementCollection FindUsable(AutomationElement root)
    {
        var cache = new CacheRequest { AutomationElementMode = AutomationElementMode.Full };
        foreach (var property in new[]
                 {
                     AutomationElement.NameProperty, AutomationElement.ControlTypeProperty,
                     AutomationElement.BoundingRectangleProperty, AutomationElement.HelpTextProperty,
                     ValuePattern.ValueProperty,
                 })
        {
            cache.Add(property);
        }
        var types = new OrCondition([.. Usable.Select(t => new PropertyCondition(AutomationElement.ControlTypeProperty, t))]);
        var condition = new AndCondition(types, new PropertyCondition(AutomationElement.IsOffscreenProperty, false));
        using (cache.Activate())
        {
            return root.FindAll(TreeScope.Descendants, condition);
        }
    }

    static string Label(AutomationElement element)
    {
        var candidates = new[]
        {
            element.Cached.Name,
            element.GetCachedPropertyValue(ValuePattern.ValueProperty, true) as string,
            element.Cached.HelpText,
        };
        var text = candidates.FirstOrDefault(t => !string.IsNullOrWhiteSpace(t)) ?? "";
        return text.Replace('\n', ' ').Replace('\r', ' ').Trim();
    }

    static AutomationElement? Element(int number)
    {
        lock (Gate)
        {
            return elements.GetValueOrDefault(number);
        }
    }

    /// Presses element `number` from the last list: its own action (a
    /// button's invoke, a check box's toggle, a list item's select), or a
    /// click in its middle.
    public static string Press(int number)
    {
        if (Element(number) is not AutomationElement element)
        {
            return $"error: no element {number}; ask for ui first";
        }
        try
        {
            if (element.TryGetCurrentPattern(InvokePattern.Pattern, out var invoke))
            {
                // Invoking a button that opens a modal dialog blocks until
                // the dialog closes: the press worked, so answer anyway.
                var done = Task.Run(((InvokePattern)invoke).Invoke);
                done.Wait(TimeSpan.FromSeconds(2));
                return "ok";
            }
            if (element.TryGetCurrentPattern(TogglePattern.Pattern, out var toggle))
            {
                ((TogglePattern)toggle).Toggle();
                return "ok";
            }
            if (element.TryGetCurrentPattern(SelectionItemPattern.Pattern, out var select))
            {
                ((SelectionItemPattern)select).Select();
                return "ok";
            }
            if (element.TryGetCurrentPattern(ExpandCollapsePattern.Pattern, out var expand))
            {
                var pattern = (ExpandCollapsePattern)expand;
                if (pattern.Current.ExpandCollapseState == ExpandCollapseState.Expanded)
                {
                    pattern.Collapse();
                }
                else
                {
                    pattern.Expand();
                }
                return "ok";
            }
        }
        catch (Exception e) when (e is ElementNotAvailableException or InvalidOperationException)
        {
            // The element went away or refused: a click may still work.
        }
        return ClickMiddle(element, number);
    }

    static string ClickMiddle(AutomationElement element, int number)
    {
        try
        {
            var r = element.Current.BoundingRectangle;
            if (r.IsEmpty)
            {
                return $"error: element {number} has no position";
            }
            return Computer.Click(new Point((int)(r.X + r.Width / 2), (int)(r.Y + r.Height / 2)), "click");
        }
        catch (ElementNotAvailableException)
        {
            return $"error: element {number} is gone; ask for ui again";
        }
    }

    /// Puts the keyboard focus in element `number`: brings its window to
    /// the front and focuses the element, or clicks it if that fails.
    public static string Focus(int number)
    {
        if (Element(number) is not AutomationElement element)
        {
            return $"error: no element {number}; ask for ui first";
        }
        nint window;
        lock (Gate)
        {
            window = listedWindow;
        }
        if (Native.GetForegroundWindow() != window)
        {
            Desktops.BringToFront(window);
            Thread.Sleep(150);
        }
        try
        {
            element.SetFocus();
            return "ok";
        }
        catch (Exception e) when (e is ElementNotAvailableException or InvalidOperationException)
        {
            return ClickMiddle(element, number);
        }
    }

    /// Fills element `number` with text: first through UI Automation,
    /// which needs no keyboard focus; else focus, select all and type, so
    /// that the program sees real typing. Then reads the field back.
    public static string Fill(int number, string text)
    {
        if (Element(number) is not AutomationElement element)
        {
            return $"error: no element {number}; ask for ui first";
        }
        bool secret;
        try
        {
            secret = element.Current.IsPassword;
            if (element.TryGetCurrentPattern(ValuePattern.Pattern, out var value)
                && !((ValuePattern)value).Current.IsReadOnly)
            {
                ((ValuePattern)value).SetValue(text);
                Thread.Sleep(100);
                if (secret || Value(element) == text)
                {
                    return "ok";
                }
            }
        }
        catch (Exception e) when (e is ElementNotAvailableException or InvalidOperationException or ArgumentException)
        {
            return $"error: element {number} is gone; ask for ui again";
        }
        var focused = Focus(number);
        if (focused != "ok")
        {
            return focused;
        }
        Thread.Sleep(100);
        Keystrokes.Press(KeyCombo.Parse("ctrl+a")!);
        Thread.Sleep(50);
        Keystrokes.Type(text);
        Thread.Sleep(200);
        if (secret)
        {
            return "ok: typed into a password field, which cannot be read back";
        }
        if (Value(element) is not string shown)
        {
            return "ok: typed, but the field's text cannot be read back; check it";
        }
        if (shown == text)
        {
            return "ok";
        }
        var brief = shown.Length > 80 ? shown[..80] + "…" : shown;
        return $"error: the field still shows \"{brief}\"; the application did not take the text";
    }

    /// A field's text: its value, or for an editor without one (Notepad's
    /// document, rich text) the text of the whole document.
    static string? Value(AutomationElement element)
    {
        try
        {
            if (element.TryGetCurrentPattern(ValuePattern.Pattern, out var value))
            {
                return ((ValuePattern)value).Current.Value;
            }
            if (element.TryGetCurrentPattern(TextPattern.Pattern, out var text))
            {
                return ((TextPattern)text).DocumentRange.GetText(100_000).TrimEnd('\r', '\n');
            }
            return null;
        }
        catch (ElementNotAvailableException)
        {
            return null;
        }
    }

    /// Runs a UI Automation request with a time limit: a program that hangs
    /// would otherwise hold the request, and the model, for good.
    static T Patiently<T>(Func<T> request)
    {
        var task = Task.Run(request);
        if (!task.Wait(Patience))
        {
            throw new TimeoutException($"no answer in {Patience.TotalSeconds} s");
        }
        return task.Result;
    }
}
