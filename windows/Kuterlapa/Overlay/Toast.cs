namespace Kuterlapa;

/// A short notice apart from the overlay: the mode, the lock, the profile.
/// A dark pill in the top right corner, below the overlay while that
/// shows, so that it never covers a conversation. It hides by itself.
///
/// The core names an SF Symbol for the notice; Windows has none, so only
/// the text shows.
sealed class Toast(OverlayPanel overlay) : Panel
{
    string text = "";
    readonly System.Windows.Forms.Timer timer = new();

    Font TextFont => new("Segoe UI", 15, FontStyle.Bold, GraphicsUnit.Point);

    public void Show(string message, double seconds)
    {
        text = message;
        using var font = TextFont;
        var size = TextRenderer.MeasureText(text, font);
        var padX = (int)(24 * Dpi);
        var padY = (int)(12 * Dpi);
        var width = Math.Clamp(size.Width + 2 * padX, (int)(160 * Dpi), (int)(900 * Dpi));
        var height = size.Height + 2 * padY;
        var area = WorkArea();
        var margin = (int)(12 * Dpi);
        var top = overlay.ShownBounds is Rectangle shown ? shown.Bottom + margin : area.Top + margin;
        ShowAt(new Rectangle(area.Right - width - margin, top, width, height), height / 2);
        timer.Stop();
        timer.Interval = Math.Max(1, (int)(seconds * 1000));
        timer.Tick -= Hide_;
        timer.Tick += Hide_;
        timer.Start();
    }

    void Hide_(object? sender, EventArgs e)
    {
        timer.Stop();
        HidePanel();
    }

    protected override void OnPaint(PaintEventArgs e)
    {
        using var font = TextFont;
        TextRenderer.DrawText(e.Graphics, text, font, ClientRectangle, Color.White,
            TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter | TextFormatFlags.NoPrefix
            | TextFormatFlags.EndEllipsis);
    }
}
