using System.Globalization;
using System.Security;
using System.Text;
using System.Text.Json;

namespace HellHarvest.Maintenance;

/// <summary>Everything that touches the machine; the logic below is tested against a fake of this.</summary>
internal interface IMaintenanceEnv
{
    /// <summary>Environment.SystemDirectory: every program is started by its full path from here.</summary>
    string SystemDir { get; }
    DateTime UtcNow { get; }
    /// <summary>Runs a program by full path without a window; returns its exit code and combined output.</summary>
    (int ExitCode, string Output) RunProcess(string file, string arguments);
}

/// <summary>What a task run leaves in results\&lt;id&gt;.json. RanAt is when the action itself last ran (a refusal carries the previous one).</summary>
internal sealed record MaintenanceResult(bool Ok, string Message, List<string> Done, List<string> Steps, DateTime FinishedAt, DateTime? RanAt)
{
    public string ToJson() => JsonSerializer.Serialize(new
    {
        ok = Ok, message = Message, done = Done, steps = Steps,
        finishedAt = Iso(FinishedAt), ranAt = RanAt is { } r ? Iso(r) : null,
    });

    static string Iso(DateTime t) => t.ToUniversalTime().ToString("o", CultureInfo.InvariantCulture);

    public static MaintenanceResult? TryParse(string json)
    {
        try
        {
            using var doc = JsonDocument.Parse(json);
            var root = doc.RootElement;
            if (root.ValueKind != JsonValueKind.Object) return null;
            if (!TryTime(root, "finishedAt", out var finished)) return null;
            DateTime? ranAt = TryTime(root, "ranAt", out var r) ? r : null;
            bool ok = root.TryGetProperty("ok", out var o) && o.ValueKind == JsonValueKind.True;
            string message = root.TryGetProperty("message", out var m) && m.ValueKind == JsonValueKind.String ? m.GetString() ?? "" : "";
            return new MaintenanceResult(ok, message, Strings(root, "done"), Strings(root, "steps"), finished, ranAt);
        }
        catch (JsonException)
        {
            return null;
        }
    }

    static bool TryTime(JsonElement root, string name, out DateTime value)
    {
        value = default;
        return root.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.String
            && DateTime.TryParse(v.GetString(), CultureInfo.InvariantCulture, DateTimeStyles.AdjustToUniversal | DateTimeStyles.AssumeUniversal, out value);
    }

    static List<string> Strings(JsonElement root, string name) =>
        root.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.Array
            ? v.EnumerateArray().Where(x => x.ValueKind == JsonValueKind.String).Select(x => x.GetString() ?? "").ToList() : new List<string>();
}

internal enum CommandKind { Invalid, Install, Uninstall, Run, Once }

internal sealed record ParsedCommand(CommandKind Kind, string? ActionId = null, string? Error = null);

/// <summary>The helper never reads or writes the user's profile or the app folder: its only files live in its own Program Files folder.</summary>
internal static class MaintenanceLogic
{
    public const string TaskPrefix = @"\Hell Harvest\Maintenance ";
    public const string InstallFolderName = "Hell Harvest Maintenance";
    public const string ExeName = "HellHarvestMaintenance.exe";
    public const string ResultsFolderName = "results";
    public const string LogName = "maintenance.log";
    public const string WinnatRestart = "winnat_restart";
    public const string TimeResync = "time_resync";
    public static readonly TimeSpan WinnatMinInterval = TimeSpan.FromMinutes(5);

    public static readonly IReadOnlySet<string> Whitelist =
        new HashSet<string>(StringComparer.Ordinal) { WinnatRestart, TimeResync };

    public static string TaskName(string id) => TaskPrefix + id;
    public static string ResultPath(string installDir, string id) => Path.Combine(installDir, ResultsFolderName, id + ".json");
    public static string LogPath(string installDir) => Path.Combine(installDir, LogName);

    public static ParsedCommand ParseArgs(string[] args)
    {
        if (args.Length == 0) return new(CommandKind.Invalid, Error: "no command");
        switch (args[0])
        {
            case "--install" when args.Length == 1: return new(CommandKind.Install);
            case "--uninstall" when args.Length == 1: return new(CommandKind.Uninstall);
            case "--run" when args.Length == 2 && Whitelist.Contains(args[1]): return new(CommandKind.Run, ActionId: args[1]);
            case "--once" when args.Length == 2 && Whitelist.Contains(args[1]): return new(CommandKind.Once, ActionId: args[1]);
            default: return new(CommandKind.Invalid, Error: "bad arguments for " + args[0]);
        }
    }

    /// <summary>Runs one whitelisted action; FinishedAt is stamped after it ends, RanAt equals it.</summary>
    public static MaintenanceResult Execute(string id, IMaintenanceEnv env)
    {
        var done = new List<string>();
        (bool ok, string message) outcome;
        if (!Whitelist.Contains(id)) outcome = (false, "unknown action");
        else
        {
            try { outcome = id == WinnatRestart ? WinnatRestartAction(env, done) : TimeResyncAction(env, done); }
            catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or InvalidOperationException or System.ComponentModel.Win32Exception or SecurityException)
            {
                outcome = (false, $"{id} failed: {ex.GetType().Name}: {ex.Message}");
            }
        }
        var now = env.UtcNow;
        return new MaintenanceResult(outcome.ok, outcome.message, done, new List<string>(), now, Whitelist.Contains(id) ? now : null);
    }

    static (bool, string) WinnatRestartAction(IMaintenanceEnv env, List<string> done)
    {
        string net = Path.Combine(env.SystemDir, "net.exe");
        var stop = env.RunProcess(net, "stop winnat");
        // 2 = the service was not running: nothing to stop
        done.Add(stop.ExitCode == 0 ? "winnat stopped" : "winnat was not running (net stop exit " + stop.ExitCode + ")");
        var start = env.RunProcess(net, "start winnat");
        if (start.ExitCode != 0) return (false, "net start winnat failed with exit code " + start.ExitCode + ": " + start.Output.Trim());
        done.Add("winnat started");
        return (true, "winnat restarted");
    }

    static (bool, string) TimeResyncAction(IMaintenanceEnv env, List<string> done)
    {
        var svc = env.RunProcess(Path.Combine(env.SystemDir, "net.exe"), "start w32time");
        // 2 = already running
        if (svc.ExitCode != 0 && svc.ExitCode != 2) return (false, "could not start the Windows Time service (exit " + svc.ExitCode + "): " + svc.Output.Trim());
        done.Add("Windows Time service is running");
        var sync = env.RunProcess(Path.Combine(env.SystemDir, "w32tm.exe"), "/resync /force");
        if (sync.ExitCode != 0) return (false, "w32tm /resync failed with exit code " + sync.ExitCode + ": " + sync.Output.Trim());
        done.Add("clock resynchronized");
        return (true, "clock resynchronized");
    }

    /// <summary>winnat_restart runs at most once per 5 minutes, judged by the time it last really ran; null when allowed.</summary>
    public static string? RateLimitReason(string id, MaintenanceResult? last, DateTime nowUtc)
    {
        if (id != WinnatRestart || last?.RanAt is not { } ran) return null;
        var wait = ran + WinnatMinInterval - nowUtc;
        return wait > TimeSpan.Zero ? $"refused: winnat was restarted less than 5 minutes ago; try again in {Math.Ceiling(wait.TotalSeconds)} s" : null;
    }

    /// <summary>Task mode: the id is baked into the task; the result and the log go to the helper's own Program Files folder only.</summary>
    public static MaintenanceResult RunTask(string id, string installDir, IMaintenanceEnv env)
    {
        if (!Whitelist.Contains(id))
        {
            var bad = Execute(id, env);
            AppendLog(LogPath(installDir), env.UtcNow, "-", bad);
            return bad;
        }
        string path = ResultPath(installDir, id);
        var last = File.Exists(path) ? MaintenanceResult.TryParse(File.ReadAllText(path, Encoding.UTF8)) : null;
        string? limited = RateLimitReason(id, last, env.UtcNow);
        var result = limited != null
            ? new MaintenanceResult(false, limited, new List<string>(), new List<string>(), env.UtcNow, last!.RanAt)
            : Execute(id, env);
        Directory.CreateDirectory(Path.GetDirectoryName(path)!);
        File.WriteAllText(path, result.ToJson(), new UTF8Encoding(false));
        AppendLog(LogPath(installDir), result.FinishedAt, id, result);
        return result;
    }

    /// <summary>--once: runs right now under a UAC prompt the user approved; takes no path and writes nothing.</summary>
    public static bool RunOnce(string id, IMaintenanceEnv env) => Execute(id, env).Ok;

    public static void AppendLog(string path, DateTime nowUtc, string id, MaintenanceResult r)
    {
        string msg = r.Message.Replace('\r', ' ').Replace('\n', ' ');
        File.AppendAllText(path, $"{nowUtc:yyyy-MM-ddTHH:mm:ssZ} {id} ok={r.Ok.ToString().ToLowerInvariant()} {msg}{Environment.NewLine}", new UTF8Encoding(false));
    }

    /// <summary>Task Scheduler XML for one action: the id is part of the command line, the exe path is literal (no environment variables), no triggers.</summary>
    public static string BuildTaskXml(string exePath, string id, string userSid)
    {
        if (!Whitelist.Contains(id)) throw new ArgumentException("unknown action: " + id, nameof(id));
        string exe = SecurityElement.Escape(exePath);
        string sid = SecurityElement.Escape(userSid);
        return $"""
            <?xml version="1.0" encoding="UTF-16"?>
            <Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
              <RegistrationInfo>
                <Description>Hell Harvest maintenance helper: runs only {id} on request.</Description>
              </RegistrationInfo>
              <Principals>
                <Principal id="Author">
                  <UserId>{sid}</UserId>
                  <LogonType>InteractiveToken</LogonType>
                  <RunLevel>HighestAvailable</RunLevel>
                </Principal>
              </Principals>
              <Settings>
                <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
                <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
                <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
                <AllowHardTerminate>true</AllowHardTerminate>
                <StartWhenAvailable>false</StartWhenAvailable>
                <AllowStartOnDemand>true</AllowStartOnDemand>
                <Enabled>true</Enabled>
                <Hidden>true</Hidden>
                <ExecutionTimeLimit>PT5M</ExecutionTimeLimit>
              </Settings>
              <Actions Context="Author">
                <Exec>
                  <Command>{exe}</Command>
                  <Arguments>--run {id}</Arguments>
                  <WorkingDirectory>{SecurityElement.Escape(Path.GetDirectoryName(exePath) ?? "")}</WorkingDirectory>
                </Exec>
              </Actions>
            </Task>
            """;
    }
}
