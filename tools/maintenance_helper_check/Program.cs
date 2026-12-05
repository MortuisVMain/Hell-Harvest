// Offline checks of the maintenance helper logic: fakes and temp folders only, nothing touches the machine.
// Usage: dotnet run --project tools/maintenance_helper_check/MaintenanceHelperCheck.csproj -c Release
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Text.Json;
using System.Text.RegularExpressions;
using System.Xml.Linq;
using HellHarvest.Maintenance;

int failures = 0, total = 0;
void Check(bool ok, string what)
{
    total++;
    if (!ok) { failures++; Console.WriteLine("FAIL: " + what); } else Console.WriteLine("ok:   " + what);
}

const string Sys = @"C:\Windows\System32";
var t0 = new DateTime(2026, 12, 5, 10, 0, 0, DateTimeKind.Utc);
var fake = new FakeEnv { UtcNow = t0 };
string tmp = Path.Combine(Path.GetTempPath(), "hh-maint-check-" + Guid.NewGuid().ToString("N"));
Directory.CreateDirectory(tmp);
try
{
    // --- whitelist
    Check(MaintenanceLogic.Whitelist.SetEquals(new[] { "winnat_restart", "time_resync" }) && MaintenanceLogic.Whitelist.Count == 2, "whitelist is exactly winnat_restart and time_resync");
    foreach (var bad in new[] { "install_folder_acl", "format_c", "", "WINNAT_RESTART", "winnat_restart ", "cmd /c calc", @"..\..\x" })
    {
        fake.Calls.Clear();
        var r = MaintenanceLogic.Execute(bad, fake);
        Check(!r.Ok && r.Message == "unknown action" && fake.Calls.Count == 0 && r.RanAt == null, $"rejects '{bad}' without running anything");
    }

    // --- actions on fakes: every program by its full System32 path
    fake.Calls.Clear();
    var winnat = MaintenanceLogic.Execute("winnat_restart", fake);
    Check(winnat.Ok && winnat.Done.Count == 2 && winnat.FinishedAt == t0 && winnat.RanAt == t0
          && fake.Calls.SequenceEqual(new[] { Sys + @"\net.exe stop winnat", Sys + @"\net.exe start winnat" }), "winnat_restart stops then starts, net.exe by full path");
    fake.Fail[Sys + @"\net.exe start winnat"] = 5;
    Check(!MaintenanceLogic.Execute("winnat_restart", fake).Ok, "winnat_restart fails when start fails");
    fake.Fail.Clear();
    fake.Calls.Clear();
    var time = MaintenanceLogic.Execute("time_resync", fake);
    Check(time.Ok && fake.Calls.SequenceEqual(new[] { Sys + @"\net.exe start w32time", Sys + @"\w32tm.exe /resync /force" }), "time_resync starts the service then resyncs, by full paths");
    fake.Fail[Sys + @"\net.exe start w32time"] = 2;
    Check(MaintenanceLogic.Execute("time_resync", fake).Ok, "time_resync tolerates an already running service");
    fake.Fail.Clear();
    Check(fake.AllCalls.All(c => c.StartsWith(Sys + @"\", StringComparison.Ordinal)), "no program is ever started by a bare name");
    bool refused = false;
    try { new SystemEnvironment().RunProcess("net.exe", "stop winnat"); }
    catch (InvalidOperationException) { refused = true; }
    Check(refused, "the real environment refuses a bare program name (no PATH search, nothing started)");

    // --- result file shape and round trip
    using (var doc = JsonDocument.Parse(time.ToJson()))
    {
        var root = doc.RootElement;
        string[] keys = root.EnumerateObject().Select(p => p.Name).OrderBy(x => x).ToArray();
        Check(keys.SequenceEqual(new[] { "done", "finishedAt", "message", "ok", "ranAt", "steps" }), "result json has ok, message, done, steps, finishedAt, ranAt");
        Check(root.GetProperty("finishedAt").GetString() == "2026-12-05T10:00:00.0000000Z" && root.GetProperty("done").ValueKind == JsonValueKind.Array
              && root.GetProperty("steps").ValueKind == JsonValueKind.Array, "finishedAt is ISO UTC; done and steps are arrays");
    }
    var back = MaintenanceResult.TryParse(time.ToJson());
    Check(back is { Ok: true } && back.FinishedAt == t0 && back.FinishedAt.Kind == DateTimeKind.Utc && back.RanAt == t0 && back.Done.SequenceEqual(time.Done), "result json round-trips");
    Check(MaintenanceResult.TryParse("{\"ok\":true}") == null && MaintenanceResult.TryParse("{half") == null && MaintenanceResult.TryParse("[1]") == null, "a result without finishedAt or a broken file is no result");

    // --- task mode end to end in a temp 'Program Files' folder
    string install = Path.Combine(tmp, "Hell Harvest Maintenance");
    Directory.CreateDirectory(install);
    fake.UtcNow = t0;
    var first = MaintenanceLogic.RunTask("winnat_restart", install, fake);
    string winnatPath = MaintenanceLogic.ResultPath(install, "winnat_restart");
    Check(first.Ok && winnatPath == Path.Combine(install, "results", "winnat_restart.json") && File.Exists(winnatPath), "task run writes results\\<id>.json in the helper's own folder");
    Check(MaintenanceResult.TryParse(File.ReadAllText(winnatPath))?.FinishedAt == t0, "the written result carries finishedAt");
    var log = File.ReadAllLines(MaintenanceLogic.LogPath(install));
    Check(MaintenanceLogic.LogPath(install) == Path.Combine(install, "maintenance.log") && log.Length == 1 && log[0].Contains("winnat_restart ok=true"), "maintenance.log in the helper's own folder gets one line per run");

    // --- rate limit: winnat_restart at most once per 5 minutes, judged by when it really ran
    fake.Calls.Clear();
    fake.UtcNow = t0.AddMinutes(2);
    var limited = MaintenanceLogic.RunTask("winnat_restart", install, fake);
    Check(!limited.Ok && limited.Message.StartsWith("refused:") && fake.Calls.Count == 0, "a second winnat_restart within 5 minutes is refused without running anything");
    var stored = MaintenanceResult.TryParse(File.ReadAllText(winnatPath))!;
    Check(stored.FinishedAt == t0.AddMinutes(2) && stored.RanAt == t0, "the refusal is written (newer finishedAt, so the app sees it) and keeps the last real run time");
    fake.UtcNow = t0.AddMinutes(4);
    MaintenanceLogic.RunTask("winnat_restart", install, fake);
    Check(fake.Calls.Count == 0, "repeated refusals do not push the 5 minute window forward");
    fake.UtcNow = t0.AddMinutes(5).AddSeconds(1);
    Check(MaintenanceLogic.RunTask("winnat_restart", install, fake).Ok && fake.Calls.Count == 2, "after 5 minutes winnat_restart runs again");
    Check(MaintenanceLogic.RateLimitReason("time_resync", stored, t0) == null, "time_resync is not rate-limited");
    Check(MaintenanceLogic.RateLimitReason("winnat_restart", null, t0) == null, "no previous result: allowed");
    fake.Calls.Clear();
    Check(!MaintenanceLogic.RunTask("format_c", install, fake).Ok && fake.Calls.Count == 0 && !File.Exists(Path.Combine(install, "results", "format_c.json")), "task mode refuses an unknown id and writes no result file for it");
    Check(Directory.GetFiles(install, "*", SearchOption.AllDirectories).Select(Path.GetFileName).OrderBy(x => x)
          .SequenceEqual(new[] { "maintenance.log", "winnat_restart.json" }), "task mode writes only the log and the result in its folder");

    // --- --once: runs now, writes nothing
    fake.Calls.Clear();
    Check(MaintenanceLogic.RunOnce("time_resync", fake) && fake.Calls.Count == 2, "--once runs the whitelisted action");
    Check(!MaintenanceLogic.RunOnce("install_folder_acl", fake), "--once rejects ids outside the whitelist");
    fake.Fail[Sys + @"\w32tm.exe /resync /force"] = 1;
    Check(!MaintenanceLogic.RunOnce("time_resync", fake), "--once reports a failed action");
    fake.Fail.Clear();

    // --- the logic API takes no app folder: nothing it does can be pointed at a user-writable path
    var parms = typeof(MaintenanceLogic).GetMethods(BindingFlags.Public | BindingFlags.Static).SelectMany(m => m.GetParameters()).Select(p => p.Name ?? "").ToList();
    Check(parms.Count > 0 && !parms.Any(n => n.Contains("app", StringComparison.OrdinalIgnoreCase)), "no public logic method has an app-folder parameter");
    Check(typeof(ParsedCommand).GetProperties().All(p => !p.Name.Contains("Dir", StringComparison.OrdinalIgnoreCase)), "the parsed command carries no folder");
    string helperDir = Path.Combine(Path.GetDirectoryName(ThisFile())!, "..", "maintenance_helper");
    string src = string.Join("\n", Directory.GetFiles(helperDir, "*.cs").Select(File.ReadAllText));
    foreach (var forbidden in new[] { "LocalApplicationData", "LOCALAPPDATA", "GetTempPath", "appDir", "AppDir", "maintenance_helper.json", "GrantModify", "SetAccessControl" })
        Check(!src.Contains(forbidden, StringComparison.Ordinal), $"helper source never uses {forbidden}");
    Check(!Regex.IsMatch(src, @"RunProcess\(\s*""") && !Regex.IsMatch(src, @"ProcessStartInfo\(\s*""") && !src.Contains("File.Copy("), "helper source starts no program by a literal name and does not copy by path");
    Check(src.Contains("FileShare.Read)") && src.Contains("self.CopyTo("), "--install pins its own exe (share read only) and copies from that stream");
    Check(src.Contains("SpecialFolder.ProgramFiles") && !src.Contains("%ProgramFiles%"), "the install folder is the known Program Files folder, not an environment variable");

    // --- command line
    Check(MaintenanceLogic.ParseArgs(new[] { "--install" }).Kind == CommandKind.Install, "--install parses");
    Check(MaintenanceLogic.ParseArgs(new[] { "--install", @"C:\Apps\HH" }).Kind == CommandKind.Invalid, "--install takes no folder");
    Check(MaintenanceLogic.ParseArgs(new[] { "--uninstall" }).Kind == CommandKind.Uninstall, "--uninstall parses");
    Check(MaintenanceLogic.ParseArgs(new[] { "--run", "winnat_restart" }) is { Kind: CommandKind.Run, ActionId: "winnat_restart" }, "--run <id> parses");
    Check(MaintenanceLogic.ParseArgs(new[] { "--run" }).Kind == CommandKind.Invalid && MaintenanceLogic.ParseArgs(new[] { "--run", "format_c" }).Kind == CommandKind.Invalid, "--run needs a whitelisted id");
    Check(MaintenanceLogic.ParseArgs(new[] { "--once", "time_resync" }) is { Kind: CommandKind.Once, ActionId: "time_resync" }, "--once <id> parses");
    Check(MaintenanceLogic.ParseArgs(new[] { "--once", "time_resync", @"C:\Apps\HH" }).Kind == CommandKind.Invalid, "--once takes no path");
    Check(MaintenanceLogic.ParseArgs(Array.Empty<string>()).Kind == CommandKind.Invalid && MaintenanceLogic.ParseArgs(new[] { "--bogus" }).Kind == CommandKind.Invalid, "no or unknown command is invalid");

    // --- task XML: one per action, id baked in
    const string sid = "S-1-5-21-111-222-333-1001";
    string exe = @"C:\Program Files\Hell Harvest Maintenance\HellHarvestMaintenance.exe";
    XNamespace ns = "http://schemas.microsoft.com/windows/2004/02/mit/task";
    foreach (string id in MaintenanceLogic.Whitelist)
    {
        var xml = XDocument.Parse(MaintenanceLogic.BuildTaskXml(exe, id, sid));
        var principal = xml.Root!.Element(ns + "Principals")!.Element(ns + "Principal")!;
        Check(principal.Element(ns + "RunLevel")!.Value == "HighestAvailable" && principal.Element(ns + "UserId")!.Value == sid
              && principal.Element(ns + "LogonType")!.Value == "InteractiveToken", $"{id}: HighestAvailable, the installing user's SID, interactive token");
        var exec = xml.Root.Element(ns + "Actions")!.Element(ns + "Exec")!;
        Check(exec.Element(ns + "Command")!.Value == exe && exec.Element(ns + "Arguments")!.Value == "--run " + id, $"{id}: command is the Program Files exe with '--run {id}'");
        Check(exec.Element(ns + "WorkingDirectory")!.Value == @"C:\Program Files\Hell Harvest Maintenance", $"{id}: working folder is the helper's own folder");
        Check(xml.Root.Element(ns + "Triggers") == null, $"{id}: no triggers");
        var settings = xml.Root.Element(ns + "Settings")!;
        Check(settings.Element(ns + "MultipleInstancesPolicy")!.Value == "IgnoreNew" && settings.Element(ns + "ExecutionTimeLimit")!.Value == "PT5M", $"{id}: IgnoreNew and a 5 minute limit");
    }
    Check(MaintenanceLogic.TaskName("winnat_restart") == @"\Hell Harvest\Maintenance winnat_restart" && MaintenanceLogic.TaskName("time_resync") == @"\Hell Harvest\Maintenance time_resync", "task names, one per action");
    bool threw = false;
    try { MaintenanceLogic.BuildTaskXml(exe, "install_folder_acl", sid); }
    catch (ArgumentException) { threw = true; }
    Check(threw, "no task XML for an id outside the whitelist");
    var tricky = XDocument.Parse(MaintenanceLogic.BuildTaskXml(@"C:\Program Files\A&B <x>\h.exe", "time_resync", sid));
    Check(tricky.Root!.Element(ns + "Actions")!.Element(ns + "Exec")!.Element(ns + "Command")!.Value == @"C:\Program Files\A&B <x>\h.exe", "XML special characters in the path are escaped");
}
finally
{
    Directory.Delete(tmp, recursive: true);
}

Console.WriteLine(failures == 0 ? $"all {total} checks passed" : $"{failures} of {total} checks FAILED");
return failures == 0 ? 0 : 1;

static string ThisFile([CallerFilePath] string path = "") => path;

internal sealed class FakeEnv : IMaintenanceEnv
{
    public string SystemDir => @"C:\Windows\System32";
    public DateTime UtcNow { get; set; }
    public List<string> Calls { get; } = new();
    public List<string> AllCalls { get; } = new();
    public Dictionary<string, int> Fail { get; } = new();
    public (int ExitCode, string Output) RunProcess(string file, string arguments)
    {
        string key = file + " " + arguments;
        Calls.Add(key);
        AllCalls.Add(key);
        return (Fail.TryGetValue(key, out int code) ? code : 0, "");
    }
}
