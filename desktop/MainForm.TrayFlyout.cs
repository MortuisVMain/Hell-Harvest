
using System.ComponentModel;
using System.Drawing;
using System.Runtime.InteropServices;
using System.Text.Json;
using System.Windows.Forms;

namespace TwitchDropsSentinel
{
    // Tray flyout: the one main window, shown borderless above the tray icon (380x640 DIP) with the page in its flyout view.
    // No second WebView: leaving the flyout hides the window through HideToTray, so the page is suspended again (#80).
    // Flyout bounds never reach window_state.json and never replace the saved normal or PiP state.
    public partial class MainForm
    {
        private const int GWL_EXSTYLE = -20, WS_EX_TOOLWINDOW = 0x80;
        private const long FlyoutToggleMs = 400; // a click on the icon within this time of a focus loss is the click that closes the flyout

        [DllImport("user32.dll")]
        private static extern int GetWindowLong(IntPtr hWnd, int nIndex);

        [DllImport("user32.dll")]
        private static extern int SetWindowLong(IntPtr hWnd, int nIndex, int dwNewLong);

        [DllImport("user32.dll")]
        private static extern IntPtr MonitorFromPoint(Point pt, uint dwFlags);

        [DllImport("user32.dll")]
        private static extern bool IsIconic(IntPtr hWnd);

        private const int SW_HIDE = 0;

        [StructLayout(LayoutKind.Sequential)]
        private struct WINDOWPLACEMENT
        {
            public int length, flags, showCmd;
            public Point ptMinPosition, ptMaxPosition;
            public RECT rcNormalPosition;
        }

        [DllImport("user32.dll", SetLastError = true)]
        private static extern bool GetWindowPlacement(IntPtr hWnd, ref WINDOWPLACEMENT lpwndpl);

        [DllImport("user32.dll", SetLastError = true)]
        private static extern bool SetWindowPlacement(IntPtr hWnd, ref WINDOWPLACEMENT lpwndpl);

        [DllImport("shcore.dll")]
        private static extern int GetDpiForMonitor(IntPtr hMonitor, int dpiType, out uint dpiX, out uint dpiY);

        private bool _flyoutMode;
        private Rectangle _flyoutSavedBounds;
        private FormWindowState _flyoutSavedState;
        private bool _flyoutSavedTopMost;
        private Point _flyoutAnchor;
        private long _flyoutFocusLostTick = -FlyoutToggleMs;
        private System.Windows.Forms.Timer? _flyoutClickTimer;
        private System.Windows.Forms.Timer? _flyoutFocusTimer;

        /// <summary>Left click on the tray icon: close an open flyout, activate a visible window, otherwise open the flyout once it is clear that no second click follows.</summary>
        private void OnTrayClick()
        {
            if (_flyoutMode) { CloseFlyout(); return; }
            if (IsShownOnScreen()) { RestoreFromTray(); return; }
            if (Environment.TickCount64 - _flyoutFocusLostTick < FlyoutToggleMs) return;
            _flyoutAnchor = Cursor.Position;
            if (_flyoutClickTimer == null)
            {
                _flyoutClickTimer = new System.Windows.Forms.Timer();
                _flyoutClickTimer.Tick += (s, e) => { _flyoutClickTimer?.Stop(); ShowFlyout(_flyoutAnchor); };
            }
            _flyoutClickTimer.Interval = Math.Max(50, SystemInformation.DoubleClickTime);
            _flyoutClickTimer.Start();
        }

        private void OnTrayDoubleClick()
        {
            _flyoutClickTimer?.Stop();
            RestoreFromTray();
        }

        private static float ScaleAt(Point point, float fallback)
        {
            try
            {
                IntPtr monitor = MonitorFromPoint(point, (uint)MONITOR_DEFAULTTONEAREST);
                if (monitor != IntPtr.Zero && GetDpiForMonitor(monitor, 0, out uint dpiX, out _) == 0 && dpiX > 0) return Math.Max(1f, dpiX / 96f);
            }
            catch (Exception ex) when (ex is DllNotFoundException or EntryPointNotFoundException)
            {
                LogDesktopError("flyout: the monitor DPI is unavailable, using the window's", ex);
            }
            return fallback;
        }

        private void SetToolWindowStyle(bool on)
        {
            int style = GetWindowLong(Handle, GWL_EXSTYLE);
            int next = on ? style | WS_EX_TOOLWINDOW : style & ~WS_EX_TOOLWINDOW;
            if (next != style) SetWindowLong(Handle, GWL_EXSTYLE, next); // no handle re-creation; the window is hidden, so the taskbar button never appears
        }

        /// <summary>Sets where a minimised window comes back to, keeping it hidden and minimised.</summary>
        private void SetRestoreRect(Rectangle rect)
        {
            var wp = new WINDOWPLACEMENT { length = Marshal.SizeOf<WINDOWPLACEMENT>() };
            if (!GetWindowPlacement(Handle, ref wp))
            {
                LogDesktopError("flyout: GetWindowPlacement", new Win32Exception(Marshal.GetLastWin32Error()));
                return;
            }
            // screen coordinates, not workspace ones: the window already has WS_EX_TOOLWINDOW
            wp.rcNormalPosition = new RECT { Left = rect.Left, Top = rect.Top, Right = rect.Right, Bottom = rect.Bottom };
            wp.showCmd = SW_HIDE;
            if (!SetWindowPlacement(Handle, ref wp))
                LogDesktopError("flyout: SetWindowPlacement", new Win32Exception(Marshal.GetLastWin32Error()));
        }

        private void PlaceFlyout(Rectangle rect) =>
            SetWindowPos(Handle, IntPtr.Zero, rect.X, rect.Y, rect.Width, rect.Height, SWP_NOZORDER | SWP_NOACTIVATE);

        /// <summary>Re-places the flyout for another monitor DPI (WM_DPICHANGED): same anchor, size from the new scale.</summary>
        private void ReplaceFlyoutForDpi(float scale)
        {
            var screen = Screen.FromPoint(_flyoutAnchor);
            PlaceFlyout(TrayFlyoutLayout.Place(_flyoutAnchor, screen.Bounds, screen.WorkingArea, scale));
        }

        private void PostFlyoutMode(bool enabled, string? tab = null)
        {
            string json = JsonSerializer.Serialize(new { type = "FLYOUT_MODE", enabled, tab });
            try { _webView?.CoreWebView2?.PostWebMessageAsJson(json); }
            catch (Exception ex) when (ex is InvalidOperationException or ObjectDisposedException or COMException)
            {
                LogDesktopError("flyout: the page was not told the mode", ex); // OnPageReady tells it again after a reload
            }
        }

        private void ShowFlyout(Point anchor)
        {
            try
            {
                if (_isShuttingDown || IsDisposed || _flyoutMode) return;
                if (IsShownOnScreen()) { RestoreFromTray(); return; } // the window came back while the double-click time ran
                var screen = Screen.FromPoint(anchor);
                float scale = ScaleAt(anchor, Math.Max(1f, DeviceDpi / 96f));
                var rect = TrayFlyoutLayout.Place(anchor, screen.Bounds, screen.WorkingArea, scale);

                _flyoutSavedState = _lastNonMinimizedState;
                _flyoutSavedBounds = WindowState == FormWindowState.Normal ? Bounds : RestoreBounds;
                _flyoutSavedTopMost = TopMost;
                _flyoutAnchor = anchor;
                _flyoutMode = true;
                _trayHintShown = true; // the user knows where the app is: no "hidden in the tray" balloon when the flyout closes

                MinimumSize = Size.Empty;
                Padding = Padding.Empty;
                WindowState = FormWindowState.Normal;
                SetToolWindowStyle(true);
                TopMost = true;
                PlaceFlyout(rect);

                _ = EnsureWebViewAsync();
                SetControllerVisible(true);
                if (_webView?.CoreWebView2 != null)
                {
                    SetWebViewMemoryTarget(Microsoft.Web.WebView2.Core.CoreWebView2MemoryUsageTargetLevel.Normal);
                    if (_webView.CoreWebView2.IsSuspended) _webView.CoreWebView2.Resume();
                    _webView.CoreWebView2.PostWebMessageAsJson("{\"type\":\"WAKEUP_SYNC\"}");
                }
                PostFlyoutMode(true);

                // hidden after Win+D / Win+M, or since a --minimized start, the window is still iconic: point its restore position at
                // the flyout while it is hidden, then restore it, as RestoreFromTray does (no frame at the old bounds)
                if (IsIconic(Handle)) SetRestoreRect(rect);
                Show();
                if (IsIconic(Handle)) ShowWindow(Handle, SW_RESTORE);
                PlaceFlyout(rect); // a first Show (or the restore) may move the window to its start position
                SetForegroundWindow(Handle);
                Activate();
                _webView?.Focus();

                if (_flyoutFocusTimer == null)
                {
                    _flyoutFocusTimer = new System.Windows.Forms.Timer { Interval = 500 };
                    _flyoutFocusTimer.Tick += (s, e) =>
                    {
                        _flyoutFocusTimer?.Stop();
                        if (_flyoutMode && !ReferenceEquals(Form.ActiveForm, this)) CloseFlyout(); // Windows refused the focus: no Deactivate will ever come
                    };
                }
                _flyoutFocusTimer.Start();
            }
            catch (Exception ex)
            {
                LogDesktopError("ShowFlyout", ex);
                if (_flyoutMode) CloseFlyout();
            }
        }

        private void LeaveFlyoutMode(string? tab)
        {
            _flyoutMode = false;
            _flyoutFocusTimer?.Stop();
            PostFlyoutMode(false, tab);
        }

        /// <summary>The window is hidden here: puts back the bounds, minimum size, topmost flag and taskbar presence the flyout replaced.</summary>
        private void RestoreWindowAfterFlyout()
        {
            SetToolWindowStyle(false);
            TopMost = _flyoutSavedTopMost;
            MinimumSize = Size.Empty;
            if (IsVisibleOnAnyScreen(_flyoutSavedBounds))
            {
                Bounds = _flyoutSavedBounds;
                // a move across DPI replaces the size with the scaled one Windows suggests; the window is on the right monitor now, so apply it again
                if (Bounds != _flyoutSavedBounds) Bounds = _flyoutSavedBounds;
            }
            float scale = Math.Max(1f, DeviceDpi / 96f);
            MinimumSize = _isPipMode ? PipMinSize(scale) : new Size((int)Math.Round(1000 * scale), (int)Math.Round(650 * scale));
            if (_flyoutSavedState == FormWindowState.Maximized) WindowState = FormWindowState.Maximized; // as it was before the flyout; the window is hidden
            _lastNonMinimizedState = _flyoutSavedState;
        }

        /// <summary>Esc, a lost focus, a second click on the icon: back to the tray through HideToTray, the minimise-to-tray path (the page is suspended again).</summary>
        private void CloseFlyout()
        {
            if (!_flyoutMode) return;
            LeaveFlyoutMode(null);
            Hide();
            RestoreWindowAfterFlyout(); // before the suspend starts: the resize messages reach a running page
            HideToTray();
        }

        /// <summary>"Open" and "Giveaways" in the flyout: the normal window with its saved bounds, optionally on a tab, optionally starting the Twitch sign-in.</summary>
        private void OpenFromFlyout(string? tab, string? then)
        {
            if (!_flyoutMode) return;
            if (tab != "giveaways") tab = null;
            LeaveFlyoutMode(tab);
            Hide(); // the taskbar button comes back with the next Show
            RestoreWindowAfterFlyout();
            RestoreFromTray();
            if (then == "twitch_login") _ = RunTwitchBrowserLoginAsync();
        }

        protected override void OnDeactivate(EventArgs e)
        {
            base.OnDeactivate(e);
            if (!_flyoutMode) return;
            _flyoutFocusLostTick = Environment.TickCount64;
            BeginInvoke(new Action(CloseFlyout));
        }

        protected override bool ProcessCmdKey(ref Message msg, Keys keyData)
        {
            if (_flyoutMode && keyData == Keys.Escape)
            {
                BeginInvoke(new Action(CloseFlyout));
                return true;
            }
            return base.ProcessCmdKey(ref msg, keyData);
        }
    }
}
