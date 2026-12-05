namespace TwitchDropsSentinel
{
    /// <summary>
    /// A restart starts the new exe while the old one still holds the single-instance mutex (Environment.Exit skips the release).
    /// The child carries a marker and waits for that mutex instead of mistaking the dying window for a running copy.
    /// </summary>
    public static class RestartHandoff
    {
        public const string RestartedArg = "--restarted";
        public const int MutexWaitMs = 12_000;

        public static bool IsRestarted(string[]? args) =>
            args != null && args.Any(a => a.Equals(RestartedArg, StringComparison.OrdinalIgnoreCase));

        public static bool ShouldWaitForMutex(bool isNewInstance, bool restarted) => !isNewInstance && restarted;

        public static string RestartArguments() => RestartedArg;

        /// <summary>The restart goes through explorer.exe (outside our job object), which passes no arguments, so the marker travels as a file.</summary>
        public const string MarkerFile = "restart.handoff";
        public static readonly TimeSpan MarkerMaxAge = TimeSpan.FromSeconds(30);

        /// <summary>The marker lives in the app's data folder (the install folder may be read-only for the user).</summary>
        public static string MarkerDir(string baseDir) => Path.Combine(baseDir, "data");

        public static void WriteMarker(string dir, DateTime utcNow)
        {
            Directory.CreateDirectory(dir);
            File.WriteAllText(Path.Combine(dir, MarkerFile), utcNow.Ticks.ToString(System.Globalization.CultureInfo.InvariantCulture));
        }

        /// <summary>True for a marker written in the last 30 s; the file is removed either way, so a stale one never makes a later start wait.
        /// The marker is parsed first: a failed delete is reported through onDeleteError and never turns a valid marker into "not restarted".</summary>
        public static bool ConsumeMarker(string dir, DateTime utcNow, Action<Exception>? onDeleteError = null)
        {
            string path = Path.Combine(dir, MarkerFile);
            if (!File.Exists(path)) return false;
            string text = File.ReadAllText(path).Trim();
            try { File.Delete(path); }
            catch (Exception ex) { onDeleteError?.Invoke(ex); }
            if (!long.TryParse(text, System.Globalization.NumberStyles.None, System.Globalization.CultureInfo.InvariantCulture, out long ticks)
                || ticks < DateTime.MinValue.Ticks || ticks > DateTime.MaxValue.Ticks) return false;
            var age = utcNow - new DateTime(ticks, DateTimeKind.Utc);
            return age >= TimeSpan.Zero && age <= MarkerMaxAge;
        }

        /// <summary>True when the mutex is ours: free, or abandoned by a parent that exited without releasing. False on timeout.</summary>
        public static bool TryAcquire(Mutex mutex, int timeoutMs)
        {
            try { return mutex.WaitOne(timeoutMs); }
            catch (AbandonedMutexException) { return true; }
        }
    }

    /// <summary>How long the host waits for the service to exit before killing it.</summary>
    public static class BackendShutdownWait
    {
        // core/steam_idle/controller.py SHUTDOWN_BUDGET_SECONDS is 19 s; the margin covers process teardown.
        public static readonly TimeSpan Graceful = TimeSpan.FromSeconds(21);
        public static readonly TimeSpan Short = TimeSpan.FromMilliseconds(2500);

        /// <summary>The service accepted /api/shutdown and is closing itself in order: give it the full budget. Otherwise it may be hung: short wait.</summary>
        public static TimeSpan For(bool shutdownAccepted) => shutdownAccepted ? Graceful : Short;
    }
}
