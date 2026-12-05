// Checks the pure logic of the 4.4.12 host self-repair: loopback HTTP without a proxy, proxy override merge, patch zip safety,
// probe failure streak, step/fix JSON, host rows, maintenance protocol. Touches only temp dirs; starts no helper and changes no setting.
// Usage: dotnet run --project tools/host_repair_check -c Release
using System.IO.Compression;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Text.Json;
using TwitchDropsSentinel;

int failures = 0;
void Check(bool ok, string what)
{
    if (!ok) { failures++; Console.WriteLine("FAIL: " + what); } else Console.WriteLine("ok:   " + what);
}

// ---- 1. LoopbackHttp never uses the system proxy ----
var proxyListener = new TcpListener(IPAddress.Loopback, 0);
proxyListener.Start();
int proxyHits = 0;
var proxyTask = Task.Run(() =>
{
    try { while (true) { using var peer = proxyListener.AcceptTcpClient(); Interlocked.Increment(ref proxyHits); } }
    catch (SocketException) { /* listener stopped */ }
});
var server = new TcpListener(IPAddress.Loopback, 0);
server.Start();
int serverPort = ((IPEndPoint)server.LocalEndpoint).Port;
var serverTask = Task.Run(() =>
{
    try
    {
        while (true)
        {
            using var peer = server.AcceptTcpClient();
            using var stream = peer.GetStream();
            stream.Read(new byte[4096], 0, 4096);
            stream.Write(Encoding.ASCII.GetBytes("HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok"));
        }
    }
    catch (Exception ex) when (ex is SocketException or IOException) { /* listener stopped */ }
});
HttpClient.DefaultProxy = new WebProxy($"http://127.0.0.1:{((IPEndPoint)proxyListener.LocalEndpoint).Port}");
using (var direct = LoopbackHttp.Create(TimeSpan.FromSeconds(5)))
{
    string body = direct.GetStringAsync($"http://127.0.0.1:{serverPort}/").GetAwaiter().GetResult();
    Check(body == "ok" && proxyHits == 0, "LoopbackHttp reaches the local server and never touches the system proxy");
}
using (var viaProxy = new HttpClient { Timeout = TimeSpan.FromSeconds(2) })
{
    try { viaProxy.GetStringAsync($"http://127.0.0.1:{serverPort}/").GetAwaiter().GetResult(); } catch (Exception ex) when (ex is HttpRequestException or TaskCanceledException) { /* the fake proxy hangs up */ }
    Check(proxyHits > 0, "control: a default HttpClient does go through the (fake) system proxy");
}
using (var capped = LoopbackHttp.Create(TimeSpan.FromSeconds(3), 1234))
    Check(capped.MaxResponseContentBufferSize == 1234 && capped.Timeout == TimeSpan.FromSeconds(3), "LoopbackHttp applies timeout and response cap");
server.Stop(); proxyListener.Stop();

// ---- 2. ProxyOverride merge ----
Check(ProxyOverride.Merge(null) == "127.0.0.1;localhost", "merge: empty list gets both entries");
Check(ProxyOverride.Merge("*.corp.local;<local>") == "*.corp.local;<local>;127.0.0.1;localhost", "merge: existing entries kept in order, ours appended");
Check(ProxyOverride.Merge("LOCALHOST;10.*") == "LOCALHOST;10.*;127.0.0.1", "merge: an entry already there (any case) is not doubled");
Check(ProxyOverride.Merge("127.0.0.1;localhost") == "127.0.0.1;localhost", "merge: idempotent");
Check(ProxyOverride.Merge(ProxyOverride.Merge("a")) == ProxyOverride.Merge("a"), "merge: applying twice equals once");
Check(!ProxyOverride.Merge("<-loopback>;x").Contains("<-loopback>"), "merge: <-loopback> (forces local traffic into the proxy) is removed");

// ---- 2b. bypass state read from the registry values (.NET IsBypassed ignored ProxyOverride in the live run) ----
Check(ProxyOverride.LoopbackBypassed(0, null, null) == true, "bypass: no proxy at all is direct");
Check(ProxyOverride.LoopbackBypassed(1, null, null) == false, "bypass: a manual proxy without exceptions catches 127.0.0.1");
Check(ProxyOverride.LoopbackBypassed(1, "*.corp;<local>", null) == false, "bypass: <local> (dotless names) does not cover 127.0.0.1");
Check(ProxyOverride.LoopbackBypassed(1, ProxyOverride.Merge("*.corp"), null) == true, "bypass: the merged list (what the fix writes) is bypassed");
Check(ProxyOverride.LoopbackBypassed(1, " 127.0.0.1 ; localhost ", null) == true, "bypass: spaces around entries are ignored");
Check(ProxyOverride.LoopbackBypassed(1, "127.*", null) == true && ProxyOverride.LoopbackBypassed(1, "*", null) == true, "bypass: wildcards covering 127.0.0.1 count");
Check(ProxyOverride.LoopbackBypassed(1, "127.0.0.1;<-loopback>", null) == false, "bypass: <-loopback> forces local traffic into the proxy");
Check(ProxyOverride.LoopbackBypassed(0, null, "http://wpad/proxy.pac") == null, "bypass: a PAC script cannot be judged from the registry");
Check(ProxyOverride.LoopbackBypassed(1, "127.0.0.1", "http://wpad/proxy.pac") == true, "bypass: with a PAC script the manual exception still decides when present");

// ---- 3. patch zip ----
Check(PatchZip.UrlFor("4.4.11") == "https://github.com/MortuisVMain/Hell-Harvest/releases/download/v4.4.11/Hell_Harvest_Patch_v4.4.11.zip", "patch url: running version release asset");
Check(PatchZip.UrlFor("4.4.11-beta") == null && PatchZip.UrlFor("../x") == null && PatchZip.UrlFor(null) == null && PatchZip.UrlFor("4.4") == null, "patch url: only plain x.y.z");
foreach (string prot in new[] { "data/state.json", "giveaways_engine/data/a.json", "sentinel_service.log", "core/x.log", "lib/a.jar", "config.json", "DATA\\x", "sub/config.json" })
    Check(PatchZip.IsProtected(prot), "protected: " + prot);
foreach (string free in new[] { "core/sentinel_service.py", "dist/index.html", "TwitchDropsSentinel.update", "giveaways_engine/main.js", "database/x.py" })
    Check(!PatchZip.IsProtected(free), "not protected: " + free);

string tmp = Path.Combine(Path.GetTempPath(), "hh_repair_check_" + Guid.NewGuid().ToString("N"));
string app = Path.Combine(tmp, "app");
Directory.CreateDirectory(app);
Check(PatchZip.ResolveTarget(app, "core/a.py") == Path.Combine(Path.GetFullPath(app), "core", "a.py"), "zip-slip: a normal entry resolves inside the folder");
foreach (string evil in new[] { "../evil.txt", "core/../../evil.txt", "..\\evil.txt", "/abs.txt", "C:/Windows/x.dll", "C:\\x", "a/../../b", "x\u0000y" })
    Check(PatchZip.ResolveTarget(app, evil) == null, "zip-slip: refused " + evil.Replace("\0", "\\0"));
Check(PatchZip.ResolveTarget(app, "../app2/x") == null, "zip-slip: a sibling folder with the same prefix is outside");

string zipPath = Path.Combine(tmp, "patch.zip");
using (var zs = new FileStream(zipPath, FileMode.Create))
using (var za = new ZipArchive(zs, ZipArchiveMode.Create))
{
    foreach (string name in new[] { "core/new.py", "data/state.json", "x.log", "lib/e.jar", "config.json", "giveaways_engine/data/p.json", "../evil.txt", "/abs.txt", "dist/index.html" })
    {
        using var w = new StreamWriter(za.CreateEntry(name).Open());
        w.Write("PATCH");
    }
    za.CreateEntry("emptydir/");
}
File.WriteAllText(Path.Combine(app, "config.json"), "USER");
Directory.CreateDirectory(Path.Combine(app, "data"));
File.WriteAllText(Path.Combine(app, "data", "state.json"), "USER");
var extracted = PatchZip.Extract(zipPath, app);
Check(File.ReadAllText(Path.Combine(app, "core", "new.py")) == "PATCH" && File.ReadAllText(Path.Combine(app, "dist", "index.html")) == "PATCH", "extract: app files are written");
Check(File.ReadAllText(Path.Combine(app, "config.json")) == "USER" && File.ReadAllText(Path.Combine(app, "data", "state.json")) == "USER", "extract: config.json and data/ keep the user's content");
Check(!File.Exists(Path.Combine(app, "x.log")) && !File.Exists(Path.Combine(app, "lib", "e.jar")) && !Directory.Exists(Path.Combine(app, "giveaways_engine")), "extract: logs, jars and engine data are skipped");
Check(!File.Exists(Path.Combine(tmp, "evil.txt")) && !File.Exists("/abs.txt") && extracted.Errors.Count == 2, "extract: the escaping entries are refused and reported");
Check(extracted.Written == 2 && extracted.Skipped == 5, "extract: counts written and skipped");
File.WriteAllText(Path.Combine(tmp, "notzip.zip"), "this is not a zip");
bool invalid = false;
try { PatchZip.Extract(Path.Combine(tmp, "notzip.zip"), app); } catch (InvalidDataException) { invalid = true; }
Check(invalid, "extract: a file that is not a zip is rejected before anything is written");

// staged extract: a locked file is collected, the rest is replaced, nothing is half-written
string app2 = Path.Combine(tmp, "app2");
Directory.CreateDirectory(Path.Combine(app2, "core"));
File.WriteAllText(Path.Combine(app2, "dist.txt"), "OLD");
string zip2 = Path.Combine(tmp, "patch2.zip");
using (var zs = new FileStream(zip2, FileMode.Create))
using (var za = new ZipArchive(zs, ZipArchiveMode.Create))
    foreach (string name in new[] { "core/svc.py", "dist.txt" })
    {
        using var w = new StreamWriter(za.CreateEntry(name).Open());
        w.Write("PATCH");
    }
PatchResult lockedRun;
using (var hold = new FileStream(Path.Combine(app2, "dist.txt"), FileMode.Open, FileAccess.Read, FileShare.Read))
    lockedRun = PatchZip.Extract(zip2, app2);
Check(lockedRun.Locked is { Count: 1 } && lockedRun.Locked[0] == "dist.txt" && lockedRun.Written == 1 && lockedRun.ServiceReplaced, "staged extract: a locked file is reported, the service files are still replaced");
Check(File.ReadAllText(Path.Combine(app2, "core", "svc.py")) == "PATCH" && File.ReadAllText(Path.Combine(app2, "dist.txt")) == "OLD", "staged extract: the locked file keeps its old content");
Check(!Directory.EnumerateDirectories(Path.GetTempPath(), "hh_stage_*").Any(), "staged extract: the temp stage folder is removed");
PatchResult lockedSvc;
using (var hold = new FileStream(Path.Combine(app2, "core", "svc.py"), FileMode.Open, FileAccess.Read, FileShare.Read))
    lockedSvc = PatchZip.Extract(zip2, app2);
Check(!lockedSvc.ServiceReplaced && lockedSvc.Locked is { Count: 1 }, "staged extract: a locked service file means the service is not replaced");

// ---- 4. probe failure streak ----
var streak = new ProbeFailureStreak();
Check(streak.Record(true, null) == null && streak.LastFailure == null, "streak: healthy probes log nothing");
Check(streak.Record(false, "HTTP 503") is { } first && first.Contains("HTTP 503"), "streak: the first failure is logged with its reason");
Check(streak.Record(false, "timeout") == null && streak.Record(false, "timeout") == null, "streak: further failures of the same streak are silent");
Check(streak.LastFailure!.EndsWith("timeout"), "streak: the last reason is kept");
Check(streak.Record(true, null) is { } end && end.Contains("3 failed checks") && end.Contains("timeout"), "streak: the end is logged with the count and last reason");
Check(streak.Record(true, null) == null && streak.LastFailure!.EndsWith("timeout"), "streak: nothing more after recovery, last reason stays for the rows");
Check(streak.Record(false, "refused") is { } again && again.Contains("refused"), "streak: a new streak logs again");
Check(new ProbeFailureStreak().Record(false, "  ") is { } blank && blank.Contains("unknown"), "streak: a blank reason becomes 'unknown reason'");
Check(ServiceProbe.DescribeStatus(HttpStatusCode.ServiceUnavailable) == "HTTP 503 ServiceUnavailable", "probe: status text");
Check(ServiceProbe.Describe(new TaskCanceledException()).StartsWith("timeout"), "probe: a cancelled request is a timeout");
Check(ServiceProbe.Describe(new HttpRequestException("x", new SocketException((int)SocketError.ConnectionRefused))).Contains("ConnectionRefused"), "probe: a refused connection names the socket error");
Check(ServiceProbe.Describe(new InvalidOperationException("boom")) == "InvalidOperationException: boom", "probe: other exceptions give type and message");

// ---- 5. step / fix JSON ----
var rows = new List<DiagnosticCheck>
{
    new("a", "warn", "A", "d", "adv", Fix: new DiagnosticFix("net_repair", "Fix", Auto: true, Elevated: true),
        Steps: Enumerable.Range(1, 12).Select(i => $"step {i}").Append("  ").ToList(),
        StepActions: new[] { new StepAction("Proxy", "open_proxy_settings"), new StepAction("Evil", "format_c"), new StepAction("", "open_logs_folder") }),
    new("b", "ok", "B", "d", ""),
};
using (var doc = JsonDocument.Parse(ServiceDiagnostics.ToJson(new DiagnosticsResult(rows, "r", new[] { new AutoFixEntry("2026-12-05T10:00:00Z", "net_repair", true, "m secret-token-value", new[] { "d1" }) }), "secret-token-value")))
{
    var root = doc.RootElement;
    var a = root.GetProperty("checks")[0];
    Check(a.GetProperty("steps").GetArrayLength() == 8, "json: steps capped at 8 and blank steps dropped");
    Check(a.GetProperty("stepActions").GetArrayLength() == 1 && a.GetProperty("stepActions")[0].GetProperty("type").GetString() == "open_proxy_settings", "json: only fixed step action types with a label survive");
    Check(a.GetProperty("fix").GetProperty("auto").GetBoolean() && a.GetProperty("fix").GetProperty("elevated").GetBoolean(), "json: fix carries auto and elevated");
    Check(root.GetProperty("checks")[1].GetProperty("steps").ValueKind == JsonValueKind.Null && root.GetProperty("checks")[1].GetProperty("stepActions").ValueKind == JsonValueKind.Null, "json: a row without steps has null steps");
    var af = root.GetProperty("autoFixes");
    Check(af.GetArrayLength() == 1 && af[0].GetProperty("id").GetString() == "net_repair" && !af[0].GetProperty("message").GetString()!.Contains("secret-token-value") && af[0].GetProperty("done")[0].GetString() == "d1", "json: autoFixes passed through, sanitized");
}
Check(JsonDocument.Parse(ServiceDiagnostics.ToJson(new DiagnosticsResult(rows, ""), null)).RootElement.GetProperty("autoFixes").GetArrayLength() == 0, "json: no auto fixes is an empty array");

var parsed = ServiceDiagnostics.ParseHealthResponse("""
    {"checks":[{"id":"net_twitch","area":"network","status":"warn","title":"T",
      "fix":{"id":"net_repair","label":"Fix","auto":true,"elevated":true},
      "steps":["one","two",3],"stepActions":[{"label":"L","type":"open_disk_cleanup"},{"label":"X","type":"rm_rf"}]}]}
    """, true);
Check(parsed[0].Fix is { Auto: true, Elevated: true } && parsed[0].Steps is { Count: 2 } && parsed[0].StepActions is { Count: 1 } && parsed[0].StepActions![0].Type == "open_disk_cleanup", "health parse: auto/elevated, string steps and allowed step actions are read");
var autoParsed = ServiceDiagnostics.ParseAutoFixes("""{"auto_fixes":[{"at":"t1","id":"logs_trim","ok":true,"message":"m","done":["a","b"]},{"id":"BAD ID!","ok":false},{"at":"t3"}],"checks":[]}""");
Check(autoParsed.Count == 2 && autoParsed[0].Id == "logs_trim" && autoParsed[0].Done.Count == 2 && autoParsed[1].Id == "service_check" && !autoParsed[1].Ok, "auto_fixes parse: entries read, bad id sanitized, entries without id dropped");
Check(ServiceDiagnostics.ParseAutoFixes("garbage").Count == 0 && ServiceDiagnostics.ParseAutoFixes(null).Count == 0 && ServiceDiagnostics.ParseAutoFixes("{}").Count == 0, "auto_fixes parse: unusable input is an empty list");
Check(ServiceDiagnostics.ParseAutoFixes("{\"auto_fixes\":[" + string.Join(",", Enumerable.Range(1, 30).Select(i => $"{{\"id\":\"f{i}\"}}")) + "]}").Count == 20, "auto_fixes parse: at most 20 entries, the newest kept");

var fixDone = ServiceDiagnostics.ParseFixResponse("disk_cleanup", 200, """{"ok":true,"message":"m","done":["Удалено 12 журналов"],"steps":["Запустите очистку диска"]}""", true);
Check(fixDone.Done is { Count: 1 } && fixDone.Done[0] == "Удалено 12 журналов" && fixDone.Steps is { Count: 1 }, "fix response: done and steps are read");
Check(ServiceDiagnostics.ParseFixResponse("x", 200, """{"ok":true,"message":"m"}""", true) is { Done: null, Steps: null }, "fix response: no done/steps stays null");
using (var doc = JsonDocument.Parse(ServiceDiagnostics.FixResultJson(new FixResult("repair_install", true, "m", true, new[] { "d secret-token-value" }, new[] { "s1" }), "secret-token-value")))
{
    var r = doc.RootElement;
    Check(r.GetProperty("done")[0].GetString() == "d ***" && r.GetProperty("steps")[0].GetString() == "s1" && r.GetProperty("restart").GetBoolean(), "FIX_RESULT carries sanitized done and steps");
}
using (var doc = JsonDocument.Parse(ServiceDiagnostics.FixResultJson(new FixResult("x", false, "m"), null)))
    Check(doc.RootElement.GetProperty("done").GetArrayLength() == 0 && doc.RootElement.GetProperty("steps").GetArrayLength() == 0, "FIX_RESULT without done/steps has empty arrays");

// ---- 6. host rows ----
var proxyBad = HostRows.ProxyRow(false, true);
Check(proxyBad is { Id: "proxy_loopback", Status: "warn", Area: "network" } && proxyBad.Fix is { Id: "proxy_loopback_bypass" } && proxyBad.Steps is { Count: > 0 }
    && proxyBad.StepActions is { Count: 1 } && proxyBad.StepActions[0].Type == "open_proxy_settings", "proxy row: not bypassed is a warning with the fix, steps and the proxy settings button");
Check(proxyBad.Fix!.Confirm!.Contains("127.0.0.1;localhost") && proxyBad.Fix.Confirm.Contains("ProxyOverride"), "proxy row: the confirm text names exactly what is written");
Check(HostRows.ProxyRow(true, false).Status == "ok" && HostRows.ProxyRow(true, false).Fix == null, "proxy row: bypassed is ok without a fix");
foreach (bool installed in new[] { true, false })
{
    var m = HostRows.MaintenanceRow(installed, false);
    Check(m is { Id: "maintenance_helper", Status: "ok", Area: "system", Fix: null, Steps: null } && m.Detail.Contains(installed ? "Installed" : "Not installed"), $"maintenance row ({(installed ? "installed" : "not installed")}) is ok with no fix and no steps");
}

string empty = Path.Combine(tmp, "empty") + Path.DirectorySeparatorChar;
Directory.CreateDirectory(empty);
var run = ServiceDiagnostics.Run(new DiagnosticsInput(28599, empty, empty, null, new[] { DateTime.UtcNow, DateTime.UtcNow, DateTime.UtcNow }, null, "t", true, LastProbeFailure: "12:00:00 timeout"));
foreach (var c in run.Checks.Where(c => c.Status != "ok" && c.Id != "health"))
    Check(c.Fix != null || c.Steps is { Count: > 0 }, $"host row '{c.Id}' ({c.Status}) offers a fix or steps");
Check(run.Checks.First(c => c.Id == "process").Fix?.Id == "service_restart" && run.Checks.First(c => c.Id == "api").Fix?.Id == "service_restart" && run.Checks.First(c => c.Id == "restarts").Fix?.Id == "service_restart", "process, api and restarts rows offer service_restart (auto=false)");
Check(run.Checks.First(c => c.Id == "restarts").Fix is { Auto: false }, "service_restart is not auto");
Check(run.Checks.First(c => c.Id == "api").Detail.Contains("12:00:00 timeout") && run.Checks.First(c => c.Id == "restarts").Detail.Contains("12:00:00 timeout"), "the last probe failure shows in the api and restarts rows");
Check(run.Checks.First(c => c.Id == "python").Fix?.Id == "repair_install", "python row with the service script missing offers repair_install");
Check(run.Checks.Any(c => c.Id == "proxy_loopback") && run.Checks.Any(c => c.Id == "maintenance_helper"), "the run lists the proxy and the helper rows");

// ---- 7. maintenance protocol ----
Check(MaintenanceProtocol.Whitelist.SequenceEqual(new[] { "winnat_restart", "time_resync" }) && !MaintenanceProtocol.IsKnown("install_folder_acl") && !MaintenanceProtocol.IsKnown("cmd") && !MaintenanceProtocol.IsKnown(null), "maintenance: whitelist is exactly winnat_restart and time_resync");
Check(MaintenanceProtocol.TaskName("winnat_restart") == @"\Hell Harvest\Maintenance winnat_restart" && MaintenanceProtocol.TaskName("time_resync") == @"\Hell Harvest\Maintenance time_resync", "maintenance: one task per action, same names as the helper");
Check(MaintenanceProtocol.ResultPath(@"C:\Program Files", "time_resync") == @"C:\Program Files\Hell Harvest Maintenance\results\time_resync.json", "maintenance: the result lives in the helper's Program Files folder, not in the app folder");
var t0 = new DateTime(2026, 12, 5, 10, 0, 0, DateTimeKind.Utc);
var res = MaintenanceProtocol.ParseResult("""{"ok":true,"message":"fine","done":["did it"],"steps":[],"finishedAt":"2026-12-05T10:00:05.0000000Z"}""", "time_resync", t0, null);
Check(res is { Ok: true, Message: "fine", Id: "time_resync" } && res.Done![0] == "did it", "maintenance: a result finished after the request is parsed");
Check(MaintenanceProtocol.ParseResult("""{"ok":true,"finishedAt":"2026-12-05T09:59:00Z"}""", "x", t0, new DateTime(2026, 12, 5, 9, 59, 0, DateTimeKind.Utc)) == null, "maintenance: the old result (same finishedAt, before the request) is ignored");
Check(MaintenanceProtocol.ParseResult("""{"ok":true,"finishedAt":"2026-12-05T09:58:00Z"}""", "x", t0, new DateTime(2026, 12, 5, 9, 50, 0, DateTimeKind.Utc)) is { Ok: true }, "maintenance: a new result is accepted even when time_resync moved the clock back");
Check(MaintenanceProtocol.ParseResult("""{"ok":true}""", "x", t0, null) == null && MaintenanceProtocol.ParseResult("""{"ok":tr""", "x", t0, null) == null && MaintenanceProtocol.ParseResult("", "x", t0, null) == null && MaintenanceProtocol.ParseResult("[1]", "x", t0, null) == null, "maintenance: a half-written file or one without finishedAt is not a result yet");
Check(MaintenanceProtocol.ParseResult("""{"ok":false,"message":"no","steps":["do x"],"finishedAt":"2026-12-05T10:01:00Z"}""", "x", t0, null) is { Ok: false, Steps: { Count: 1 } }, "maintenance: a failed result keeps its steps");
Check(MaintenanceProtocol.OnceArguments("time_resync") == "--once time_resync" && MaintenanceProtocol.OnceArguments("install_folder_acl") == null && MaintenanceProtocol.OnceArguments("format_c") == null, "maintenance: --once takes only a whitelisted id, never a path");
Check(!MaintenanceClient.Run("format_c", empty, false).Ok, "maintenance client: an id outside the whitelist is refused before anything runs");
Check(!MaintenanceClient.IsInstalled(empty), "maintenance client: no marker hint means not installed (no task query needed)");
Check(MaintenanceClient.ManualSteps("winnat_restart", false).Contains("net stop winnat") && MaintenanceClient.ManualSteps("time_resync", true).Length >= 2, "maintenance client: manual steps exist for the elevated fixes");

// ---- 8. step actions ----
Check(StepActionTypes.Allowed.Length == 5 && StepActionTypes.Allowed.All(StepActionTypes.IsAllowed), "step actions: the fixed five types");
Check(StepActionTypes.Resolve("open_proxy_settings", "L", "A") is { File: "ms-settings:network-proxy" } && StepActionTypes.Resolve("open_windows_security", "L", "A") is { File: "windowsdefender:" }
    && StepActionTypes.Resolve("open_disk_cleanup", "L", "A") is { File: "cleanmgr.exe" }, "step actions: proxy, security and cleanup commands");
Check(StepActionTypes.Resolve("open_logs_folder", @"C:\logs\", @"C:\app\") is { File: "explorer.exe", Args: "\"C:\\logs\"" } && StepActionTypes.Resolve("open_app_folder", @"C:\logs\", @"C:\app\") is { Args: "\"C:\\app\"" }, "step actions: folders open in Explorer");
Check(StepActionTypes.Resolve("cmd.exe /c calc", "L", "A") == null && StepActionTypes.Resolve(null, "L", "A") == null && !StepActionTypes.IsAllowed("anything"), "step actions: anything else resolves to nothing");

try { Directory.Delete(tmp, true); } catch (IOException ex) { Console.WriteLine("temp not deleted: " + ex.Message); }
Console.WriteLine(failures == 0 ? "ALL HOST REPAIR CHECKS PASSED" : $"{failures} CHECK(S) FAILED");
return failures == 0 ? 0 : 1;
