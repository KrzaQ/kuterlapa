using System.Drawing.Drawing2D;
using System.Media;
using System.Text.Json;

namespace Kuterlapa;

/// The overlay: a panel in the top right corner of the screen, with the
/// state the core sends (`overlay <json>`). The fields are the macOS
/// shell's (shells/macos/Sources/Kuterlapa/Overlay/OverlayPanel.swift): title, status,
/// heading, text, activity, detail, hint, help, choices, buttons,
/// countdown, badge, frame and attention.
///
/// The text is a model's answer in Markdown (Markdown.cs).
sealed class OverlayPanel : Panel
{
    static readonly Color Orange = Color.FromArgb(255, 159, 10);
    static readonly Color Primary = Color.FromArgb(240, 240, 240);
    static readonly Color Secondary = Color.FromArgb(170, 170, 175);
    static readonly Color Tertiary = Color.FromArgb(120, 120, 125);
    static readonly Color Selected = Color.FromArgb(60, 100, 200);
    static readonly Color Link = Color.FromArgb(110, 170, 255);

    /// One piece of the panel, from top to bottom.
    sealed record Block(string Text, Font Font, Color Color, int SpaceAfter = 6, bool Highlight = false,
        Markdown? Md = null);

    readonly List<Block> blocks = [];
    readonly System.Windows.Forms.Timer countdownTimer = new() { Interval = 33 };
    string badgeText = "", badgeTone = "";
    bool dashed, attention, wasAsking;
    DateTime? countdownEnds;
    double countdownTotal;
    float scale = 1;

    /// Where the panel is while it shows, so that the toast can go below.
    public Rectangle? ShownBounds { get; private set; }

    public OverlayPanel()
    {
        countdownTimer.Tick += (_, _) =>
        {
            Invalidate();
            if (countdownEnds is DateTime ends && DateTime.UtcNow > ends)
            {
                countdownTimer.Stop();
            }
        };
    }

    float Width_ => 520 * scale * Dpi;
    int Padding_ => (int)(14 * Dpi);

    public void SetScale(float value)
    {
        scale = Math.Clamp(value, 0.5f, 3f);
    }

    /// Fonts are kept: the overlay changes several times a second while a
    /// model works, and each new font holds a GDI handle until collected.
    readonly Dictionary<(float, FontStyle, string), Font> fonts = [];

    Font F(float size, FontStyle style = FontStyle.Regular, string family = "Segoe UI")
    {
        var key = (size * scale, style, family);
        if (!fonts.TryGetValue(key, out var font))
        {
            font = new Font(family, size * scale, style, GraphicsUnit.Point);
            fonts[key] = font;
        }
        return font;
    }

    public void Update(JsonElement state)
    {
        if (!Bool(state, "visible"))
        {
            HidePanel();
            ShownBounds = null;
            countdownTimer.Stop();
            return;
        }
        blocks.Clear();
        Add(Str(state, "title"), F(10, FontStyle.Bold), Secondary);
        Add(Str(state, "status"), F(10), Orange);
        Add(Str(state, "heading"), F(18, FontStyle.Bold), Primary);
        var text = Str(state, "text");
        if (text.Length > 0)
        {
            // Answers from a model are Markdown.
            var md = new Markdown(text, 13 * scale, Primary, Secondary, Link, (size, style, family) => F(size / scale, style, family), Dpi);
            blocks.Add(new Block(text, F(13), Primary, 8, Md: md));
        }
        AddActivity(state);
        AddHelp(state);
        AddChoices(state);
        AddButtons(state);
        Add(Str(state, "detail"), F(10), Secondary);
        Add(Str(state, "hint"), F(9), Tertiary);

        var badge = state.TryGetProperty("badge", out var b) && b.ValueKind == JsonValueKind.Object ? b : default;
        badgeText = badge.ValueKind == JsonValueKind.Object ? Str(badge, "text") : "";
        badgeTone = badge.ValueKind == JsonValueKind.Object ? Str(badge, "tone") : "";
        dashed = Str(state, "frame") == "dashed";
        attention = Bool(state, "attention");
        if (attention && !wasAsking)
        {
            SystemSounds.Asterisk.Play();
        }
        wasAsking = attention;

        countdownEnds = null;
        if (state.TryGetProperty("countdown", out var countdown) && countdown.ValueKind == JsonValueKind.Object
            && countdown.TryGetProperty("ends", out var ends) && countdown.TryGetProperty("total", out var total)
            && total.GetDouble() > 0)
        {
            countdownEnds = DateTimeOffset.FromUnixTimeMilliseconds((long)(ends.GetDouble() * 1000)).UtcDateTime;
            countdownTotal = total.GetDouble();
            countdownTimer.Start();
        }
        else
        {
            countdownTimer.Stop();
        }

        var area = WorkArea();
        var margin = (int)(12 * Dpi);
        var width = (int)Width_;
        var height = Math.Min(Measure(width), area.Height - 2 * margin);
        var bounds = new Rectangle(area.Right - width - margin, area.Top + margin, width, height);
        ShownBounds = bounds;
        ShowAt(bounds, (int)(12 * Dpi));
    }

    void Add(string text, Font font, Color color, int spaceAfter = 6, bool highlight = false)
    {
        if (text.Length > 0)
        {
            blocks.Add(new Block(text, font, color, spaceAfter, highlight));
        }
    }

    void AddActivity(JsonElement state)
    {
        if (!state.TryGetProperty("activity", out var lines) || lines.ValueKind != JsonValueKind.Array)
        {
            return;
        }
        foreach (var line in lines.EnumerateArray())
        {
            var text = Str(line, "text");
            switch (Str(line, "kind"))
            {
                case "tool":
                    var mark = Str(line, "state") switch { "done" => "✓", "failed" => "✗", _ => "⋯" };
                    var name = Str(line, "name");
                    Add($"{mark} {name}{(text.Length > 0 ? "  " + text : "")}", F(9, family: "Consolas"), Secondary, 2);
                    break;
                case "thinking":
                    Add($"💭 {text}", F(9, FontStyle.Italic), Secondary, 2);
                    break;
                default:
                    Add(text, F(9), Tertiary, 2);
                    break;
            }
        }
    }

    /// The help as one column: each group's title, then its rows.
    void AddHelp(JsonElement state)
    {
        if (!state.TryGetProperty("help", out var groups) || groups.ValueKind != JsonValueKind.Array)
        {
            return;
        }
        foreach (var group in groups.EnumerateArray())
        {
            Add(Str(group, "title").ToUpperInvariant(), F(9, FontStyle.Bold), Orange, 3);
            if (group.TryGetProperty("rows", out var rows) && rows.ValueKind == JsonValueKind.Array)
            {
                foreach (var row in rows.EnumerateArray())
                {
                    Add($"{Str(row, "keys")}   {Str(row, "text")}", F(11), Primary, 2);
                }
            }
            if (blocks.Count > 0)
            {
                blocks[^1] = blocks[^1] with { SpaceAfter = 10 };
            }
        }
    }

    void AddChoices(JsonElement state)
    {
        if (!state.TryGetProperty("choices", out var choices) || choices.ValueKind != JsonValueKind.Array)
        {
            return;
        }
        var i = 0;
        foreach (var choice in choices.EnumerateArray())
        {
            i++;
            Add($"{i}. {Str(choice, "text")}", F(12), Primary, 4, Bool(choice, "selected"));
        }
    }

    void AddButtons(JsonElement state)
    {
        if (!state.TryGetProperty("buttons", out var buttons) || buttons.ValueKind != JsonValueKind.Array)
        {
            return;
        }
        var parts = buttons.EnumerateArray().Select(b => $"{Str(b, "key")} · {Str(b, "label")}").ToList();
        Add(string.Join("     ", parts), F(10, FontStyle.Bold), Orange, 6);
    }

    const TextFormatFlags Flags = TextFormatFlags.WordBreak | TextFormatFlags.NoPrefix | TextFormatFlags.TextBoxControl;

    int Measure(int width)
    {
        var inner = width - 2 * Padding_;
        var height = Padding_;
        foreach (var block in blocks)
        {
            height += block.Md?.Measure(inner)
                ?? TextRenderer.MeasureText(block.Text, block.Font, new Size(inner, int.MaxValue), Flags).Height;
            height += (int)(block.SpaceAfter * Dpi);
        }
        if (countdownEnds is not null)
        {
            height += (int)(10 * Dpi);
        }
        return Math.Max(height + Padding_ - (blocks.Count > 0 ? (int)(blocks[^1].SpaceAfter * Dpi) : 0), (int)(40 * Dpi));
    }

    protected override void OnPaint(PaintEventArgs e)
    {
        var g = e.Graphics;
        g.SmoothingMode = SmoothingMode.AntiAlias;
        var inner = Width - 2 * Padding_;
        var y = Padding_;
        foreach (var block in blocks)
        {
            if (block.Md is Markdown md)
            {
                md.Draw(g, Padding_, y, inner);
                y += md.Measure(inner) + (int)(block.SpaceAfter * Dpi);
                continue;
            }
            var size = TextRenderer.MeasureText(block.Text, block.Font, new Size(inner, int.MaxValue), Flags);
            var rect = new Rectangle(Padding_, y, inner, size.Height);
            if (block.Highlight)
            {
                using var brush = new SolidBrush(Selected);
                g.FillRectangle(brush, Rectangle.Inflate(rect, (int)(4 * Dpi), (int)(1 * Dpi)));
            }
            TextRenderer.DrawText(g, block.Text, block.Font, rect, block.Color, Flags);
            y += size.Height + (int)(block.SpaceAfter * Dpi);
        }
        if (countdownEnds is DateTime ends)
        {
            var left = Math.Clamp((ends - DateTime.UtcNow).TotalSeconds / countdownTotal, 0, 1);
            using var brush = new SolidBrush(Orange);
            g.FillRectangle(brush, Padding_, Height - Padding_ - (int)(4 * Dpi), (int)(inner * left), (int)(4 * Dpi));
        }
        if (badgeText.Length > 0)
        {
            var font = F(9, FontStyle.Bold);
            var size = TextRenderer.MeasureText(badgeText, font);
            var rect = new Rectangle(Width - Padding_ - size.Width - (int)(6 * Dpi), Padding_ - (int)(4 * Dpi),
                size.Width + (int)(6 * Dpi), size.Height);
            using var brush = new SolidBrush(BadgeColor(badgeTone));
            using var path = Rounded(rect, (int)(5 * Dpi));
            g.FillPath(brush, path);
            TextRenderer.DrawText(g, badgeText, font, rect, Color.White,
                TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter | TextFormatFlags.NoPrefix);
        }
        if (attention || dashed)
        {
            using var pen = new Pen(attention ? Orange : Color.FromArgb(220, 100, 180, 255), 2 * Dpi);
            if (!attention)
            {
                pen.DashStyle = DashStyle.Dash;
            }
            using var path = Rounded(new Rectangle(1, 1, Width - 3, Height - 3), (int)(11 * Dpi));
            g.DrawPath(pen, path);
        }
    }

    /// The macOS shell's badge colors: blue for a one-off command, orange
    /// for everything else.
    static Color BadgeColor(string tone) => tone == "command" ? Color.FromArgb(128, 176, 255) : Orange;

    static string Str(JsonElement e, string name) =>
        e.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.String ? v.GetString()! : "";

    static bool Bool(JsonElement e, string name) =>
        e.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.True;
}
