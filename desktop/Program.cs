using System.ComponentModel;
using System.Diagnostics;
using System.Globalization;
using System.Runtime.InteropServices;
using System.Windows.Forms;

namespace TwitchDropsSentinel
{
    public static class Program
    {
        [DllImport("shell32.dll", SetLastError = true)]
        private static extern int SetCurrentProcessExplicitAppUserModelID([MarshalAs(UnmanagedType.LPWStr)] string AppID);

        [DllImport("user32.dll", SetLastError = true, CharSet = CharSet.Auto)]
        public static extern uint RegisterWindowMessage(string lpString);

        [DllImport("user32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        public static extern bool PostMessage(IntPtr hWnd, uint Msg, IntPtr wParam, IntPtr lParam);

        private delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);

        [DllImport("user32.dll")]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool EnumWindows(EnumWindowsProc callback, IntPtr lParam);

        [DllImport("user32.dll")]
        private static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint processId);

        private const uint WM_CLOSE = 0x0010;
        private static readonly IntPtr HWND_BROADCAST = new IntPtr(0xffff);
        public static uint WM_SENTINEL_SHOW;
        public static uint WM_SENTINEL_HEALTH;
        private static InstanceMutexes? _instance;

        private static void LogCrash(string tag, Exception ex)
        {
            try
            {
                string log = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "crash.log");
                File.AppendAllText(log, $"[{DateTime.UtcNow:O}] [{tag}] {ex}\n");
            }
            catch { }
        }

        private static void LogStartConflict(string message)
        {
            try { File.AppendAllText(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "crash.log"), $"[{DateTime.UtcNow:O}] [StartConflict] {message}\n"); }
            catch { }
        }

        /// <summary>
        /// The mutex is taken. When the owner is an older copy from another folder and the user agrees, close it (politely, then its
        /// whole process tree) and take the mutex over; true means this copy goes on starting. Any failure keeps the old behaviour.
        /// </summary>
        private static bool TryReplaceOlderCopy()
        {
            var handles = new Dictionary<int, Process>();
            try
            {
                string ownDir = AppContext.BaseDirectory.TrimEnd('\\', '/');
                string ownVersion = StartConflict.ReadVersion(ownDir) ?? typeof(Program).Assembly.GetName().Version?.ToString(3) ?? "0";
                var running = new List<RunningCopy>();
                foreach (var process in AppIds.ExeNames.SelectMany(n => Process.GetProcessesByName(Path.GetFileNameWithoutExtension(n))))
                {
                    try
                    {
                        string? exe = process.MainModule?.FileName;
                        if (exe != null)
                        {
                            running.Add(new RunningCopy(process.Id, exe, process.StartTime));
                            handles[process.Id] = process; // kept: the close re-checks this very process, not a pid
                            continue;
                        }
                    }
                    catch (Exception ex) when (ex is Win32Exception || ex is InvalidOperationException) { } // another user's process
                    process.Dispose();
                }
                bool russian = StartConflict.IsRussian(ownDir, CultureInfo.CurrentUICulture.TwoLetterISOLanguageName);
                return StartConflict.Resolve(ownDir, ownVersion, Environment.ProcessId, running, StartConflict.ReadVersion,
                    copies => AskReplace(StartConflict.DialogText(copies, russian)),
                    copy => StartConflict.CloseVerified(copy, new ProcessHandle(handles[copy.Pid]), StartConflict.CloseGrace, LogStartConflict),
                    () => _instance != null && _instance.TryAcquireAll(StartConflict.MutexWait))
                    == StartConflictOutcome.StartThisCopy;
            }
            catch (Exception ex)
            {
                LogCrash("StartConflict", ex);
                return false;
            }
            finally
            {
                foreach (var process in handles.Values) process.Dispose();
            }
        }

        /// <summary>Yes/No in front of everything, with No as the default: Enter or a stray key must not close a running copy.</summary>
        private static bool AskReplace(string text)
        {
            using var owner = new Form
            {
                TopMost = true, ShowInTaskbar = false, FormBorderStyle = FormBorderStyle.None, StartPosition = FormStartPosition.Manual,
                Location = new System.Drawing.Point(-32000, -32000), Size = new System.Drawing.Size(1, 1)
            };
            owner.Show();
            owner.Activate();
            return MessageBox.Show(owner, text, "Hell Harvest", MessageBoxButtons.YesNo, MessageBoxIcon.Question,
                MessageBoxDefaultButton.Button2) == DialogResult.Yes;
        }

        /// <summary>
        /// The old copy as the close logic sees it. The polite close is WM_CLOSE to every top-level window of the process, hidden ones
        /// included (CloseMainWindow only reaches a visible main window, and a copy in the tray has none).
        /// </summary>
        private sealed class ProcessHandle : IProcessHandle
        {
            private readonly Process _process;
            public ProcessHandle(Process process) { _process = process; }
            public bool HasExited => _process.HasExited;
            public DateTime StartTime => _process.StartTime;
            public string? ExePath => _process.MainModule?.FileName;
            public bool WaitForExit(TimeSpan timeout) => _process.WaitForExit((int)timeout.TotalMilliseconds);
            public void KillTree() => _process.Kill(entireProcessTree: true);

            public bool RequestClose()
            {
                uint pid = (uint)_process.Id;
                bool posted = false;
                EnumWindows((hwnd, _) =>
                {
                    GetWindowThreadProcessId(hwnd, out uint owner);
                    if (owner == pid) posted |= PostMessage(hwnd, WM_CLOSE, IntPtr.Zero, IntPtr.Zero);
                    return true;
                }, IntPtr.Zero);
                return posted;
            }
        }

        /// <summary>Lets a click on the service toast start this exe: hellharvest:// is registered for the current user (HKCU\Software\Classes), nothing machine-wide.</summary>
        private static void RegisterToastScheme()
        {
            try { HealthLaunch.EnsureRegistered(new CurrentUserProtocolStore(), Environment.ProcessPath ?? ""); }
            catch (Exception ex) when (ex is System.Security.SecurityException || ex is UnauthorizedAccessException || ex is IOException) { LogCrash("ToastScheme", ex); }
        }

        private static void LogMigration(string message)
        {
            try { File.AppendAllText(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "crash.log"), $"[{DateTime.UtcNow:O}] [Rename] {message}\n"); }
            catch { }
        }

        /// <summary>The file version of a built exe, null for a missing or damaged file.</summary>
        private static Version? ExeVersion(string path)
        {
            try { return Version.TryParse(FileVersionInfo.GetVersionInfo(path).FileVersion, out var v) ? v : null; }
            catch (Exception ex) when (ex is FileNotFoundException || ex is IOException || ex is UnauthorizedAccessException) { return null; }
        }

        /// <summary>True when this process runs as TwitchDropsSentinel.exe and HellHarvest.exe was started in its place (docs/adr/007-rename-internal-ids.md).</summary>
        private static bool HandOffFromLegacyExe(string[] args)
        {
            try
            {
                return LegacyMigration.HandOff(Environment.ProcessPath ?? "",
                    (from, to) => LegacyMigration.PlaceNewExe(from, to, ExeVersion, LogMigration),
                    exe =>
                    {
                        var start = new ProcessStartInfo(exe) { UseShellExecute = false, WorkingDirectory = Path.GetDirectoryName(exe) ?? "" };
                        foreach (string arg in args) start.ArgumentList.Add(arg);
                        try { using var _ = Process.Start(start); return true; }
                        catch (Exception ex) when (ex is Win32Exception || ex is InvalidOperationException) { LogMigration("start failed: " + ex.Message); return false; }
                    },
                    LogMigration);
            }
            catch (Exception ex)
            {
                LogCrash("Rename", ex);
                return false;
            }
        }

        /// <summary>Running as HellHarvest.exe: autostart, shortcuts and the old exe of this folder are moved over in the background.</summary>
        private static void StartLegacyCleanup()
        {
            string? exe = Environment.ProcessPath;
            if (exe == null || !Path.GetFileName(exe).Equals(AppIds.ExeName, StringComparison.OrdinalIgnoreCase)) return;
            string dir = Path.GetDirectoryName(exe) ?? "";
            Task.Run(() =>
            {
                try { LegacyMigration.Run(dir, new CurrentUserRunStore(), new UserShortcutStore(), TimeSpan.FromSeconds(30), LogMigration); }
                catch (Exception ex) { LogCrash("Rename", ex); }
            });
        }

        [STAThread]
        public static void Main(string[] args)
        {
            try
            {
                SetCurrentProcessExplicitAppUserModelID(AppIds.Aumid);
            }
            catch { }

            WM_SENTINEL_SHOW = RegisterWindowMessage("WM_SENTINEL_SHOW_V3_0");
            WM_SENTINEL_HEALTH = RegisterWindowMessage("WM_SENTINEL_HEALTH_V4_2");
            bool openHealth = HealthLaunch.FindHealthArg(args) != null; // a click on the service toast starts this exe with hellharvest://health

            // started as TwitchDropsSentinel.exe (the 4.4.x updater restarts that name): hand over to HellHarvest.exe before any mutex is taken
            if (HandOffFromLegacyExe(args)) return;

            bool isNewInstance = false;
            try
            {
                // the new name and the 4.4.x one: an old copy started later still finds this one running
                _instance = new InstanceMutexes(AppIds.MutexName, AppIds.LegacyMutexName);
                isNewInstance = _instance.OwnsAll;
            }
            catch
            {
                isNewInstance = true;
            }

            try
            {
                Application.SetUnhandledExceptionMode(UnhandledExceptionMode.CatchException);
                ApplicationConfiguration.Initialize(); // before the first window: the question below is one
            }
            catch (Exception ex)
            {
                LogCrash("Initialize", ex);
                return;
            }

            bool restarted = RestartHandoff.IsRestarted(args);
            try { restarted |= RestartHandoff.ConsumeMarker(RestartHandoff.MarkerDir(AppDomain.CurrentDomain.BaseDirectory), DateTime.UtcNow, ex => LogCrash("RestartHandoff marker delete", ex)); }
            catch (Exception ex) { LogCrash("RestartHandoff marker", ex); }
            if (RestartHandoff.ShouldWaitForMutex(isNewInstance, restarted) && _instance != null)
            {
                // Started by the restart of the previous window, which still holds the mutex until its process is gone.
                isNewInstance = _instance.TryAcquireAll(TimeSpan.FromMilliseconds(RestartHandoff.MutexWaitMs));
                if (!isNewInstance) LogCrash("RestartHandoff", new TimeoutException("the previous window still holds the single-instance mutex after " + RestartHandoff.MutexWaitMs + " ms"));
            }

            if (!isNewInstance && !TryReplaceOlderCopy())
            {
                // App already running! Wake existing instance from tray and exit immediately
                if (openHealth) PostMessage(HWND_BROADCAST, WM_SENTINEL_HEALTH, IntPtr.Zero, IntPtr.Zero);
                else PostMessage(HWND_BROADCAST, WM_SENTINEL_SHOW, IntPtr.Zero, IntPtr.Zero);
                return;
            }

            AppDomain.CurrentDomain.UnhandledException += (s, e) =>
            {
                try
                {
                    string log = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "crash.log");
                    File.AppendAllText(log, $"[{DateTime.UtcNow:O}] [UnhandledException] {e.ExceptionObject}\n");
                }
                catch { }
            };

            Application.ThreadException += (s, e) =>
            {
                try
                {
                    string log = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "crash.log");
                    File.AppendAllText(log, $"[{DateTime.UtcNow:O}] [ThreadException] {e.Exception}\n");
                }
                catch { }
            };

            try
            {
                bool startMinimized = args != null && args.Any(a => a.Equals("--minimized", StringComparison.OrdinalIgnoreCase));
                RegisterToastScheme();
                StartLegacyCleanup();
                Application.Run(new MainForm(startMinimized && !openHealth, openHealth));
            }
            catch (Exception ex)
            {
                try
                {
                    string log = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "crash.log");
                    File.AppendAllText(log, $"[{DateTime.UtcNow:O}] [MainException] {ex}\n");
                }
                catch { }
            }
            finally
            {
                _instance?.Dispose();
            }
        }
    }
}
