// Checks the rename migration (docs/adr/007-rename-internal-ids.md) without touching the real registry or shortcuts: both are fakes.
using TwitchDropsSentinel;

int failures = 0;
void Check(bool ok, string what)
{
    if (!ok) { failures++; Console.WriteLine("FAIL: " + what); }
    else Console.WriteLine("ok:   " + what);
}

string root = Path.Combine(Path.GetTempPath(), "legacy_ids_" + Guid.NewGuid().ToString("N"));
string App = Path.Combine(root, "Hell Harvest");
string Other = Path.Combine(root, "Other Copy");
Directory.CreateDirectory(App);
Directory.CreateDirectory(Other);
string Legacy = Path.Combine(App, "TwitchDropsSentinel.exe");
string New = Path.Combine(App, "HellHarvest.exe");
var log = new List<string>();

try
{
    // names
    Check(AppIds.IsExeName(New) && AppIds.IsExeName(Legacy.ToUpperInvariant()) && !AppIds.IsExeName(Path.Combine(App, "notepad.exe")), "both exe names, any case, and nothing else");
    Check(AppIds.MutexName != AppIds.LegacyMutexName && AppIds.LegacyMutexName == @"Global\TwitchDropsSentinel_v3_Mutex", "the 4.4.x mutex name is kept as the legacy one");

    // Run commands
    Check(LegacyMigration.RetargetCommand($"\"{Legacy}\" --minimized", App) == $"\"{New}\" --minimized", "quoted old exe of this folder: re-pointed, arguments kept");
    Check(LegacyMigration.RetargetCommand($"{Legacy.ToUpperInvariant()} --minimized", App) == $"\"{New}\" --minimized", "bare path, other case: re-pointed and quoted");
    Check(LegacyMigration.RetargetCommand($"\"{Path.Combine(Other, "TwitchDropsSentinel.exe")}\" --minimized", App) == null, "the old exe of another copy is not ours");
    Check(LegacyMigration.RetargetCommand($"\"{New}\" --minimized", App) == null, "already the new exe: nothing to do");
    Check(LegacyMigration.RetargetCommand("\"unterminated", App) == null && LegacyMigration.RetargetCommand("", App) == null, "unreadable commands are left alone");

    // Run value
    var runs = new FakeRuns();
    runs.Values["TwitchDropsSentinel"] = $"\"{Legacy}\" --minimized";
    runs.Approved["TwitchDropsSentinel"] = new byte[] { 3, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8 }; // disabled in Task Manager
    Check(LegacyMigration.MigrateRunValue(runs, App, log.Add), "the move reports success");
    Check(runs.Values.GetValueOrDefault("HellHarvest") == $"\"{New}\" --minimized" && !runs.Values.ContainsKey("TwitchDropsSentinel"), "the value moves to the new name and the old one is gone");
    Check(runs.Approved.GetValueOrDefault("HellHarvest")?[0] == 3 && !runs.Approved.ContainsKey("TwitchDropsSentinel"), "a disabled autostart stays disabled under the new name");
    Check(runs.Order.IndexOf("set HellHarvest") < runs.Order.IndexOf("delete TwitchDropsSentinel"), "the new value is written before the old one is removed");

    runs = new FakeRuns();
    runs.Values["TwitchDropsSentinel"] = $"\"{Legacy}\" --minimized";
    runs.Values["HellHarvest"] = $"\"{New}\"";
    LegacyMigration.MigrateRunValue(runs, App, log.Add);
    Check(runs.Values["HellHarvest"] == $"\"{New}\"" && runs.Values.Count == 1, "a new value already there wins; the old one is removed, no duplicate");

    runs = new FakeRuns();
    string foreign = $"\"{Path.Combine(Other, "TwitchDropsSentinel.exe")}\" --minimized";
    runs.Values["TwitchDropsSentinel"] = foreign;
    LegacyMigration.MigrateRunValue(runs, App, log.Add);
    Check(runs.Values["TwitchDropsSentinel"] == foreign && !runs.Values.ContainsKey("HellHarvest"), "the autostart of another copy is left to that copy");
    Check(LegacyMigration.MigrateRunValue(new FakeRuns(), App, log.Add) && new FakeRuns().Order.Count == 0, "no old value: nothing written");

    runs = new FakeRuns();
    runs.Values["HellHarvest"] = $"\"{Legacy}\" --minimized";
    LegacyMigration.MigrateRunValue(runs, App, log.Add);
    Check(runs.Values["HellHarvest"] == $"\"{New}\" --minimized", "a new-name value that still starts the old exe is re-pointed before the old exe goes");

    runs = new FakeRuns();
    string otherNew = $"\"{Path.Combine(Other, "HellHarvest.exe")}\"";
    runs.Values["HellHarvest"] = otherNew;
    runs.Values["TwitchDropsSentinel"] = $"\"{Legacy}\" --minimized";
    LegacyMigration.MigrateRunValue(runs, App, log.Add);
    Check(runs.Values["HellHarvest"] == otherNew && runs.Values["TwitchDropsSentinel"] == $"\"{New}\" --minimized",
        "the new name taken by another copy: this folder keeps its autostart under the old name, starting the new exe");

    // shortcuts
    var links = new FakeLinks();
    links.Targets[@"start\Hell Harvest.lnk"] = Legacy;
    links.Targets[@"taskbar\Hell Harvest.lnk"] = Legacy.ToUpperInvariant();
    links.Targets[@"desktop\Other.lnk"] = Path.Combine(Other, "TwitchDropsSentinel.exe");
    links.Targets[@"desktop\Notes.lnk"] = @"C:\Windows\notepad.exe";
    Check(LegacyMigration.RetargetShortcuts(links, App, log.Add), "all shortcuts of this folder re-pointed");
    Check(links.Targets[@"start\Hell Harvest.lnk"] == New && links.Targets[@"taskbar\Hell Harvest.lnk"] == New, "Start menu and taskbar pin now start the new exe");
    Check(links.Targets[@"desktop\Other.lnk"] == Path.Combine(Other, "TwitchDropsSentinel.exe") && links.Targets[@"desktop\Notes.lnk"] == @"C:\Windows\notepad.exe", "other copies and other programs are untouched");
    Check(links.WorkDirs.Values.All(d => d == App), "the working folder is the app folder");
    links = new FakeLinks { Failing = { @"start\Locked.lnk" } };
    links.Targets[@"start\Locked.lnk"] = Legacy;
    Check(!LegacyMigration.RetargetShortcuts(links, App, log.Add), "a shortcut that cannot be written is reported, not hidden");

    // an uninstaller from before the rename knows only the old names
    Check(!AppIds.KeepsLegacyIds(App), "no uninstaller (portable copy): the new names");
    File.WriteAllText(Path.Combine(App, "unins000.exe"), "uninstaller");
    Check(AppIds.KeepsLegacyIds(App), "an uninstaller without the marker: the old names stay");
    Check(!LegacyMigration.HandOff(Legacy, (a, b) => true, s => true, log.Add), "no hand-off in a folder whose uninstaller knows only the old exe");
    File.WriteAllText(Legacy, "old");
    var keptRuns = new FakeRuns();
    keptRuns.Values["TwitchDropsSentinel"] = $"\"{Legacy}\" --minimized";
    LegacyMigration.Run(App, keptRuns, new FakeLinks(), TimeSpan.Zero, log.Add);
    Check(File.Exists(Legacy) && keptRuns.Order.Count == 0, "nor any clean-up there");
    File.WriteAllText(Path.Combine(App, AppIds.UninstallIdsMarker), "2");
    Check(!AppIds.KeepsLegacyIds(App), "the new setup's marker: the new names");
    File.Delete(Legacy);
    Check(AppIds.KeepsLegacyIds(Path.Combine(root, "missing")), "an unreadable folder keeps the old names (the safe answer)");

    // hand-off
    var copied = new List<string>();
    var started = new List<string>();
    Check(!LegacyMigration.HandOff(New, (a, b) => { copied.Add(b); return true; }, s => { started.Add(s); return true; }, log.Add) && copied.Count == 0, "the new exe never hands off");
    Check(LegacyMigration.HandOff(Legacy, (a, b) => { copied.Add(b); return true; }, s => { started.Add(s); return true; }, log.Add)
        && copied.SequenceEqual(new[] { New }) && started.SequenceEqual(new[] { New }), "the old exe copies itself to HellHarvest.exe and starts it");
    started.Clear();
    Check(!LegacyMigration.HandOff(Legacy, (a, b) => false, s => { started.Add(s); return true; }, log.Add) && started.Count == 0, "a failed copy keeps running under the old name");
    Check(!LegacyMigration.HandOff(Legacy, (a, b) => true, s => false, log.Add), "a failed start keeps running under the old name");

    // placing HellHarvest.exe: whole files only, never a downgrade
    var versions = new Dictionary<string, Version?>(StringComparer.OrdinalIgnoreCase);
    Version? VersionOf(string p) => File.Exists(p) ? versions.GetValueOrDefault(Path.GetFileName(p)) : null;
    string place = Path.Combine(root, "Place");
    Directory.CreateDirectory(place);
    string src = Path.Combine(place, "TwitchDropsSentinel.exe"), dst = Path.Combine(place, "HellHarvest.exe");
    File.WriteAllText(src, new string('x', 1000));
    versions["TwitchDropsSentinel.exe"] = new Version(4, 4, 8);
    versions["HellHarvest.exe"] = new Version(4, 4, 8);
    Check(LegacyMigration.PlaceNewExe(src, dst, VersionOf, log.Add) && File.ReadAllText(dst).Length == 1000, "missing: the build is copied in");
    Check(!Directory.EnumerateFiles(place, "*.tmp").Any(), "no temporary file is left");
    File.WriteAllText(dst, "trunc");
    Check(LegacyMigration.PlaceNewExe(src, dst, VersionOf, log.Add) && File.ReadAllText(dst).Length == 1000, "same version but cut short (power loss): replaced");
    versions["HellHarvest.exe"] = null;
    File.WriteAllText(dst, "garbage");
    Check(LegacyMigration.PlaceNewExe(src, dst, VersionOf, log.Add) && File.ReadAllText(dst).Length == 1000, "unreadable as a build: replaced");
    versions["HellHarvest.exe"] = new Version(4, 5, 0);
    File.WriteAllText(dst, "newer build");
    Check(LegacyMigration.PlaceNewExe(src, dst, VersionOf, log.Add) && File.ReadAllText(dst) == "newer build", "a newer HellHarvest.exe is never downgraded by a stale old-name exe");
    versions["HellHarvest.exe"] = new Version(4, 4, 7);
    Check(LegacyMigration.PlaceNewExe(src, dst, VersionOf, log.Add) && File.ReadAllText(dst).Length == 1000, "an older HellHarvest.exe is replaced");
    versions["HellHarvest.exe"] = new Version(4, 4, 8);
    using (var inUse = new FileStream(dst, FileMode.Open, FileAccess.Read, FileShare.Read))
    {
        Check(LegacyMigration.PlaceNewExe(src, dst, VersionOf, log.Add), "a complete one already in place (and in use) is used as it is");
    }

    // deleting the old exe
    File.WriteAllText(Legacy, "old");
    File.WriteAllText(Legacy + ".old", "older");
    using (var held = new FileStream(Legacy, FileMode.Open, FileAccess.Read, FileShare.None))
        Check(!LegacyMigration.DeleteLegacyExe(App, TimeSpan.FromMilliseconds(600), log.Add) && File.Exists(Legacy), "a locked old exe is kept and reported");
    Check(LegacyMigration.DeleteLegacyExe(App, TimeSpan.FromSeconds(2), log.Add) && !File.Exists(Legacy) && !File.Exists(Legacy + ".old"), "once free, the old exe and its .old are deleted");

    // the whole run
    File.WriteAllText(Legacy, "old");
    runs = new FakeRuns();
    runs.Values["TwitchDropsSentinel"] = $"\"{Legacy}\" --minimized";
    links = new FakeLinks { Failing = { "pin.lnk" } };
    links.Targets["pin.lnk"] = Legacy;
    LegacyMigration.Run(App, runs, links, TimeSpan.FromMilliseconds(200), log.Add);
    Check(File.Exists(Legacy) && runs.Values.ContainsKey("HellHarvest"), "a shortcut still on the old exe keeps the old exe; the autostart moved anyway");
    links.Failing.Clear();
    LegacyMigration.Run(App, runs, links, TimeSpan.FromSeconds(2), log.Add);
    Check(!File.Exists(Legacy) && links.Targets["pin.lnk"] == New, "the next start finishes: shortcut re-pointed, old exe gone");
    Check(File.Exists(Path.Combine(App, "data", LegacyMigration.MigratedMarker)), "a complete migration leaves its marker");
    // a setup upgrade removed the old exe and moved the Run value itself: the first start still re-points the taskbar pin
    File.Delete(Path.Combine(App, "data", LegacyMigration.MigratedMarker));
    var pinOnly = new FakeLinks();
    pinOnly.Targets["taskbar.lnk"] = Legacy;
    LegacyMigration.Run(App, new FakeRuns(), pinOnly, TimeSpan.Zero, log.Add);
    Check(pinOnly.Targets["taskbar.lnk"] == New && File.Exists(Path.Combine(App, "data", LegacyMigration.MigratedMarker)),
        "after a setup upgrade the first start re-points pins too and then writes the marker");
    var quiet = new FakeLinks();
    LegacyMigration.Run(App, new FakeRuns(), quiet, TimeSpan.Zero, log.Add);
    Check(quiet.Scans == 0, "nothing left to migrate: the shortcut folders are not even scanned");

    // mutexes: a 4.4.x copy holds only the old name, a new copy both
    string tag = Guid.NewGuid().ToString("N");
    string newName = @"Local\hh_check_new_" + tag, oldName = @"Local\hh_check_old_" + tag;
    using var oldCopyHolds = new ManualResetEventSlim();
    using var oldCopyQuits = new ManualResetEventSlim();
    var oldCopy = new Thread(() =>
    {
        using var m = new Mutex(true, oldName, out _);
        oldCopyHolds.Set();
        oldCopyQuits.Wait();
        m.ReleaseMutex();
    });
    oldCopy.Start();
    oldCopyHolds.Wait();
    bool ownsWhileOldRuns = true, acquiredAfter = false, ownsAfter = false;
    var newCopy = new Thread(() =>
    {
        using var mine = new InstanceMutexes(newName, oldName);
        ownsWhileOldRuns = mine.OwnsAll;
        bool early = mine.TryAcquireAll(TimeSpan.FromMilliseconds(200));
        oldCopyQuits.Set();
        acquiredAfter = !early && mine.TryAcquireAll(TimeSpan.FromSeconds(5));
        ownsAfter = mine.OwnsAll;
    });
    newCopy.Start();
    newCopy.Join();
    oldCopy.Join();
    Check(!ownsWhileOldRuns, "a running 4.4.x copy (old mutex only) is detected by a new copy");
    Check(acquiredAfter && ownsAfter, "once the old copy is gone the new one owns both mutexes");
    bool oldSeesNew = false;
    using (var first = new InstanceMutexes(newName, oldName))
    {
        var probe = new Thread(() => { using var m = new Mutex(true, oldName, out bool created); oldSeesNew = !created; });
        probe.Start();
        probe.Join();
        Check(first.OwnsAll && oldSeesNew, "a new copy holds the old name too, so a 4.4.x copy started later sees it running");
    }
}
finally
{
    try { Directory.Delete(root, true); } catch (IOException) { } catch (UnauthorizedAccessException) { }
}

if (failures > 0)
{
    Console.WriteLine($"{failures} LEGACY ID CHECK(S) FAILED");
    return 1;
}
Console.WriteLine("ALL LEGACY ID CHECKS PASSED");
return 0;

sealed class FakeRuns : IRunStore
{
    public readonly Dictionary<string, string> Values = new();
    public readonly Dictionary<string, byte[]> Approved = new();
    public readonly List<string> Order = new();
    public string? Get(string name) => Values.GetValueOrDefault(name);
    public void Set(string name, string command) { Values[name] = command; Order.Add("set " + name); }
    public void Delete(string name) { Values.Remove(name); Order.Add("delete " + name); }
    public byte[]? GetApproved(string name) => Approved.GetValueOrDefault(name);
    public void SetApproved(string name, byte[] state) => Approved[name] = state;
    public void DeleteApproved(string name) => Approved.Remove(name);
}

sealed class FakeLinks : IShortcutStore
{
    public readonly Dictionary<string, string> Targets = new();
    public readonly Dictionary<string, string> WorkDirs = new();
    public readonly HashSet<string> Failing = new();
    public int Scans;
    public IEnumerable<string> Links() { Scans++; return Targets.Keys.ToList(); }
    public string? Target(string link) => Targets.GetValueOrDefault(link);
    public void Retarget(string link, string target, string workingDirectory)
    {
        if (Failing.Contains(link)) throw new UnauthorizedAccessException("read-only");
        Targets[link] = target;
        WorkDirs[link] = workingDirectory;
    }
}
