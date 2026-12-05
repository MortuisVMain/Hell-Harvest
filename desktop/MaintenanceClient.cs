using System.Diagnostics;
using System.Globalization;
using System.Text;
using System.Text.Json;

namespace TwitchDropsSentinel
{
    /// <summary>What the app shares with HellHarvestMaintenance.exe: a fixed whitelist, one scheduled task per id, one result file per id in the helper's Program Files folder.</summary>
    public static class MaintenanceProtocol
    {
        public static readonly string[] Whitelist = { "winnat_restart", "time_resync" };
        public const string TaskPrefix = @"\Hell Harvest\Maintenance ";
        public const string InstallFolderName = "Hell Harvest Maintenance";

        public static bool IsKnown(string? id) => id != null && Array.IndexOf(Whitelist, id) >= 0;

        public static string TaskName(string id) => TaskPrefix + id;

        /// <summary>Written by the app (not elevated) after the helper installed; only a hint, the task query decides.</summary>
        public static string MarkerPath(string appDir) => Path.Combine(appDir, "data", "maintenance_helper.json");

        /// <summary>Program Files is writable by administrators only, so a user process cannot forge the result.</summary>
        public static string ResultPath(string programFiles, string id) => Path.Combine(programFiles, InstallFolderName, "results", id + ".json");

        public static string MarkerJson() => JsonSerializer.Serialize(new { installed = true });

        /// <summary>The finishedAt of a result file, or null when it is missing or not readable whole.</summary>
        public static DateTime? FinishedAt(string? json)
        {
            if (string.IsNullOrWhiteSpace(json)) return null;
            try
            {
                using var doc = JsonDocument.Parse(json);
                var root = doc.RootElement;
                return root.ValueKind == JsonValueKind.Object && root.TryGetProperty("finishedAt", out var f) && f.ValueKind == JsonValueKind.String
                    && DateTime.TryParse(f.GetString(), CultureInfo.InvariantCulture, DateTimeStyles.AdjustToUniversal | DateTimeStyles.AssumeUniversal, out var t) ? t : null;
            }
            catch (JsonException)
            {
                return null;  // half-written file: the next poll reads it whole
            }
        }

        /// <summary>The result as a FixResult, or null when it is not readable yet or is not newer than the request.
        /// Newer = finishedAt later than the moment of the request, or different from the result that was there before
        /// (time_resync can move the clock back, so the clock alone cannot decide).</summary>
        public static FixResult? ParseResult(string? json, string id, DateTime requestedUtc, DateTime? previousFinishedAt)
        {
            if (FinishedAt(json) is not { } finished || (finished <= requestedUtc && finished == previousFinishedAt)) return null;
            using var doc = JsonDocument.Parse(json!);
            var root = doc.RootElement;
            bool ok = root.TryGetProperty("ok", out var o) && o.ValueKind == JsonValueKind.True;
            string message = root.TryGetProperty("message", out var m) && m.ValueKind == JsonValueKind.String ? m.GetString() ?? "" : "";
            if (message.Length == 0) message = ok ? "Done." : "The helper reported a failure.";
            return new FixResult(id, ok, message, Done: Strings(root, "done"), Steps: Strings(root, "steps"));
        }

        private static IReadOnlyList<string>? Strings(JsonElement root, string name) =>
            root.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.Array
                ? v.EnumerateArray().Where(x => x.ValueKind == JsonValueKind.String).Select(x => x.GetString() ?? "").ToList() : null;

        /// <summary>Arguments of the bundled helper for the no-task path; null for an unknown id. No path is ever passed.</summary>
        public static string? OnceArguments(string id) => IsKnown(id) ? "--once " + id : null;
    }

    /// <summary>Runs the administrator fixes: through the helper's scheduled task (no prompt), else through one UAC prompt.</summary>
    public static class MaintenanceClient
    {
        public const string HelperExe = "HellHarvestMaintenance.exe";
        private const int UacDeclined = 1223;

        private static string L(bool ru, string r, string e) => ru ? r : e;

        /// <summary>Full path: a bare name would be searched in the app folder and on PATH.</summary>
        private static string Schtasks => Path.Combine(Environment.SystemDirectory, "schtasks.exe");

        private static string ProgramFiles => Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles);

        /// <summary>The marker is a cheap hint (no marker: no query); the scheduled tasks answering a query decide.</summary>
        public static bool IsInstalled(string appDir)
        {
            try
            {
                if (!File.Exists(MaintenanceProtocol.MarkerPath(appDir))) return false;
                return MaintenanceProtocol.Whitelist.All(id => RunHidden(Schtasks, $"/Query /TN \"{MaintenanceProtocol.TaskName(id)}\"", 15000) == 0);
            }
            catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or System.ComponentModel.Win32Exception)
            {
                Debug.WriteLine("MaintenanceClient: install check failed: " + ex.Message);
                return false;
            }
        }

        /// <summary>Runs one whitelisted fix. Never throws: every failure is a FixResult with the manual steps.</summary>
        public static FixResult Run(string id, string appDir, bool ru, int timeoutMs = 90000)
        {
            if (!MaintenanceProtocol.IsKnown(id)) return new FixResult(id, false, L(ru, "Неизвестное исправление.", "Unknown fix."));
            try
            {
                if (File.Exists(MaintenanceProtocol.MarkerPath(appDir)))
                {
                    var viaHelper = RunViaHelper(id, ru, timeoutMs);
                    if (viaHelper != null) return viaHelper;
                }
                return RunViaUac(id, appDir, ru, timeoutMs);
            }
            catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or System.ComponentModel.Win32Exception or InvalidOperationException)
            {
                Debug.WriteLine("MaintenanceClient: " + id + " failed: " + ex);
                return new FixResult(id, false, L(ru, "Исправление не выполнено: ", "The fix did not run: ") + ex.Message, Steps: ManualSteps(id, ru));
            }
        }

        private static string? ReadResult(string path)
        {
            try { return File.Exists(path) ? File.ReadAllText(path) : null; }
            catch (IOException ex) { Debug.WriteLine("MaintenanceClient: result not readable yet: " + ex.Message); return null; }  // the helper still writes it
        }

        /// <summary>Null when the task could not be started (the caller falls back to UAC).</summary>
        private static FixResult? RunViaHelper(string id, bool ru, int timeoutMs)
        {
            string resultPath = MaintenanceProtocol.ResultPath(ProgramFiles, id);
            DateTime? previous = MaintenanceProtocol.FinishedAt(ReadResult(resultPath));
            DateTime requested = DateTime.UtcNow;
            int exit = RunHidden(Schtasks, $"/Run /TN \"{MaintenanceProtocol.TaskName(id)}\"", 15000);
            if (exit != 0)
            {
                Debug.WriteLine($"MaintenanceClient: schtasks /Run exited {exit}; falling back to UAC");
                return null;
            }
            var deadline = DateTime.UtcNow.AddMilliseconds(timeoutMs);
            while (DateTime.UtcNow < deadline)
            {
                Thread.Sleep(500);
                var result = MaintenanceProtocol.ParseResult(ReadResult(resultPath), id, requested, previous);
                if (result != null) return result.Ok ? result : result with { Steps = result.Steps is { Count: > 0 } ? result.Steps : ManualSteps(id, ru) };
            }
            return new FixResult(id, false, L(ru, $"Помощник не ответил за {timeoutMs / 1000} с.", $"The helper did not answer within {timeoutMs / 1000} s."), Steps: ManualSteps(id, ru));
        }

        /// <summary>No task: the bundled helper runs the action once under a UAC prompt and answers with its exit code only.</summary>
        private static FixResult RunViaUac(string id, string appDir, bool ru, int timeoutMs)
        {
            string file = Path.Combine(appDir, HelperExe);
            string? args = MaintenanceProtocol.OnceArguments(id);
            if (args == null || !File.Exists(file))
                return new FixResult(id, false, L(ru, "Помощник не найден в папке приложения.", "The helper was not found in the app folder."), Steps: ManualSteps(id, ru));
            var (declined, exit) = RunElevated(file, args, timeoutMs);
            if (declined) return new FixResult(id, false, L(ru, "Windows не получил разрешение: запрос прав отклонён.", "Windows did not get permission: the administrator prompt was declined."), Steps: ManualSteps(id, ru));
            if (exit != 0) return new FixResult(id, false, L(ru, $"Команда завершилась с кодом {exit}.", $"The command exited with code {exit}."), Steps: ManualSteps(id, ru));
            return new FixResult(id, true, L(ru, "Готово.", "Done."), Done: new[] { DoneLine(id, ru) });
        }

        private static string DoneLine(string id, bool ru) => id == "winnat_restart"
            ? L(ru, "Служба winnat перезапущена.", "The winnat service was restarted.")
            : L(ru, "Время Windows синхронизировано.", "Windows time was synchronized.");

        public static string[] ManualSteps(string id, bool ru) => id == "winnat_restart"
            ? new[] { L(ru, "Откройте командную строку от имени администратора.", "Open a command prompt as administrator."), "net stop winnat", "net start winnat" }
            : new[] { L(ru, "Откройте командную строку от имени администратора.", "Open a command prompt as administrator."), "net start w32time", "w32tm /resync /force" };

        /// <summary>Installs the helper (one UAC prompt); the marker is written here, not elevated, after it succeeded.</summary>
        public static (bool Ok, string Message) Install(string appDir, bool ru)
        {
            var r = RunBundled(appDir, "--install", ru);
            if (!r.Ok) return r;
            try
            {
                string marker = MaintenanceProtocol.MarkerPath(appDir);
                Directory.CreateDirectory(Path.GetDirectoryName(marker)!);
                File.WriteAllText(marker, MaintenanceProtocol.MarkerJson(), new UTF8Encoding(false));
                return r;
            }
            catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
            {
                Debug.WriteLine("MaintenanceClient: marker not written: " + ex);
                return (false, ex.Message);
            }
        }

        public static (bool Ok, string Message) Uninstall(string appDir, bool ru)
        {
            var r = RunBundled(appDir, "--uninstall", ru);
            if (!r.Ok) return r;
            try
            {
                File.Delete(MaintenanceProtocol.MarkerPath(appDir));
                return r;
            }
            catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
            {
                Debug.WriteLine("MaintenanceClient: marker not deleted: " + ex);
                return (false, ex.Message);
            }
        }

        private static (bool Ok, string Message) RunBundled(string appDir, string verb, bool ru)
        {
            string file = Path.Combine(appDir, HelperExe);
            if (!File.Exists(file)) return (false, L(ru, "Помощник не найден в папке приложения.", "The helper was not found in the app folder."));
            try
            {
                var (declined, exit) = RunElevated(file, verb, 60000);
                if (declined) return (false, L(ru, "Запрос прав администратора отклонён.", "The administrator prompt was declined."));
                return exit == 0 ? (true, "") : (false, L(ru, $"Помощник завершился с кодом {exit}.", $"The helper exited with code {exit}."));
            }
            catch (Exception ex) when (ex is System.ComponentModel.Win32Exception or InvalidOperationException)
            {
                Debug.WriteLine("MaintenanceClient: " + verb + " failed: " + ex);
                return (false, ex.Message);
            }
        }

        private static (bool Declined, int ExitCode) RunElevated(string file, string args, int timeoutMs)
        {
            try
            {
                using var proc = Process.Start(new ProcessStartInfo { FileName = file, Arguments = args, UseShellExecute = true, Verb = "runas", WindowStyle = ProcessWindowStyle.Hidden, WorkingDirectory = Environment.SystemDirectory });
                if (proc == null) return (false, -1);
                if (!proc.WaitForExit(timeoutMs)) return (false, -2);
                return (false, proc.ExitCode);
            }
            catch (System.ComponentModel.Win32Exception ex) when (ex.NativeErrorCode == UacDeclined)
            {
                return (true, -1);
            }
        }

        private static int RunHidden(string file, string args, int timeoutMs)
        {
            using var proc = Process.Start(new ProcessStartInfo { FileName = file, Arguments = args, CreateNoWindow = true, UseShellExecute = false, WorkingDirectory = Environment.SystemDirectory });
            if (proc == null) return -1;
            if (proc.WaitForExit(timeoutMs)) return proc.ExitCode;
            try { proc.Kill(); }
            catch (InvalidOperationException ex) { Debug.WriteLine($"MaintenanceClient: {file} already exited: {ex.Message}"); }
            return -2;
        }
    }
}
