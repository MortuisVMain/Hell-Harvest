// Checks where the tray flyout opens: every taskbar side, 100% and 150% scaling, a second monitor, an auto-hidden taskbar, a tiny screen.
using System.Drawing;
using TwitchDropsSentinel;

int failures = 0;
void Check(bool ok, string what)
{
    if (!ok) { failures++; Console.WriteLine("FAIL: " + what); }
    else Console.WriteLine("ok:   " + what);
}
bool Inside(Rectangle inner, Rectangle outer) => outer.Contains(inner);

// 1920x1080 at 100%: a 48 px taskbar on each side in turn
var screen = new Rectangle(0, 0, 1920, 1080);
var bottom = new Rectangle(0, 0, 1920, 1032);
var top = new Rectangle(0, 48, 1920, 1032);
var left = new Rectangle(48, 0, 1872, 1080);
var right = new Rectangle(0, 0, 1872, 1080);

Check(TrayFlyoutLayout.SizeFor(1f) == new Size(380, 640), "380x640 at 100%");
Check(TrayFlyoutLayout.SizeFor(1.5f) == new Size(570, 960), "570x960 pixels at 150%");

Check(TrayFlyoutLayout.DetectEdge(screen, bottom, new Point(1800, 1056)) == TaskbarEdge.Bottom, "taskbar at the bottom");
Check(TrayFlyoutLayout.DetectEdge(screen, top, new Point(1800, 20)) == TaskbarEdge.Top, "taskbar at the top");
Check(TrayFlyoutLayout.DetectEdge(screen, left, new Point(20, 1000)) == TaskbarEdge.Left, "taskbar on the left");
Check(TrayFlyoutLayout.DetectEdge(screen, right, new Point(1900, 1000)) == TaskbarEdge.Right, "taskbar on the right");
Check(TrayFlyoutLayout.DetectEdge(screen, screen, new Point(1800, 1075)) == TaskbarEdge.Bottom, "auto-hidden taskbar: the edge nearest to the click (bottom)");
Check(TrayFlyoutLayout.DetectEdge(screen, screen, new Point(1800, 3)) == TaskbarEdge.Top, "auto-hidden taskbar: top");
Check(TrayFlyoutLayout.DetectEdge(screen, screen, new Point(2, 500)) == TaskbarEdge.Left, "auto-hidden taskbar: left");
Check(TrayFlyoutLayout.DetectEdge(screen, screen, new Point(1917, 500)) == TaskbarEdge.Right, "auto-hidden taskbar: right");

// bottom taskbar, tray icon near the right end: the flyout sits on top of the taskbar, a gap above it, and is centred on the icon as far as the screen allows
var r = TrayFlyoutLayout.Place(new Point(1800, 1056), screen, bottom, 1f);
Check(r.Size == new Size(380, 640) && r.Bottom == 1032 - 12, "bottom 100%: size 380x640, 12 px above the taskbar");
Check(r.Right == 1920 - 12, "bottom 100%: pushed in from the right edge (the icon is near it)");
Check(Inside(r, bottom), "bottom 100%: inside the working area");
r = TrayFlyoutLayout.Place(new Point(900, 1056), screen, bottom, 1f);
Check(r.X == 900 - 190, "bottom 100%: centred on an icon in the middle");

// 150% scaling: pixel size scales, the gap scales, still inside the working area
var screen150 = new Rectangle(0, 0, 2880, 1620);
var bottom150 = new Rectangle(0, 0, 2880, 1548);
r = TrayFlyoutLayout.Place(new Point(2700, 1584), screen150, bottom150, 1.5f);
Check(r.Size == new Size(570, 960), "bottom 150%: 570x960 px");
Check(r.Bottom == 1548 - 18 && r.Right == 2880 - 18, "bottom 150%: 18 px gap");
Check(Inside(r, bottom150), "bottom 150%: inside the working area");

// top taskbar
r = TrayFlyoutLayout.Place(new Point(1800, 24), screen, top, 1f);
Check(r.Y == 48 + 12 && Inside(r, top), "top 100%: 12 px below the taskbar");

// left and right taskbars: against the bar, vertically around the icon (icons sit at the bottom: pushed up to fit)
r = TrayFlyoutLayout.Place(new Point(24, 1050), screen, left, 1f);
Check(r.X == 48 + 12 && r.Bottom == 1080 - 12 && Inside(r, left), "left 100%: 12 px right of the taskbar, kept above the screen bottom");
r = TrayFlyoutLayout.Place(new Point(1896, 1050), screen, right, 1f);
Check(r.Right == 1872 - 12 && r.Bottom == 1080 - 12 && Inside(r, right), "right 100%: 12 px left of the taskbar");
r = TrayFlyoutLayout.Place(new Point(1896, 540), screen, right, 1.5f);
Check(Inside(r, right) && r.Y == 540 - 480, "right 150%: centred vertically on an icon in the middle");

// a second monitor to the left of the primary one (negative coordinates) and above it
var second = new Rectangle(-1920, -200, 1920, 1080);
var secondWork = new Rectangle(-1920, -200, 1920, 1032);
r = TrayFlyoutLayout.Place(new Point(-100, 808), second, secondWork, 1f);
Check(Inside(r, secondWork) && r.Bottom == secondWork.Bottom - 12, "second monitor with negative coordinates: stays on that monitor");

// a screen too small for 380x640: the flyout shrinks and stays inside
var tiny = new Rectangle(0, 0, 800, 600);
var tinyWork = new Rectangle(0, 0, 800, 552);
r = TrayFlyoutLayout.Place(new Point(780, 576), tiny, tinyWork, 1f);
Check(Inside(r, tinyWork) && r.Height == 552 - 24 && r.Width == 380, "tiny screen: the height shrinks to the working area minus the gaps");
var sliver = new Rectangle(0, 0, 10, 10);
r = TrayFlyoutLayout.Place(new Point(5, 5), sliver, sliver, 1f);
Check(r.Width >= 1 && r.Height >= 1, "a degenerate screen does not throw");

// the icon far to the left of a bottom taskbar: pushed in from the left edge
r = TrayFlyoutLayout.Place(new Point(5, 1056), screen, bottom, 1f);
Check(r.X == 12, "icon at the left end: 12 px from the left edge");

Console.WriteLine(failures == 0 ? "ALL TRAY FLYOUT CHECKS PASSED" : failures + " CHECK(S) FAILED");
return failures == 0 ? 0 : 1;
