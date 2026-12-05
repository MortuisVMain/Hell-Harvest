// Checks the restart hand-off (marker argument, mutex wait) and the backend shutdown wait without a second copy of the app.
using TwitchDropsSentinel;

int failures = 0;
void Check(bool ok, string what)
{
    if (!ok) { failures++; Console.WriteLine("FAIL: " + what); }
    else Console.WriteLine("ok:   " + what);
}

// marker argument
Check(RestartHandoff.RestartedArg == "--restarted", "the marker is --restarted");
Check(RestartHandoff.IsRestarted(new[] { "--restarted" }), "the marker is found");
Check(RestartHandoff.IsRestarted(new[] { "--minimized", "--RESTARTED" }), "the marker is found among other args, any case");
Check(!RestartHandoff.IsRestarted(new[] { "--minimized", "hellharvest://health" }), "other args are not the marker");
Check(!RestartHandoff.IsRestarted(null) && !RestartHandoff.IsRestarted(Array.Empty<string>()), "null and empty are not the marker");

// when to wait for the old copy
Check(RestartHandoff.ShouldWaitForMutex(false, true), "restarted child with a held mutex waits for it");
Check(!RestartHandoff.ShouldWaitForMutex(true, true), "restarted child that owns the mutex does not wait");
Check(!RestartHandoff.ShouldWaitForMutex(false, false), "a plain second start never waits (it wakes the running copy)");

// marker file (the restart goes through explorer.exe, which passes no arguments)
string dir = Path.Combine(Path.GetTempPath(), "hh-handoff-" + Guid.NewGuid().ToString("N"));
Directory.CreateDirectory(dir);
try
{
    var now = new DateTime(2026, 12, 5, 4, 0, 0, DateTimeKind.Utc);
    Check(!RestartHandoff.ConsumeMarker(dir, now), "no marker file: not a restart");
    RestartHandoff.WriteMarker(dir, now);
    Check(RestartHandoff.ConsumeMarker(dir, now.AddSeconds(5)), "a fresh marker is a restart");
    Check(!File.Exists(Path.Combine(dir, RestartHandoff.MarkerFile)), "the marker is removed once read");
    Check(!RestartHandoff.ConsumeMarker(dir, now.AddSeconds(6)), "a consumed marker does not count twice");
    RestartHandoff.WriteMarker(dir, now);
    Check(!RestartHandoff.ConsumeMarker(dir, now.AddMinutes(2)), "a stale marker (a crash before the restart) is not a restart");
    Check(!File.Exists(Path.Combine(dir, RestartHandoff.MarkerFile)), "a stale marker is removed too");
    File.WriteAllText(Path.Combine(dir, RestartHandoff.MarkerFile), "junk");
    Check(!RestartHandoff.ConsumeMarker(dir, now), "an unreadable marker is not a restart");
}
finally { Directory.Delete(dir, true); }

// the marker lives in <app>\data and the folder is created on write; a failed delete keeps a valid marker valid
Check(RestartHandoff.MarkerDir("/base") == Path.Combine("/base", "data"), "the marker folder is data under the app folder");
string appDir = Path.Combine(Path.GetTempPath(), "hh-handoff-app-" + Guid.NewGuid().ToString("N"));
try
{
    string dataDir = RestartHandoff.MarkerDir(appDir);
    var t0 = new DateTime(2026, 12, 5, 4, 0, 0, DateTimeKind.Utc);
    RestartHandoff.WriteMarker(dataDir, t0);
    Check(File.Exists(Path.Combine(appDir, "data", RestartHandoff.MarkerFile)) && !File.Exists(Path.Combine(appDir, RestartHandoff.MarkerFile)), "the marker is written into a data folder created on demand");
    Exception? deleteError = null;
    using (var keep = new FileStream(Path.Combine(dataDir, RestartHandoff.MarkerFile), FileMode.Open, FileAccess.Read, FileShare.Read))
        Check(RestartHandoff.ConsumeMarker(dataDir, t0.AddSeconds(3), ex => deleteError = ex), "a valid marker still counts when the delete fails");
    Check(deleteError != null, "the failed delete is reported, not swallowed");
    Check(RestartHandoff.ConsumeMarker(dataDir, t0.AddSeconds(4)), "the undeleted marker is still there and is removed by the next read");
    Check(!File.Exists(Path.Combine(dataDir, RestartHandoff.MarkerFile)), "the marker is gone after a delete that works");
}
finally { Directory.Delete(appDir, true); }
Check(RestartHandoff.MutexWaitMs >= 10_000 && RestartHandoff.MutexWaitMs <= 15_000, "the wait is bounded to 10-15 s");

// acquiring the mutex of a dying parent
using (var free = new Mutex(false))
    Check(RestartHandoff.TryAcquire(free, 200), "a free mutex is acquired at once");

using (var held = new Mutex(false))
{
    var holding = new ManualResetEventSlim();
    var release = new ManualResetEventSlim();
    var t = new Thread(() => { held.WaitOne(); holding.Set(); release.Wait(); });
    t.Start();
    holding.Wait();
    var sw = System.Diagnostics.Stopwatch.StartNew();
    bool got = RestartHandoff.TryAcquire(held, 300);
    Check(!got && sw.ElapsedMilliseconds >= 250, "a mutex that stays held times out and reports false");
    release.Set(); // the thread ends without ReleaseMutex: the mutex is abandoned
    t.Join();
    Check(RestartHandoff.TryAcquire(held, 2000), "an abandoned mutex (parent exited without releasing) counts as acquired");
}

// restart command line
Check(RestartHandoff.RestartArguments() == "--restarted", "the restart passes only the marker");

// backend shutdown wait
var quick = BackendShutdownWait.For(false);
var graceful = BackendShutdownWait.For(true);
Check(quick == TimeSpan.FromMilliseconds(2500), "a failed /api/shutdown keeps the short 2.5 s wait");
Check(graceful >= TimeSpan.FromSeconds(20) && graceful <= TimeSpan.FromSeconds(25), "an accepted /api/shutdown waits for the Steam IDLE budget (19 s) plus margin");

Console.WriteLine(failures == 0 ? "ALL PASSED" : $"{failures} FAILED");
return failures == 0 ? 0 : 1;
