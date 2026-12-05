using System.Diagnostics;
using System.Security.Principal;

namespace HellHarvest.Maintenance;

/// <summary>The real machine: processes started by full path from the system folder.</summary>
internal sealed class SystemEnvironment : IMaintenanceEnv
{
    public string SystemDir => Environment.SystemDirectory;

    public DateTime UtcNow => DateTime.UtcNow;

    /// <summary>Refuses a bare name: a PATH search could pick a program from a user-writable folder.</summary>
    public (int ExitCode, string Output) RunProcess(string file, string arguments)
    {
        if (!Path.IsPathFullyQualified(file)) throw new InvalidOperationException("refusing to start a program without a full path: " + file);
        var psi = new ProcessStartInfo(file, arguments)
        {
            UseShellExecute = false, CreateNoWindow = true, WorkingDirectory = Environment.SystemDirectory,
            RedirectStandardOutput = true, RedirectStandardError = true,
        };
        using var p = Process.Start(psi) ?? throw new InvalidOperationException("could not start " + file);
        var stdout = p.StandardOutput.ReadToEndAsync();
        var stderr = p.StandardError.ReadToEndAsync();
        if (!p.WaitForExit(120_000))
        {
            p.Kill(true);
            throw new InvalidOperationException(file + " did not finish in 120 s");
        }
        return (p.ExitCode, stdout.Result + stderr.Result);
    }

    public static bool IsElevated()
    {
        using var id = WindowsIdentity.GetCurrent();
        return new WindowsPrincipal(id).IsInRole(WindowsBuiltInRole.Administrator);
    }

    public static string CurrentUserSid()
    {
        using var id = WindowsIdentity.GetCurrent();
        return id.User?.Value ?? throw new InvalidOperationException("the process token has no user SID");
    }
}
