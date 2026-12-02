using System.Diagnostics;

namespace TwitchDropsSentinel
{
    /// <summary>
    /// Windows-facing ids of the app and the ones kept from Twitch Drops Sentinel (docs/adr/007-rename-internal-ids.md).
    /// The origin app.sentinel, the WebView2 folders and the installer AppId are not renamed: user data is keyed by them.
    /// </summary>
    public static class AppIds
    {
        public const string ExeName = "HellHarvest.exe";
        public const string LegacyExeName = "TwitchDropsSentinel.exe";
        public static readonly string[] ExeNames = { ExeName, LegacyExeName };
        public const string MutexName = @"Global\HellHarvest_Mutex";
        // held as well, so a 4.4.x copy (which only knows this name) sees a new one running
        public const string LegacyMutexName = @"Global\TwitchDropsSentinel_v3_Mutex";
        public const string RunValue = "HellHarvest";
        public const string LegacyRunValue = "TwitchDropsSentinel";
        // kept: a taskbar pin carries the AUMID of the window it was pinned from, a new one would split the pin from the window
        public const string Aumid = "Mortuis_V_Studio.TwitchDropsSentinel.Luna.v3_1";

        public static bool IsExeName(string path) =>
            ExeNames.Any(n => Path.GetFileName(path).Equals(n, StringComparison.OrdinalIgnoreCase));

        /// <summary>Written by the setup next to an uninstaller that removes the new names as well as the old ones.</summary>
        public const string UninstallIdsMarker = "uninstall-ids.txt";

        /// <summary>
        /// True when the folder has an uninstaller from before the rename (a setup install updated only by patch zips): it removes
        /// only the old exe, Run value and task, so those keep their old names here until a new setup runs.
        /// </summary>
        public static bool KeepsLegacyIds(string appDir)
        {
            try
            {
                return Directory.EnumerateFiles(appDir, "unins*.exe").Any() && !File.Exists(Path.Combine(appDir, UninstallIdsMarker));
            }
            catch (Exception ex) when (ex is IOException || ex is UnauthorizedAccessException || ex is ArgumentException)
            {
                return true; // unknown: the old names are the safe answer
            }
        }
    }

    /// <summary>
    /// The single-instance mutexes, the new name and the legacy one; the instance is the only one when it owns all of them.
    /// They are taken in the given order and the taking stops at the first one held elsewhere, so two copies started at the
    /// same moment never end up holding one each (both would then give way and neither would run).
    /// </summary>
    public sealed class InstanceMutexes : IDisposable
    {
        private readonly Mutex[] _mutexes;
        private readonly bool[] _owned;

        public InstanceMutexes(params string[] names)
        {
            _mutexes = new Mutex[names.Length];
            _owned = new bool[names.Length];
            try
            {
                for (int i = 0; i < names.Length; i++) _mutexes[i] = new Mutex(false, names[i]);
            }
            catch
            {
                foreach (var m in _mutexes) m?.Dispose(); // e.g. a name an elevated process created: none is kept half-open
                throw;
            }
            TryAcquireAll(TimeSpan.Zero);
        }

        public bool OwnsAll => _owned.All(o => o);

        /// <summary>Waits for each mutex not owned yet (an abandoned one counts as taken) within one shared timeout.</summary>
        public bool TryAcquireAll(TimeSpan timeout)
        {
            var clock = Stopwatch.StartNew();
            for (int i = 0; i < _mutexes.Length; i++)
            {
                if (_owned[i]) continue;
                TimeSpan left = timeout - clock.Elapsed;
                try { _owned[i] = _mutexes[i].WaitOne(left > TimeSpan.Zero ? left : TimeSpan.Zero); }
                catch (AbandonedMutexException) { _owned[i] = true; }
                if (!_owned[i]) return false;
            }
            return true;
        }

        public void Dispose()
        {
            for (int i = 0; i < _mutexes.Length; i++)
            {
                if (_owned[i])
                {
                    try { _mutexes[i].ReleaseMutex(); }
                    catch (ApplicationException) { } // released by its thread already: nothing left to give back
                    _owned[i] = false;
                }
                _mutexes[i].Dispose();
            }
        }
    }

    /// <summary>HKCU Run and its StartupApproved\Run twin (the enabled/disabled state Task Manager writes).</summary>
    public interface IRunStore
    {
        string? Get(string name);
        void Set(string name, string command);
        void Delete(string name);
        byte[]? GetApproved(string name);
        void SetApproved(string name, byte[] state);
        void DeleteApproved(string name);
    }

    /// <summary>The .lnk files that may start the app and their targets.</summary>
    public interface IShortcutStore
    {
        IEnumerable<string> Links();
        string? Target(string link);
        void Retarget(string link, string target, string workingDirectory);
    }

    /// <summary>Moves what still points at the old exe of this folder to the new one; everything else is left as it is.</summary>
    public static class LegacyMigration
    {
        /// <summary>The program of a Run command: a quoted first token, or a bare path up to ".exe".</summary>
        public static (string Exe, string Args)? SplitCommand(string command)
        {
            string text = command.Trim();
            if (text.StartsWith('"'))
            {
                int end = text.IndexOf('"', 1);
                return end < 0 ? null : (text[1..end], text[(end + 1)..]);
            }
            int exe = text.IndexOf(".exe", StringComparison.OrdinalIgnoreCase);
            return exe < 0 ? null : (text[..(exe + 4)], text[(exe + 4)..]);
        }

        public static bool SameFile(string a, string b)
        {
            try { return string.Equals(Path.GetFullPath(a), Path.GetFullPath(b), StringComparison.OrdinalIgnoreCase); }
            catch (Exception ex) when (ex is ArgumentException || ex is NotSupportedException || ex is PathTooLongException) { return false; }
        }

        /// <summary>The command with the old exe of appDir replaced by the new one (arguments kept), or null when it starts something else.</summary>
        public static string? RetargetCommand(string command, string appDir)
        {
            var split = SplitCommand(command);
            if (split == null || !SameFile(split.Value.Exe, Path.Combine(appDir, AppIds.LegacyExeName))) return null;
            return "\"" + Path.Combine(appDir, AppIds.ExeName) + "\"" + split.Value.Args;
        }

        /// <summary>
        /// The legacy Run value of this folder becomes the new one with the same enabled state. A new value already there wins.
        /// True when nothing of this folder is left under the old name.
        /// </summary>
        public static bool MigrateRunValue(IRunStore store, string appDir, Action<string> log)
        {
            // a value under the new name that still starts the old exe (written while this copy ran under the old name)
            string? current = store.Get(AppIds.RunValue);
            string? repointed = current == null ? null : RetargetCommand(current, appDir);
            if (repointed != null)
            {
                store.Set(AppIds.RunValue, repointed);
                log("Autostart value " + AppIds.RunValue + " re-pointed to " + AppIds.ExeName);
                current = repointed;
            }
            string? legacy = store.Get(AppIds.LegacyRunValue);
            if (legacy == null) return true;
            string? moved = RetargetCommand(legacy, appDir);
            if (moved == null)
            {
                log("Autostart value " + AppIds.LegacyRunValue + " starts another copy, left as is: " + legacy);
                return true;
            }
            if (current != null && !StartsFrom(current, appDir))
            {
                // the new name starts another copy: this folder keeps its autostart under the old name, now starting the new exe
                store.Set(AppIds.LegacyRunValue, moved);
                log("Autostart value " + AppIds.RunValue + " belongs to another copy; " + AppIds.LegacyRunValue + " kept and re-pointed to " + AppIds.ExeName);
                return true;
            }
            if (current == null)
            {
                store.Set(AppIds.RunValue, moved);
                byte[]? state = store.GetApproved(AppIds.LegacyRunValue);
                if (state != null) store.SetApproved(AppIds.RunValue, state);
            }
            store.Delete(AppIds.LegacyRunValue);
            store.DeleteApproved(AppIds.LegacyRunValue);
            log("Autostart value " + AppIds.LegacyRunValue + " moved to " + AppIds.RunValue);
            return true;
        }

        /// <summary>True when the command starts a program in appDir.</summary>
        public static bool StartsFrom(string command, string appDir)
        {
            var split = SplitCommand(command);
            string? dir = split == null ? null : Path.GetDirectoryName(split.Value.Exe);
            return dir != null && SameFile(dir, appDir);
        }

        /// <summary>Shortcuts to the old exe of this folder start the new one. True when none is left pointing at the old exe.</summary>
        public static bool RetargetShortcuts(IShortcutStore store, string appDir, Action<string> log)
        {
            string legacy = Path.Combine(appDir, AppIds.LegacyExeName);
            string target = Path.Combine(appDir, AppIds.ExeName);
            bool clean = true;
            foreach (string link in store.Links())
            {
                try
                {
                    string? current = store.Target(link);
                    if (current == null || !SameFile(current, legacy)) continue;
                    store.Retarget(link, target, appDir);
                    log("Shortcut re-pointed to " + AppIds.ExeName + ": " + link);
                }
                catch (Exception ex) when (ex is IOException || ex is UnauthorizedAccessException || ex is System.Runtime.InteropServices.COMException)
                {
                    clean = false;
                    log("Could not re-point the shortcut " + link + ": " + ex.Message);
                }
            }
            return clean;
        }

        /// <summary>
        /// Started under the old name (the 4.4.x updater restarts TwitchDropsSentinel.exe): copy this exe to HellHarvest.exe and start it
        /// with the same arguments. True when the new exe was started and this process should exit without touching the mutexes.
        /// </summary>
        public static bool HandOff(string exePath, Func<string, string, bool> copy, Func<string, bool> start, Action<string> log)
        {
            if (!Path.GetFileName(exePath).Equals(AppIds.LegacyExeName, StringComparison.OrdinalIgnoreCase)) return false;
            string? dir = Path.GetDirectoryName(exePath);
            if (dir == null || AppIds.KeepsLegacyIds(dir)) return false;
            string target = Path.Combine(dir, AppIds.ExeName);
            if (!copy(exePath, target))
            {
                log("Could not copy " + AppIds.LegacyExeName + " to " + AppIds.ExeName + "; starting under the old name");
                return false;
            }
            if (!start(target))
            {
                log("Could not start " + target + "; starting under the old name");
                return false;
            }
            log("Handed over to " + target);
            return true;
        }

        /// <summary>
        /// Puts the running old-name exe in place as HellHarvest.exe. An existing one is kept when it is a complete build of the same
        /// or a newer version (updates go into it, a stale old-name exe must not downgrade it); a missing, older or damaged one is
        /// replaced. The copy goes to a temporary name first and is moved in whole, so power loss or a second copy doing the same
        /// at the same moment never leaves a half-written exe. versionOf is null for a file that is not a readable build.
        /// </summary>
        public static bool PlaceNewExe(string source, string target, Func<string, Version?> versionOf, Action<string> log)
        {
            Version? mine = versionOf(source);
            if (File.Exists(target))
            {
                Version? theirs = versionOf(target);
                bool complete = theirs != null && (theirs > mine || (theirs == mine && new FileInfo(target).Length == new FileInfo(source).Length));
                if (mine == null || complete) return true;
                log($"{AppIds.ExeName} ({theirs?.ToString() ?? "unreadable"}, {new FileInfo(target).Length} bytes) is replaced by this build ({mine})");
            }
            string temp = target + "." + Environment.ProcessId + ".tmp";
            try
            {
                File.Copy(source, temp, overwrite: true);
                File.Move(temp, target, overwrite: true);
                return true;
            }
            catch (Exception ex) when (ex is IOException || ex is UnauthorizedAccessException)
            {
                // another copy may have moved its own in first (or the target runs): a complete one there is just as good
                Version? now = File.Exists(target) ? versionOf(target) : null;
                bool usable = now != null && now >= mine && new FileInfo(target).Length == new FileInfo(source).Length;
                log((usable ? "Using the " : "Could not place ") + AppIds.ExeName + ": " + ex.Message);
                return usable;
            }
            finally
            {
                try { File.Delete(temp); }
                catch (Exception ex) when (ex is IOException || ex is UnauthorizedAccessException) { log("Could not delete " + temp + ": " + ex.Message); }
            }
        }

        /// <summary>The leftovers of the old exe; tried until they are gone or the time is up (the old process may still be exiting).</summary>
        public static bool DeleteLegacyExe(string appDir, TimeSpan patience, Action<string> log)
        {
            var clock = Stopwatch.StartNew();
            string[] files = { Path.Combine(appDir, AppIds.LegacyExeName), Path.Combine(appDir, AppIds.LegacyExeName + ".old") };
            while (true)
            {
                string? error = null;
                foreach (string file in files)
                {
                    try { File.Delete(file); }
                    catch (Exception ex) when (ex is IOException || ex is UnauthorizedAccessException) { error = file + ": " + ex.Message; }
                }
                if (error == null) return true;
                if (clock.Elapsed >= patience)
                {
                    log("Could not delete the old exe, tried again at the next start: " + error);
                    return false;
                }
                Thread.Sleep(500);
            }
        }

        /// <summary>The whole clean-up of a start as HellHarvest.exe. The old exe goes only when nothing of this folder points at it any more.</summary>
        public static void Run(string appDir, IRunStore runs, IShortcutStore links, TimeSpan patience, Action<string> log)
        {
            if (AppIds.KeepsLegacyIds(appDir)) return;
            // written once everything was moved: later starts skip the shortcut scan. A setup upgrade already removed the old exe
            // and moved the Run value, so only this marker tells that taskbar pins and Startup links were not looked at yet.
            string marker = Path.Combine(appDir, "data", MigratedMarker);
            string? current = runs.Get(AppIds.RunValue);
            bool leftovers = File.Exists(Path.Combine(appDir, AppIds.LegacyExeName)) || File.Exists(Path.Combine(appDir, AppIds.LegacyExeName + ".old"))
                || runs.Get(AppIds.LegacyRunValue) != null || (current != null && RetargetCommand(current, appDir) != null);
            if (!leftovers && File.Exists(marker)) return;
            bool clean = MigrateRunValue(runs, appDir, log);
            clean &= RetargetShortcuts(links, appDir, log);
            if (!clean)
            {
                log("The old exe is kept: something still points at it");
                return;
            }
            if (!DeleteLegacyExe(appDir, patience, log)) return;
            try
            {
                Directory.CreateDirectory(Path.GetDirectoryName(marker)!);
                File.WriteAllText(marker, "2");
            }
            catch (Exception ex) when (ex is IOException || ex is UnauthorizedAccessException)
            {
                log("Could not write " + marker + "; the shortcuts are checked again at the next start: " + ex.Message);
            }
        }

        /// <summary>In the app's data folder once the rename migration of this folder is complete.</summary>
        public const string MigratedMarker = "legacy-ids-migrated.txt";
    }

    /// <summary>The real HKCU Run key and its StartupApproved twin.</summary>
    public sealed class CurrentUserRunStore : IRunStore
    {
        private const string RunKey = @"Software\Microsoft\Windows\CurrentVersion\Run";
        private const string ApprovedKey = @"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run";

        public string? Get(string name)
        {
            using var key = Microsoft.Win32.Registry.CurrentUser.OpenSubKey(RunKey);
            return key?.GetValue(name) as string;
        }

        public void Set(string name, string command)
        {
            using var key = Microsoft.Win32.Registry.CurrentUser.CreateSubKey(RunKey);
            key.SetValue(name, command, Microsoft.Win32.RegistryValueKind.String);
        }

        public void Delete(string name)
        {
            using var key = Microsoft.Win32.Registry.CurrentUser.OpenSubKey(RunKey, writable: true);
            key?.DeleteValue(name, throwOnMissingValue: false);
        }

        public byte[]? GetApproved(string name)
        {
            using var key = Microsoft.Win32.Registry.CurrentUser.OpenSubKey(ApprovedKey);
            return key?.GetValue(name) as byte[];
        }

        public void SetApproved(string name, byte[] state)
        {
            using var key = Microsoft.Win32.Registry.CurrentUser.CreateSubKey(ApprovedKey);
            key.SetValue(name, state, Microsoft.Win32.RegistryValueKind.Binary);
        }

        public void DeleteApproved(string name)
        {
            using var key = Microsoft.Win32.Registry.CurrentUser.OpenSubKey(ApprovedKey, writable: true);
            key?.DeleteValue(name, throwOnMissingValue: false);
        }
    }

    /// <summary>Shortcuts in the user's Start menu, desktop, Startup folder and taskbar pins, read and written through WScript.Shell.</summary>
    public sealed class UserShortcutStore : IShortcutStore
    {
        public IEnumerable<string> Links()
        {
            string appData = Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData);
            var folders = new[]
            {
                (Environment.GetFolderPath(Environment.SpecialFolder.Programs), SearchOption.AllDirectories),
                (Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory), SearchOption.TopDirectoryOnly),
                (Environment.GetFolderPath(Environment.SpecialFolder.Startup), SearchOption.TopDirectoryOnly),
                (Path.Combine(appData, "Microsoft", "Internet Explorer", "Quick Launch", "User Pinned", "TaskBar"), SearchOption.TopDirectoryOnly),
            };
            var links = new List<string>();
            foreach (var (folder, depth) in folders)
            {
                if (folder.Length == 0 || !Directory.Exists(folder)) continue;
                try { links.AddRange(Directory.EnumerateFiles(folder, "*.lnk", depth)); }
                catch (Exception ex) when (ex is IOException || ex is UnauthorizedAccessException) { } // an unreadable folder holds nothing we can fix
            }
            return links;
        }

        public string? Target(string link) => WithShortcut(link, s => (string?)s.TargetPath);

        public void Retarget(string link, string target, string workingDirectory) => WithShortcut<object?>(link, s =>
        {
            string icon = (string)s.IconLocation;
            s.TargetPath = target;
            s.WorkingDirectory = workingDirectory;
            if (icon.Contains(AppIds.LegacyExeName, StringComparison.OrdinalIgnoreCase))
            {
                int comma = icon.LastIndexOf(',');
                s.IconLocation = target + (comma >= 0 ? icon[comma..] : "");
            }
            s.Save();
            return null;
        });

        private static T WithShortcut<T>(string link, Func<dynamic, T> use)
        {
            Type shellType = Type.GetTypeFromProgID("WScript.Shell") ?? throw new IOException("WScript.Shell is not available");
            dynamic shell = Activator.CreateInstance(shellType) ?? throw new IOException("WScript.Shell could not be created");
            dynamic? shortcut = null;
            try
            {
                shortcut = shell.CreateShortcut(link);
                return use(shortcut);
            }
            finally
            {
                if (shortcut != null) System.Runtime.InteropServices.Marshal.FinalReleaseComObject(shortcut);
                System.Runtime.InteropServices.Marshal.FinalReleaseComObject(shell);
            }
        }
    }
}
