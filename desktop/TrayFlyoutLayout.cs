using System.Drawing;

namespace TwitchDropsSentinel;

public enum TaskbarEdge { Bottom, Top, Left, Right }

/// <summary>Where the tray flyout goes: pure geometry (no WinForms, no Win32), so tools/tray_flyout_check can test every taskbar side and scale.</summary>
public static class TrayFlyoutLayout
{
    // The one place the flyout size is defined (the page lays itself out for 380x640 DIP; tools/tray_flyout_check reads these).
    public const int WidthDip = 380, HeightDip = 640, GapDip = 12;

    public static Size SizeFor(float scale) => new((int)Math.Round(WidthDip * scale), (int)Math.Round(HeightDip * scale));

    /// <summary>Which side of the screen the taskbar is on: the side where the working area is smaller than the screen. An auto-hidden taskbar shrinks nothing, so the edge nearest to the click wins.</summary>
    public static TaskbarEdge DetectEdge(Rectangle bounds, Rectangle workArea, Point anchor)
    {
        if (workArea.Bottom < bounds.Bottom) return TaskbarEdge.Bottom;
        if (workArea.Top > bounds.Top) return TaskbarEdge.Top;
        if (workArea.Left > bounds.Left) return TaskbarEdge.Left;
        if (workArea.Right < bounds.Right) return TaskbarEdge.Right;
        int toBottom = bounds.Bottom - anchor.Y, toTop = anchor.Y - bounds.Top, toLeft = anchor.X - bounds.Left, toRight = bounds.Right - anchor.X;
        int nearest = Math.Min(Math.Min(toBottom, toTop), Math.Min(toLeft, toRight));
        if (nearest == toBottom) return TaskbarEdge.Bottom;
        if (nearest == toTop) return TaskbarEdge.Top;
        return nearest == toLeft ? TaskbarEdge.Left : TaskbarEdge.Right;
    }

    /// <summary>The flyout rectangle in pixels: against the taskbar side, centred on the tray icon along it, and always inside the working area (it shrinks on a screen too small for it).</summary>
    public static Rectangle Place(Point anchor, Rectangle bounds, Rectangle workArea, float scale)
    {
        int gap = (int)Math.Round(GapDip * scale);
        var size = SizeFor(scale);
        int w = Math.Min(size.Width, Math.Max(1, workArea.Width - 2 * gap));
        int h = Math.Min(size.Height, Math.Max(1, workArea.Height - 2 * gap));
        int x, y;
        switch (DetectEdge(bounds, workArea, anchor))
        {
            case TaskbarEdge.Top:
                x = anchor.X - w / 2; y = workArea.Top + gap; break;
            case TaskbarEdge.Left:
                x = workArea.Left + gap; y = anchor.Y - h / 2; break;
            case TaskbarEdge.Right:
                x = workArea.Right - w - gap; y = anchor.Y - h / 2; break;
            default:
                x = anchor.X - w / 2; y = workArea.Bottom - h - gap; break;
        }
        x = Math.Max(workArea.Left + gap, Math.Min(x, workArea.Right - w - gap)); // not Math.Clamp: it throws when the bounds cross on a tiny screen
        y = Math.Max(workArea.Top + gap, Math.Min(y, workArea.Bottom - h - gap));
        return new Rectangle(x, y, w, h);
    }
}
