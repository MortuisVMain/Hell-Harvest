using System.Diagnostics;
using System.Text;
using HellHarvest.Maintenance;

return Entry.Execute(args);

namespace HellHarvest.Maintenance
{
    internal static class Entry
    {
        /// <summary>Known-folder path (HKLM), not the ProgramFiles environment variable: the user's environment cannot move it.</summary>
        static string InstallDir => Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), MaintenanceLogic.InstallFolderName);

        public static int Execute(string[] args)
        {
            var cmd = MaintenanceLogic.ParseArgs(args);
            var env = new SystemEnvironment();
            FileStream? self = null;
            try
            {
                // --install copies itself: pin the file first so it cannot be swapped until the copy is done
                if (cmd.Kind == CommandKind.Install) self = OpenSelf();
                switch (cmd.Kind)
                {
                    case CommandKind.Install: return Install(self!, env);
                    case CommandKind.Uninstall: return Uninstall(env);
                    case CommandKind.Run:
                        return MaintenanceLogic.RunTask(cmd.ActionId!, InstallDir, env).Ok ? 0 : 1;
                    case CommandKind.Once:
                        return MaintenanceLogic.RunOnce(cmd.ActionId!, env) ? 0 : 1;
                    default:
                        Log("bad command line: " + cmd.Error);
                        return 2;
                }
            }
            catch (Exception ex)
            {
                Log($"{cmd.Kind} failed: {ex.GetType().Name}: {ex.Message}");
                return 3;
            }
            finally { self?.Dispose(); }
        }

        static FileStream OpenSelf()
        {
            string path = Environment.ProcessPath ?? throw new InvalidOperationException("no process path");
            return new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read);
        }

        /// <summary>No console and no UI: failures go to the log in the helper's Program Files folder, never next to a copy in a user folder.</summary>
        static void Log(string line)
        {
            try
            {
                if (Directory.Exists(InstallDir))
                    File.AppendAllText(MaintenanceLogic.LogPath(InstallDir), $"{DateTime.UtcNow:yyyy-MM-ddTHH:mm:ssZ} {line}{Environment.NewLine}", new UTF8Encoding(false));
                else Debug.WriteLine("HellHarvestMaintenance: " + line);
            }
            catch (IOException ex) { Debug.WriteLine("HellHarvestMaintenance: log not written: " + ex.Message + " | " + line); }
            catch (UnauthorizedAccessException ex) { Debug.WriteLine("HellHarvestMaintenance: log not written (not elevated): " + ex.Message + " | " + line); }
        }

        static int Install(FileStream self, SystemEnvironment env)
        {
            if (!SystemEnvironment.IsElevated()) { Log("--install refused: not elevated"); return 4; }
            string sid = SystemEnvironment.CurrentUserSid();
            string target = Path.Combine(InstallDir, MaintenanceLogic.ExeName);
            Directory.CreateDirectory(InstallDir);
            if (!string.Equals(Path.GetFullPath(self.Name), Path.GetFullPath(target), StringComparison.OrdinalIgnoreCase))
            {
                using var dst = new FileStream(target, FileMode.Create, FileAccess.Write, FileShare.None);
                self.CopyTo(dst);
            }
            self.Dispose();

            string schtasks = Path.Combine(env.SystemDir, "schtasks.exe");
            foreach (string id in MaintenanceLogic.Whitelist)
            {
                // staged in the admin-only folder: a user process cannot rewrite it before schtasks reads it
                string xml = Path.Combine(InstallDir, "task-" + id + ".xml");
                try
                {
                    File.WriteAllText(xml, MaintenanceLogic.BuildTaskXml(target, id, sid), Encoding.Unicode);
                    var r = env.RunProcess(schtasks, $"/Create /XML \"{xml}\" /TN \"{MaintenanceLogic.TaskName(id)}\" /F");
                    if (r.ExitCode != 0) { Log($"schtasks /Create {id} failed: {r.ExitCode} {r.Output.Trim()}"); return 6; }
                }
                finally { File.Delete(xml); }
            }
            return 0;
        }

        static int Uninstall(SystemEnvironment env)
        {
            if (!SystemEnvironment.IsElevated()) { Log("--uninstall refused: not elevated"); return 4; }
            string schtasks = Path.Combine(env.SystemDir, "schtasks.exe");
            foreach (string id in MaintenanceLogic.Whitelist)
            {
                var del = env.RunProcess(schtasks, $"/Delete /TN \"{MaintenanceLogic.TaskName(id)}\" /F");
                // a missing task is fine: uninstall is idempotent
                if (del.ExitCode != 0 && !del.Output.Contains("does not exist", StringComparison.OrdinalIgnoreCase) && !del.Output.Contains("cannot find", StringComparison.OrdinalIgnoreCase))
                    Log($"schtasks /Delete {id} exit {del.ExitCode}: {del.Output.Trim()}");
            }
            if (Directory.Exists(InstallDir))
            {
                try { Directory.Delete(InstallDir, recursive: true); }
                catch (IOException) when (IsRunningFrom(InstallDir))
                {
                    // our own exe is locked: let cmd remove the folder a moment after we exit
                    string cmd = Path.Combine(env.SystemDir, "cmd.exe"), ping = Path.Combine(env.SystemDir, "PING.EXE");
                    Process.Start(new ProcessStartInfo(cmd, $"/s /c \"\"{ping}\" -n 3 127.0.0.1 >nul & rmdir /s /q \"{InstallDir}\"\"")
                    { UseShellExecute = false, CreateNoWindow = true, WorkingDirectory = env.SystemDir });
                }
            }
            return 0;
        }

        static bool IsRunningFrom(string dir) =>
            Path.GetFullPath(AppContext.BaseDirectory).StartsWith(Path.GetFullPath(dir), StringComparison.OrdinalIgnoreCase);
    }
}
