using System;

using System.Diagnostics;

using System.Drawing;

using System.IO;

using System.Reflection;

using System.Runtime.InteropServices;

using System.Text;

using System.Text.Json;

using System.Threading.Tasks;

using System.Windows.Forms;

using Microsoft.Web.WebView2.Core;

using Microsoft.Web.WebView2.WinForms;

using System.Collections.Generic;

using System.Linq;

using System.Management;



namespace TwitchDropsSentinel

{

    public partial class MainForm : Form

    {

        [DllImport("dwmapi.dll", PreserveSig = true)]

        private static extern int DwmSetWindowAttribute(IntPtr hwnd, int attr, ref int attrValue, int attrSize);



        [DllImport("user32.dll", SetLastError = true)]

        private static extern bool LockWorkStation();



        [DllImport("powrprof.dll", SetLastError = true)]

        private static extern bool SetSuspendState(bool hibernate, bool forceCritical, bool disableWakeEvent);



        [DllImport("user32.dll", CharSet = CharSet.Auto)]

        private static extern IntPtr SendMessage(IntPtr hWnd, uint msg, IntPtr wParam, IntPtr lParam);



        private const uint WM_SETICON = 0x0080;

        private static readonly IntPtr ICON_SMALL = IntPtr.Zero;

        private static readonly IntPtr ICON_BIG = new IntPtr(1);



        private const int DWMWA_USE_IMMERSIVE_DARK_MODE = 20;

        private const int DWMWA_BORDER_COLOR = 34;

        private const int DWMWA_CAPTION_COLOR = 35;

        private const int DWMWA_TEXT_COLOR = 36;

        private const int DWMWA_WINDOW_CORNER_PREFERENCE = 33;

        private const int DWMWCP_ROUND = 2;



        [DllImport("user32.dll")]

        public static extern bool ReleaseCapture();



        [DllImport("dwmapi.dll")]

        private static extern int DwmExtendFrameIntoClientArea(IntPtr hWnd, ref MARGINS pMarInset);



        [StructLayout(LayoutKind.Sequential)]

        private struct MARGINS

        {

            public int cxLeftWidth;

            public int cxRightWidth;

            public int cyTopHeight;

            public int cyBottomHeight;

        }



        private const int WM_NCLBUTTONDOWN = 0xA1;

        private const int HTCAPTION = 0x2;

        private const int WM_NCHITTEST = 0x84;

        private const int HTCLIENT = 1;

        private const int HTLEFT = 10;

        private const int HTRIGHT = 11;

        private const int HTTOP = 12;

        private const int HTTOPLEFT = 13;

        private const int HTTOPRIGHT = 14;

        private const int HTBOTTOM = 15;

        private const int HTBOTTOMLEFT = 16;

        private const int HTBOTTOMRIGHT = 17;



        [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Auto)]

        public struct PHYSICAL_MONITOR

        {

            public IntPtr hPhysicalMonitor;

            [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 128)]

            public string szPhysicalMonitorDescription;

        }



        public delegate bool MonitorEnumProc(IntPtr hMonitor, IntPtr hdcMonitor, ref RECT lprcMonitor, IntPtr dwData);



        [StructLayout(LayoutKind.Sequential)]

        public struct RECT

        {

            public int Left;

            public int Top;

            public int Right;

            public int Bottom;

        }



        [StructLayout(LayoutKind.Sequential)]

        public struct POINT

        {

            public int x;

            public int y;

            public POINT(int x, int y) { this.x = x; this.y = y; }

        }



        [StructLayout(LayoutKind.Sequential)]

        public struct MINMAXINFO

        {

            public POINT ptReserved;

            public POINT ptMaxSize;

            public POINT ptMaxPosition;

            public POINT ptMinTrackSize;

            public POINT ptMaxTrackSize;

        }



        [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Auto)]

        public struct MONITORINFO

        {

            public int cbSize;

            public RECT rcMonitor;

            public RECT rcWork;

            public uint dwFlags;

        }



        [DllImport("user32.dll", SetLastError = true)]

        private static extern bool SetWindowPos(IntPtr hWnd, IntPtr hWndInsertAfter, int X, int Y, int cx, int cy, uint uFlags);



        [DllImport("user32.dll")]
        private static extern uint GetDpiForWindow(IntPtr hWnd);

        [DllImport("user32.dll")]
        private static extern IntPtr MonitorFromWindow(IntPtr hwnd, uint dwFlags);



        [DllImport("user32.dll", SetLastError = true)]

        private static extern bool GetMonitorInfo(IntPtr hMonitor, ref MONITORINFO lpmi);



        private const int WM_MOVE = 0x0003;

        private const int WM_SIZE = 0x0005;

        private const int WM_GETMINMAXINFO = 0x0024;

        private const int WM_WINDOWPOSCHANGED = 0x0047;

        private const int WM_DPICHANGED = 0x02E0;
        private const int WM_EXITSIZEMOVE = 0x0232;



        private const uint SWP_NOSIZE = 0x0001;

        private const uint SWP_NOMOVE = 0x0002;

        private const uint SWP_NOZORDER = 0x0004;

        private const uint SWP_NOACTIVATE = 0x0010;

        private const uint SWP_FRAMECHANGED = 0x0020;

        private const uint SWP_NOOWNERZORDER = 0x0200;

        private const int MONITOR_DEFAULTTONEAREST = 2;



        [DllImport("user32.dll")]

        private static extern int GetSystemMetrics(int nIndex);



        private const int SM_CXSIZEFRAME = 32;

        private const int SM_CYSIZEFRAME = 33;

        private const int SM_CXPADDEDBORDER = 92;



        [DllImport("user32.dll")]

        public static extern bool EnumDisplayMonitors(IntPtr hdc, IntPtr lprcClip, MonitorEnumProc lpfnEnum, IntPtr dwData);



        [DllImport("kernel32.dll", SetLastError = true)]

        public static extern uint SetThreadExecutionState(uint esFlags);



        public const uint ES_CONTINUOUS = 0x80000000;

        public const uint ES_SYSTEM_REQUIRED = 0x00000001;

        public const uint ES_AWAYMODE_REQUIRED = 0x00000040;



        [DllImport("dxva2.dll", SetLastError = true)]

        [return: MarshalAs(UnmanagedType.Bool)]

        public static extern bool GetNumberOfPhysicalMonitorsFromHMONITOR(IntPtr hMonitor, out uint pdwNumberOfPhysicalMonitors);



        [DllImport("dxva2.dll", SetLastError = true)]

        [return: MarshalAs(UnmanagedType.Bool)]

        public static extern bool GetPhysicalMonitorsFromHMONITOR(IntPtr hMonitor, uint dwPhysicalMonitorArraySize, [Out] PHYSICAL_MONITOR[] pPhysicalMonitorArray);



        [DllImport("dxva2.dll", SetLastError = true)]

        [return: MarshalAs(UnmanagedType.Bool)]

        public static extern bool GetMonitorBrightness(IntPtr hMonitor, out uint pdwMinimumBrightness, out uint pdwCurrentBrightness, out uint pdwMaximumBrightness);



        [DllImport("dxva2.dll", SetLastError = true)]

        [return: MarshalAs(UnmanagedType.Bool)]

        public static extern bool SetMonitorBrightness(IntPtr hMonitor, uint dwNewBrightness);



        [DllImport("dxva2.dll", SetLastError = true)]

        [return: MarshalAs(UnmanagedType.Bool)]

        public static extern bool DestroyPhysicalMonitors(uint dwPhysicalMonitorArraySize, [In] PHYSICAL_MONITOR[] pPhysicalMonitorArray);

        [DllImport("user32.dll", SetLastError = true)]

        private static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);

        [DllImport("user32.dll", SetLastError = true)]

        private static extern bool RegisterHotKey(IntPtr hWnd, int id, uint fsModifiers, uint vk);

        [DllImport("user32.dll", SetLastError = true)]

        private static extern bool UnregisterHotKey(IntPtr hWnd, int id);

        public const int HOTKEY_ID_BLACKOUT = 9001;
        public const int HOTKEY_ID_RESTORE = 9002;
        public const uint MOD_ALT = 0x0001;
        public const uint MOD_SHIFT = 0x0004;
        public const uint VK_BACK = 0x08;



        [DllImport("user32.dll", SetLastError = true)]

        private static extern bool SetForegroundWindow(IntPtr hWnd);



        private const int SW_RESTORE = 9;

        private const int SW_MAXIMIZE = 3;



        private readonly WebView2 _webView;

        private NotifyIcon? _trayIcon;

        private Process? _pythonBackendProcess;

        private System.Windows.Forms.Timer? _backendWatchdogTimer;
        private readonly BackendRestartPolicy _restartPolicy = new(); // the only owner of "start or restart the service"; MainForm executes its decisions on the UI thread
        private readonly HashSet<int> _killedByUs = new(); // UI thread only: pids closed on purpose, their Exited is not a crash
        private readonly BackendStartLog _backendStarts = new();
        private readonly PageCrashGate _pageCrashes = new();
        private DateTime? _loggedBackoff;
        private bool _watchdogBusy;

        private volatile bool _isShuttingDown = false;

        private volatile bool _isForceClosing = false;
        private string _closeAction = "ask"; // ask | tray | exit
        private bool _closeDialogOpen;

        private FormWindowState _lastNonMinimizedState = FormWindowState.Normal;

        private readonly List<BlackoutOverlayForm> _activeBlackoutForms = new();

        private Rectangle _savedBoundsBeforePip;

        private bool _isPipMode = false;

        private bool _wasMaximizedBeforePip;

        // Mini-window size in DIP: the one place it is defined (tools/check_pip_layout.cjs reads PipWidthDip / PipHeightDip from here)
        private const int PipWidthDip = 560, PipHeightDip = 247, PipMinWidthDip = 320, PipMinHeightDip = 247;

        private static Size PipSize(float dpiScale) => new Size((int)Math.Round(PipWidthDip * dpiScale), (int)Math.Round(PipHeightDip * dpiScale));

        private static Size PipMinSize(float dpiScale) => new Size((int)Math.Round(PipMinWidthDip * dpiScale), (int)Math.Round(PipMinHeightDip * dpiScale));



        private class WindowStateConfig

        {

            public int X { get; set; }

            public int Y { get; set; }

            public int Width { get; set; }

            public int Height { get; set; }

            public bool IsMaximized { get; set; }

        }



        private static string GetWindowStateFilePath()

        {

            string dataDir = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "data");

            if (!Directory.Exists(dataDir))

            {

                Directory.CreateDirectory(dataDir);

            }

            return Path.Combine(dataDir, "window_state.json");

        }



        // A saved window rectangle is usable only when at least 200x200 px of it lies on a connected screen.
        private static bool IsVisibleOnAnyScreen(Rectangle bounds)

        {

            foreach (var screen in Screen.AllScreens)

            {

                Rectangle intersection = Rectangle.Intersect(screen.WorkingArea, bounds);

                if (intersection.Width >= 200 && intersection.Height >= 200) return true;

            }

            return false;

        }



        private void LoadWindowState()

        {

            try

            {

                string stateFile = GetWindowStateFilePath();

                if (File.Exists(stateFile))

                {

                    string json = File.ReadAllText(stateFile);

                    var state = JsonSerializer.Deserialize<WindowStateConfig>(json);

                    if (state != null && state.Width >= 1000 && state.Height >= 650)

                    {

                        Rectangle savedBounds = new Rectangle(state.X, state.Y, state.Width, state.Height);

                        if (IsVisibleOnAnyScreen(savedBounds))

                        {

                            StartPosition = FormStartPosition.Manual;

                            Bounds = savedBounds;

                            if (state.IsMaximized)

                            {

                                WindowState = FormWindowState.Maximized;

                            }

                            return;

                        }

                    }

                }

            }

            catch (Exception ex)

            {

                Debug.WriteLine($"Failed to load window state: {ex.Message}");

            }



            // Spacious and comfortable initial default size

            Rectangle workingArea = Screen.PrimaryScreen?.WorkingArea ?? new Rectangle(0, 0, 1920, 1080);

            int defaultWidth = Math.Min(1580, (int)(workingArea.Width * 0.92));

            int defaultHeight = Math.Min(980, (int)(workingArea.Height * 0.90));

            ClientSize = new Size(defaultWidth, defaultHeight);

            StartPosition = FormStartPosition.CenterScreen;

        }



        // One HttpClient for the whole host (a client per call burns a socket and a handler each time). The timeout is per request,
        // through a CancellationTokenSource, because HttpClient.Timeout is global. The token is constant for the run.
        private static readonly System.Net.Http.HttpClient HostHttp = CreateHostHttp();

        private static System.Net.Http.HttpClient CreateHostHttp()
        {
            var client = LoopbackHttp.Create(Timeout.InfiniteTimeSpan);
            client.DefaultRequestHeaders.Add(LocalApiToken.HeaderName, LocalApiToken.Current);
            return client;
        }

        // A drag fires Move dozens of times a second; the position is written once, when the window has been still for 500 ms.
        private readonly WindowSaveDebounce _moveSaveDebounce = new(TimeSpan.FromMilliseconds(500));
        private System.Windows.Forms.Timer? _moveSaveTimer;

        private void OnWindowMoved()
        {
            if (WindowState != FormWindowState.Normal || _isPipMode || _flyoutMode) return;
            _moveSaveDebounce.Touch(DateTime.UtcNow);
            if (_moveSaveTimer == null)
            {
                _moveSaveTimer = new System.Windows.Forms.Timer { Interval = 250 };
                _moveSaveTimer.Tick += (s, e) =>
                {
                    if (_moveSaveDebounce.IsDue(DateTime.UtcNow))
                    {
                        _moveSaveTimer?.Stop();
                        SaveWindowState();
                    }
                };
            }
            _moveSaveTimer.Start();
        }

        /// <summary>Tells WebView2 how much memory the page may keep: Low while hidden in the tray, Normal when shown again.</summary>
        private void SetWebViewMemoryTarget(Microsoft.Web.WebView2.Core.CoreWebView2MemoryUsageTargetLevel level)
        {
            try
            {
                if (_webView?.CoreWebView2 != null) _webView.CoreWebView2.MemoryUsageTargetLevel = level;
            }
            catch (Exception ex) when (ex is System.Runtime.InteropServices.COMException or NotImplementedException or NotSupportedException or InvalidCastException)
            {
                LogDesktopError($"SetWebViewMemoryTarget({level}): the installed WebView2 runtime does not support it", ex);
            }
        }

        private void SaveWindowState()

        {

            _moveSaveDebounce.Flush(); // a save from any path covers the pending Move save
            _moveSaveTimer?.Stop();

            try

            {

                if (WindowState == FormWindowState.Minimized) return;



                // In PiP the window is the small mini-window: persist the state it will return to, never the PiP bounds.
                // In the flyout persist what it returns to (an exit while it is open still saves the real window), never the flyout bounds.
                bool isMaximized = _isPipMode ? _wasMaximizedBeforePip : _flyoutMode ? _flyoutSavedState == FormWindowState.Maximized : (WindowState == FormWindowState.Maximized);

                Rectangle boundsToSave = _isPipMode ? _savedBoundsBeforePip : _flyoutMode ? _flyoutSavedBounds : (isMaximized ? RestoreBounds : Bounds);



                if (boundsToSave.Width < 800 || boundsToSave.Height < 600) return;



                var state = new WindowStateConfig

                {

                    X = boundsToSave.X,

                    Y = boundsToSave.Y,

                    Width = boundsToSave.Width,

                    Height = boundsToSave.Height,

                    IsMaximized = isMaximized

                };



                string stateFile = GetWindowStateFilePath();

                string json = JsonSerializer.Serialize(state, new JsonSerializerOptions { WriteIndented = true });

                File.WriteAllText(stateFile, json);

            }

            catch (Exception ex)

            {

                Debug.WriteLine($"Failed to save window state: {ex.Message}");

            }

        }



        private volatile string _lastDiagnosticsReport = ""; // the sanitized report of the newest check: the "For developer" actions write this one
        private volatile bool _pageReady;                    // the page has told it listens (APP_READY)
        private volatile bool _pendingOpenHealth;            // a toast click arrived before the page was ready
        private readonly HealthExport.ExportGuard _exportGuard = new(); // one run per "For developer" action at a time



        public MainForm(bool startMinimized = false, bool openHealthCenter = false)

        {

            _brightnessDebouncer = new BrightnessDebouncer(
                (span, ct) => Task.Delay(span, ct),
                (id, level) => { lock (_brightnessDebounceLock) { return SetHardwareBrightness(id, level); } },
                ex => LogDesktopError("запись яркости монитора", ex));

            _startHiddenPending = startMinimized;
            _pendingOpenHealth = openHealthCenter;

            Text = "Hell Harvest";

            MinimumSize = new Size(1180, 750);

            BackColor = Color.FromArgb(5, 6, 8);

            FormBorderStyle = FormBorderStyle.None; // Frameless Luxury Window

            Padding = new Padding(3);



            // Load and restore previous window size & position

            LoadWindowState();
            LoadShellSettings();



            // Load app icon safely

            LoadAppIcon();



            // System tray icon initialization

            InitializeTrayIcon();



            // Ensure background Python service is active

            EnsurePythonBackendRunning();



            // Start continuous background watchdog to resurrect backend if it ever crashes/stops

            StartBackendWatchdog();



            _webView = new WebView2

            {

                Dock = DockStyle.Fill,

                DefaultBackgroundColor = Color.FromArgb(5, 6, 8)

            };

            Controls.Add(_webView);



            KeyPreview = true;

            KeyDown += (s, e) =>

            {

                if (e.KeyCode == Keys.F5)

                {

                    _webView?.CoreWebView2?.Reload();

                }

            };



            ResizeEnd += (s, e) => SaveWindowState();

            Move += (s, e) => OnWindowMoved();



            // A normal start loads the UI now; a --minimized start never shows the window (SetVisibleCore) and loads it on the first restore from the tray
            Shown += async (s, e) => await EnsureWebViewAsync();

        }

        private bool _startHiddenPending;
        private Task? _webViewInit;

        /// <summary>Starts WebView2 once (UI thread only): the first call wins, later calls get the same task.</summary>
        private Task EnsureWebViewAsync()
        {
            if (_webViewInit is { IsCompleted: true } && _webView?.CoreWebView2 == null) _webViewInit = null; // a failed start is retried on the next show
            return _webViewInit ??= InitializeWebViewAsync();
        }

        /// <summary>--minimized: the first Show request is swallowed, the handle is still created (hotkeys, wake messages, dimmer need it) and the form never flashes.</summary>
        protected override void SetVisibleCore(bool value)
        {
            if (_startHiddenPending && value)
            {
                _startHiddenPending = false;
                if (!IsHandleCreated) CreateHandle();
                base.SetVisibleCore(false);
                return;
            }
            base.SetVisibleCore(value);
        }



        private void StartBackendWatchdog()

        {

            _backendWatchdogTimer = new System.Windows.Forms.Timer();

            _backendWatchdogTimer.Interval = 4000; // Check every 4 seconds

            _backendWatchdogTimer.Tick += async (s, e) =>

            {

                if (_watchdogBusy) return; // a check can outlast the tick interval; overlapping checks would count one failure twice
                _watchdogBusy = true;
                try

                {

                    if (_isShuttingDown || IsDisposed) return;

                    bool isAlive = await CheckBackendAliveAsync();
                    if (_isShuttingDown || IsDisposed) return;

                    // A slow but running service is not dead: restarting it starts the Twitch sign-in over with a new code
                    // and a new browser tab. The policy waits out the start grace and several missed checks before it kills anything.
                    NotifyBackendExitIfAny(); // fallback for an Exited event that could not be delivered
                    ApplyRestartDecision(_restartPolicy.OnHealthCheck(isAlive, DateTime.UtcNow));

                }

                catch (Exception ex)

                {

                    Debug.WriteLine($"Hell Harvest Watchdog Tick error: {ex.Message}");

                }
                finally
                {
                    _watchdogBusy = false;
                }

            };

            _backendWatchdogTimer.Start();

        }



        /// <summary>Liveness probe (see ServiceProbe): safe to block the UI thread on.</summary>
        private static Task<System.Net.Http.HttpResponseMessage> ProbeServiceAsync(CancellationToken ct) =>
            ServiceProbe.ProbeAsync(HostHttp, "http://127.0.0.1:28492", ct);

        private async Task<bool> CheckBackendAliveAsync()

        {

            try

            {

                using var cts = new CancellationTokenSource(TimeSpan.FromSeconds(3));
                using var res = await ProbeServiceAsync(cts.Token);

                if (!res.IsSuccessStatusCode)
                {
                    NoteProbe(false, ServiceProbe.DescribeStatus(res.StatusCode));
                    return false;
                }

                try
                {
                    if (_trayIcon != null)
                    {
                        string json = await res.Content.ReadAsStringAsync();
                        using var doc = JsonDocument.Parse(json);
                        var root = doc.RootElement;
                        string tip = "Hell Harvest";
                        if (root.TryGetProperty("hardware", out var hw) && hw.ValueKind == JsonValueKind.Object &&
                            hw.TryGetProperty("is_paused", out var pausedProp) && pausedProp.ValueKind == JsonValueKind.True)
                        {
                            tip = "Hell Harvest • На паузе";
                        }
                        else if (root.TryGetProperty("active_drop", out var drop) && drop.ValueKind == JsonValueKind.Object)
                        {
                            string game = drop.TryGetProperty("game", out var gProp) && gProp.ValueKind == JsonValueKind.String ? gProp.GetString() ?? "" : "";
                            int pct = drop.TryGetProperty("progress_percent", out var pProp) && pProp.ValueKind == JsonValueKind.Number ? pProp.GetInt32() : 0;
                            if (!string.IsNullOrWhiteSpace(game))
                            {
                                tip = $"Hell Harvest • {game} ({pct}%)";
                            }
                        }
                        else
                        {
                            tip = "Hell Harvest • Ожидание дропов";
                        }
                        if (tip.Length > 63) tip = tip.Substring(0, 62) + "…";
                        if (_trayIcon.Text != tip) _trayIcon.Text = tip;
                    }
                }
                catch { }

                NoteProbe(true, null);
                return true;

            }

            catch (Exception ex)

            {

                NoteProbe(false, ServiceProbe.Describe(ex));
                return false;

            }

        }

        private readonly ProbeFailureStreak _probeStreak = new();

        /// <summary>Logs the first failed probe of a streak and the end of the streak, not every 4-second tick.</summary>
        private void NoteProbe(bool ok, string? reason)
        {
            string? line = _probeStreak.Record(ok, reason);
            if (line != null) LogDesktopError("service probe", new InvalidOperationException(line));
        }

        private static void CleanupStalePort28492()
        {
            try
            {
                var listeners = System.Net.NetworkInformation.IPGlobalProperties.GetIPGlobalProperties()
                    .GetActiveTcpListeners();
                if (!listeners.Any(ep => ep.Port == 28492)) return;

                var psi = new ProcessStartInfo
                {
                    FileName = "cmd.exe",
                    Arguments = "/c netstat -ano -p tcp | findstr :28492",
                    CreateNoWindow = true,
                    UseShellExecute = false,
                    RedirectStandardOutput = true
                };
                using var proc = Process.Start(psi);
                if (proc == null) return;
                string output = proc.StandardOutput.ReadToEnd();
                proc.WaitForExit(2000);

                foreach (string line in output.Split(new[] { '\r', '\n' }, StringSplitOptions.RemoveEmptyEntries))
                {
                    if (line.Contains("LISTENING"))
                    {
                        var parts = line.Trim().Split(new[] { ' ' }, StringSplitOptions.RemoveEmptyEntries);
                        if (parts.Length >= 5 && int.TryParse(parts[parts.Length - 1], out int pid) && pid > 0)
                        {
                            try
                            {
                                var staleProc = Process.GetProcessById(pid);
                                if (!staleProc.HasExited && staleProc.ProcessName.ToLowerInvariant().Contains("python"))
                                {
                                    staleProc.Kill(true);
                                    staleProc.WaitForExit(1500);
                                }
                            }
                            catch { }
                        }
                    }
                }
            }
            catch { }
        }



        /// <summary>Startup only: starts the service when nothing answers and nothing is tracked. A running service is never killed here.</summary>
        private void EnsurePythonBackendRunning()
        {
            if (_isShuttingDown || IsDisposed) return;
            bool answers = false;
            try
            {
                using var cts = new CancellationTokenSource(TimeSpan.FromMilliseconds(400));
                using var res = ProbeServiceAsync(cts.Token).GetAwaiter().GetResult();
                answers = res.IsSuccessStatusCode;
            }
            catch (Exception ex) when (ex is System.Net.Http.HttpRequestException or TaskCanceledException)
            {
                Debug.WriteLine($"Hell Harvest: service does not answer at startup: {ex.Message}");
            }
            ApplyRestartDecision(_restartPolicy.OnHealthCheck(answers, DateTime.UtcNow));
        }

        /// <summary>Executes a decision of the restart policy. UI thread only; every start is reported back to the policy.</summary>
        private void ApplyRestartDecision(RestartDecision decision)
        {
            if (_isShuttingDown || IsDisposed) return;
            switch (decision.Action)
            {
                case RestartAction.KillAndStart:
                    Debug.WriteLine($"Hell Harvest Watchdog: restarting the service ({decision.Reason})");
                    bool oldGone = KillTrackedBackend();
                    StartBackendProcess(decision.CleanStalePort || !oldGone); // a survivor holds the port: clear it, or the new one cannot bind
                    break;
                case RestartAction.Start:
                    Debug.WriteLine($"Hell Harvest Watchdog: starting the service ({decision.Reason})");
                    StartBackendProcess(decision.CleanStalePort);
                    break;
                case RestartAction.Backoff:
                    if (_loggedBackoff != decision.Until) // the watchdog sees the same pause every 4 s: log it once
                    {
                        _loggedBackoff = decision.Until;
                        LogDesktopError("service restarts paused", new InvalidOperationException($"{decision.Reason}; no restart until {decision.Until:HH:mm:ss} UTC"));
                    }
                    break;
            }
        }

        /// <summary>Closes the tracked process; true when it is gone. Never throws: the policy already counts a start in flight, so the start must follow.</summary>
        private bool KillTrackedBackend()
        {
            var old = _pythonBackendProcess;
            if (old == null) return true;
            try
            {
                if (old.HasExited) return true;
                _killedByUs.Add(old.Id); // marked before the Kill so its Exited is never taken for a crash
                old.Kill(true);
                return old.WaitForExit(1500);
            }
            catch (Exception ex) // AggregateException from a tree kill included
            {
                LogDesktopError("closing the stalled service", ex);
                return false;
            }
        }

        private void StartBackendProcess(bool cleanStalePort)
        {
            bool reported = false;
            try
            {
                try { _pythonBackendProcess?.Dispose(); }
                catch (InvalidOperationException ex) { LogDesktopError("disposing the previous service process", ex); }
                _pythonBackendProcess = null;

                // only on a cold start or after a crash pause, when nothing of ours is running: never right after our own start
                if (cleanStalePort) CleanupStalePort28492();

                var backend = ServiceDiagnostics.ResolveBackend(AppDomain.CurrentDomain.BaseDirectory, Directory.GetCurrentDirectory());
                string? scriptPath = backend.ScriptPath;
                if (scriptPath == null)
                {
                    LogDesktopError("service start", new FileNotFoundException("core\\sentinel_service.py was not found"));
                    return;
                }
                string projectRoot = backend.ProjectRoot;
                string pythonExe = backend.PythonExe;
                var psi = new ProcessStartInfo
                {
                    FileName = pythonExe,
                    Arguments = $"-X utf8 \"{scriptPath}\"",
                    WorkingDirectory = projectRoot,
                    CreateNoWindow = true,
                    UseShellExecute = false,
                    RedirectStandardOutput = true,
                    RedirectStandardError = true,
                    StandardOutputEncoding = Encoding.UTF8,
                    StandardErrorEncoding = Encoding.UTF8
                };
                psi.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";
                psi.EnvironmentVariables["PYTHONUTF8"] = "1";
                psi.EnvironmentVariables["PYTHONUNBUFFERED"] = "1";
                psi.EnvironmentVariables["SENTINEL_HOSTED"] = "1"; // the host writes stdout to sentinel_stdout.log: the service keeps its records in sentinel_service.log only
                psi.EnvironmentVariables[LocalApiToken.EnvName] = LocalApiToken.Current; // environment only: never the command line, a file or a log

                _pythonBackendProcess = Process.Start(psi);
                var proc = _pythonBackendProcess;
                if (proc == null) return;
                int pid = proc.Id;
                _restartPolicy.OnStarted(pid, DateTime.UtcNow);
                reported = true;
                _backendStarts.Record();

                ChildProcessTracker.AddProcess(proc);
                proc.EnableRaisingEvents = true;
                        string stdoutLog = Path.Combine(projectRoot, "sentinel_stdout.log");

                        string stderrLog = Path.Combine(projectRoot, "sentinel_stderr.log");



                        Action<string, string> writeRotatedLog = (filePath, line) =>

                        {

                            try

                            {

                                var fi = new FileInfo(filePath);

                                if (fi.Exists && fi.Length > 5 * 1024 * 1024)

                                {

                                    string oldPath = filePath + ".old";

                                    if (File.Exists(oldPath)) File.Delete(oldPath);

                                    File.Move(filePath, oldPath);

                                }

                                File.AppendAllText(filePath, line + Environment.NewLine, Encoding.UTF8);

                            }

                            catch { }

                        };



                        proc.OutputDataReceived += (s, e) =>

                        {

                            if (e.Data != null) writeRotatedLog(stdoutLog, e.Data);

                        };

                        proc.ErrorDataReceived += (s, e) =>

                        {

                            if (e.Data != null) writeRotatedLog(stderrLog, e.Data);

                        };

                        proc.BeginOutputReadLine();

                        proc.BeginErrorReadLine();

                // never restarts anything here: the policy decides on the UI thread
                proc.Exited += (s, ev) => PostBackendExit(pid);
            }
            catch (Exception ex)
            {
                LogDesktopError("service start failed", ex);
            }
            finally
            {
                if (!reported) ApplyRestartDecision(_restartPolicy.OnStartFailed(DateTime.UtcNow)); // never starts again at once: the next watchdog tick retries
            }
        }

        private void PostBackendExit(int pid)
        {
            if (_isShuttingDown || IsDisposed) return;
            try
            {
                BeginInvoke(new Action(() => OnBackendExited(pid)));
            }
            catch (Exception ex) when (ex is InvalidOperationException or ObjectDisposedException)
            {
                LogDesktopError("service exit not delivered to the UI thread (the watchdog will notice)", ex);
            }
        }

        private void OnBackendExited(int pid)
        {
            if (_isShuttingDown || IsDisposed) return;
            bool killed = _killedByUs.Remove(pid);
            ApplyRestartDecision(_restartPolicy.OnExited(pid, DateTime.UtcNow, killed));
        }

        /// <summary>
        /// The page renderer crashed (WebView2 158 hits STATUS_ACCESS_VIOLATION inside msedge.dll) or hung: reload instead of leaving the
        /// browser error page up. PageCrashGate caps it at 3 reloads per 5 minutes; past that the error page and its Refresh button stay.
        /// </summary>
        private void OnWebViewProcessFailed(object? sender, CoreWebView2ProcessFailedEventArgs e)
        {
            var kind = e.ProcessFailedKind;
            bool renderer = kind is CoreWebView2ProcessFailedKind.RenderProcessExited or CoreWebView2ProcessFailedKind.RenderProcessUnresponsive;
            bool reload = renderer && !_isShuttingDown && !IsDisposed && _pageCrashes.ShouldReload(DateTime.UtcNow);
            LogDesktopError("window page crashed", new InvalidOperationException($"{kind}, reason {e.Reason}, exit code {e.ExitCode}; {(reload ? "reloading" : "not reloaded")}"));
            if (!reload) return;
            try { _webView?.CoreWebView2?.Reload(); }
            catch (Exception ex) when (ex is InvalidOperationException or System.Runtime.InteropServices.COMException)
            {
                LogDesktopError("reloading the crashed page", ex);
            }
        }

        /// <summary>Watchdog fallback: the tracked process is gone but its Exited event never reached the UI thread.</summary>
        private void NotifyBackendExitIfAny()
        {
            var proc = _pythonBackendProcess;
            int? pid = _restartPolicy.TrackedPid;
            if (proc == null || pid == null) return;
            bool exited;
            try { exited = proc.HasExited; }
            catch (InvalidOperationException ex) { LogDesktopError("tracked service process unreadable", ex); exited = true; }
            if (exited) OnBackendExited(pid.Value);
        }



        private void ShutdownBackend()

        {

            _isShuttingDown = true;
            // The graceful wait below can take up to ~21 s (Steam IDLE unlock); don't leave a frozen window on screen.
            if (Visible) Hide();

            _dimmerModule?.Shutdown();

            _brightnessDebouncer.CancelAll();
            _hardwareCts.Cancel();
            try { _blackoutMute.Exit(() => AudioEndpointController.SetMute(false)); } catch (Exception ex) { LogDesktopError("возврат звука при закрытии", ex); }

            try

            {

                SetBlackout(false);

            }

            catch { }

            try

            {

                _backendWatchdogTimer?.Stop();

                _backendWatchdogTimer?.Dispose();

                _backendWatchdogTimer = null;

            }

            catch { }



            bool shutdownAccepted = false;

            try

            {

                using var cts = new CancellationTokenSource(TimeSpan.FromSeconds(2));
                using var shutdownResponse = HostHttp.PostAsync("http://127.0.0.1:28492/api/shutdown", null, cts.Token).GetAwaiter().GetResult();
                shutdownAccepted = shutdownResponse.IsSuccessStatusCode;

            }

            catch

            {

                // Ignored

            }



            try

            {

                if (_pythonBackendProcess != null && !_pythonBackendProcess.HasExited)

                {

                    _pythonBackendProcess.WaitForExit((int)BackendShutdownWait.For(shutdownAccepted).TotalMilliseconds);

                    if (!_pythonBackendProcess.HasExited)

                    {

                        _pythonBackendProcess.Kill(true);

                    }

                    _pythonBackendProcess.Dispose();

                    _pythonBackendProcess = null;

                }

            }

            catch

            {

                // Ignored

            }

        }



        private void LoadAppIcon()

        {

            Icon = SystemIcons.Application;

            try

            {

                string baseDir = AppDomain.CurrentDomain.BaseDirectory;

                string[] candidatePaths = new[]

                {

                    Path.Combine(baseDir, "app.ico"),

                    Path.Combine(baseDir, "icon.ico"),

                    Path.Combine(Directory.GetCurrentDirectory(), "app.ico"),

                    Path.Combine(Directory.GetCurrentDirectory(), "icon.ico"),

                    Path.Combine(baseDir, "..", "..", "..", "..", "app.ico"),

                    Path.Combine(baseDir, "..", "..", "..", "..", "icon.ico")

                };



                foreach (var path in candidatePaths)

                {

                    if (File.Exists(path))

                    {

                        Icon = new Icon(path);

                        return;

                    }

                }



                using var stream = Assembly.GetExecutingAssembly().GetManifestResourceStream("TwitchDropsSentinel.app.ico");

                if (stream != null)

                {

                    Icon = new Icon(stream);

                }

            }

            catch

            {

                Icon = SystemIcons.Application;

            }

        }



        // The tray shows the imp head without the plate: it stays readable at 16 px.
        private static Icon? LoadTrayIcon()
        {
            try
            {
                using var stream = Assembly.GetExecutingAssembly().GetManifestResourceStream("TwitchDropsSentinel.tray.ico");
                return stream != null ? new Icon(stream) : null;
            }
            catch (Exception ex)
            {
                Debug.WriteLine($"Tray icon load failed: {ex.Message}");
                return null;
            }
        }

        protected override void OnHandleDestroyed(EventArgs e)
        {
            _dimmerModule?.Shutdown(); // the hotkeys belong to this handle: release them while it is still valid
            base.OnHandleDestroyed(e);
        }

        protected override void OnHandleCreated(EventArgs e)

        {

            base.OnHandleCreated(e);

            _hotkeyWindow.Handle = this.Handle;
            if (_dimmerModule == null)
            {
                _dimmerModule = new DimmerModule(_hotkeyWindow, LiftDimmer,
                    Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "data", "dimmer_module.json"),
                    (msg, ex) => LogDesktopError(msg, ex ?? new InvalidOperationException("hotkey not registered")),
                    () => _isBlackout || _isUltraDark);
                _dimmerModule.Start();
            }
            else _dimmerModule.Rebind(); // a recreated handle lost its hotkeys with the old window: same module, new handle
            LoadBaselineBrightness();

            LoadAppIcon();

            EnableDarkTitleBar();

            if (Icon != null)

            {

                try

                {

                    SendMessage(Handle, WM_SETICON, ICON_SMALL, Icon.Handle);

                    SendMessage(Handle, WM_SETICON, ICON_BIG, Icon.Handle);

                }

                catch { }

            }

        }



        private void EnableDarkTitleBar()

        {

            try

            {

                int darkMode = 1;

                DwmSetWindowAttribute(Handle, DWMWA_USE_IMMERSIVE_DARK_MODE, ref darkMode, sizeof(int));



                // Windows 11 Build 22000+: Override title bar caption, text and border colors

                // Eliminates blue title bar when Windows accent color is active

                // COLORREF format is 0x00BBGGRR:

                // Caption color #171d1c -> R=0x17, G=0x1D, B=0x1C -> 0x001C1D17

                int captionColor = 0x001C1D17;

                DwmSetWindowAttribute(Handle, DWMWA_CAPTION_COLOR, ref captionColor, sizeof(int));



                // Text color #e9eeec -> R=0xE9, G=0xEE, B=0xEC -> 0x00ECEEE9

                int textColor = 0x00ECEEE9;

                DwmSetWindowAttribute(Handle, DWMWA_TEXT_COLOR, ref textColor, sizeof(int));



                // Border color #303a35 -> R=0x30, G=0x3A, B=0x35 -> 0x00353A30

                int borderColor = 0x00353A30;

                DwmSetWindowAttribute(Handle, DWMWA_BORDER_COLOR, ref borderColor, sizeof(int));



                // Hardware rounded corners for Windows 11 Build 22000+

                int cornerPref = DWMWCP_ROUND;

                DwmSetWindowAttribute(Handle, DWMWA_WINDOW_CORNER_PREFERENCE, ref cornerPref, sizeof(int));



                // Native DWM drop shadow for frameless window

                var margins = new MARGINS { cxLeftWidth = 1, cxRightWidth = 1, cyTopHeight = 1, cyBottomHeight = 1 };

                DwmExtendFrameIntoClientArea(Handle, ref margins);

            }

            catch

            {

                // Ignored on legacy systems

            }

        }



        private async Task InitializeWebViewAsync()

        {

            try

            {

                string userDataFolder = Path.Combine(

                    Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),

                    "TwitchDropsSentinel",

                    "WebView2Data"

                );

                // a reset the panel asked for runs now, before WebView2 opens the folder (only the exact WebView2Data folder is ever deleted)
                if (!WebViewDataReset.ApplyPending(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), out string resetNote) && resetNote.Length > 0)
                    LogDesktopError("window data reset", new IOException(resetNote));
                Directory.CreateDirectory(userDataFolder);



                var env = await CoreWebView2Environment.CreateAsync(null, userDataFolder);

                await _webView.EnsureCoreWebView2Async(env);



                _webView.CoreWebView2.Settings.IsStatusBarEnabled = false;

                _webView.CoreWebView2.Settings.AreDefaultContextMenusEnabled = false;

                _webView.CoreWebView2.Settings.IsZoomControlEnabled = false;

                _webView.CoreWebView2.Settings.AreDevToolsEnabled = DevToolsAllowed();



                _webView.CoreWebView2.WebMessageReceived += OnWebMessageReceived;
                _webView.CoreWebView2.NavigationStarting += OnNavigationStarting;
                _webView.CoreWebView2.ProcessFailed += OnWebViewProcessFailed;

                _webView.CoreWebView2.NewWindowRequested += (s, args) =>

                {

                    args.Handled = true;

                    try

                    {

                        OpenExternalLink(args.Uri, "NewWindowRequested");

                    }

                    catch (Exception ex) { LogDesktopError("открытие внешней ссылки", ex); }

                };



                // The page learns the per-launch secret of the local service from this script, and only on the app's own origin; it must exist before the first Navigate
                await _webView.CoreWebView2.AddScriptToExecuteOnDocumentCreatedAsync(LocalApiToken.PageScript(LocalApiToken.Current));

                // Priority 1: dist/ folder next to .exe or in project root

                string baseDir = AppDomain.CurrentDomain.BaseDirectory;

                string distFolder = Path.GetFullPath(Path.Combine(baseDir, "dist"));

                if (!Directory.Exists(distFolder))

                {

                    distFolder = Path.GetFullPath(Path.Combine(baseDir, "..", "dist"));

                }

                if (!Directory.Exists(distFolder))

                {

                    distFolder = Path.GetFullPath(Path.Combine(baseDir, "..", "..", "dist"));

                }

                if (!Directory.Exists(distFolder))

                {

                    distFolder = Path.GetFullPath(Path.Combine(baseDir, "..", "..", "..", "..", "dist"));

                }

                if (!Directory.Exists(distFolder))

                {

                    distFolder = Path.GetFullPath(Path.Combine(Directory.GetCurrentDirectory(), "dist"));

                }



                string indexPath = Path.Combine(distFolder, "index.html");



                if (File.Exists(indexPath))

                {

                    _webView.CoreWebView2.SetVirtualHostNameToFolderMapping(

                        "app.sentinel",

                        distFolder,

                        CoreWebView2HostResourceAccessKind.Allow

                    );

                    _webView.CoreWebView2.Navigate($"https://app.sentinel/index.html?v={DateTime.UtcNow.Ticks}");

                }

                else

                {

                    // Fallback to embedded resource index.html

                    using var stream = Assembly.GetExecutingAssembly().GetManifestResourceStream("TwitchDropsSentinel.Resources.index.html");

                    if (stream != null)

                    {

                        // NavigateToString gives the page an opaque origin that the service refuses: serve it from the same virtual host
                        string fallbackFolder = Path.Combine(Path.GetTempPath(), "TwitchDropsSentinel_ui");
                        Directory.CreateDirectory(fallbackFolder);
                        using (var file = File.Create(Path.Combine(fallbackFolder, "index.html")))
                        {
                            await stream.CopyToAsync(file);
                        }
                        _webView.CoreWebView2.SetVirtualHostNameToFolderMapping("app.sentinel", fallbackFolder, CoreWebView2HostResourceAccessKind.Allow);
                        _webView.CoreWebView2.Navigate($"https://app.sentinel/index.html?v={DateTime.UtcNow.Ticks}");

                    }

                    else

                    {

                        // This last fallback cannot use the token: its origin is not the app's, so the page script stays inert and the page cannot talk to the service (it only shows this message)
                        _allowInlineNavigation = true; // NavigateToString arrives as a data: navigation; OnNavigationStarting lets this one through
                        _webView.CoreWebView2.NavigateToString("<html style=\"background:#0b0d13;color:#fff;font-family:sans-serif;padding:40px;\"><h2>Hell Harvest</h2><p>dist/index.html not found. Please run npm run build.</p></html>");

                    }

                }

            }

            catch (Exception ex)

            {

                // A PC without the WebView2 Runtime gets an explanation and the download page, not a bare English error
                if (ex is WebView2RuntimeNotFoundException)
                {
                    var answer = MessageBox.Show(
                        "Для работы окна Hell Harvest нужен Microsoft Edge WebView2 Runtime, он не найден на этом компьютере.\n\n" +
                        "Открыть страницу загрузки? Установите «Evergreen Bootstrapper» и запустите Hell Harvest снова.",
                        "Hell Harvest", MessageBoxButtons.YesNo, MessageBoxIcon.Warning);
                    if (answer == DialogResult.Yes)
                    {
                        Process.Start(new ProcessStartInfo("https://developer.microsoft.com/microsoft-edge/webview2/") { UseShellExecute = true });
                    }
                }
                else
                {
                    MessageBox.Show($"Не удалось запустить окно интерфейса (WebView2):\n{ex.Message}", "Hell Harvest", MessageBoxButtons.OK, MessageBoxIcon.Error);
                }

            }

        }



        private bool _allowInlineNavigation;

        /// <summary>The window stays on the app origin. Anything else is cancelled; an http(s) target goes to the default browser instead.</summary>
        private void OnNavigationStarting(object? sender, CoreWebView2NavigationStartingEventArgs e)
        {
            if (_allowInlineNavigation && e.Uri.StartsWith("data:text/html", StringComparison.OrdinalIgnoreCase))
            {
                _allowInlineNavigation = false;
                _pageReady = false; // the page is about to reload: it says APP_READY again when it listens
                return;
            }
            if (AppOriginPolicy.IsAppUri(e.Uri)) { _pageReady = false; return; }
            e.Cancel = true;
            try
            {
                OpenExternalLink(e.Uri, "NavigationStarting");
            }
            catch (Exception ex) { LogDesktopError("navigation blocked", ex); }
        }

        private void OnWebMessageReceived(object? sender, CoreWebView2WebMessageReceivedEventArgs e)

        {

            try

            {

                if (!AppOriginPolicy.IsAppUri(e.Source))
                {
                    string shown = new string((e.Source ?? "").Where(c => !char.IsControl(c)).Take(200).ToArray());
                    LogDesktopError("web message ignored", new InvalidOperationException("not from the app origin: " + shown));
                    return;
                }

                string json = e.WebMessageAsJson;

                using var doc = JsonDocument.Parse(json);

                var root = doc.RootElement;



                if (!root.TryGetProperty("type", out var typeProp)) return;

                string type = typeProp.GetString() ?? "";



                if (type == "POWER_ACTION" && root.TryGetProperty("mode", out var modeProp))

                {

                    string mode = modeProp.GetString() ?? "";

                    ExecutePowerAction(mode);

                }

                else if (type == "CANCEL_POWER")

                {

                    CancelPowerAction();

                }

                else if (type == "COPY_TO_CLIPBOARD" && root.TryGetProperty("text", out var textProp))

                {

                    string textToCopy = textProp.GetString() ?? "";

                    if (!string.IsNullOrEmpty(textToCopy))

                    {

                        this.BeginInvoke(new Action(() =>

                        {

                            try

                            {

                                Clipboard.SetDataObject(textToCopy, true, 5, 100);

                            }

                            catch

                            {

                                try { Clipboard.SetText(textToCopy); } catch { }

                            }

                        }));

                    }

                }

                else if (type == "GET_CLOSE_ACTION")
                {
                    PostCloseAction();
                }
                else if (type == "SET_CLOSE_ACTION" && root.TryGetProperty("value", out var closeProp))
                {
                    SetCloseAction(closeProp.GetString());
                }
                else if (type == "SELECT_FOLDER" || type == "BROWSE_FOLDER")

                {

                    this.BeginInvoke(new Action(() =>

                    {

                        using var dlg = new FolderBrowserDialog

                        {

                            Description = "Выберите папку с установленными играми для Hell Harvest",

                            UseDescriptionForTitle = true,

                            ShowNewFolderButton = false

                        };

                        if (dlg.ShowDialog(this) == DialogResult.OK && Directory.Exists(dlg.SelectedPath))

                        {

                            string safePath = dlg.SelectedPath.Replace("\\", "\\\\").Replace("\"", "\\\"");

                            string responseJson = $"{{\"type\":\"FOLDER_SELECTED\",\"cancelled\":false,\"path\":\"{safePath}\"}}";

                            _webView.CoreWebView2.PostWebMessageAsJson(responseJson);

                        }

                        else

                        {

                            string responseJson = "{\"type\":\"FOLDER_SELECTED\",\"cancelled\":true,\"path\":\"\"}";

                            _webView.CoreWebView2.PostWebMessageAsJson(responseJson);

                        }

                    }));

                }

                else if (type == "RESTART_APP" || type == "RESTART_SENTINEL")

                {

                    this.BeginInvoke(new Action(() =>

                    {

                        _isForceClosing = true;

                        _isShuttingDown = true;

                        ShutdownBackend();

                        try { _webView?.Dispose(); } catch { }

                        _dimmerModule?.Shutdown();

                if (_trayIcon != null) { _trayIcon.Visible = false; _trayIcon.Dispose(); _trayIcon = null; }

                        // the exe an update swapped in; a copy still under the old name hands itself over to HellHarvest.exe when it starts
                        string targetExe = AppIds.ExeNames.Select(n => Path.Combine(AppDomain.CurrentDomain.BaseDirectory, n)).FirstOrDefault(File.Exists) ?? "";
                        // Started by explorer (DCOM), not as our child: a child inherits our job object, and when the app was once launched
                        // from a packaged app (Claude Desktop, MSIX) Windows kills that whole job on the packaged app's update (2026-12-05 03:59).
                        // explorer passes no arguments: the --restarted marker goes as a file the new copy reads and removes.
                        string exe = targetExe.Length > 0 ? targetExe : Application.ExecutablePath;
                        bool markerWritten = false;
                        try { RestartHandoff.WriteMarker(RestartHandoff.MarkerDir(AppDomain.CurrentDomain.BaseDirectory), DateTime.UtcNow); markerWritten = true; }
                        catch (Exception ex) { LogDesktopError("restart marker", ex); }
                        try
                        {
                            if (!markerWritten) throw new IOException("no restart marker: starting directly with --restarted");
                            Process.Start(new ProcessStartInfo
                            {
                                FileName = "explorer.exe",
                                Arguments = $"\"{exe}\"",
                                UseShellExecute = false,
                                WorkingDirectory = AppDomain.CurrentDomain.BaseDirectory
                            });
                        }
                        catch (Exception ex)
                        {
                            LogDesktopError("restart through explorer", ex);
                            StartRestartFallback(exe);
                        }
                        Environment.Exit(0);

                    }));

                }

                else if (type == "RUN_DIAGNOSTICS")
                {
                    RunDiagnosticsAsync(null);
                }
                else if (type == "CLOSE_OTHER_SERVICE")
                {
                    int pid = root.TryGetProperty("pid", out var pidProp) && pidProp.TryGetInt32(out int p) ? p : 0;
                    RunDiagnosticsAsync(pid);
                }
                else if (type == "HEALTH_FIX")
                {
                    RunHealthFixAsync(root.TryGetProperty("id", out var fixIdProp) && fixIdProp.ValueKind == JsonValueKind.String ? fixIdProp.GetString() ?? "" : "");
                }
                else if (type == "STEP_ACTION")
                {
                    RunStepAction(root.TryGetProperty("action", out var stepActionProp) && stepActionProp.ValueKind == JsonValueKind.String ? stepActionProp.GetString() : null);
                }
                else if (type == "MAINTENANCE_STATUS" || type == "MAINTENANCE_INSTALL" || type == "MAINTENANCE_UNINSTALL")
                {
                    RunMaintenanceMessageAsync(type);
                }
                else if (type == "OPEN_TWITCH_ACTIVATE")
                {
                    // the service's address is checked again here: only https on twitch.tv, otherwise the usual sign-in page
                    OpenExternalLink(TwitchActivatePolicy.Resolve(root.TryGetProperty("uri", out var activateProp) && activateProp.ValueKind == JsonValueKind.String ? activateProp.GetString() : null), "twitch activate");
                }
                else if (type == "TWITCH_BROWSER_LOGIN")
                {
                    _ = RunTwitchBrowserLoginAsync();
                }
                else if (type == "APP_READY")
                {
                    OnPageReady();
                }
                else if (type == "FLYOUT_CLOSE")
                {
                    BeginInvoke(new Action(CloseFlyout));
                }
                else if (type == "FLYOUT_OPEN")
                {
                    string? flyoutTab = root.TryGetProperty("tab", out var flyoutTabProp) && flyoutTabProp.ValueKind == JsonValueKind.String ? flyoutTabProp.GetString() : null;
                    string? flyoutThen = root.TryGetProperty("then", out var flyoutThenProp) && flyoutThenProp.ValueKind == JsonValueKind.String ? flyoutThenProp.GetString() : null;
                    BeginInvoke(new Action(() => OpenFromFlyout(flyoutTab, flyoutThen)));
                }
                else if (type == "SAVE_HEALTH_REPORT" || type == "COLLECT_HEALTH_LOGS" || type == "REPORT_HEALTH_PROBLEM")
                {
                    RunHealthExportAsync(type == "SAVE_HEALTH_REPORT" ? "report" : type == "COLLECT_HEALTH_LOGS" ? "logs" : "issue");
                }
                else if (type == "OPEN_LOGS_FOLDER")
                {
                    OpenLogsFolder();
                }
                else if (type == "DIMMER_MODULE")
                {
                    if (DimmerModulePayload.TryReadEnabled(root, out bool moduleEnabled))
                    {
                        _dimmerModule?.Apply(moduleEnabled);
                    }
                    else
                    {
                        LogDesktopError("DIMMER_MODULE ignored", new InvalidOperationException("'enabled' must be true or false"));
                    }
                }

                else if (type == "DIMMER_COMMAND")

                {

                    string action = root.TryGetProperty("action", out var actProp) ? actProp.GetString() ?? "" : "";

                    if (_dimmerModule is { Enabled: false })
                    {
                        // the Dimmer tab is off: only the commands that lift the dimmer still go through
                        bool wantsOn = root.TryGetProperty("enabled", out var offEn) && offEn.ValueKind == JsonValueKind.True;
                        int wantsMinutes = root.TryGetProperty("minutes", out var offMin) && offMin.ValueKind == JsonValueKind.Number ? offMin.GetInt32() : 0;
                        if (!DimmerCommandPolicy.IsLifting(action, wantsOn, wantsMinutes)) return;
                    }

                    if (action == "GET_STATE")

                    {

                        NotifyWebviewDimmerState();

                    }

                    else if (action == "SET_BRIGHTNESS")
                    {
                        string monId = root.TryGetProperty("monitorId", out var mProp) ? mProp.GetString() ?? "master" : "master";
                        int level = root.TryGetProperty("level", out var lProp) ? lProp.GetInt32() : 75;
                        int clamped = Math.Clamp(level, 0, 100);
                        var allMons = GetHardwareMonitors();
                        monId = MonitorIds.Resolve(monId, allMons.Select(m => m.Id).ToList());

                        if (monId == "master")
                        {
                            _masterBrightness = clamped;
                            _masterSet = true;
                            foreach (var m in allMons)
                            {
                                _monitorBrightnessMap[m.Id] = clamped;
                            }
                        }
                        else
                        {
                            _monitorBrightnessMap[monId] = clamped;
                            if (allMons.Count > 0)
                            {
                                var vals = allMons.Select(m => _monitorBrightnessMap.TryGetValue(m.Id, out int known) ? known : m.CurrentBrightness);
                                _masterBrightness = (int)Math.Round(vals.Average());
                                _masterSet = true;
                            }
                        }

                        SetHardwareBrightnessDebounced(monId, clamped);
                        NotifyWebviewDimmerState();
                    }

                    else if (action == "SET_BLACKOUT")

                    {

                        bool enabled = root.TryGetProperty("enabled", out var enProp) && enProp.GetBoolean();

                        int? solo = root.TryGetProperty("soloIndex", out var sProp) && sProp.ValueKind == JsonValueKind.Number ? sProp.GetInt32() : (int?)null;

                        SetBlackout(enabled, solo);

                        NotifyWebviewDimmerState();

                    }

                    else if (action == "SET_ULTRA_DARK")

                    {

                        bool enabled = root.TryGetProperty("enabled", out var uEn) && uEn.GetBoolean();

                        int? tint = root.TryGetProperty("tint", out var tProp) && tProp.ValueKind == JsonValueKind.Number ? tProp.GetInt32() : (int?)null;

                        SetUltraDark(enabled, tint);

                    }

                    else if (action == "SET_TIMER")

                    {

                        int minutes = root.TryGetProperty("minutes", out var minProp) && minProp.ValueKind == JsonValueKind.Number ? minProp.GetInt32() : 0;

                        SetSleepTimer(minutes);

                    }

                    else if (action == "SET_MUTE_ON_BLACKOUT")

                    {

                        bool mute = root.TryGetProperty("enabled", out var muProp) && muProp.GetBoolean();

                        _muteAudioOnBlackout = mute;

                        NotifyWebviewDimmerState();

                    }

                    else if (action == "SAVE_BASELINE")
                    {
                        SaveBaselineBrightness();
                        NotifyWebviewDimmerState();
                    }
                    else if (action == "RESTORE_BASELINE")
                    {
                        RestoreBaselineBrightness();
                    }
                    else if (action == "SCAN_MONITORS")
                    {
                        NotifyWebviewDimmerState(explicitRefresh: true);
                    }
                }

                else if (type == "DRAG_WINDOW")

                {

                    ReleaseCapture();

                    SendMessage(this.Handle, WM_NCLBUTTONDOWN, (IntPtr)HTCAPTION, IntPtr.Zero);

                }

                else if (type == "OPEN_VAULT" || type == "OPEN_TROPHIES")

                {

                    try

                    {

                        string baseDir = AppDomain.CurrentDomain.BaseDirectory;

                        string vaultPath = Path.Combine(baseDir, "Trophies.md");

                        if (!File.Exists(vaultPath))

                        {

                            File.WriteAllText(vaultPath, "# 🏆 Журнал Трофеев Hell Harvest\n\n| Дата и Время | Игра | Награда (Дроп) | Кампания | Статус |\n| :--- | :--- | :--- | :--- | :--- |\n");

                        }

                        Process.Start(new ProcessStartInfo(vaultPath) { UseShellExecute = true });

                    }

                    catch (Exception ex) { LogDesktopError("открытие журнала трофеев", ex); }

                }

                else if (type == "OPEN_LOG_FILE")

                {

                    // The page sends only the request name: the path is found here, next to the service script, never taken from the message.
                    try

                    {

                        string? logPath = FindServiceLogFile();

                        if (logPath == null)
                        {
                            LogDesktopError("открытие файла логов", new FileNotFoundException("core/sentinel_service.py was not found next to the app"));
                        }
                        else if (File.Exists(logPath))
                        {
                            Process.Start(new ProcessStartInfo("explorer.exe") { Arguments = "/select,\"" + logPath + "\"", UseShellExecute = false });
                        }
                        else
                        {
                            // not written yet: open the folder instead of failing
                            Process.Start(new ProcessStartInfo("explorer.exe") { Arguments = "\"" + Path.GetDirectoryName(logPath) + "\"", UseShellExecute = false });
                        }

                    }

                    catch (Exception ex) { LogDesktopError("открытие файла логов", ex); }

                }

                else if (type == "SET_PIP_MODE")

                {

                    bool enabled = root.TryGetProperty("enabled", out var enProp) && enProp.GetBoolean();

                    this.BeginInvoke(new Action(() =>

                    {

                        // A repeated request (page reload, renderer recovery) must not overwrite the saved pre-PiP state.
                        if (enabled == _isPipMode) return;

                        if (enabled)

                        {

                            _isPipMode = true;

                            this.Padding = Padding.Empty;

                            _wasMaximizedBeforePip = WindowState == FormWindowState.Maximized;

                            if (_wasMaximizedBeforePip) WindowState = FormWindowState.Normal;

                            _savedBoundsBeforePip = this.Bounds;

                            this.FormBorderStyle = FormBorderStyle.None;

                            float dpiScale = this.DeviceDpi / 96f;

                            if (dpiScale < 1.0f) dpiScale = 1.0f;

                            this.MinimumSize = PipMinSize(dpiScale);

                            this.Size = PipSize(dpiScale);

                            this.TopMost = true;

                        }

                        else

                        {

                            _isPipMode = false;

                            this.Padding = new Padding(3);

                            this.FormBorderStyle = FormBorderStyle.None;

                            this.TopMost = false;

                            if (_savedBoundsBeforePip.Width >= 1000 && IsVisibleOnAnyScreen(_savedBoundsBeforePip))

                            {

                                // No minimum while moving, so a restore onto a monitor with another DPI cannot be clamped;
                                // the minimum is derived from the DPI the window ends up on.
                                this.MinimumSize = Size.Empty;

                                this.Bounds = _savedBoundsBeforePip;
                                // A move across DPI replaces the size with the scaled one Windows suggests; the window is on the right monitor now, so apply it again.
                                if (this.Bounds != _savedBoundsBeforePip) this.Bounds = _savedBoundsBeforePip;

                                float restoredScale = Math.Max(1.0f, this.DeviceDpi / 96f);

                                this.MinimumSize = new Size((int)Math.Round(1000 * restoredScale), (int)Math.Round(650 * restoredScale));

                            }

                            else

                            {

                                float dpiScale = Math.Max(1.0f, this.DeviceDpi / 96f);

                                this.MinimumSize = new Size((int)Math.Round(1000 * dpiScale), (int)Math.Round(650 * dpiScale));

                                this.Size = new Size((int)Math.Round(1400 * dpiScale), (int)Math.Round(920 * dpiScale));

                                this.CenterToScreen();

                            }

                            if (_wasMaximizedBeforePip)

                            {

                                _wasMaximizedBeforePip = false;

                                WindowState = FormWindowState.Maximized;

                            }

                        }

                    }));

                }

                else if (type == "SET_TOPMOST")

                {

                    bool enabled = root.GetProperty("enabled").GetBoolean();

                    // Only the PiP bar posts this; outside PiP the window is never topmost.
                    this.BeginInvoke(new Action(() => { if (_isPipMode) this.TopMost = enabled; }));

                }

                else if (type == "WINDOW_CONTROL")

                {

                    string action = root.TryGetProperty("action", out var actProp) ? actProp.GetString() ?? "" : "";

                    this.BeginInvoke(new Action(() =>

                    {

                        if (action == "minimize")

                        {

                            this.WindowState = FormWindowState.Minimized;

                        }

                        else if (action == "maximize")

                        {

                            this.WindowState = (this.WindowState == FormWindowState.Maximized) ? FormWindowState.Normal : FormWindowState.Maximized;

                        }

                        else if (action == "close")
{
    HandleCloseRequest();
}
}));

                }

            }

            catch (Exception ex)

            {

                Debug.WriteLine($"Error handling web message: {ex.Message}");

            }

        }



        private void ExecutePowerAction(string mode)

        {

            try

            {

                switch (mode)

                {

                    case "shutdown":

                        Process.Start(new ProcessStartInfo("shutdown.exe", "/s /t 0") { CreateNoWindow = true, UseShellExecute = false });

                        break;

                    case "sleep":

                        SetSuspendState(false, true, false);

                        break;

                    case "lock":

                        LockWorkStation();

                        break;

                }

            }

            catch (Exception ex)

            {

                Debug.WriteLine($"Power command execution failed: {ex.Message}");

            }

        }



        private void CancelPowerAction()

        {

            try

            {

                Process.Start(new ProcessStartInfo("shutdown.exe", "/a") { CreateNoWindow = true, UseShellExecute = false });

            }

            catch

            {

                // Ignored

            }

        }



        private void InitializeTrayIcon()

        {

            try

            {

                var trayMenu = new ContextMenuStrip();

                var showItem = new ToolStripMenuItem("Показать Hell Harvest", null, (s, e) => RestoreFromTray());

                showItem.Font = new Font(showItem.Font, FontStyle.Bold);

                var exitItem = new ToolStripMenuItem("Выход из Hell Harvest", null, (s, e) => ExitApplication());



                trayMenu.Items.Add(showItem);

                trayMenu.Items.Add(new ToolStripSeparator());

                trayMenu.Items.Add(exitItem);



                _trayIcon = new NotifyIcon

                {

                    Text = "Hell Harvest",

                    Icon = LoadTrayIcon() ?? this.Icon ?? SystemIcons.Application,

                    ContextMenuStrip = trayMenu,

                    Visible = true

                };



                // a click opens the flyout (after the double-click time), a double click opens the window
                _trayIcon.MouseClick += (s, e) =>

                {

                    if (e.Button == MouseButtons.Left)

                    {

                        OnTrayClick();

                    }

                };

                _trayIcon.DoubleClick += (s, e) => OnTrayDoubleClick();

            }

            catch (Exception ex)

            {

                Debug.WriteLine($"Tray icon init failed: {ex.Message}");

            }

        }



        private static readonly MethodInfo? _notifyParentPositionMethod = typeof(CoreWebView2Controller).GetMethod("NotifyParentWindowPositionChanged");

        private static readonly FieldInfo? _controllerField = typeof(WebView2).GetField("_coreWebView2Controller", BindingFlags.Instance | BindingFlags.NonPublic);



        private void NotifyWebViewPositionChanged()

        {

            try

            {

                if (_webView != null && _controllerField != null && _notifyParentPositionMethod != null)

                {

                    var controller = _controllerField.GetValue(_webView);

                    if (controller != null)

                    {

                        _notifyParentPositionMethod.Invoke(controller, null);

                    }

                }

            }

            catch (Exception ex)

            {

                Debug.WriteLine($"NotifyWebViewPositionChanged error: {ex.Message}");

            }

        }



        protected override void OnDpiChanged(DpiChangedEventArgs e)

        {

            base.OnDpiChanged(e);

            if (WindowState == FormWindowState.Maximized)

            {

                int borderX = GetSystemMetrics(SM_CXSIZEFRAME) + GetSystemMetrics(SM_CXPADDEDBORDER);

                int borderY = GetSystemMetrics(SM_CYSIZEFRAME) + GetSystemMetrics(SM_CXPADDEDBORDER);

                Padding = new Padding(borderX, borderY, borderX, borderY);

            }

            if (_webView != null)

            {

                _webView.Bounds = this.ClientRectangle;

            }

            NotifyWebViewPositionChanged();

        }



        protected override void OnResize(EventArgs e)

        {

            base.OnResize(e);

            if (WindowState == FormWindowState.Maximized)

            {

                int borderX = GetSystemMetrics(SM_CXSIZEFRAME) + GetSystemMetrics(SM_CXPADDEDBORDER);

                int borderY = GetSystemMetrics(SM_CYSIZEFRAME) + GetSystemMetrics(SM_CXPADDEDBORDER);

                Padding = new Padding(borderX, borderY, borderX, borderY);

            }

            else if (_isPipMode || _flyoutMode)

            {

                Padding = Padding.Empty;

            }

            else

            {

                Padding = new Padding(3);

            }



            if (_webView != null && _webView.CoreWebView2 != null)

            {

                bool isMax = (WindowState == FormWindowState.Maximized);

                _webView.CoreWebView2.PostWebMessageAsJson($"{{\"type\":\"WINDOW_STATE_CHANGED\",\"isMaximized\":{isMax.ToString().ToLower()}}}");

                NotifyWebViewPositionChanged();

            }



            if (WindowState != FormWindowState.Minimized)

            {

                _lastNonMinimizedState = WindowState;

            }



            if (WindowState == FormWindowState.Minimized)

            {

                Hide();

                try

                {

                    if (_webView?.CoreWebView2 != null)

                    {

                        SetWebViewMemoryTarget(Microsoft.Web.WebView2.Core.CoreWebView2MemoryUsageTargetLevel.Low);
                        _ = SuspendWebViewAsync("minimize");

                    }

                }

                catch (Exception ex) { LogDesktopError("minimize: suspending the window", ex); }

                if (_trayIcon != null)

                {

                    _trayIcon.Visible = true;

                    ShowTrayHint();

                }

            }

        }



        protected override void OnFormClosing(FormClosingEventArgs e)

        {

            SaveWindowState();

            if (_isForceClosing)

            {

                ShutdownBackend();

                try { _webView?.Dispose(); } catch { }

                if (_trayIcon != null) { _trayIcon.Visible = false; _trayIcon.Dispose(); _trayIcon = null; }

                base.OnFormClosing(e);

                return;

            }



            if (e.CloseReason == CloseReason.UserClosing)
{
    e.Cancel = true;
    HandleCloseRequest();
}
else

            {

                ShutdownBackend();

                try

                {

                    _webView?.Dispose();

                }

                catch { }

                if (_trayIcon != null)

                {

                    _trayIcon.Visible = false;

                    _trayIcon.Dispose();

                    _trayIcon = null;

                }

                base.OnFormClosing(e);

            }

        }



        private const int WM_SYSCOMMAND = 0x0112;

        private const int SC_MINIMIZE = 0xF020;



        protected override CreateParams CreateParams

        {

            get

            {

                CreateParams cp = base.CreateParams;

                cp.Style |= 0x20000; // WS_MINIMIZEBOX: allow minimize from taskbar

                cp.Style |= 0x10000; // WS_MAXIMIZEBOX: allow maximize

                cp.ClassStyle |= 0x20000; // CS_DROPSHADOW

                return cp;

            }

        }



        protected override void WndProc(ref Message m)

        {

            const int WM_QUERYENDSESSION = 0x0011;

            const int WM_ENDSESSION = 0x0016;

            const int WM_DISPLAYCHANGE = 0x007E;

            const int WM_HOTKEY = 0x0312;

            if (m.Msg == WM_DISPLAYCHANGE)
            {
                _monitorTopologyDirty = true;
            }

            if (m.Msg == WM_QUERYENDSESSION || m.Msg == WM_ENDSESSION)

            {

                SetBlackout(false);

                SetUltraDark(false);

                _ = SetHardwareBrightness("master", 75);

                m.Result = (IntPtr)1;

                return;

            }

            if (m.Msg == WM_HOTKEY)
            {
                if (_dimmerModule is { Enabled: false }) return; // a hotkey already queued when the tab was turned off
                int hotkeyId = (int)m.WParam;
                if (hotkeyId == HOTKEY_ID_BLACKOUT)
                {
                    SetBlackout(!_isBlackout);
                    NotifyWebviewDimmerState();
                    return;
                }
                else if (hotkeyId == HOTKEY_ID_RESTORE)
                {
                    RestoreBaselineBrightness();
                    return;
                }
            }

            if (m.Msg == WM_NCHITTEST && WindowState == FormWindowState.Normal && !_isPipMode && !_flyoutMode)

            {

                base.WndProc(ref m);

                Point cursor = this.PointToClient(Cursor.Position);

                int resizeBorder = 8;

                bool isLeft = cursor.X <= resizeBorder;

                bool isRight = cursor.X >= this.ClientSize.Width - resizeBorder;

                bool isTop = cursor.Y <= resizeBorder;

                bool isBottom = cursor.Y >= this.ClientSize.Height - resizeBorder;



                if (isTop && isLeft) { m.Result = (IntPtr)HTTOPLEFT; return; }

                if (isTop && isRight) { m.Result = (IntPtr)HTTOPRIGHT; return; }

                if (isBottom && isLeft) { m.Result = (IntPtr)HTBOTTOMLEFT; return; }

                if (isBottom && isRight) { m.Result = (IntPtr)HTBOTTOMRIGHT; return; }

                if (isLeft) { m.Result = (IntPtr)HTLEFT; return; }

                if (isRight) { m.Result = (IntPtr)HTRIGHT; return; }

                if (isTop) { m.Result = (IntPtr)HTTOP; return; }

                if (isBottom) { m.Result = (IntPtr)HTBOTTOM; return; }

                return;

            }

            if (m.Msg == WM_GETMINMAXINFO)

            {

                try

                {

                    MINMAXINFO mmi = Marshal.PtrToStructure<MINMAXINFO>(m.LParam);

                    IntPtr hMonitor = MonitorFromWindow(this.Handle, MONITOR_DEFAULTTONEAREST);

                    if (hMonitor != IntPtr.Zero)

                    {

                        MONITORINFO mi = new MONITORINFO();

                        mi.cbSize = Marshal.SizeOf(typeof(MONITORINFO));

                        if (GetMonitorInfo(hMonitor, ref mi))

                        {

                            RECT rcWork = mi.rcWork;

                            RECT rcMonitor = mi.rcMonitor;



                            mmi.ptMaxPosition.x = rcWork.Left;

                            mmi.ptMaxPosition.y = rcWork.Top;

                            mmi.ptMaxSize.x = rcWork.Right - rcWork.Left;

                            mmi.ptMaxSize.y = rcWork.Bottom - rcWork.Top;



                            float dpiScale = this.DeviceDpi / 96f;

                            if (dpiScale < 1.0f) dpiScale = 1.0f;

                            if (_flyoutMode)

                            {

                                mmi.ptMinTrackSize.x = 1;

                                mmi.ptMinTrackSize.y = 1;

                            }

                            else if (_isPipMode)

                            {

                                mmi.ptMinTrackSize.x = PipMinSize(dpiScale).Width;

                                mmi.ptMinTrackSize.y = PipMinSize(dpiScale).Height;

                            }

                            else

                            {

                                mmi.ptMinTrackSize.x = (int)Math.Round(1000 * dpiScale);

                                mmi.ptMinTrackSize.y = (int)Math.Round(650 * dpiScale);

                            }

                        }

                    }

                    Marshal.StructureToPtr(mmi, m.LParam, true);

                    m.Result = IntPtr.Zero;

                    return;

                }

                catch (Exception ex)

                {

                    Debug.WriteLine($"WM_GETMINMAXINFO error: {ex.Message}");

                }

            }



            if (m.Msg == WM_DPICHANGED)

            {

                int newDpiX = (int)(m.WParam.ToInt64() & 0xFFFF);

                float newDpiScale = Math.Max(1.0f, newDpiX / 96f);

                if (_flyoutMode)
                {
                    base.WndProc(ref m);
                    ReplaceFlyoutForDpi(newDpiScale);
                    return;
                }

                if (_isPipMode)

                {

                    this.MinimumSize = PipMinSize(newDpiScale);

                    try

                    {

                        RECT rect = Marshal.PtrToStructure<RECT>(m.LParam);

                        int targetW = PipSize(newDpiScale).Width;

                        int targetH = PipSize(newDpiScale).Height;



                        SetWindowPos(

                            m.HWnd,

                            IntPtr.Zero,

                            rect.Left,

                            rect.Top,

                            targetW,

                            targetH,

                            SWP_NOZORDER | SWP_NOOWNERZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED

                        );



                        if (_webView != null)

                        {

                            _webView.Bounds = this.ClientRectangle;

                        }

                        NotifyWebViewPositionChanged();

                    }

                    catch (Exception ex)

                    {

                        Debug.WriteLine($"WM_DPICHANGED PiP error: {ex.Message}");

                    }

                    m.Result = IntPtr.Zero;

                    return;

                }

                else

                {

                    this.MinimumSize = new Size((int)Math.Round(1000 * newDpiScale), (int)Math.Round(650 * newDpiScale));

                    base.WndProc(ref m);

                    try

                    {

                        RECT rect = Marshal.PtrToStructure<RECT>(m.LParam);

                        if (WindowState == FormWindowState.Normal)

                        {

                            int targetW = rect.Right - rect.Left;

                            int targetH = rect.Bottom - rect.Top;



                            SetWindowPos(

                                m.HWnd,

                                IntPtr.Zero,

                                rect.Left,

                                rect.Top,

                                targetW,

                                targetH,

                                SWP_NOZORDER | SWP_NOOWNERZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED

                            );

                        }

                        if (_webView != null)

                        {

                            _webView.Bounds = this.ClientRectangle;

                        }

                        NotifyWebViewPositionChanged();

                    }

                    catch (Exception ex)

                    {

                        Debug.WriteLine($"WM_DPICHANGED error: {ex.Message}");

                    }

                    m.Result = IntPtr.Zero;

                    return;

                }

            }



            if (m.Msg == WM_EXITSIZEMOVE)

            {

                base.WndProc(ref m);

                if (_isPipMode)

                {

                    try

                    {

                        uint currentDpi = GetDpiForWindow(this.Handle);

                        if (currentDpi == 0) currentDpi = (uint)this.DeviceDpi;

                        float currentDpiScale = Math.Max(1.0f, currentDpi / 96f);

                        int expectedW = PipSize(currentDpiScale).Width;

                        int expectedH = PipSize(currentDpiScale).Height;



                        if (Math.Abs(this.Width - expectedW) > 2 || Math.Abs(this.Height - expectedH) > 2)

                        {

                            this.Size = new Size(expectedW, expectedH);

                        }

                        if (_webView != null)

                        {

                            _webView.Bounds = this.ClientRectangle;

                        }

                        NotifyWebViewPositionChanged();

                    }

                    catch (Exception ex)

                    {

                        Debug.WriteLine($"WM_EXITSIZEMOVE PiP error: {ex.Message}");

                    }

                }

                else

                {

                    NotifyWebViewPositionChanged();

                }

                m.Result = IntPtr.Zero;

                return;

            }



            if (m.Msg == WM_MOVE || m.Msg == WM_WINDOWPOSCHANGED)

            {

                base.WndProc(ref m);

                NotifyWebViewPositionChanged();

                return;

            }



            if (Program.WM_SENTINEL_SHOW != 0 && m.Msg == (int)Program.WM_SENTINEL_SHOW)

            {

                RestoreFromTray();

                return;

            }



            if (Program.WM_SENTINEL_HEALTH != 0 && m.Msg == (int)Program.WM_SENTINEL_HEALTH)
            {
                RestoreFromTray();
                PostOpenHealthCenter();
                return;
            }

            if (m.Msg == WM_SYSCOMMAND && (m.WParam.ToInt32() & 0xFFF0) == SC_MINIMIZE)

            {

                HideToTray();

                return;

            }



            base.WndProc(ref m);

        }



        private void EnsureValidWindowBounds()

        {

            try

            {

                if (WindowState == FormWindowState.Normal)

                {

                    if (Width < 1000 || Height < 650 || ClientSize.Width < 900 || ClientSize.Height < 600)

                    {

                        // 1. Try restoring from saved window_state.json if valid

                        string stateFile = GetWindowStateFilePath();

                        if (File.Exists(stateFile))

                        {

                            try

                            {

                                string json = File.ReadAllText(stateFile);

                                var state = JsonSerializer.Deserialize<WindowStateConfig>(json);

                                if (state != null && state.Width >= 1000 && state.Height >= 650)

                                {

                                    Rectangle savedBounds = new Rectangle(state.X, state.Y, state.Width, state.Height);

                                    foreach (var screen in Screen.AllScreens)

                                    {

                                        if (Rectangle.Intersect(screen.WorkingArea, savedBounds).Width >= 200)

                                        {

                                            Bounds = savedBounds;

                                            return;

                                        }

                                    }

                                }

                            }

                            catch (Exception ex) { LogDesktopError("восстановление положения окна", ex); }

                        }



                        // 2. Comfortable fallback

                        Rectangle workingArea = Screen.PrimaryScreen?.WorkingArea ?? new Rectangle(0, 0, 1920, 1080);

                        int safeWidth = Math.Min(1580, (int)(workingArea.Width * 0.92));

                        int safeHeight = Math.Min(980, (int)(workingArea.Height * 0.90));

                        Size = new Size(safeWidth, safeHeight);

                        Location = new Point(

                            workingArea.X + Math.Max(0, (workingArea.Width - safeWidth) / 2),

                            workingArea.Y + Math.Max(0, (workingArea.Height - safeHeight) / 2)

                        );

                    }

                    else

                    {

                        bool isVisible = false;

                        foreach (var screen in Screen.AllScreens)

                        {

                            Rectangle intersection = Rectangle.Intersect(screen.WorkingArea, Bounds);

                            if (intersection.Width >= 200 && intersection.Height >= 200)

                            {

                                isVisible = true;

                                break;

                            }

                        }

                        if (!isVisible)

                        {

                            Rectangle primary = Screen.PrimaryScreen?.WorkingArea ?? new Rectangle(0, 0, 1920, 1080);

                            Location = new Point(

                                primary.X + Math.Max(0, (primary.Width - Width) / 2),

                                primary.Y + Math.Max(0, (primary.Height - Height) / 2)

                            );

                        }

                    }

                }

            }

            catch (Exception ex)

            {

                Debug.WriteLine($"EnsureValidWindowBounds error: {ex.Message}");

            }

        }



        private static string GetShellSettingsFilePath()
        {
            return Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "data", "shell_settings.json");
        }

        private static string NormalizeCloseAction(string? value)
        {
            return value == "tray" || value == "exit" ? value : "ask";
        }

        private void LoadShellSettings()
        {
            try
            {
                string file = GetShellSettingsFilePath();
                if (!File.Exists(file)) return;
                using var doc = JsonDocument.Parse(File.ReadAllText(file));
                if (doc.RootElement.TryGetProperty("close_action", out var prop))
                {
                    _closeAction = NormalizeCloseAction(prop.GetString());
                }
            }
            catch (Exception ex)
            {
                LogDesktopError("LoadShellSettings", ex);
            }
        }

        private void SetCloseAction(string? value)
        {
            _closeAction = NormalizeCloseAction(value);
            try
            {
                string file = GetShellSettingsFilePath();
                Directory.CreateDirectory(Path.GetDirectoryName(file)!);
                File.WriteAllText(file, JsonSerializer.Serialize(new Dictionary<string, string> { ["close_action"] = _closeAction }, new JsonSerializerOptions { WriteIndented = true }));
            }
            catch (Exception ex)
            {
                LogDesktopError("SaveShellSettings", ex);
            }
            PostCloseAction();
        }

        private void PostCloseAction()
        {
            try
            {
                _webView?.CoreWebView2?.PostWebMessageAsJson($"{{\"type\":\"CLOSE_ACTION\",\"value\":\"{_closeAction}\"}}");
            }
            catch (Exception ex)
            {
                LogDesktopError("PostCloseAction", ex);
            }
        }

        private bool _trayHintShown = false;

        private void ShowTrayHint()
        {
            if (_trayHintShown) return;
            _trayHintShown = true;
            _trayIcon?.ShowBalloonTip(5000, "Hell Harvest", "Окно скрыто, фарм продолжается в трее. Краткий вид: клик по значку, полное окно: двойной клик. Выйти полностью: правый клик по значку → «Выход из Hell Harvest».", ToolTipIcon.Info);
        }

        private void HideToTray()
        {
            if (_flyoutMode) { CloseFlyout(); return; }
            if (WindowState != FormWindowState.Minimized)
            {
                _lastNonMinimizedState = WindowState;
            }
            Hide();
            try
            {
                if (_webView?.CoreWebView2 != null)
                {
                    SetWebViewMemoryTarget(Microsoft.Web.WebView2.Core.CoreWebView2MemoryUsageTargetLevel.Low);
                    _ = SuspendWebViewAsync("HideToTray");
                }
            }
            catch (Exception ex) { LogDesktopError("HideToTray: suspending the window", ex); }
            if (_trayIcon != null)
            {
                _trayIcon.Visible = true;
                ShowTrayHint();
            }
        }

        /// <summary>Suspends the hidden page; a restore that lands while the suspend is in flight wins. A refusal (false) and a failure are logged.</summary>
        private async Task SuspendWebViewAsync(string where)
        {
            try
            {
                var core = _webView?.CoreWebView2;
                if (core == null) return;
                // Form.Hide() leaves the controller's IsVisible true (measured), and TrySuspendAsync then fails with
                // ERROR_INVALID_STATE 0x8007139F, which the wrapper reports as "control is disposed". RestoreFromTray sets it back.
                if (IsShownOnScreen()) return;
                SetControllerVisible(false);
                bool suspended = await core.TrySuspendAsync();
                if (IsShownOnScreen()) // restored while suspending: RestoreFromTray may have run before the suspend finished
                {
                    SetControllerVisible(true);
                    if (core.IsSuspended) core.Resume();
                    return;
                }
                if (!suspended) LogDesktopError(where + ": TrySuspendAsync", new InvalidOperationException("returned false, the page stays active"));
                else Debug.WriteLine(where + ": TrySuspendAsync returned true");
            }
            catch (Exception ex)
            {
                LogDesktopError(where + ": TrySuspendAsync", ex);
            }
        }

        private bool IsShownOnScreen() => Visible && WindowState != FormWindowState.Minimized;

        /// <summary>The page is suspended only while the controller is invisible; the WinForms control does not pass a hidden form on to it.</summary>
        private void SetControllerVisible(bool visible)
        {
            if (_webView == null || _controllerField?.GetValue(_webView) is not CoreWebView2Controller controller) return;
            if (controller.IsVisible != visible) controller.IsVisible = visible;
        }

        private void ExitApplication()
        {
            SaveWindowState();
            ShutdownBackend();
            try { _webView?.Dispose(); } catch (Exception ex) { LogDesktopError("ExitApplication.WebView", ex); }
            if (_trayIcon != null)
            {
                _trayIcon.Visible = false;
                _trayIcon.Dispose();
                _trayIcon = null;
            }
            Application.Exit();
        }

        /// <summary>The X button, Alt+F4 and the UI close button all land here: tray, exit, or ask once and remember.</summary>
        private void HandleCloseRequest()
        {
            if (_closeAction == "exit") { ExitApplication(); return; }
            if (_closeAction == "tray") { HideToTray(); return; }
            if (_closeDialogOpen) return;
            _closeDialogOpen = true;
            try
            {
                var trayButton = new TaskDialogButton("Свернуть в трей");
                var exitButton = new TaskDialogButton("Выйти полностью");
                var remember = new TaskDialogVerificationCheckBox("Запомнить мой выбор");
                var page = new TaskDialogPage
                {
                    Caption = "Hell Harvest",
                    Heading = "Что сделать при закрытии окна?",
                    Text = "В трее фарм дропов продолжается, а окно можно открыть кликом по значку. При полном выходе фарм остановится. Выбор можно изменить в Настройках.",
                    Icon = TaskDialogIcon.Information,
                    AllowCancel = true,
                    Verification = remember,
                    Buttons = { trayButton, exitButton }
                };
                var result = TaskDialog.ShowDialog(this, page);
                if (result != trayButton && result != exitButton) return;
                if (remember.Checked) SetCloseAction(result == exitButton ? "exit" : "tray");
                if (result == exitButton) ExitApplication(); else HideToTray();
            }
            catch (Exception ex)
            {
                LogDesktopError("HandleCloseRequest", ex);
                HideToTray();
            }
            finally
            {
                _closeDialogOpen = false;
            }
        }

        private void RestoreFromTray()

        {

            try

            {

                if (_flyoutMode)
                {
                    LeaveFlyoutMode(null);
                    Hide(); // the taskbar button comes back with the Show below
                    RestoreWindowAfterFlyout();
                }

                FormWindowState targetState = (_lastNonMinimizedState == FormWindowState.Maximized)

                    ? FormWindowState.Maximized

                    : FormWindowState.Normal;



                WindowState = targetState;



                if (!Visible)

                {

                    Show();

                }



                ShowWindow(Handle, targetState == FormWindowState.Maximized ? SW_MAXIMIZE : SW_RESTORE);



                EnsureValidWindowBounds();



                SetForegroundWindow(Handle);

                BringToFront();

                Activate();

                Focus();



                // first restore after a --minimized start: the UI loads now (a fresh page asks the service for its state, so no WAKEUP_SYNC is needed)
                _ = EnsureWebViewAsync();

                try

                {

                    SetControllerVisible(true); // SuspendWebViewAsync hid it; a visible controller also resumes the page

                    if (_webView?.CoreWebView2 != null)

                    {

                        SetWebViewMemoryTarget(Microsoft.Web.WebView2.Core.CoreWebView2MemoryUsageTargetLevel.Normal);
                        if (_webView.CoreWebView2.IsSuspended) _webView.CoreWebView2.Resume();
                        _webView.CoreWebView2.PostWebMessageAsJson("{\"type\":\"WAKEUP_SYNC\"}");
                        _webView.CoreWebView2.PostWebMessageAsJson("{\"type\":\"FLYOUT_MODE\",\"enabled\":false}"); // a page that was suspended in the flyout view must not stay in it

                    }

                }

                catch (Exception ex) { LogDesktopError("RestoreFromTray: resuming the window", ex); }



                _webView?.Invalidate();

            }

            catch (Exception ex)

            {

                Debug.WriteLine($"RestoreFromTray error: {ex.Message}");

            }

        }



        private int _masterBrightness = 75;
        private bool _masterSet; // set by the user or a poll; before that the dial shows what the displays report

        private bool _isBlackout = false;

        private int? _soloBlackoutIndex = null;

        private readonly System.Collections.Concurrent.ConcurrentDictionary<string, int> _monitorBrightnessMap = new();
        private readonly System.Collections.Concurrent.ConcurrentDictionary<string, int> _baselineBrightnessMap = new();

        private bool _muteAudioOnBlackout = false;

        private readonly BlackoutMuteMemory _blackoutMute = new();

        private readonly List<UltraDarkOverlayForm> _activeUltraDarkForms = new();

        private bool _isUltraDark = false;

        private int _ultraDarkTintPercentage = 55;

        private System.Windows.Forms.Timer? _sleepTimer;

        private int _sleepTimerMinutes = 0;

        private int _sleepTimerRemainingSeconds = 0;

        private static readonly object _brightnessDebounceLock = new object();
        private static readonly System.Threading.SemaphoreSlim _i2cHardwareBusLock = new System.Threading.SemaphoreSlim(1, 1);

        private readonly BrightnessDebouncer _brightnessDebouncer;
        private readonly CancellationTokenSource _hardwareCts = new();
        private List<NativeMonitorInfo>? _cachedMonitorTopology = null;
        private volatile bool _monitorTopologyDirty = true;



        public class NativeMonitorInfo

        {

            public string Id { get; set; } = string.Empty;

            public string Name { get; set; } = string.Empty;

            public string DeviceName { get; set; } = string.Empty;

            public bool IsPrimary { get; set; }

            public bool IsLaptopInternal { get; set; }

            public int CurrentBrightness { get; set; } = 75;
            public int BaselineBrightness { get; set; } = 75;

            public uint MinBrightness { get; set; } = 0;

            public uint MaxBrightness { get; set; } = 100;

            public bool SupportsControl { get; set; } = true;

        }



        private List<NativeMonitorInfo> GetHardwareMonitors(bool explicitRefresh = false)

        {
            if (!explicitRefresh && !_monitorTopologyDirty && _cachedMonitorTopology != null && _cachedMonitorTopology.Count > 0)
            {
                return _cachedMonitorTopology.Select(m =>
                {
                    int currentBri = BrightnessReading.Resolve(_monitorBrightnessMap, m.Id, m.CurrentBrightness, _masterBrightness, false, _brightnessDebouncer.IsPending(m.Id));
                    int baselineBri = _baselineBrightnessMap.TryGetValue(m.Id, out int savedBase) ? savedBase : m.BaselineBrightness;
                    return new NativeMonitorInfo
                    {
                        Id = m.Id,
                        Name = m.Name,
                        DeviceName = m.DeviceName,
                        IsPrimary = m.IsPrimary,
                        IsLaptopInternal = m.IsLaptopInternal,
                        CurrentBrightness = currentBri,
                        BaselineBrightness = baselineBri,
                        MinBrightness = m.MinBrightness,
                        MaxBrightness = m.MaxBrightness,
                        SupportsControl = m.SupportsControl
                    };
                }).ToList();
            }

            var list = new List<NativeMonitorInfo>();

            var screens = Screen.AllScreens;



            // 1. DDC/CI Monitors (External)

            var ddcList = new List<PHYSICAL_MONITOR>();

            try

            {

                EnumDisplayMonitors(IntPtr.Zero, IntPtr.Zero, (IntPtr hMon, IntPtr hdc, ref RECT rc, IntPtr data) =>

                {

                    if (GetNumberOfPhysicalMonitorsFromHMONITOR(hMon, out uint count) && count > 0)

                    {

                        var phys = new PHYSICAL_MONITOR[count];

                        if (GetPhysicalMonitorsFromHMONITOR(hMon, count, phys))

                        {

                            ddcList.AddRange(phys);

                        }

                    }

                    return true;

                }, IntPtr.Zero);



                int validDdcIndex = 0;
                for (int i = 0; i < ddcList.Count; i++)
                {
                    var mon = ddcList[i];
                    uint min = 0, max = 100;
                    if (!GetMonitorBrightness(mon.hPhysicalMonitor, out min, out uint cur, out max))
                    {
                        // Internal laptop screen or unsupported display, skip from DDC list (WMI will handle it)
                        continue;
                    }

                    string desc = (mon.szPhysicalMonitorDescription ?? "").Trim();
                    if (string.IsNullOrEmpty(desc)) desc = $"Display {validDdcIndex + 1}";
                    string id = $"DDC_{validDdcIndex}_{desc}";
                    int currentBri = BrightnessReading.Resolve(_monitorBrightnessMap, id, (int)cur, _masterBrightness, explicitRefresh, _brightnessDebouncer.IsPending(id));

                    int baselineBri = _baselineBrightnessMap.GetOrAdd(id, currentBri);

                    list.Add(new NativeMonitorInfo
                    {
                        Id = id,
                        Name = $"Внешний монитор ({desc})",
                        DeviceName = (validDdcIndex < screens.Length) ? screens[validDdcIndex].DeviceName : $@"\\.\DISPLAY{validDdcIndex + 1}",
                        IsPrimary = (validDdcIndex < screens.Length) && screens[validDdcIndex].Primary,
                        IsLaptopInternal = false,
                        CurrentBrightness = currentBri,
                        BaselineBrightness = baselineBri,
                        MinBrightness = min,
                        MaxBrightness = max,
                        SupportsControl = true
                    });
                    validDdcIndex++;
                }
            }
            catch (Exception ex)
            {
                Debug.WriteLine($"[DDC/CI] Enumeration error: {ex.Message}");
            }
            finally
            {
                if (ddcList.Count > 0)
                {
                    try { DestroyPhysicalMonitors((uint)ddcList.Count, ddcList.ToArray()); } catch { }
                }
            }

            // 2. WMI Monitors (Internal Laptop Panel)

            try

            {

                using var searcher = new ManagementObjectSearcher(@"root\WMI", "SELECT InstanceName, CurrentBrightness FROM WmiMonitorBrightness WHERE Active = True");

                using var coll = searcher.Get();

                int idx = 0;

                foreach (ManagementObject obj in coll)

                {

                    try

                    {

                        string name = obj["InstanceName"]?.ToString() ?? $"InternalPanel_{idx}";

                        int? hardware = null;

                        if (obj["CurrentBrightness"] != null)

                        {

                            hardware = Convert.ToInt32(obj["CurrentBrightness"]);

                        }

                        string id = $"WMI_{name}";

                        int bri = BrightnessReading.Resolve(_monitorBrightnessMap, id, hardware, _masterBrightness, explicitRefresh, _brightnessDebouncer.IsPending(id));



                        list.Add(new NativeMonitorInfo

                        {

                            Id = id,

                            Name = "Встроенный дисплей ноутбука",

                            DeviceName = "Laptop_Internal",

                            IsPrimary = false,

                            IsLaptopInternal = true,
                            BaselineBrightness = _baselineBrightnessMap.TryGetValue(id, out int savedBaseline) ? savedBaseline : bri,

                            CurrentBrightness = bri,

                            MinBrightness = 0,

                            MaxBrightness = 100,

                            SupportsControl = true

                        });

                        idx++;

                    }

                    catch { }

                    finally { obj.Dispose(); }

                }

            }

            catch (Exception ex)

            {

                Debug.WriteLine($"[WMI] Brightness enumeration error: {ex.Message}");

            }



            // 3. Fallback if no DDC/CI or WMI found

            if (list.Count == 0)

            {

                for (int i = 0; i < screens.Length; i++)

                {

                    var s = screens[i];

                    string id = $"DISP_{i}_{s.DeviceName}";

                    int bri = BrightnessReading.Resolve(_monitorBrightnessMap, id, null, _masterBrightness, explicitRefresh, _brightnessDebouncer.IsPending(id));



                    list.Add(new NativeMonitorInfo

                    {

                        Id = id,

                        Name = s.Primary ? "Основной дисплей" : $"Дисплей {i + 1}",

                        DeviceName = s.DeviceName,

                        IsPrimary = s.Primary,

                        IsLaptopInternal = false,

                        CurrentBrightness = bri,

                        MinBrightness = 0,

                        MaxBrightness = 100,

                        SupportsControl = true

                    });

                }

            }



            _cachedMonitorTopology = list;
            _monitorTopologyDirty = false;
            return list;

        }



        private void SetHardwareBrightnessDebounced(string monitorId, int level)

        {

            _brightnessDebouncer.Post(monitorId, level);

        }



        public void SetUltraDark(bool enabled, int? tint = null)

        {

            if (tint.HasValue) _ultraDarkTintPercentage = Math.Clamp(tint.Value, 10, 95);

            _isUltraDark = enabled;

            this.BeginInvoke(new Action(() =>

            {

                foreach (var f in _activeUltraDarkForms)

                {

                    try { f.Close(); f.Dispose(); } catch { }

                }

                _activeUltraDarkForms.Clear();

                if (enabled)

                {

                    var screens = Screen.AllScreens;

                    foreach (var s in screens)

                    {

                        var ud = new UltraDarkOverlayForm(s.Bounds, _ultraDarkTintPercentage);

                        ud.Show();

                        _activeUltraDarkForms.Add(ud);

                    }

                }

                NotifyWebviewDimmerState();

            }));

        }



        public void SetSleepTimer(int minutes)

        {

            this.BeginInvoke(new Action(() =>

            {

                _sleepTimer?.Stop();

                _sleepTimer?.Dispose();

                _sleepTimer = null;

                _sleepTimerMinutes = Math.Max(0, minutes);

                _sleepTimerRemainingSeconds = _sleepTimerMinutes * 60;

                if (_sleepTimerMinutes > 0)

                {

                    _sleepTimer = new System.Windows.Forms.Timer();

                    _sleepTimer.Interval = 1000;

                    _sleepTimer.Tick += (s, e) =>

                    {

                        _sleepTimerRemainingSeconds--;

                        if (_sleepTimerRemainingSeconds <= 0)

                        {

                            _sleepTimer.Stop();

                            _sleepTimerMinutes = 0;

                            SetBlackout(true);

                            NotifyWebviewDimmerState();

                        }

                    };

                    _sleepTimer.Start();

                }

                NotifyWebviewDimmerState();

            }));

        }



        private void LoadBaselineBrightness()
        {
            try
            {
                string baseDir = AppDomain.CurrentDomain.BaseDirectory;
                string filePath = Path.Combine(baseDir, "data", "dimmer_baseline.json");
                if (File.Exists(filePath))
                {
                    string json = File.ReadAllText(filePath);
                    var dict = JsonSerializer.Deserialize<Dictionary<string, int>>(json);
                    if (dict != null)
                    {
                        foreach (var kvp in dict)
                        {
                            _baselineBrightnessMap[kvp.Key] = kvp.Value;
                        }
                    }
                }
            }
            catch (Exception ex) { LogDesktopError("загрузка baseline яркости", ex); }
        }

        /// <summary>DevTools can read the page's data and run script in it: on in Debug builds, in Release only with SENTINEL_DEVTOOLS=1.</summary>
        private static bool DevToolsAllowed()
        {
#if DEBUG
            return true;
#else
            return Environment.GetEnvironmentVariable("SENTINEL_DEVTOOLS") == "1";
#endif
        }

        /// <summary>Hands a link from the page to the default browser. Only absolute http(s) goes to the shell; anything else is logged and dropped.</summary>
        private static void OpenExternalLink(string? raw, string source)
        {
            if (!ExternalLinkPolicy.TryGetOpenable(raw, out var uri))
            {
                string shown = new string((raw ?? "").Where(c => !char.IsControl(c)).Take(200).ToArray());
                LogDesktopError("external link refused (" + source + ")", new InvalidOperationException("not an absolute http(s) address: " + shown));
                return;
            }
            try
            {
                Process.Start(new ProcessStartInfo(uri) { UseShellExecute = true });
            }
            catch (Exception ex) { LogDesktopError("open external link (" + source + ")", ex); }
        }

        /// <summary>core/sentinel_service.log next to the service script, searched in the same places the host looks for the script.</summary>
        private static string? FindServiceLogFile()
        {
            string baseDir = AppDomain.CurrentDomain.BaseDirectory;
            string[] coreDirs =
            {
                Path.Combine(baseDir, "core"),
                Path.Combine(baseDir, "..", "core"),
                Path.Combine(baseDir, "..", "..", "..", "..", "core"),
                Path.Combine(Directory.GetCurrentDirectory(), "core"),
            };
            foreach (string coreDir in coreDirs)
            {
                if (File.Exists(Path.Combine(coreDir, "sentinel_service.py")))
                {
                    return Path.GetFullPath(Path.Combine(coreDir, "sentinel_service.log"));
                }
            }
            return null;
        }

        private const int ServicePort = 28492;

        /// <summary>Runs the service diagnostics off the UI thread and posts DIAGNOSTICS_RESULT. With closePid the foreign service is closed first.</summary>
        private void RunDiagnosticsAsync(int? closePid)
        {
            var tracked = _pythonBackendProcess;
            var starts = _backendStarts.Snapshot();
            var crashBackoff = _restartPolicy.BackoffUntil;
            Task.Run(() =>
            {
                string json;
                try
                {
                    string baseDir = AppDomain.CurrentDomain.BaseDirectory;
                    var backend = ServiceDiagnostics.ResolveBackend(baseDir, Directory.GetCurrentDirectory());
                    string closeNote = "";
                    if (closePid.HasValue)
                    {
                        int? trackedPid = null;
                        var current = _pythonBackendProcess; // the watchdog may have started a new service since the click
                        try { if (current is { HasExited: false }) trackedPid = current.Id; }
                        catch (InvalidOperationException ex) { LogDesktopError("diagnostics: tracked pid", ex); }
                        if (!ServiceDiagnostics.TryCloseOther(ServicePort, closePid.Value, trackedPid, out string closeError))
                            closeNote = closeError;
                    }
                    bool ru = StartConflict.IsRussian(backend.ProjectRoot, System.Globalization.CultureInfo.CurrentUICulture.TwoLetterISOLanguageName);
                    string version = StartConflict.ReadVersion(backend.ProjectRoot) ?? "unknown";
                    var result = ServiceDiagnostics.Run(new DiagnosticsInput(ServicePort, baseDir, Directory.GetCurrentDirectory(), tracked, starts, LocalApiToken.Current, version, ru, crashBackoff, _probeStreak.LastFailure));
                    if (closeNote.Length > 0)
                    {
                        var checks = result.Checks.Append(new DiagnosticCheck("close", "fail", ru ? "Закрытие чужой службы" : "Closing the other service", closeNote, "")).ToList();
                        result = new DiagnosticsResult(checks, ServiceDiagnostics.BuildReport(checks, version, LocalApiToken.Current));
                    }
                    _lastDiagnosticsReport = result.Report;
                    json = ServiceDiagnostics.ToJson(result, LocalApiToken.Current);
                }
                catch (Exception ex)
                {
                    LogDesktopError("diagnostics failed", ex);
                    json = JsonSerializer.Serialize(new { type = "DIAGNOSTICS_RESULT", error = ex.Message, checks = Array.Empty<object>(), report = "" });
                }
                try
                {
                    BeginInvoke(new Action(() =>
                    {
                        if (_isShuttingDown || IsDisposed) return;
                        try { _webView?.CoreWebView2?.PostWebMessageAsJson(json); }
                        catch (Exception ex) when (ex is InvalidOperationException or ObjectDisposedException or System.Runtime.InteropServices.COMException)
                        { LogDesktopError("diagnostics result not posted", ex); }
                    }));
                }
                catch (Exception ex) when (ex is InvalidOperationException or ObjectDisposedException)
                {
                    LogDesktopError("diagnostics result not delivered", ex);
                }
            });
        }

        /// <summary>The restart when explorer.exe cannot be used: the old direct start (a child of this process) with the --restarted argument.</summary>
        private static void StartRestartFallback(string exe)
        {
            try
            {
                Process.Start(new ProcessStartInfo
                {
                    FileName = exe,
                    Arguments = RestartHandoff.RestartArguments(),
                    UseShellExecute = true,
                    WorkingDirectory = AppDomain.CurrentDomain.BaseDirectory
                });
            }
            catch (Exception ex) { LogDesktopError("restart direct start", ex); }
        }

        private static readonly SemaphoreSlim ElevatedFixGate = new(1, 1);

        /// <summary>Runs one fix off the UI thread: the window data reset here, every other fix through the service. Posts FIX_RESULT, then runs the diagnostics again.</summary>
        private void RunHealthFixAsync(string fixId)
        {
            Task.Run(() =>
            {
                FixResult result;
                try
                {
                    var backend = ServiceDiagnostics.ResolveBackend(AppDomain.CurrentDomain.BaseDirectory, Directory.GetCurrentDirectory());
                    bool ru = StartConflict.IsRussian(backend.ProjectRoot, System.Globalization.CultureInfo.CurrentUICulture.TwoLetterISOLanguageName);
                    if (fixId == "webview_reset")
                    {
                        result = WebViewDataReset.Schedule(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), out string scheduleError)
                            ? new FixResult(fixId, true, ru ? "Сброс запланирован: перезапустите приложение, и данные окна удалятся при старте." : "Reset scheduled: restart the app and the window data is deleted at the start.", Restart: true)
                            : new FixResult(fixId, false, (ru ? "Не удалось запланировать сброс: " : "Could not schedule the reset: ") + scheduleError);
                    }
                    else if (fixId == "service_restart") result = RestartServiceFix(ru);
                    else if (fixId == "close_other") result = CloseOtherFix(ru);
                    else if (fixId == "proxy_loopback_bypass") result = HostFixes.ApplyProxyBypass(ru);
                    else if (fixId == "repair_install") result = HostFixes.RepairInstall(AppDomain.CurrentDomain.BaseDirectory, RunningVersion(), ru);
                    else if (MaintenanceProtocol.IsKnown(fixId))
                    {
                        // one elevated fix at a time: two HEALTH_FIX messages must not raise two UAC prompts or run the helper twice
                        ElevatedFixGate.Wait();
                        try { result = MaintenanceClient.Run(fixId, AppDomain.CurrentDomain.BaseDirectory, ru); }
                        finally { ElevatedFixGate.Release(); }
                    }
                    else
                    {
                        result = ServiceDiagnostics.PostFix(ServicePort, LocalApiToken.Current, fixId, ru);
                    }
                }
                catch (Exception ex)
                {
                    LogDesktopError("health fix failed", ex);
                    result = new FixResult(ServiceDiagnostics.SafeId(fixId), false, ex.Message);
                }
                PostToPage(ServiceDiagnostics.FixResultJson(result, LocalApiToken.Current), "fix result");
                RunDiagnosticsAsync(null);
            });
        }

        /// <summary>The version of the running exe (x.y.z), not of the files on disk: the repair downloads the archive of exactly this release.</summary>
        private static string? RunningVersion()
        {
            string? v = Assembly.GetExecutingAssembly().GetCustomAttribute<AssemblyInformationalVersionAttribute>()?.InformationalVersion;
            return v?.Split('+')[0];
        }

        private static bool IsRussianUi()
        {
            var backend = ServiceDiagnostics.ResolveBackend(AppDomain.CurrentDomain.BaseDirectory, Directory.GetCurrentDirectory());
            return StartConflict.IsRussian(backend.ProjectRoot, System.Globalization.CultureInfo.CurrentUICulture.TwoLetterISOLanguageName);
        }

        /// <summary>The "restart service" fix: the same kill-and-start the watchdog does, then up to 15 s of waiting for the service to answer.</summary>
        private FixResult RestartServiceFix(bool ru)
        {
            int? oldPid = _restartPolicy.TrackedPid;
            BeginInvoke(new Action(() => ApplyRestartDecision(new RestartDecision(RestartAction.KillAndStart, "restart requested from the health panel", CleanStalePort: true))));
            for (int i = 0; i < 15; i++)
            {
                Thread.Sleep(1000);
                try
                {
                    using var cts = new CancellationTokenSource(TimeSpan.FromSeconds(2));
                    using var res = ProbeServiceAsync(cts.Token).GetAwaiter().GetResult();
                    int? newPid = _restartPolicy.TrackedPid;
                    if (res.IsSuccessStatusCode && newPid != null && newPid != oldPid) // an answer from the old process does not count
                    {
                        Debug.WriteLine($"service_restart: PID {oldPid?.ToString() ?? "none"} -> {newPid}, the service answers");
                        return new FixResult("service_restart", true, ru ? "Служба перезапущена и отвечает." : "The service was restarted and answers.", Done: new[] { ru ? "Служба перезапущена." : "The service was restarted." });
                    }
                }
                catch (Exception ex) when (ex is System.Net.Http.HttpRequestException or OperationCanceledException)
                {
                    Debug.WriteLine("service_restart: not answering yet: " + ex.Message);
                }
            }
            return new FixResult("service_restart", false, ru ? "Служба запущена, но ещё не отвечает." : "The service was started but does not answer yet.",
                Steps: new[] { ru ? "Подождите минуту и нажмите «Проверить снова»." : "Wait a minute and press Check again.", ru ? "Если не отвечает, откройте папку логов и посмотрите sentinel_stderr.log." : "If it still does not answer, open the logs folder and read sentinel_stderr.log." });
        }

        /// <summary>The "close the other copy" fix: every listener on the port except this copy's own service goes through TryCloseOther (python only).</summary>
        private FixResult CloseOtherFix(bool ru)
        {
            int? trackedPid = null;
            var current = _pythonBackendProcess;
            try { if (current is { HasExited: false }) trackedPid = current.Id; }
            catch (InvalidOperationException ex) { LogDesktopError("close_other: tracked pid", ex); }
            var others = ServiceDiagnostics.FindListeners(ServicePort).Where(p => p != trackedPid).ToList();
            var done = new List<string>();
            string lastError = ru ? "на порту нет чужой службы" : "no other service holds the port";
            foreach (int pid in others)
            {
                if (ServiceDiagnostics.TryCloseOther(ServicePort, pid, trackedPid, out string error)) done.Add(ru ? $"Закрыт процесс PID {pid}." : $"Closed process PID {pid}.");
                else lastError = error;
            }
            if (done.Count > 0)
                return new FixResult("close_other", true, ru ? "Чужая служба закрыта: приложение запустит свою в течение нескольких секунд." : "The other service is closed: the app starts its own within a few seconds.", Done: done);
            return new FixResult("close_other", false, (ru ? "Не удалось закрыть: " : "Could not close it: ") + lastError,
                Steps: new[] { ru ? "Закройте другую копию Hell Harvest, в том числе значок в трее." : "Close the other Hell Harvest copy, also its tray icon.", ru ? "Если не помогло, завершите python.exe в Диспетчере задач." : "If that did not help, end python.exe in Task Manager." });
        }

        /// <summary>STEP_ACTION from the page: only the fixed types of StepActionTypes, each a fixed command.</summary>
        private void RunStepAction(string? action)
        {
            try
            {
                var backend = ServiceDiagnostics.ResolveBackend(AppDomain.CurrentDomain.BaseDirectory, Directory.GetCurrentDirectory());
                var command = StepActionTypes.Resolve(action, backend.ProjectRoot, AppDomain.CurrentDomain.BaseDirectory);
                if (command == null)
                {
                    LogDesktopError("step action refused", new InvalidOperationException("not a known action: " + (action ?? "null")));
                    return;
                }
                Process.Start(new ProcessStartInfo { FileName = command.Value.File, Arguments = command.Value.Args, UseShellExecute = true });
            }
            catch (Exception ex) { LogDesktopError("step action " + action, ex); }
        }

        /// <summary>MAINTENANCE_STATUS / INSTALL / UNINSTALL: the helper runs elevated through one UAC prompt; the page always gets MAINTENANCE_STATE.</summary>
        private void RunMaintenanceMessageAsync(string type)
        {
            Task.Run(() =>
            {
                string appDir = AppDomain.CurrentDomain.BaseDirectory;
                bool ru = true;
                string message = "";
                bool ok = true;
                try
                {
                    ru = IsRussianUi();
                    if (type == "MAINTENANCE_INSTALL") (ok, message) = MaintenanceClient.Install(appDir, ru);
                    else if (type == "MAINTENANCE_UNINSTALL") (ok, message) = MaintenanceClient.Uninstall(appDir, ru);
                }
                catch (Exception ex)
                {
                    LogDesktopError(type, ex);
                    ok = false;
                    message = ex.Message;
                }
                if (!ok) LogDesktopError(type, new InvalidOperationException(message));
                bool installed = false;
                try { installed = MaintenanceClient.IsInstalled(appDir); }
                catch (Exception ex) { LogDesktopError("maintenance state", ex); }
                PostToPage(JsonSerializer.Serialize(new { type = "MAINTENANCE_STATE", installed, ok, message = ServiceDiagnostics.Sanitize(message, LocalApiToken.Current) }), "maintenance state");
            });
        }

        private bool _twitchLoginOpen;

        /// <summary>
        /// The twitch.tv sign-in window (Android client): its token goes to the service in the body of a POST, never in a URL or a log line.
        /// The page gets TWITCH_BROWSER_LOGIN_RESULT with a result code (ok, cancelled, denied, rejected, unreachable, failed); the
        /// service's own wording of a refusal goes to desktop_errors.log.
        /// </summary>
        private async Task RunTwitchBrowserLoginAsync()
        {
            if (_twitchLoginOpen) { TwitchLoginWindow.TryFocusExisting(); return; }
            _twitchLoginOpen = true;
            string result;
            try
            {
                var login = await TwitchLoginWindow.ShowAsync(this, LogDesktopError);
                if (login.Token != null)
                {
                    using var cts = new System.Threading.CancellationTokenSource(TimeSpan.FromSeconds(30));
                    using var content = new System.Net.Http.StringContent(JsonSerializer.Serialize(new { token = login.Token }), Encoding.UTF8, "application/json");
                    using var response = await HostHttp.PostAsync($"http://127.0.0.1:{ServicePort}/api/auth/android-token", content, cts.Token);
                    if (response.IsSuccessStatusCode) result = "ok";
                    else
                    {
                        result = (int)response.StatusCode == 400 ? "rejected" : "failed";
                        LogDesktopError("twitch login refused by the service", new InvalidOperationException(
                            $"HTTP {(int)response.StatusCode}: {ReadServiceError(await response.Content.ReadAsStringAsync(cts.Token))}"));
                    }
                }
                else if (login.Error == "access_denied") result = "denied";
                else if (login.Error != null)
                {
                    result = "failed";
                    LogDesktopError("twitch login ended with an error", new InvalidOperationException(login.Error));
                }
                else result = "cancelled";
            }
            catch (Exception ex) when (ex is System.Net.Http.HttpRequestException or TaskCanceledException)
            {
                LogDesktopError("twitch login: the service did not answer", ex);
                result = "unreachable";
            }
            catch (Exception ex)
            {
                LogDesktopError("twitch login", ex);
                result = "failed";
            }
            finally { _twitchLoginOpen = false; }
            if (!_isShuttingDown && !IsDisposed)
                PostToPage(JsonSerializer.Serialize(new { type = "TWITCH_BROWSER_LOGIN_RESULT", result }), "twitch login result");
        }

        private static string ReadServiceError(string body)
        {
            try
            {
                using var doc = JsonDocument.Parse(body);
                return doc.RootElement.TryGetProperty("error", out var e) && e.ValueKind == JsonValueKind.String ? e.GetString() ?? "" : "";
            }
            catch (JsonException) { return ""; }
        }

        private void PostOpenHealthCenter()
        {
            if (_pageReady) PostToPage("{\"type\":\"OPEN_HEALTH_CENTER\"}", "open health center");
            else _pendingOpenHealth = true;
        }

        private void OnPageReady()
        {
            _pageReady = true;
            if (_flyoutMode) PostFlyoutMode(true); // the flyout opened before the page was loaded, or the page reloaded
            if (!IsShownOnScreen()) // the flyout closed (or the window was hidden) while the page was still loading: it must not run in the tray
            {
                SetWebViewMemoryTarget(Microsoft.Web.WebView2.Core.CoreWebView2MemoryUsageTargetLevel.Low);
                _ = SuspendWebViewAsync("page ready while hidden");
            }
            if (!_pendingOpenHealth) return;
            _pendingOpenHealth = false;
            PostToPage("{\"type\":\"OPEN_HEALTH_CENTER\"}", "open health center");
        }

        private void PostExportResult(string kind, bool ok, string message) =>
            PostToPage(JsonSerializer.Serialize(new { type = "HEALTH_EXPORT_RESULT", kind, ok, message = ServiceDiagnostics.Sanitize(message, LocalApiToken.Current) }), "health export result");

        /// <summary>
        /// The "For developer" actions of the health center, off the UI thread: the report as a file on the Desktop, the sanitized logs ZIP on the Desktop, or the
        /// clipboard plus the project new-issue page. Answers HEALTH_EXPORT_RESULT. The page sends only the kind; every name, folder and address is decided here.
        /// </summary>
        private void RunHealthExportAsync(string kind)
        {
            var lease = _exportGuard.TryEnter(kind);
            if (lease == null) return; // the same action is still running: a double click does nothing
            Task.Run(() =>
            {
                using var held = lease;
                bool ru = true;
                try
                {
                    var backend = ServiceDiagnostics.ResolveBackend(AppDomain.CurrentDomain.BaseDirectory, Directory.GetCurrentDirectory());
                    ru = StartConflict.IsRussian(backend.ProjectRoot, System.Globalization.CultureInfo.CurrentUICulture.TwoLetterISOLanguageName);
                    string version = StartConflict.ReadVersion(backend.ProjectRoot) ?? "unknown";
                    string report = _lastDiagnosticsReport;
                    string? token = LocalApiToken.Current;
                    DateTime now = DateTime.Now;
                    string desktop = HealthExport.DesktopFolder(Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory), Environment.GetFolderPath(Environment.SpecialFolder.UserProfile),
                        Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "TwitchDropsSentinel"));
                    if (kind == "logs")
                    {
                        var sources = HealthExport.StandardSources(backend.ProjectRoot, AppDomain.CurrentDomain.BaseDirectory);
                        var built = HealthExport.BuildLogZipUnique(desktop, HealthExport.LogsZipName(now), report.Length > 0 ? report : "(no report yet)", sources, token, now, version);
                        string zip = built.Path;
                        var included = built.Included;
                        RevealInExplorer(zip);
                        PostExportResult(kind, true, (ru ? "Логи собраны на рабочем столе: " : "Logs collected on the Desktop: ") + Path.GetFileName(zip) + " (" + included.Count + (ru ? " файлов)" : " files)"));
                    }
                    else if (report.Length == 0)
                    {
                        PostExportResult(kind, false, ru ? "Отчёта ещё нет: дождитесь конца проверки." : "There is no report yet: wait for the check to finish.");
                    }
                    else if (kind == "report")
                    {
                        string file = HealthExport.SaveReport(desktop, report, now, token);
                        RevealInExplorer(file);
                        PostExportResult(kind, true, (ru ? "Отчёт сохранён на рабочем столе: " : "Report saved on the Desktop: ") + Path.GetFileName(file));
                    }
                    else
                    {
                        bool copied = (bool)Invoke(new Func<bool>(() =>
                        {
                            try { Clipboard.SetDataObject(report, true, 5, 100); return true; }
                            catch (System.Runtime.InteropServices.ExternalException ex) { LogDesktopError("report problem: clipboard", ex); return false; }
                        }));
                        string url = HealthExport.IssueUrl(version, System.Runtime.InteropServices.RuntimeInformation.OSDescription + " (" + Environment.OSVersion.Version + ")");
                        if (!copied)
                            PostExportResult(kind, false, ru ? "Не удалось скопировать отчёт в буфер обмена." : "The report could not be copied to the clipboard.");
                        else if (!HealthExport.IsAllowedIssueUrl(url))
                            PostExportResult(kind, false, ru ? "Адрес страницы обращения не прошёл проверку." : "The issue page address did not pass the check.");
                        else
                        {
                            OpenExternalLink(url, "report problem");
                            PostExportResult(kind, true, ru ? "Отчёт скопирован. Вставьте его в обращение на открывшейся странице GitHub." : "The report is copied. Paste it into the issue on the GitHub page that opened.");
                        }
                    }
                }
                catch (Exception ex)
                {
                    LogDesktopError("health export (" + kind + ")", ex);
                    PostExportResult(kind, false, (ru ? "Не получилось: " : "Failed: ") + ex.Message);
                }
            });
        }

        /// <summary>Selects the file in Explorer. A failure is only logged: the file is written, the export did not fail.</summary>
        private static void RevealInExplorer(string path) =>
            HealthExport.TryReveal(p =>
            {
                using var explorer = Process.Start(new ProcessStartInfo("explorer.exe") { Arguments = "/select,\"" + p + "\"", UseShellExecute = false });
            }, path, ex => LogDesktopError("reveal in Explorer", ex));

        private void PostToPage(string json, string what)
        {
            try
            {
                BeginInvoke(new Action(() =>
                {
                    if (_isShuttingDown || IsDisposed) return;
                    try { _webView?.CoreWebView2?.PostWebMessageAsJson(json); }
                    catch (Exception ex) when (ex is InvalidOperationException or ObjectDisposedException or System.Runtime.InteropServices.COMException)
                    { LogDesktopError(what + " not posted", ex); }
                }));
            }
            catch (Exception ex) when (ex is InvalidOperationException or ObjectDisposedException)
            {
                LogDesktopError(what + " not delivered", ex);
            }
        }

        private void OpenLogsFolder()
        {
            try
            {
                var backend = ServiceDiagnostics.ResolveBackend(AppDomain.CurrentDomain.BaseDirectory, Directory.GetCurrentDirectory());
                Process.Start(new ProcessStartInfo { FileName = "explorer.exe", Arguments = "\"" + backend.ProjectRoot + "\"", UseShellExecute = true });
            }
            catch (Exception ex) { LogDesktopError("open logs folder", ex); }
        }

        private static void LogDesktopError(string context, Exception ex)
        {
            try
            {
                string path = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "desktop_errors.log");
                var fi = new FileInfo(path);
                if (fi.Exists && fi.Length > 1024 * 1024) File.Delete(path);
                File.AppendAllText(path, $"{DateTime.Now:yyyy-MM-dd HH:mm:ss} [{context}] {ex.GetType().Name}: {ex.Message}{Environment.NewLine}", Encoding.UTF8);
            }
            catch (Exception logEx)
            {
                Debug.WriteLine($"LogDesktopError failed: {logEx.Message}");
            }
        }

        public void SaveBaselineBrightness()
        {
            var monitors = GetHardwareMonitors();
            foreach (var m in monitors)
            {
                _baselineBrightnessMap[m.Id] = m.CurrentBrightness;
            }
            try
            {
                string baseDir = AppDomain.CurrentDomain.BaseDirectory;
                string dataDir = Path.Combine(baseDir, "data");
                if (!Directory.Exists(dataDir)) Directory.CreateDirectory(dataDir);
                string json = JsonSerializer.Serialize(_baselineBrightnessMap, new JsonSerializerOptions { WriteIndented = true });
                File.WriteAllText(Path.Combine(dataDir, "dimmer_baseline.json"), json);
            }
            catch (Exception ex) { LogDesktopError("сохранение baseline яркости", ex); }
            NotifyWebviewDimmerState();
        }

        /// <summary>The dimmer tab was turned off: stop the sleep timer and, only if a blackout or ultra-dark was active, lift the overlays and return the saved brightness. Each step runs even if another failed.</summary>
        private void LiftDimmer()
        {
            bool dark = _isBlackout || _isUltraDark;
            var steps = new List<(string, Action)> { ("sleep timer", () => SetSleepTimer(0)) };
            if (dark)
            {
                steps.Add(("ultra-dark", () => SetUltraDark(false)));
                steps.Add(("blackout", () => SetBlackout(false)));
                steps.Add(("baseline brightness", RestoreBaselineBrightness));
            }
            DimmerModule.RunSteps((msg, ex) => LogDesktopError(msg, ex ?? new InvalidOperationException("dimmer lift")), steps.ToArray());
        }

        private DimmerModule? _dimmerModule;
        private readonly Win32Hotkeys _hotkeyWindow = new();

        private sealed class Win32Hotkeys : IHotkeyRegistrar
        {
            private int _lastError;
            /// <summary>The window the hotkeys belong to; set again whenever the form gets a new handle.</summary>
            public IntPtr Handle { get; set; }
            public int LastError => _lastError;
            public bool Register(int id, uint modifiers, uint key)
            {
                bool ok = RegisterHotKey(Handle, id, modifiers, key);
                _lastError = ok ? 0 : System.Runtime.InteropServices.Marshal.GetLastWin32Error();
                return ok;
            }
            public bool Unregister(int id) => UnregisterHotKey(Handle, id);
        }

        public void RestoreBaselineBrightness()
        {
            if (_isBlackout)
            {
                SetBlackout(false);
            }
            var monitors = GetHardwareMonitors();
            var targets = new List<int>();
            foreach (var m in monitors)
            {
                int targetBri = _baselineBrightnessMap.TryGetValue(m.Id, out int savedBaseline) ? savedBaseline : m.CurrentBrightness;
                _monitorBrightnessMap[m.Id] = targetBri;
                _ = SetHardwareBrightness(m.Id, targetBri);
                targets.Add(targetBri);
            }
            if (targets.Count > 0)
            {
                _masterBrightness = (int)Math.Round(targets.Average());
                _masterSet = true;
            }
            NotifyWebviewDimmerState();
        }

        private Task SetHardwareBrightness(string monitorId, int level)

        {

            int clamped = Math.Clamp(level, 0, 100);

            var allMons = GetHardwareMonitors();

            monitorId = MonitorIds.Resolve(monitorId, allMons.Select(m => m.Id).ToList());

            if (monitorId == "master")

            {

                _masterBrightness = clamped;
                            _masterSet = true;

                var mons = GetHardwareMonitors();

                var writes = new List<Task>();
                foreach (var m in mons)
                {
                    writes.Add(SetHardwareBrightness(m.Id, clamped));
                }
                return Task.WhenAll(writes);

            }



            _monitorBrightnessMap[monitorId] = clamped;



            // Run in background task to avoid blocking WebView2 UI thread (serialized via SemaphoreSlim to protect I2C bus)

            return Task.Run(async () =>

            {

                // Wait for the bus as long as it takes (the last value must arrive); only closing the app stops the wait
                try { await _i2cHardwareBusLock.WaitAsync(_hardwareCts.Token); }
                catch (OperationCanceledException) { return; }

                try

                {

                    if (monitorId.StartsWith("DDC_"))

                    {

                        var ddcList = new List<PHYSICAL_MONITOR>();

                        try

                        {

                            EnumDisplayMonitors(IntPtr.Zero, IntPtr.Zero, (IntPtr hMon, IntPtr hdc, ref RECT rc, IntPtr data) =>

                            {

                                if (GetNumberOfPhysicalMonitorsFromHMONITOR(hMon, out uint count) && count > 0)

                                {

                                    var phys = new PHYSICAL_MONITOR[count];

                                    if (GetPhysicalMonitorsFromHMONITOR(hMon, count, phys))

                                    {

                                        ddcList.AddRange(phys);

                                    }

                                }

                                return true;

                            }, IntPtr.Zero);



                            int validDdcIndex = 0;
                            for (int i = 0; i < ddcList.Count; i++)
                            {
                                var mon = ddcList[i];
                                uint min = 0, max = 100;
                                if (!GetMonitorBrightness(mon.hPhysicalMonitor, out min, out uint cur, out max))
                                {
                                    continue;
                                }

                                string desc = (mon.szPhysicalMonitorDescription ?? "").Trim();
                                if (string.IsNullOrEmpty(desc)) desc = $"Display {validDdcIndex + 1}";
                                string checkId = $"DDC_{validDdcIndex}_{desc}";
                                if (checkId == monitorId)
                                {
                                    SetMonitorBrightness(mon.hPhysicalMonitor, (uint)clamped);
                                }
                                validDdcIndex++;
                            }
                        }
                        finally

                        {

                            if (ddcList.Count > 0)

                            {

                                try { DestroyPhysicalMonitors((uint)ddcList.Count, ddcList.ToArray()); } catch { }

                            }

                        }

                    }

                    else if (monitorId.StartsWith("WMI_"))

                    {

                        string targetInstance = monitorId.Substring(4);

                        using var searcher = new ManagementObjectSearcher(@"root\WMI", "SELECT * FROM WmiMonitorBrightnessMethods WHERE Active = True");

                        using var coll = searcher.Get();

                        foreach (ManagementObject obj in coll)

                        {

                            try

                            {

                                string inst = obj["InstanceName"]?.ToString() ?? "";

                                if (string.IsNullOrEmpty(targetInstance) || inst == targetInstance)

                                {

                                    using var inParams = obj.GetMethodParameters("WmiSetBrightness");

                                    inParams["Timeout"] = (uint)1;

                                    inParams["Brightness"] = (byte)clamped;

                                    obj.InvokeMethod("WmiSetBrightness", inParams, null);

                                }

                            }

                            catch { }

                            finally { obj.Dispose(); }

                        }

                    }

                }

                catch (Exception ex)

                {

                    Debug.WriteLine($"[HardwareBrightness] Error: {ex.Message}");

                }

                finally
                {
                    _i2cHardwareBusLock.Release();
                }

            });

        }



        private void NotifyWebviewDimmerState(bool explicitRefresh = false)

        {

            try

            {

                var monitors = GetHardwareMonitors(explicitRefresh);

                if (explicitRefresh && !_isBlackout && monitors.Count > 0)
                {
                    // The poll shows what the hardware reports; the saved baseline is not touched
                    _masterBrightness = (int)Math.Round(monitors.Average(m => m.CurrentBrightness));
                    _masterSet = true;
                }
                if (!_isBlackout)
                    _masterBrightness = MasterBrightness.Shown(_masterSet, _masterBrightness, monitors.Select(m => m.CurrentBrightness).ToList());

                var stateObj = new

                {

                    type = "DIMMER_STATE_CHANGED",

                    state = new

                    {

                        monitors = monitors.Select(m => new

                        {

                            id = m.Id,

                            name = m.Name,

                            device_name = m.DeviceName,

                            is_primary = m.IsPrimary,

                            is_laptop_internal = m.IsLaptopInternal,

                            current_brightness = m.CurrentBrightness,
                            baseline_brightness = m.BaselineBrightness,

                            min_brightness = m.MinBrightness,

                            max_brightness = m.MaxBrightness,

                            supports_control = m.SupportsControl

                        }).ToList(),

                        master_brightness = _masterBrightness,

                        is_dimmed = _masterBrightness < 50,

                        is_blackout = _isBlackout,

                        solo_screen_index = _soloBlackoutIndex,

                        sleep_timer_minutes = _sleepTimerMinutes,

                        sleep_timer_remaining = _sleepTimerRemainingSeconds,

                        away_mode_active = _isBlackout,

                        mute_audio_on_blackout = _muteAudioOnBlackout,

                        ultra_dark_active = _isUltraDark,

                        ultra_dark_tint = _ultraDarkTintPercentage,
                        has_baseline_saved = _baselineBrightnessMap.Count > 0

                    }

                };



                string json = JsonSerializer.Serialize(stateObj);

                this.BeginInvoke(new Action(() =>

                {

                    try

                    {

                        _webView?.CoreWebView2?.PostWebMessageAsJson(json);

                    }

                    catch (Exception ex) { LogDesktopError("отправка сообщения в WebView", ex); }

                }));

            }

            catch (Exception ex)

            {

                Debug.WriteLine($"NotifyWebviewDimmerState error: {ex.Message}");

            }

        }



        private void SetBlackout(bool enabled, int? soloIndex = null)

        {

            _isBlackout = enabled;

            _soloBlackoutIndex = soloIndex;



            this.BeginInvoke(new Action(() =>

            {

                try

                {

                    foreach (var form in _activeBlackoutForms)

                    {

                        try { form.Close(); form.Dispose(); } catch { }

                    }

                    _activeBlackoutForms.Clear();



                    if (enabled)

                    {

                        if (_muteAudioOnBlackout)

                        {

                            try { _blackoutMute.Enter(AudioEndpointController.GetIsMuted, () => AudioEndpointController.SetMute(true)); } catch (Exception ex) { LogDesktopError("выключение звука при блэкауте", ex); }

                        }

                        SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_AWAYMODE_REQUIRED);

                        var screens = Screen.AllScreens;

                        for (int i = 0; i < screens.Length; i++)

                        {

                            if (soloIndex.HasValue && soloIndex.Value != i) continue;

                            var bf = new BlackoutOverlayForm(screens[i].Bounds, () =>

                            {

                                SetBlackout(false);

                                NotifyWebviewDimmerState();

                            });

                            bf.Show();

                            _activeBlackoutForms.Add(bf);

                        }

                    }

                    else

                    {

                        // Returns the sound only if this blackout muted it (the memory is empty otherwise)
                        {

                            try { _blackoutMute.Exit(() => AudioEndpointController.SetMute(false)); } catch (Exception ex) { LogDesktopError("возврат звука после блэкаута", ex); }

                        }

                        SetThreadExecutionState(ES_CONTINUOUS);

                    }

                }

                catch (Exception ex)

                {

                    Debug.WriteLine($"Error toggling blackout: {ex.Message}");

                }

            }));

        }



        internal class BlackoutOverlayForm : Form

        {

            private readonly Action _onDismiss;



            public BlackoutOverlayForm(Rectangle bounds, Action onDismiss)

            {

                _onDismiss = onDismiss;

                AutoScaleMode = AutoScaleMode.None;

                FormBorderStyle = FormBorderStyle.None;

                StartPosition = FormStartPosition.Manual;

                Bounds = bounds;

                BackColor = Color.Black;

                TopMost = true;

                DoubleBuffered = true;

                Cursor = Cursors.Default;



                                KeyDown += (s, e) =>

                {

                    if (e.KeyCode == Keys.Escape || (e.Alt && e.KeyCode == Keys.Back))

                    {

                        _onDismiss?.Invoke();

                    }

                };


            }



            protected override CreateParams CreateParams

            {

                get

                {

                    CreateParams cp = base.CreateParams;

                    cp.ExStyle |= 0x80 | 0x08; // WS_EX_TOOLWINDOW | WS_EX_TOPMOST

                    return cp;

                }

            }

        }



        internal class UltraDarkOverlayForm : Form

        {

            public UltraDarkOverlayForm(Rectangle bounds, int tintPercent)

            {

                AutoScaleMode = AutoScaleMode.None;

                FormBorderStyle = FormBorderStyle.None;

                StartPosition = FormStartPosition.Manual;

                Bounds = bounds;

                BackColor = Color.Black;

                TopMost = true;


                DoubleBuffered = true;

                Opacity = Math.Clamp(tintPercent, 10, 95) / 100.0;

            }



            protected override CreateParams CreateParams

            {

                get

                {

                    CreateParams cp = base.CreateParams;

                    cp.ExStyle |= 0x20 | 0x80 | 0x08 | 0x08000000;

                    return cp;

                }

            }



            protected override bool ShowWithoutActivation => true;

        }

    }



    public static class ChildProcessTracker

    {

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode)]

        static extern IntPtr CreateJobObject(IntPtr lpJobAttributes, string? lpName);



        [DllImport("kernel32.dll")]

        static extern bool SetInformationJobObject(IntPtr hJob, JobObjectInfoType infoType, IntPtr lpJobObjectInfo, uint cbJobObjectInfoLength);



        [DllImport("kernel32.dll", SetLastError = true)]

        static extern bool AssignProcessToJobObject(IntPtr hJob, IntPtr hProcess);



        private static readonly IntPtr _jobHandle;



        static ChildProcessTracker()

        {

            try

            {

                _jobHandle = CreateJobObject(IntPtr.Zero, null);

                if (_jobHandle != IntPtr.Zero)

                {

                    var info = new JOBOBJECT_BASIC_LIMIT_INFORMATION

                    {

                        LimitFlags = 0x2000 // JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE

                    };

                    var extendedInfo = new JOBOBJECT_EXTENDED_LIMIT_INFORMATION

                    {

                        BasicLimitInformation = info

                    };

                    int length = Marshal.SizeOf(typeof(JOBOBJECT_EXTENDED_LIMIT_INFORMATION));

                    IntPtr extendedInfoPtr = Marshal.AllocHGlobal(length);

                    try

                    {

                        Marshal.StructureToPtr(extendedInfo, extendedInfoPtr, false);

                        SetInformationJobObject(_jobHandle, JobObjectInfoType.ExtendedLimitInformation, extendedInfoPtr, (uint)length);

                    }

                    finally

                    {

                        Marshal.FreeHGlobal(extendedInfoPtr);

                    }

                }

            }

            catch (Exception ex)

            {

                Debug.WriteLine($"Failed to initialize JobObject: {ex.Message}");

            }

        }



        public static void AddProcess(Process process)

        {

            if (_jobHandle != IntPtr.Zero && process != null)

            {

                try

                {

                    AssignProcessToJobObject(_jobHandle, process.Handle);

                }

                catch (Exception ex)

                {

                    Debug.WriteLine($"Failed to assign process to JobObject: {ex.Message}");

                }

            }

        }



        [StructLayout(LayoutKind.Sequential)]

        struct IO_COUNTERS

        {

            public ulong ReadOperationCount;

            public ulong WriteOperationCount;

            public ulong OtherOperationCount;

            public ulong ReadTransferCount;

            public ulong WriteTransferCount;

            public ulong OtherTransferCount;

        }



        [StructLayout(LayoutKind.Sequential)]

        struct JOBOBJECT_BASIC_LIMIT_INFORMATION

        {

            public long PerProcessUserTimeLimit;

            public long PerJobUserTimeLimit;

            public uint LimitFlags;

            public UIntPtr MinimumWorkingSetSize;

            public UIntPtr MaximumWorkingSetSize;

            public uint ActiveProcessLimit;

            public UIntPtr Affinity;

            public uint PriorityClass;

            public uint SchedulingClass;

        }



        [StructLayout(LayoutKind.Sequential)]

        struct JOBOBJECT_EXTENDED_LIMIT_INFORMATION

        {

            public JOBOBJECT_BASIC_LIMIT_INFORMATION BasicLimitInformation;

            public IO_COUNTERS IoInfo;

            public UIntPtr ProcessMemoryLimit;

            public UIntPtr JobMemoryLimit;

            public UIntPtr PeakProcessMemoryLimit;

            public UIntPtr PeakJobMemoryLimit;

        }



        enum JobObjectInfoType

        {

            ExtendedLimitInformation = 9

        }

    }

}









