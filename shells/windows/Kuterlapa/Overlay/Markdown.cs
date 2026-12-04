using System.Text.RegularExpressions;

namespace Kuterlapa;

/// The Markdown of a model's answer, laid out for the overlay: the same
/// subset as the macOS shell (shells/macos/Sources/Kuterlapa/Overlay/Markdown.swift).
/// Blocks go line by line: headings, list items, code blocks, tables.
/// Inside a line: **bold**, *italic*, `code`, ~~struck~~ and [links](…).
///
/// WinForms has no styled text to draw in a window like the overlay, so
/// this class wraps the words itself and draws each piece.
sealed partial class Markdown
{
    /// Gives the font for a size in points, a style and a family. The
    /// overlay keeps its fonts, so this class never disposes them.
    public delegate Font FontFor(float size, FontStyle style, string family);

    readonly record struct Style(float Size, FontStyle Font, bool Code, bool Link, bool Muted, string Family = "Segoe UI");

    readonly record struct Run(string Text, Style Style);

    /// One line of the source, as a kind of block.
    abstract record Line;
    sealed record TextLine(List<Run> Runs, float Indent, string Marker) : Line;
    sealed record CodeLine(string Text) : Line;
    sealed record TableBlock(List<string[]> Rows) : Line;

    /// A piece placed on the panel, relative to the top left of the text.
    readonly record struct Piece(string Text, Font Font, Color Color, Point At, bool Shade, bool Strike);

    const TextFormatFlags Flags = TextFormatFlags.NoPadding | TextFormatFlags.NoPrefix | TextFormatFlags.SingleLine;

    readonly List<Line> lines = [];
    readonly float size;
    readonly Color color, muted, link;
    readonly FontFor fontFor;
    readonly float dpi;
    List<Piece> pieces = [];
    int laidOutWidth = -1;
    int height;

    public Markdown(string text, float size, Color color, Color muted, Color link, FontFor fontFor, float dpi)
    {
        this.size = size;
        this.color = color;
        this.muted = muted;
        this.link = link;
        this.fontFor = fontFor;
        this.dpi = dpi;
        Parse(text.Replace("\r\n", "\n").Split('\n'));
    }

    /// The height of the text laid out in `width` pixels.
    public int Measure(int width)
    {
        Layout(width);
        return height;
    }

    public void Draw(Graphics g, int x, int y, int width)
    {
        Layout(width);
        foreach (var piece in pieces)
        {
            var at = new Point(x + piece.At.X, y + piece.At.Y);
            if (piece.Shade)
            {
                var box = TextRenderer.MeasureText(g, piece.Text, piece.Font, Size.Empty, Flags);
                using var brush = new SolidBrush(Color.FromArgb(40, 255, 255, 255));
                g.FillRectangle(brush, at.X - 1, at.Y, box.Width + 2, box.Height);
            }
            TextRenderer.DrawText(g, piece.Text, piece.Font, at, piece.Color, Flags);
            if (piece.Strike)
            {
                var box = TextRenderer.MeasureText(g, piece.Text, piece.Font, Size.Empty, Flags);
                using var pen = new Pen(piece.Color);
                g.DrawLine(pen, at.X, at.Y + box.Height / 2, at.X + box.Width, at.Y + box.Height / 2);
            }
        }
    }

    // Parsing.

    void Parse(string[] source)
    {
        var inCode = false;
        for (var i = 0; i < source.Length; i++)
        {
            var line = source[i];
            var trimmed = line.Trim();
            if (trimmed.StartsWith("```"))
            {
                inCode = !inCode;
                continue;
            }
            if (inCode)
            {
                lines.Add(new CodeLine(line));
                continue;
            }
            // A table: a row, a separator ("|---|---|"), more rows.
            if (IsRow(trimmed) && i + 1 < source.Length && IsSeparator(source[i + 1]))
            {
                var rows = new List<string[]> { Cells(trimmed) };
                var next = i + 2;
                while (next < source.Length && IsRow(source[next].Trim()))
                {
                    rows.Add(Cells(source[next].Trim()));
                    next++;
                }
                lines.Add(new TableBlock(rows));
                i = next - 1;
                continue;
            }
            var normal = new Style(size, FontStyle.Regular, false, false, false);
            if (Heading(trimmed) is string heading)
            {
                lines.Add(new TextLine(Inline(heading, normal with { Size = size + 1, Font = FontStyle.Bold }), 0, ""));
            }
            else if (ListItem(line) is var (marker, rest, indent))
            {
                lines.Add(new TextLine(Inline(rest, normal), indent, marker));
            }
            else
            {
                lines.Add(new TextLine(Inline(line, normal), 0, ""));
            }
        }
    }

    static bool IsRow(string line) => line.StartsWith('|') && line.Length > 1;

    static bool IsSeparator(string line)
    {
        var t = line.Trim();
        return t.StartsWith('|') && t.Contains('-') && t.All(c => "|-: ".Contains(c));
    }

    /// The cells of a row, without the inline marks: a grid has no room for
    /// styles inside a cell.
    static string[] Cells(string row)
    {
        var inner = row.Trim('|');
        return [.. inner.Split('|').Select(cell =>
            cell.Trim().Replace("**", "").Replace("__", "").Replace("`", "").Replace("<br>", " "))];
    }

    static string? Heading(string line)
    {
        var text = line.TrimStart('#');
        return line.StartsWith('#') && text.StartsWith(' ') ? text.Trim() : null;
    }

    /// "- text", "* text", "+ text" or "1. text": the marker to show, the
    /// text, and the indent of nested items in points.
    static (string, string, float)? ListItem(string line)
    {
        var spaces = line.TakeWhile(c => c == ' ').Count();
        var indent = spaces / 2 * 16f;
        var rest = line[spaces..];
        foreach (var bullet in new[] { "- ", "* ", "+ " })
        {
            if (rest.StartsWith(bullet))
            {
                return ("•  ", rest[2..], indent);
            }
        }
        var digits = rest.TakeWhile(char.IsAsciiDigit).Count();
        if (digits > 0 && rest[digits..].StartsWith(". "))
        {
            return ($"{rest[..digits]}.  ", rest[(digits + 2)..], indent);
        }
        return null;
    }

    [GeneratedRegex(@"(`[^`]+`)|(\*\*[^*]+\*\*)|(__[^_]+__)|(~~[^~]+~~)|(\[[^\]]+\]\([^)]+\))|((?<![\w*])\*[^*\s][^*]*\*(?!\w))|((?<!\w)_[^_\s][^_]*_(?!\w))")]
    private static partial Regex InlineMark();

    /// The runs of one line: plain text and the marked parts.
    static List<Run> Inline(string text, Style style)
    {
        var runs = new List<Run>();
        var at = 0;
        foreach (Match m in InlineMark().Matches(text))
        {
            if (m.Index > at)
            {
                runs.Add(new Run(text[at..m.Index], style));
            }
            var v = m.Value;
            if (m.Groups[1].Success)
            {
                runs.Add(new Run(v[1..^1], style with { Code = true, Family = "Consolas", Size = style.Size - 1 }));
            }
            else if (m.Groups[2].Success || m.Groups[3].Success)
            {
                runs.AddRange(Inline(v[2..^2], style with { Font = style.Font | FontStyle.Bold }));
            }
            else if (m.Groups[4].Success)
            {
                runs.AddRange(Inline(v[2..^2], style with { Font = style.Font | FontStyle.Strikeout }));
            }
            else if (m.Groups[5].Success)
            {
                runs.Add(new Run(v[1..v.IndexOf("](")], style with { Link = true }));
            }
            else
            {
                runs.AddRange(Inline(v[1..^1], style with { Font = style.Font | FontStyle.Italic }));
            }
            at = m.Index + m.Length;
        }
        if (at < text.Length)
        {
            runs.Add(new Run(text[at..], style));
        }
        return runs;
    }

    // Layout.

    Font FontOf(Style s) => fontFor(s.Size, s.Font & ~FontStyle.Strikeout, s.Family);

    Color ColorOf(Style s) => s.Link ? link : s.Code || s.Muted ? muted : color;

    static int Width(string text, Font font) =>
        text.Length == 0 ? 0 : TextRenderer.MeasureText(text, font, Size.Empty, Flags).Width;

    /// The width of a space, which MeasureText leaves out at the end of a
    /// text.
    static int SpaceWidth(Font font) => Width("a a", font) - Width("aa", font);

    void Layout(int width)
    {
        if (width == laidOutWidth)
        {
            return;
        }
        laidOutWidth = width;
        pieces = [];
        var y = 0;
        var gap = (int)(2 * dpi);
        foreach (var line in lines)
        {
            y = line switch
            {
                TextLine t => LayoutText(t, width, y),
                CodeLine c => LayoutCode(c, width, y),
                TableBlock table => LayoutTable(table, width, y),
                _ => y,
            } + gap;
        }
        height = Math.Max(0, y - gap);
    }

    int LayoutText(TextLine line, int width, int y)
    {
        var normal = fontFor(size, FontStyle.Regular, "Segoe UI");
        var lineHeight = normal.Height;
        if (line.Runs.Count == 0 || line.Runs.All(r => r.Text.Trim().Length == 0))
        {
            // An empty line: half a line of space, as between paragraphs.
            return y + lineHeight / 2;
        }
        var left = (int)(line.Indent * dpi);
        if (line.Marker.Length > 0)
        {
            pieces.Add(new Piece(line.Marker, normal, muted, new Point(left, y), false, false));
            // Wrapped lines of an item start under its text, not its marker.
            left += Width(line.Marker.TrimEnd(), normal) + SpaceWidth(normal) * 2;
        }
        var x = left;
        var rowPieces = new List<Piece>();
        var rowHeight = lineHeight;
        void NewRow()
        {
            pieces.AddRange(rowPieces.Select(p => p with { At = new Point(p.At.X, y + rowHeight - p.Font.Height) }));
            rowPieces.Clear();
            y += rowHeight;
            rowHeight = lineHeight;
            x = left;
        }
        foreach (var run in line.Runs)
        {
            var font = FontOf(run.Style);
            var space = SpaceWidth(font);
            // A piece of code stays whole, with one shade behind it; only a
            // piece too long for the line is cut.
            var words = run.Style.Code ? [run.Text] : run.Text.Split(' ');
            for (var i = 0; i < words.Length; i++)
            {
                if (i > 0)
                {
                    x += space;
                }
                var word = words[i];
                if (word.Length == 0)
                {
                    continue;
                }
                var w = Width(word, font);
                if (x + w > width && x > left)
                {
                    NewRow();
                }
                // A word longer than the line (a path, a URL) is cut.
                while (w > width - left && word.Length > 1)
                {
                    var fit = word.Length - 1;
                    while (fit > 1 && Width(word[..fit], font) > width - x)
                    {
                        fit--;
                    }
                    rowPieces.Add(new Piece(word[..fit], font, ColorOf(run.Style), new Point(x, 0), run.Style.Code,
                        run.Style.Font.HasFlag(FontStyle.Strikeout)));
                    rowHeight = Math.Max(rowHeight, font.Height);
                    NewRow();
                    word = word[fit..];
                    w = Width(word, font);
                }
                rowPieces.Add(new Piece(word, font, ColorOf(run.Style), new Point(x, 0), run.Style.Code,
                    run.Style.Font.HasFlag(FontStyle.Strikeout)));
                rowHeight = Math.Max(rowHeight, font.Height);
                x += w;
            }
        }
        NewRow();
        return y;
    }

    int LayoutCode(CodeLine line, int width, int y)
    {
        var font = fontFor(size - 1, FontStyle.Regular, "Consolas");
        var text = line.Text.Replace("\t", "    ");
        if (text.Length == 0)
        {
            return y + font.Height;
        }
        // Code keeps its spaces; a long line goes on in the next row.
        while (text.Length > 0)
        {
            var fit = text.Length;
            while (fit > 1 && Width(text[..fit], font) > width)
            {
                fit--;
            }
            pieces.Add(new Piece(text[..fit], font, muted, new Point(0, y), false, false));
            y += font.Height;
            text = text[fit..];
        }
        return y;
    }

    /// The rows in columns. The first row is bold, with a line under it. A
    /// table wider than the room gets a smaller font (down to 8 points),
    /// and then its widest cells are cut.
    int LayoutTable(TableBlock table, int width, int y)
    {
        var count = table.Rows.Max(r => r.Length);
        var rows = table.Rows.Select(r => r.Concat(Enumerable.Repeat("", count - r.Length)).ToArray()).ToList();
        Font FontAt(float s, int row) => fontFor(s, row == 0 ? FontStyle.Bold : FontStyle.Regular, "Segoe UI");
        int[] Columns(float s) =>
            [.. Enumerable.Range(0, count).Select(c => rows.Select((r, i) => Width(r[c], FontAt(s, i))).Max())];
        var fontSize = size - 1;
        var gapOf = (float s) => (int)(s * 1.1f * dpi);
        var widths = Columns(fontSize);
        while (fontSize > 8 && widths.Sum() + gapOf(fontSize) * (count - 1) > width)
        {
            fontSize -= 1;
            widths = Columns(fontSize);
        }
        var gap = gapOf(fontSize);
        // Still too wide: the widest columns are cut down to what is left.
        while (widths.Sum() + gap * (count - 1) > width)
        {
            var widest = Array.IndexOf(widths, widths.Max());
            var excess = widths.Sum() + gap * (count - 1) - width;
            var target = Math.Max(widths[widest] - excess, (int)(fontSize * 3 * dpi));
            if (target >= widths[widest])
            {
                break;
            }
            widths[widest] = target;
        }
        for (var r = 0; r < rows.Count; r++)
        {
            var font = FontAt(fontSize, r);
            var x = 0;
            for (var c = 0; c < count; c++)
            {
                var text = rows[r][c];
                if (Width(text, font) > widths[c])
                {
                    while (text.Length > 1 && Width(text + "…", font) > widths[c])
                    {
                        text = text[..^1];
                    }
                    text += "…";
                }
                pieces.Add(new Piece(text, font, color, new Point(x, y), false, false));
                x += widths[c] + gap;
            }
            y += font.Height;
            if (r == 0)
            {
                // A thin line as wide as the table.
                var line = fontFor(fontSize * 0.7f, FontStyle.Regular, "Segoe UI");
                var total = widths.Sum() + gap * (count - 1);
                var dash = Math.Max(1, Width("─", line));
                pieces.Add(new Piece(new string('─', Math.Max(1, total / dash)), line, muted, new Point(0, y), false, false));
                y += line.Height;
            }
        }
        return y;
    }
}
