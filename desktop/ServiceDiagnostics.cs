using System.Diagnostics;
using System.Net;
using System.Net.NetworkInformation;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;

namespace TwitchDropsSentinel
{
    /// <summary>A one-click fix a row offers. Confirm is the text naming what is lost (null for a harmless fix); Client means the page does it itself (Uri and Code are what it needs).</summary>
    public sealed record DiagnosticFix(string Id, string Label, string? Confirm = null, bool Client = false, string? Uri = null, string? Code = null, bool Auto = false, bool Elevated = false);

    /// <summary>A button beside a row's manual steps. Type is one of StepActionTypes.Allowed; the host maps it to a fixed command.</summary>
    public sealed record StepAction(string Label, string Type);

    /// <summary>The outcome of a fix, as the page is told: Restart when it takes effect only after the app restarts.</summary>
    public sealed record FixResult(string Id, bool Ok, string Message, bool Restart = false, IReadOnlyList<string>? Done = null, IReadOnlyList<string>? Steps = null);

    /// <summary>One line of the check. Status is "ok", "warn" or "fail"; Action is a button the page may show; Area groups the lines in the panel ("service" for what the host sees); Fix is the one-click fix of the row.</summary>
    public sealed record DiagnosticCheck(string Id, string Status, string Title, string Detail, string Advice, string? Action = null, int? Pid = null, string Area = "service", DiagnosticFix? Fix = null,
        IReadOnlyList<string>? Steps = null, IReadOnlyList<StepAction>? StepActions = null);

    /// <summary>One self-repair the service did on its own (GET /api/v1/health auto_fixes), passed to the page as autoFixes.</summary>
    public sealed record AutoFixEntry(string At, string Id, bool Ok, string Message, IReadOnlyList<string> Done);

    public sealed record DiagnosticsResult(IReadOnlyList<DiagnosticCheck> Checks, string Report, IReadOnlyList<AutoFixEntry>? AutoFixes = null);

    /// <summary>The service's own rows plus what it fixed by itself.</summary>
    public sealed record HealthFetch(IReadOnlyList<DiagnosticCheck> Rows, IReadOnlyList<AutoFixEntry> AutoFixes);

    /// <summary>Where the host finds the service script, the install root and the python that runs it.</summary>
    public sealed record BackendLocation(string? ScriptPath, string ProjectRoot, string PythonExe, bool PythonFound);

    public sealed record DiagnosticsInput(int Port, string BaseDir, string CurrentDir, Process? Tracked, IReadOnlyList<DateTime> Starts,
        string? Token, string AppVersion, bool Russian, DateTime? CrashBackoffUntil = null, string? LastProbeFailure = null);

    /// <summary>Thread-safe list of the moments the host started the service process.</summary>
    public sealed class BackendStartLog
    {
        private readonly object _gate = new();
        private readonly List<DateTime> _starts = new();

        public void Record() => Record(DateTime.UtcNow);

        public void Record(DateTime utc)
        {
            lock (_gate)
            {
                _starts.Add(utc);
                if (_starts.Count > 50) _starts.RemoveRange(0, _starts.Count - 50);
            }
        }

        public IReadOnlyList<DateTime> Snapshot()
        {
            lock (_gate) return _starts.ToArray();
        }
    }

    /// <summary>
    /// What the host can tell when the local service does not answer: process, port, API, restart loop, folder, python, reserved ports.
    /// No WinForms here: the same code runs in the app and in tools/service_diagnostics_check.
    /// </summary>
    public static class ServiceDiagnostics
    {
        public const int SlowApiMs = 1500;
        public const int ApiTimeoutMs = 5000;
        public const int RestartWindowMinutes = 5;
        public const int RestartLoopCount = 3;
        public const int LogTailLines = 15;
        public const int HealthTimeoutMs = 12000;
        public const int HealthMaxBytes = 1024 * 1024;
        public const int FixTimeoutMs = 30000;
        public const int MaxFixMessage = 500;
        private static readonly Regex SafeCodePattern = new(@"\A[A-Za-z0-9-]{1,32}\z", RegexOptions.Compiled);
        private static readonly Regex SafeIdPattern = new(@"\A[a-z0-9_]{1,40}\z", RegexOptions.Compiled);
        private static readonly string[] HealthAreas = { "twitch", "steam", "giveaways", "network", "updates", "settings", "system" };

        private static string L(bool ru, string r, string e) => ru ? r : e;

        private static DiagnosticFix RestartFix(bool ru, bool confirm = false) =>
            new("service_restart", L(ru, "Перезапустить сервис", "Restart service"),
                confirm ? L(ru, "Служба будет перезапущена. Если в этот момент шёл вход в Twitch, код входа выдадут заново.", "The service will be restarted. If a Twitch sign-in was in progress, a new code is issued.") : null);

        private static IReadOnlyList<StepAction> Buttons(bool ru, params string[] types) =>
            types.Select(t => new StepAction(t switch
            {
                StepActionTypes.OpenLogsFolder => L(ru, "Открыть папку логов", "Open logs folder"),
                StepActionTypes.OpenAppFolder => L(ru, "Открыть папку приложения", "Open app folder"),
                StepActionTypes.OpenWindowsSecurity => L(ru, "Открыть Безопасность Windows", "Open Windows Security"),
                StepActionTypes.OpenDiskCleanup => L(ru, "Очистка диска", "Disk Cleanup"),
                _ => L(ru, "Открыть настройки прокси", "Open proxy settings"),
            }, t)).ToList();

        private static string LastProbe(DiagnosticsInput input) =>
            string.IsNullOrEmpty(input.LastProbeFailure) ? "" : "\n" + L(input.Russian, "Последний сбой проверки живости: ", "Last liveness probe failure: ") + input.LastProbeFailure;

        /// <summary>Check ids are plain names: anything else (markup, capitals, over 40 characters) becomes "service_check".</summary>
        public static string SafeId(string id) => SafeIdPattern.IsMatch(id) ? id : "service_check";

        // ---- backend location (shared with MainForm.EnsurePythonBackendRunning) ----

        /// <summary>The same search the host always used: portable python next to the exe, in portable_runtime, then installed system pythons, then PATH.</summary>
        public static BackendLocation ResolveBackend(string baseDir, string currentDir)
        {
            string scriptPath = Path.Combine(baseDir, "core", "sentinel_service.py");
            if (!File.Exists(scriptPath)) scriptPath = Path.Combine(baseDir, "..", "core", "sentinel_service.py");
            if (!File.Exists(scriptPath)) scriptPath = Path.Combine(baseDir, "..", "..", "..", "..", "core", "sentinel_service.py");
            if (!File.Exists(scriptPath)) scriptPath = Path.Combine(currentDir, "core", "sentinel_service.py");

            bool scriptFound = File.Exists(scriptPath);
            string coreDir = scriptFound ? Path.GetDirectoryName(scriptPath) ?? "" : Path.Combine(baseDir, "core");
            string projectRoot = Directory.GetParent(coreDir)?.FullName ?? coreDir;

            string python = Path.Combine(baseDir, "python", "python.exe");
            if (!File.Exists(python)) python = Path.Combine(baseDir, "portable_runtime", "python", "python.exe");
            if (!File.Exists(python)) python = Path.Combine(baseDir, "..", "..", "..", "..", "portable_runtime", "python", "python.exe");
            if (!File.Exists(python))
            {
                string local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
                string[] system =
                {
                    @"C:\Program Files\Python314\python.exe",
                    @"C:\Program Files\Python313\python.exe",
                    @"C:\Program Files\Python312\python.exe",
                    @"C:\Program Files\Python311\python.exe",
                    @"C:\Program Files\Python310\python.exe",
                    Path.Combine(local, @"Programs\Python\Python312\python.exe"),
                    Path.Combine(local, @"Programs\Python\Python311\python.exe"),
                };
                foreach (string candidate in system)
                {
                    if (File.Exists(candidate)) { python = candidate; break; }
                }
            }
            bool found = File.Exists(python);
            return new BackendLocation(scriptFound ? scriptPath : null, projectRoot, found ? python : "python", found);
        }

        // ---- pure parsers (checked without a machine) ----

        /// <summary>Numeric rows of "netsh int ipv4 show excludedportrange"; the headers may be in any language.</summary>
        public static IReadOnlyList<(int Start, int End)> ParseExcludedRanges(string output)
        {
            var list = new List<(int, int)>();
            foreach (string line in output.Split(new[] { '\r', '\n' }, StringSplitOptions.RemoveEmptyEntries))
            {
                var m = Regex.Match(line, @"^\s*(\d{1,5})\s+(\d{1,5})\s*\*?\s*$");
                if (m.Success) list.Add((int.Parse(m.Groups[1].Value), int.Parse(m.Groups[2].Value)));
            }
            return list;
        }

        public static (int Start, int End)? RangeContaining(IReadOnlyList<(int Start, int End)> ranges, int port)
        {
            foreach (var r in ranges)
            {
                if (port >= r.Start && port <= r.End) return r;
            }
            return null;
        }

        /// <summary>PIDs listening on the TCP port, from "netstat -ano -p tcp" (the state word is localized on some systems, so a zero foreign port is the test).</summary>
        public static IReadOnlyList<int> ParseListeningPids(string netstat, int port)
        {
            var pids = new List<int>();
            foreach (string line in netstat.Split(new[] { '\r', '\n' }, StringSplitOptions.RemoveEmptyEntries))
            {
                var parts = line.Trim().Split(new[] { ' ', '\t' }, StringSplitOptions.RemoveEmptyEntries);
                if (parts.Length < 5 || !parts[0].Equals("TCP", StringComparison.OrdinalIgnoreCase)) continue;
                if (!parts[1].EndsWith(":" + port) || !parts[2].EndsWith(":0")) continue;
                if (int.TryParse(parts[^1], out int pid) && pid > 0 && !pids.Contains(pid)) pids.Add(pid);
            }
            return pids;
        }

        public static string TailLines(string text, int count)
        {
            var lines = text.Split(new[] { '\r', '\n' }, StringSplitOptions.RemoveEmptyEntries);
            return string.Join(Environment.NewLine, lines.Skip(Math.Max(0, lines.Length - count)));
        }

        /// <summary>Profile path to %USERPROFILE%, Steam IDs masked, the token removed.</summary>
        public static string Sanitize(string text, string? token = null)
        {
            if (string.IsNullOrEmpty(text)) return text;
            string profile = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
            if (!string.IsNullOrEmpty(profile))
                text = Regex.Replace(text, Regex.Escape(profile), "%USERPROFILE%", RegexOptions.IgnoreCase);
            text = Regex.Replace(text, @"\b7656\d{13}\b", m => m.Value[..4] + new string('*', 13));
            if (!string.IsNullOrEmpty(token) && token.Length >= 8) text = text.Replace(token, "***");
            return text;
        }

        public static string BuildReport(IReadOnlyList<DiagnosticCheck> checks, string appVersion, string? token = null)
        {
            var sb = new StringBuilder();
            sb.AppendLine("Hell Harvest service diagnostics");
            sb.AppendLine("App version: " + (string.IsNullOrEmpty(appVersion) ? "unknown" : appVersion));
            sb.AppendLine("Windows: " + RuntimeInformation.OSDescription + " (" + Environment.OSVersion.Version + ")");
            sb.AppendLine("Time (UTC): " + DateTime.UtcNow.ToString("yyyy-MM-dd HH:mm:ss"));
            sb.AppendLine();
            foreach (var c in checks)
            {
                string tag = c.Status == "ok" ? "[OK]  " : c.Status == "warn" ? "[WARN]" : "[FAIL]";
                sb.AppendLine(c.Area == "service" ? $"{tag} {c.Title}" : $"{tag} ({c.Area}) {c.Title}");
                if (c.Detail.Length > 0) sb.AppendLine("       " + c.Detail.Replace("\n", "\n       "));
                if (c.Advice.Length > 0) sb.AppendLine("       -> " + c.Advice.Replace("\n", "\n          "));
            }
            return Sanitize(sb.ToString(), token);
        }

        public static string ToJson(DiagnosticsResult result, string? token = null)
        {
            var checks = result.Checks.Select(c => new
            {
                id = SafeId(c.Id), ok = c.Status == "ok", status = c.Status,
                title = Sanitize(c.Title, token), detail = Sanitize(c.Detail, token), advice = Sanitize(c.Advice, token),
                action = c.Action, pid = c.Pid, area = c.Area,
                fix = c.Fix is null ? null : new
                {
                    id = SafeId(c.Fix.Id), label = Sanitize(c.Fix.Label, token), confirm = c.Fix.Confirm is null ? null : Sanitize(c.Fix.Confirm, token),
                    client = c.Fix.Client, uri = c.Fix.Uri, code = c.Fix.Code, auto = c.Fix.Auto, elevated = c.Fix.Elevated,
                },
                steps = CleanSteps(c.Steps, token),
                stepActions = CleanStepActions(c.StepActions, token),
            });
            var autoFixes = (result.AutoFixes ?? Array.Empty<AutoFixEntry>()).Select(a => new
            {
                at = AtSeconds(a.At), id = SafeId(a.Id), ok = a.Ok, message = Sanitize(a.Message, token), done = CleanLines(a.Done, MaxDone, token) ?? Array.Empty<string>(),
            });
            return JsonSerializer.Serialize(new { type = "DIAGNOSTICS_RESULT", checks, report = result.Report, autoFixes });
        }

        // ---- steps, step actions and done lines: short plain lines, a fixed list of buttons ----

        public const int MaxSteps = 8;
        public const int MaxDone = 20;
        public const int MaxLine = 300;

        private static string[]? CleanLines(IEnumerable<string>? lines, int max, string? token)
        {
            var clean = (lines ?? Array.Empty<string>()).Select(l => (l ?? "").Trim()).Where(l => l.Length > 0)
                .Take(max).Select(l => Sanitize(Cut(l, MaxLine), token)).ToArray();
            return clean.Length > 0 ? clean : null;
        }

        /// <summary>Up to 8 trimmed non-empty steps, or null.</summary>
        public static string[]? CleanSteps(IEnumerable<string>? steps, string? token = null) => CleanLines(steps, MaxSteps, token);

        /// <summary>Only the fixed button types survive; anything else is dropped.</summary>
        public static object[]? CleanStepActions(IEnumerable<StepAction>? actions, string? token = null)
        {
            var clean = (actions ?? Array.Empty<StepAction>()).Where(a => StepActionTypes.IsAllowed(a.Type) && !string.IsNullOrWhiteSpace(a.Label))
                .Take(MaxSteps).Select(a => (object)new { label = Sanitize(Cut(a.Label.Trim(), 100), token), type = a.Type }).ToArray();
            return clean.Length > 0 ? clean : null;
        }

        private static IReadOnlyList<string>? ReadStrings(JsonElement el, string name)
        {
            if (!el.TryGetProperty(name, out var v) || v.ValueKind != JsonValueKind.Array) return null;
            return v.EnumerateArray().Where(x => x.ValueKind == JsonValueKind.String).Select(x => x.GetString() ?? "").ToList();
        }

        private static IReadOnlyList<StepAction>? ReadStepActions(JsonElement el)
        {
            if (!el.TryGetProperty("stepActions", out var v) || v.ValueKind != JsonValueKind.Array) return null;
            var list = v.EnumerateArray().Where(x => x.ValueKind == JsonValueKind.Object)
                .Select(x => new StepAction(Text(x, "label"), Text(x, "type"))).Where(a => StepActionTypes.IsAllowed(a.Type) && a.Label.Length > 0).ToList();
            return list.Count > 0 ? list : null;
        }

        /// <summary>The service's auto_fixes list (newest last), at most 20 entries; anything unusable gives an empty list.</summary>
        public static IReadOnlyList<AutoFixEntry> ParseAutoFixes(string? json)
        {
            if (string.IsNullOrWhiteSpace(json)) return Array.Empty<AutoFixEntry>();
            try
            {
                using var doc = JsonDocument.Parse(json);
                if (doc.RootElement.ValueKind != JsonValueKind.Object || !doc.RootElement.TryGetProperty("auto_fixes", out var list) || list.ValueKind != JsonValueKind.Array)
                    return Array.Empty<AutoFixEntry>();
                var entries = new List<AutoFixEntry>();
                foreach (var el in list.EnumerateArray())
                {
                    if (el.ValueKind != JsonValueKind.Object || Text(el, "id") is not { Length: > 0 } id) continue;
                    entries.Add(new AutoFixEntry(Cut(Text(el, "at"), 40), SafeId(id), el.TryGetProperty("ok", out var ok) && ok.ValueKind == JsonValueKind.True,
                        Cut(Text(el, "message"), MaxFixMessage), ReadStrings(el, "done")?.Take(MaxDone).Select(d => Cut(d, MaxLine)).ToList() ?? new List<string>()));
                }
                return entries.Skip(Math.Max(0, entries.Count - MaxDone)).ToList();
            }
            catch (JsonException ex)
            {
                Debug.WriteLine("ServiceDiagnostics: auto_fixes unreadable: " + ex.Message);
                return Array.Empty<AutoFixEntry>();
            }
        }

        // ---- the service's own checks (GET /api/v1/health) ----

        private static DiagnosticCheck HealthFallback(bool ru, string reason) =>
            new("health", "warn", L(ru, "Проверки службы недоступны", "Service checks unavailable"), reason,
                L(ru, "Нажмите «Проверить снова» или перезапустите сервис. Проверки выше выполнены без помощи службы.", "Press Check again or restart the service. The checks above did not need the service."));

        /// <summary>The health answer as check rows; anything unusable gives the one warning row instead. Pure, so it is checked without a service.</summary>
        public static IReadOnlyList<DiagnosticCheck> ParseHealthResponse(string? json, bool ru)
        {
            if (string.IsNullOrWhiteSpace(json)) return new[] { HealthFallback(ru, L(ru, "Служба вернула пустой ответ.", "The service returned an empty answer.")) };
            try
            {
                using var doc = JsonDocument.Parse(json);
                if (doc.RootElement.ValueKind != JsonValueKind.Object || !doc.RootElement.TryGetProperty("checks", out var list) || list.ValueKind != JsonValueKind.Array)
                    return new[] { HealthFallback(ru, L(ru, "Неожиданный ответ службы.", "Unexpected answer of the service.")) };
                var rows = new List<DiagnosticCheck>();
                foreach (var el in list.EnumerateArray())
                {
                    if (el.ValueKind != JsonValueKind.Object || Text(el, "id") is not { Length: > 0 } id) continue;
                    string status = Text(el, "status");
                    string area = Text(el, "area");
                    rows.Add(new DiagnosticCheck(SafeId(id), status is "ok" or "warn" or "fail" ? status : "warn", Text(el, "title"), Text(el, "detail"), Text(el, "advice"),
                        Area: Array.IndexOf(HealthAreas, area) >= 0 ? area : "service", Fix: ReadFix(el),
                        Steps: ReadStrings(el, "steps"), StepActions: ReadStepActions(el)));
                }
                return rows.Count > 0 ? rows : new[] { HealthFallback(ru, L(ru, "Служба не вернула ни одной проверки.", "The service returned no checks.")) };
            }
            catch (JsonException ex)
            {
                return new[] { HealthFallback(ru, L(ru, "Ответ службы не разобран: ", "The service answer could not be read: ") + ex.Message) };
            }
        }

        private static string Text(JsonElement el, string name) =>
            el.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.String ? v.GetString() ?? "" : "";

        private static string Cut(string text, int max) => text.Length <= max ? text : text[..max];

        /// <summary>The row's fix, only when its id is a plain name and it has a label. The service cannot hand the page an address or a code the host would not open or copy.</summary>
        private static DiagnosticFix? ReadFix(JsonElement row)
        {
            if (!row.TryGetProperty("fix", out var f) || f.ValueKind != JsonValueKind.Object) return null;
            string id = Text(f, "id"), label = Text(f, "label"), confirm = Text(f, "confirm");
            if (!SafeIdPattern.IsMatch(id) || label.Length == 0) return null;
            bool client = f.TryGetProperty("client", out var c) && c.ValueKind == JsonValueKind.True;
            string? uri = client ? TwitchActivatePolicy.Resolve(Text(f, "uri")) : null;
            string code = client ? Text(f, "code") : "";
            bool auto = f.TryGetProperty("auto", out var a) && a.ValueKind == JsonValueKind.True;
            bool elevated = f.TryGetProperty("elevated", out var e) && e.ValueKind == JsonValueKind.True;
            return new DiagnosticFix(id, Cut(label, 200), confirm.Length > 0 ? Cut(confirm, 600) : null, client, uri, SafeCodePattern.IsMatch(code) ? code : null, auto, elevated);
        }

        // ---- fixes: the host relays the page's request to the service and tells the page how it went ----

        /// <summary>The service's answer to a fix as a FixResult. Pure: nothing usable (no body, not JSON, wrong shape, a failing status) is a failure with a text.</summary>
        public static FixResult ParseFixResponse(string id, int status, string? json, bool ru)
        {
            string safe = SafeId(id);
            FixResult Failed(string why) => new(safe, false, why);
            if (string.IsNullOrWhiteSpace(json)) return Failed(L(ru, $"Служба ответила HTTP {status} без текста.", $"The service answered HTTP {status} without a text."));
            try
            {
                using var doc = JsonDocument.Parse(json);
                var root = doc.RootElement;
                if (root.ValueKind != JsonValueKind.Object) return Failed(L(ru, "Неожиданный ответ службы.", "Unexpected answer of the service."));
                bool ok = status is >= 200 and < 300 && root.TryGetProperty("ok", out var o) && o.ValueKind == JsonValueKind.True;
                bool restart = ok && root.TryGetProperty("restart", out var r) && r.ValueKind == JsonValueKind.True;
                string message = Cut(Text(root, "message"), MaxFixMessage);
                if (message.Length == 0) message = ok ? L(ru, "Готово.", "Done.") : L(ru, $"Служба ответила HTTP {status}.", $"The service answered HTTP {status}.");
                return new FixResult(safe, ok, message, restart, ReadStrings(root, "done")?.Take(MaxDone).Select(d => Cut(d, MaxLine)).ToList(), ReadStrings(root, "steps")?.Take(MaxSteps).Select(d => Cut(d, MaxLine)).ToList());
            }
            catch (JsonException ex)
            {
                return Failed(L(ru, "Ответ службы не разобран: ", "The service answer could not be read: ") + ex.Message);
            }
        }

        /// <summary>Asks the service to run one of its fixes (POST /api/v1/health/fix with the token). Only a plain id is sent; every failure is a FixResult, never an exception.</summary>
        public static FixResult PostFix(int port, string? token, string id, bool ru)
        {
            string safe = SafeId(id);
            if (!SafeIdPattern.IsMatch(id)) return new FixResult(safe, false, L(ru, "Неизвестное исправление.", "Unknown fix."));
            try
            {
                using var client = LoopbackHttp.Create(TimeSpan.FromMilliseconds(FixTimeoutMs), HealthMaxBytes);
                if (!string.IsNullOrEmpty(token)) client.DefaultRequestHeaders.Add(LocalApiToken.HeaderName, token);
                using var body = new StringContent(JsonSerializer.Serialize(new { id }), Encoding.UTF8, "application/json");
                using var res = client.PostAsync($"http://127.0.0.1:{port}/api/v1/health/fix?lang={(ru ? "ru" : "en")}", body).GetAwaiter().GetResult();
                return ParseFixResponse(id, (int)res.StatusCode, res.Content.ReadAsStringAsync().GetAwaiter().GetResult(), ru);
            }
            catch (TaskCanceledException)
            {
                return new FixResult(safe, false, L(ru, $"Служба не ответила за {FixTimeoutMs / 1000} с.", $"The service did not answer within {FixTimeoutMs / 1000} s."));
            }
            catch (HttpRequestException ex)
            {
                return new FixResult(safe, false, L(ru, "Не удалось связаться со службой: ", "Could not reach the service: ") + ex.Message);
            }
            catch (Exception ex) when (ex is not OutOfMemoryException)
            {
                Debug.WriteLine("ServiceDiagnostics: fix request failed: " + ex);
                return new FixResult(safe, false, L(ru, "Исправление не выполнено: ", "The fix did not run: ") + ex.Message);
            }
        }

        /// <summary>The FIX_RESULT message for the page.</summary>
        public static string FixResultJson(FixResult result, string? token = null) =>
            JsonSerializer.Serialize(new
            {
                type = "FIX_RESULT", id = SafeId(result.Id), ok = result.Ok, message = Sanitize(result.Message, token), restart = result.Restart,
                done = CleanLines(result.Done, MaxDone, token) ?? Array.Empty<string>(), steps = CleanSteps(result.Steps, token) ?? Array.Empty<string>(),
            });

        /// <summary>Asks the running service for its checks (token header, 12 s). A service that cannot answer gives the one warning row.</summary>
        public static IReadOnlyList<DiagnosticCheck> FetchHealth(int port, string? token, bool ru) => FetchHealthFull(port, token, ru).Rows;

        private static HealthFetch OnlyRow(DiagnosticCheck row) => new(new[] { row }, Array.Empty<AutoFixEntry>());

        /// <summary>FetchHealth plus the service's auto_fixes.</summary>
        public static HealthFetch FetchHealthFull(int port, string? token, bool ru)
        {
            try
            {
                using var client = LoopbackHttp.Create(TimeSpan.FromMilliseconds(HealthTimeoutMs), HealthMaxBytes);
                if (!string.IsNullOrEmpty(token)) client.DefaultRequestHeaders.Add(LocalApiToken.HeaderName, token);
                using var res = client.GetAsync($"http://127.0.0.1:{port}/api/v1/health?lang={(ru ? "ru" : "en")}").GetAwaiter().GetResult();
                if (!res.IsSuccessStatusCode)
                    return OnlyRow(HealthFallback(ru, L(ru, $"Служба ответила HTTP {(int)res.StatusCode}.", $"The service answered HTTP {(int)res.StatusCode}.")));
                string body = res.Content.ReadAsStringAsync().GetAwaiter().GetResult();
                return new HealthFetch(ParseHealthResponse(body, ru), ParseAutoFixes(body));
            }
            catch (TaskCanceledException)
            {
                return OnlyRow(HealthFallback(ru, L(ru, $"Служба не ответила за {HealthTimeoutMs / 1000} с.", $"The service did not answer within {HealthTimeoutMs / 1000} s.")));
            }
            catch (HttpRequestException ex)
            {
                return OnlyRow(HealthFallback(ru, L(ru, "Не удалось связаться со службой: ", "Could not reach the service: ") + ex.Message));
            }
            catch (Exception ex) when (ex is not OutOfMemoryException)
            {
                // whatever else goes wrong here (a bad header value, a reset stream) must not lose the host checks already collected
                Debug.WriteLine("ServiceDiagnostics: health fetch failed: " + ex);
                return OnlyRow(HealthFallback(ru, L(ru, "Проверки службы не выполнены: ", "The service checks failed: ") + ex.Message));
            }
        }

        // ---- the run ----

        /// <summary>The service sends an ISO time; the page wants epoch seconds. Null when it does not parse.</summary>
        public static long? AtSeconds(string? iso) =>
            DateTimeOffset.TryParse(iso, System.Globalization.CultureInfo.InvariantCulture, System.Globalization.DateTimeStyles.AssumeUniversal, out var t) ? t.ToUnixTimeSeconds() : null;

        private static bool MaintenanceInstalled(string baseDir)
        {
            try { return MaintenanceClient.IsInstalled(baseDir); }
            catch (Exception ex) when (ex is not OutOfMemoryException)
            {
                Debug.WriteLine("ServiceDiagnostics: maintenance helper state unreadable: " + ex);
                return false;
            }
        }

        public static DiagnosticsResult Run(DiagnosticsInput input)
        {
            bool ru = input.Russian;
            var backend = ResolveBackend(input.BaseDir, input.CurrentDir);
            var checks = new List<DiagnosticCheck>
            {
                CheckProcess(input, backend),
                CheckPort(input, backend),
                CheckApi(input),
                CheckRestarts(input),
                CheckFolder(backend, ru),
                CheckPython(backend, ru),
                CheckExcludedPorts(input.Port, ru),
                WebViewDataReset.BuildRow(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), ru),
                HostRows.ProxyRow(input.Port, ru),
                HostRows.MaintenanceRow(MaintenanceInstalled(input.BaseDir), ru),
            };
            // the service's own read-only checks, only when it answers at all (a slow answer still counts)
            IReadOnlyList<AutoFixEntry> autoFixes = Array.Empty<AutoFixEntry>();
            if (checks.First(c => c.Id == "api").Status != "fail")
            {
                var health = FetchHealthFull(input.Port, input.Token, ru);
                checks.AddRange(health.Rows);
                autoFixes = health.AutoFixes;
            }
            return new DiagnosticsResult(checks, BuildReport(checks, input.AppVersion, input.Token), autoFixes);
        }

        private static DiagnosticCheck CheckProcess(DiagnosticsInput input, BackendLocation backend)
        {
            bool ru = input.Russian;
            string title = L(ru, "Процесс службы", "Service process");
            var p = input.Tracked;
            bool? exited = null;
            int exitCode = 0;
            int pid = 0;
            try
            {
                if (p != null)
                {
                    pid = p.Id;
                    exited = p.HasExited;
                    if (exited == true) exitCode = p.ExitCode;
                }
            }
            catch (Exception ex) when (ex is InvalidOperationException or System.ComponentModel.Win32Exception)
            {
                Debug.WriteLine("ServiceDiagnostics: tracked process unreadable: " + ex.Message);
                exited = null;
                p = null;
            }
            if (p != null && exited == false)
                return new("process", "ok", title, L(ru, $"Процесс службы запущен (PID {pid}).", $"The service process is running (PID {pid})."), "");

            string tail = ReadLogTail(Path.Combine(backend.ProjectRoot, "sentinel_stderr.log"));
            string logPart = tail.Length > 0 ? "\n" + L(ru, "Последние строки sentinel_stderr.log:", "Last lines of sentinel_stderr.log:") + "\n" + tail : "";
            if (p != null)
                return new("process", "fail", title,
                    L(ru, $"Процесс службы завершился (код выхода {exitCode}).", $"The service process exited (exit code {exitCode}).") + logPart,
                    L(ru, "Нажмите «Перезапустить сервис». Если это повторяется, отправьте отчёт разработчику.", "Press Restart service. If it keeps happening, send the report to the developer."),
                    Fix: RestartFix(ru));
            return new("process", "warn", title,
                L(ru, "В этом запуске приложение ещё не запускало службу.", "The app has not started the service in this run.") + logPart,
                L(ru, "Подождите несколько секунд или нажмите «Перезапустить сервис».", "Wait a few seconds or press Restart service."), Fix: RestartFix(ru));
        }

        private static DiagnosticCheck CheckPort(DiagnosticsInput input, BackendLocation backend)
        {
            bool ru = input.Russian;
            string title = L(ru, $"Порт {input.Port}", $"Port {input.Port}");
            bool listening;
            try
            {
                listening = IPGlobalProperties.GetIPGlobalProperties().GetActiveTcpListeners().Any(ep => ep.Port == input.Port);
            }
            catch (NetworkInformationException ex)
            {
                Debug.WriteLine("ServiceDiagnostics: listeners unreadable: " + ex.Message);
                return new("port", "warn", title, L(ru, "Не удалось узнать, кто слушает порт: ", "Could not read who listens on the port: ") + ex.Message, "",
                    Steps: new[] { L(ru, "Нажмите «Проверить снова» через несколько секунд.", "Press Check again in a few seconds."), L(ru, "Если не проходит, перезагрузите компьютер.", "If it persists, restart the PC.") });
            }
            if (!listening)
                return new("port", "warn", title, L(ru, "Порт свободен: никто его не слушает.", "The port is free: nobody listens on it."),
                    L(ru, "Служба не запущена. Нажмите «Перезапустить сервис».", "The service is not running. Press Restart service."), Fix: RestartFix(ru));

            var pids = FindListeners(input.Port);
            if (pids.Count == 0)
                return new("port", "warn", title, L(ru, "Порт занят, но владельца определить не удалось.", "The port is taken but the owner could not be found."),
                    L(ru, "Перезагрузите компьютер или завершите программу, занявшую порт.", "Restart the PC or close the program that holds the port."),
                    Steps: new[] { L(ru, "Откройте Диспетчер задач (Ctrl+Shift+Esc).", "Open Task Manager (Ctrl+Shift+Esc)."), L(ru, "Завершите лишние python.exe и копии Hell Harvest.", "End stray python.exe and Hell Harvest copies."), L(ru, "Если не помогло, перезагрузите компьютер.", "If that did not help, restart the PC.") });

            int pid = pids[0];
            int? trackedId = null;
            try { if (input.Tracked is { HasExited: false } t) trackedId = t.Id; }
            catch (InvalidOperationException ex) { Debug.WriteLine("ServiceDiagnostics: tracked pid unreadable: " + ex.Message); }

            string name = "?";
            string? path = null;
            try
            {
                using var proc = Process.GetProcessById(pid);
                name = proc.ProcessName;
                try { path = proc.MainModule?.FileName; }
                catch (Exception ex) when (ex is System.ComponentModel.Win32Exception or InvalidOperationException)
                { Debug.WriteLine($"ServiceDiagnostics: path of pid {pid} unreadable: {ex.Message}"); }
            }
            catch (ArgumentException ex) { Debug.WriteLine($"ServiceDiagnostics: pid {pid} is gone: {ex.Message}"); }

            if (name == "?")
                return new("port", "warn", title, L(ru, $"Порт слушает процесс PID {pid}, но он уже недоступен (мог только что завершиться).", $"The port is held by PID {pid}, which is no longer readable (it may have just exited)."),
                    L(ru, "Проверьте ещё раз через несколько секунд.", "Check again in a few seconds."),
                    Steps: new[] { L(ru, "Нажмите «Проверить снова» через несколько секунд.", "Press Check again in a few seconds.") });

            string who = $"{name}.exe, PID {pid}" + (path != null ? $", {path}" : "");
            if (trackedId == pid)
                return new("port", "ok", title, L(ru, $"Порт слушает служба этой копии ({who}).", $"The port is held by this copy's service ({who})."), "");

            if (name.StartsWith("python", StringComparison.OrdinalIgnoreCase))
            {
                bool inOurFolder = path != null && path.StartsWith(backend.ProjectRoot, StringComparison.OrdinalIgnoreCase);
                if (!inOurFolder)
                    return new("port", "fail", title,
                        L(ru, $"Порт занят службой другой копии: {who}.", $"The port is held by another copy's service: {who}."),
                        L(ru, "Закройте старую копию, затем нажмите «Перезапустить сервис».", "Close the old copy, then press Restart service."),
                        "close_other", pid, Fix: CloseOtherFix(ru, who));
                return new("port", "warn", title,
                    L(ru, $"Порт слушает python из этой папки, но не тот процесс, который запустило приложение: {who}.", $"The port is held by a python from this folder that this app did not start: {who}."),
                    L(ru, "Нажмите «Перезапустить сервис».", "Press Restart service."), "close_other", pid, Fix: CloseOtherFix(ru, who));
            }
            return new("port", "fail", title,
                L(ru, $"Порт занят чужой программой: {who}.", $"The port is held by a foreign program: {who}."),
                L(ru, $"Закройте программу «{name}» и нажмите «Перезапустить сервис».", $"Close \"{name}\" and press Restart service."),
                Steps: new[] { L(ru, $"Закройте программу «{name}» (PID {pid}) через Диспетчер задач.", $"Close \"{name}\" (PID {pid}) in Task Manager."), L(ru, "Нажмите «Проверить снова»: приложение само запустит службу.", "Press Check again: the app starts the service itself.") });
        }

        private static DiagnosticFix CloseOtherFix(bool ru, string who) =>
            new("close_other", L(ru, "Закрыть чужую службу", "Close the other service"),
                L(ru, $"Будет закрыт процесс другой копии Hell Harvest ({who}). Её работа остановится; эта копия сама запустит свою службу.", $"The other copy's service process ({who}) will be closed and its work stops; this copy then starts its own service."));

        private static DiagnosticCheck CheckApi(DiagnosticsInput input)
        {
            bool ru = input.Russian;
            string title = L(ru, "Ответ службы (/api/state)", "Service answer (/api/state)");
            var sw = Stopwatch.StartNew();
            try
            {
                using var client = LoopbackHttp.Create(TimeSpan.FromMilliseconds(ApiTimeoutMs));
                if (!string.IsNullOrEmpty(input.Token)) client.DefaultRequestHeaders.Add(LocalApiToken.HeaderName, input.Token);
                using var res = client.GetAsync($"http://127.0.0.1:{input.Port}/api/state").GetAwaiter().GetResult();
                long ms = sw.ElapsedMilliseconds;
                int code = (int)res.StatusCode;
                if (code == 401 || code == 403)
                    return new("api", "fail", title,
                        L(ru, $"На порту отвечает служба с другим ключом доступа (HTTP {code}, {ms} мс). Скорее всего это другая копия приложения.", $"A service with a different access key answers on the port (HTTP {code}, {ms} ms). Most likely another copy of the app.") + LastProbe(input),
                        L(ru, "Закройте другую копию Hell Harvest (в том числе из трея) и перезапустите сервис.", "Close the other copy of Hell Harvest (also from the tray) and restart the service."),
                        Fix: CloseOtherFix(ru, L(ru, $"порт {input.Port}", $"port {input.Port}")),
                        Steps: new[] { L(ru, "Закройте другую копию Hell Harvest, в том числе значок в трее.", "Close the other Hell Harvest copy, also its tray icon."), L(ru, "Нажмите «Проверить снова».", "Press Check again.") });
                if (!res.IsSuccessStatusCode)
                    return new("api", "fail", title, L(ru, $"Служба ответила ошибкой HTTP {code} за {ms} мс.", $"The service answered with HTTP {code} in {ms} ms.") + LastProbe(input),
                        L(ru, "Нажмите «Перезапустить сервис».", "Press Restart service."), Fix: RestartFix(ru, true));
                if (ms > SlowApiMs)
                    return new("api", "warn", title, L(ru, $"Служба отвечает медленно: {ms} мс.", $"The service is slow: {ms} ms."),
                        L(ru, "Подождите: на медленном ПК первый запуск идёт дольше. Если не проходит, перезапустите сервис.", "Wait: the first start is slower on a slow PC. If it persists, restart the service."), Fix: RestartFix(ru, true));
                return new("api", "ok", title, L(ru, $"Служба отвечает за {ms} мс.", $"The service answers in {ms} ms.") + LastProbe(input), "");
            }
            catch (TaskCanceledException)
            {
                return new("api", "fail", title, L(ru, $"Служба не ответила за {ApiTimeoutMs / 1000} с (таймаут).", $"The service did not answer within {ApiTimeoutMs / 1000} s (timeout).") + LastProbe(input),
                    L(ru, "Служба зависла или перегружена. Нажмите «Перезапустить сервис».", "The service is stuck or overloaded. Press Restart service."), Fix: RestartFix(ru, true));
            }
            catch (HttpRequestException ex)
            {
                bool refused = ex.InnerException is SocketException { SocketErrorCode: SocketError.ConnectionRefused };
                return new("api", "fail", title,
                    (refused ? L(ru, "Соединение отклонено: на порту никто не отвечает.", "Connection refused: nobody answers on the port.")
                            : L(ru, "Не удалось подключиться: ", "Could not connect: ") + ex.Message) + LastProbe(input),
                    L(ru, "Нажмите «Перезапустить сервис».", "Press Restart service."), Fix: RestartFix(ru));
            }
        }

        private static string[] RestartSteps(bool ru) => new[]
        {
            L(ru, "Откройте папку логов и посмотрите последние строки sentinel_stderr.log.", "Open the logs folder and read the last lines of sentinel_stderr.log."),
            L(ru, "Если там ошибка про порт, python или файлы, исправьте соответствующую строку выше.", "If it names a port, python or files, fix the matching row above."),
            L(ru, "Сохраните отчёт и отправьте его разработчику.", "Save the report and send it to the developer."),
        };

        private static DiagnosticCheck CheckRestarts(DiagnosticsInput input)
        {
            bool ru = input.Russian;
            string title = L(ru, "Перезапуски службы", "Service restarts");
            if (input.CrashBackoffUntil is { } until && until > DateTime.UtcNow)
                return new("restarts", "fail", title,
                    L(ru, $"Служба падает при запуске: приложение не перезапускает её до {until.ToLocalTime():HH:mm:ss}, чтобы не плодить коды входа Twitch.", $"The service crashes at start: the app pauses its restarts until {until.ToLocalTime():HH:mm:ss} so that it does not issue Twitch sign-in codes in a loop."),
                    L(ru, "Посмотрите последние строки журнала ошибок выше и откройте папку логов. После паузы приложение попробует ещё раз.", "See the last error-log lines above and open the logs folder. After the pause the app tries once more."),
                    Fix: RestartFix(ru), Steps: RestartSteps(ru), StepActions: Buttons(ru, StepActionTypes.OpenLogsFolder));
            var cutoff = DateTime.UtcNow.AddMinutes(-RestartWindowMinutes);
            int n = input.Starts.Count(t => t >= cutoff);
            if (n >= RestartLoopCount)
                return new("restarts", "fail", title,
                    L(ru, $"Служба запускалась {n} раз за последние {RestartWindowMinutes} минут: она перезапускается по кругу.", $"The service started {n} times in the last {RestartWindowMinutes} minutes: it restarts in a loop.") + LastProbe(input),
                    L(ru, "Посмотрите последние строки журнала ошибок выше и откройте папку логов.", "See the last error-log lines above and open the logs folder."),
                    Fix: RestartFix(ru), Steps: RestartSteps(ru), StepActions: Buttons(ru, StepActionTypes.OpenLogsFolder));
            return new("restarts", "ok", title, L(ru, $"Запусков за {RestartWindowMinutes} минут: {n}.", $"Starts in {RestartWindowMinutes} minutes: {n}.") + LastProbe(input), "");
        }

        private static DiagnosticCheck CheckFolder(BackendLocation backend, bool ru)
        {
            string title = L(ru, "Папка установки", "Install folder");
            string probe = Path.Combine(backend.ProjectRoot, ".hh_write_test_" + Guid.NewGuid().ToString("N") + ".tmp");
            try
            {
                File.WriteAllText(probe, "x");
                File.Delete(probe);
                return new("folder", "ok", title, L(ru, $"В папку можно писать: {backend.ProjectRoot}", $"The folder is writable: {backend.ProjectRoot}"), "");
            }
            catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
            {
                Debug.WriteLine("ServiceDiagnostics: install folder not writable: " + ex.Message);
                return new("folder", "fail", title,
                    L(ru, $"В папку нельзя писать: {backend.ProjectRoot} ({ex.Message})", $"The folder is not writable: {backend.ProjectRoot} ({ex.Message})"),
                    L(ru, @"Переустановите приложение в папку по умолчанию (%LOCALAPPDATA%\Programs\Hell Harvest) и не ставьте его в Program Files.", @"Reinstall into the default folder (%LOCALAPPDATA%\Programs\Hell Harvest) and do not install into Program Files."),
                    Steps: new[] { L(ru, "Запустите установщик Hell Harvest ещё раз.", "Run the Hell Harvest installer again."), L(ru, @"Установите приложение в папку по умолчанию (%LOCALAPPDATA%\Programs\Hell Harvest).", @"Install into the default folder (%LOCALAPPDATA%\Programs\Hell Harvest)."), L(ru, "Не ставьте приложение в Program Files.", "Do not install into Program Files.") },
                    StepActions: Buttons(ru, StepActionTypes.OpenAppFolder));
            }
        }

        /// <summary>The patch archive carries the app files, not the python runtime, so a missing runtime is a manual reinstall.</summary>
        private static string[] PythonSteps(bool ru) => new[]
        {
            L(ru, "Откройте Безопасность Windows и добавьте папку приложения в исключения антивируса.", "Open Windows Security and add the app folder to the antivirus exclusions."),
            L(ru, "Скачайте полную версию Hell Harvest со страницы релизов и переустановите.", "Download the full Hell Harvest version from the releases page and reinstall."),
            L(ru, "Данные в папке data сохранятся при переустановке в ту же папку.", "The data folder is kept when you reinstall into the same folder."),
        };

        private static DiagnosticFix RepairFix(bool ru) =>
            new("repair_install", L(ru, "Восстановить файлы приложения", "Repair app files"),
                L(ru, "Из релиза GitHub вашей версии будет скачан архив обновления, и файлы приложения перезапишутся. Папки data, журналы, config.json и *.jar не затрагиваются. Приложение перезапустится.", "The update archive of your version is downloaded from the GitHub release and the app files are overwritten. The data folders, logs, config.json and *.jar are not touched. The app restarts."));

        private static DiagnosticCheck CheckPython(BackendLocation backend, bool ru)
        {
            string title = L(ru, "Python службы", "Service python");
            if (backend.ScriptPath == null)
                return new("python", "fail", title, L(ru, "Не найден файл core\\sentinel_service.py.", "core\\sentinel_service.py was not found."),
                    L(ru, "Файлы приложения повреждены или удалены антивирусом: добавьте папку в исключения и переустановите.", "App files are damaged or removed by an antivirus: add the folder to exclusions and reinstall."),
                    Fix: RepairFix(ru),
                    Steps: new[] { L(ru, "Откройте Безопасность Windows и добавьте папку приложения в исключения.", "Open Windows Security and add the app folder to exclusions."), L(ru, "Нажмите «Проверить снова».", "Press Check again.") },
                    StepActions: Buttons(ru, StepActionTypes.OpenWindowsSecurity, StepActionTypes.OpenAppFolder));
            if (backend.PythonFound)
                return new("python", "ok", title, backend.PythonExe, "");
            string? onPath = FindOnPath("python.exe");
            if (onPath != null)
                return new("python", "warn", title, L(ru, $"Встроенного python нет, будет использован python из PATH: {onPath}", $"No bundled python; python from PATH will be used: {onPath}"),
                    L(ru, "Лучше переустановить приложение: встроенный python надёжнее.", "Better reinstall the app: the bundled python is more reliable."),
                    Steps: PythonSteps(ru), StepActions: Buttons(ru, StepActionTypes.OpenWindowsSecurity, StepActionTypes.OpenAppFolder));
            return new("python", "fail", title, L(ru, "python.exe не найден.", "python.exe was not found."),
                L(ru, "Возможно, его удалил антивирус: добавьте папку приложения в исключения антивируса и переустановите.", "An antivirus may have removed it: add the app folder to the antivirus exclusions and reinstall."),
                Steps: PythonSteps(ru), StepActions: Buttons(ru, StepActionTypes.OpenWindowsSecurity, StepActionTypes.OpenAppFolder));
        }

        private static DiagnosticCheck CheckExcludedPorts(int port, bool ru)
        {
            string title = L(ru, "Зарезервированные порты Windows", "Windows reserved ports");
            string output = RunTool("netsh", "int ipv4 show excludedportrange protocol=tcp", out string? error);
            if (error != null)
                return new("excluded", "warn", title, L(ru, "Не удалось прочитать список: ", "Could not read the list: ") + error, "",
                    Steps: new[] { L(ru, "Нажмите «Проверить снова».", "Press Check again.") });
            var hit = RangeContaining(ParseExcludedRanges(output), port);
            if (hit == null)
                return new("excluded", "ok", title, L(ru, $"Порт {port} не зарезервирован.", $"Port {port} is not reserved."), "");
            return new("excluded", "fail", title,
                L(ru, $"Порт {port} попал в зарезервированный Windows диапазон {hit.Value.Start}-{hit.Value.End}, служба не может его занять.", $"Port {port} is inside the Windows reserved range {hit.Value.Start}-{hit.Value.End}; the service cannot bind it."),
                L(ru, "Откройте командную строку от имени администратора и выполните по очереди: net stop winnat, затем net start winnat. После этого перезапустите сервис.", "Open a command prompt as administrator and run: net stop winnat, then net start winnat. Then restart the service."),
                Fix: new DiagnosticFix("winnat_restart", L(ru, "Перезапустить winnat", "Restart winnat"),
                    L(ru, "Будет перезапущена служба Windows winnat (net stop winnat, net start winnat). Сетевые подключения виртуальных машин и контейнеров на секунду прервутся.", "The Windows winnat service is restarted (net stop winnat, net start winnat). Network connections of virtual machines and containers drop for a second."), Elevated: true),
                Steps: new[] { L(ru, "Откройте командную строку от имени администратора.", "Open a command prompt as administrator."), "net stop winnat", "net start winnat", L(ru, "Нажмите «Проверить снова».", "Press Check again.") });
        }

        // ---- process helpers ----

        public static IReadOnlyList<int> FindListeners(int port)
        {
            string output = RunTool("netstat", "-ano -p tcp", out string? error);
            if (error != null) { Debug.WriteLine("ServiceDiagnostics: netstat failed: " + error); return Array.Empty<int>(); }
            return ParseListeningPids(output, port);
        }

        /// <summary>Kills a foreign python that holds the port. Refuses anything else, and never the tracked process of this copy.</summary>
        public static bool TryCloseOther(int port, int pid, int? trackedPid, out string error)
        {
            error = "";
            if (trackedPid == pid) { error = "that is this copy's own service"; return false; }
            if (!FindListeners(port).Contains(pid)) { error = "that process does not listen on the port"; return false; }
            try
            {
                using var proc = Process.GetProcessById(pid);
                if (!proc.ProcessName.StartsWith("python", StringComparison.OrdinalIgnoreCase)) { error = "that process is not python"; return false; }
                proc.Kill(entireProcessTree: true);
                proc.WaitForExit(2000);
                return true;
            }
            catch (Exception ex) when (ex is ArgumentException or InvalidOperationException or System.ComponentModel.Win32Exception)
            {
                Debug.WriteLine($"ServiceDiagnostics: close pid {pid} failed: {ex.Message}");
                error = ex.Message;
                return false;
            }
        }

        private static string ReadLogTail(string file)
        {
            try
            {
                if (!File.Exists(file)) return "";
                using var fs = new FileStream(file, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete);
                long take = Math.Min(fs.Length, 16 * 1024);
                fs.Seek(-take, SeekOrigin.End);
                var buf = new byte[take];
                int read = fs.Read(buf, 0, buf.Length);
                return Sanitize(TailLines(Encoding.UTF8.GetString(buf, 0, read), LogTailLines));
            }
            catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
            {
                Debug.WriteLine("ServiceDiagnostics: log unreadable: " + ex.Message);
                return "";
            }
        }

        private static string? FindOnPath(string exe)
        {
            foreach (string dir in (Environment.GetEnvironmentVariable("PATH") ?? "").Split(';', StringSplitOptions.RemoveEmptyEntries))
            {
                try
                {
                    string candidate = Path.Combine(dir.Trim().Trim('"'), exe);
                    if (File.Exists(candidate)) return candidate;
                }
                catch (ArgumentException ex) { Debug.WriteLine("ServiceDiagnostics: bad PATH entry: " + ex.Message); }
            }
            return null;
        }

        private static string RunTool(string file, string args, out string? error)
        {
            error = null;
            try
            {
                var psi = new ProcessStartInfo { FileName = file, Arguments = args, CreateNoWindow = true, UseShellExecute = false, RedirectStandardOutput = true };
                using var proc = Process.Start(psi);
                if (proc == null) { error = file + " did not start"; return ""; }
                // Read asynchronously: a blocking ReadToEnd would outlive the timeout if the tool hangs
                var output = proc.StandardOutput.ReadToEndAsync();
                if (!output.Wait(5000) || !proc.WaitForExit(5000))
                {
                    try { proc.Kill(); } catch (InvalidOperationException ex) { Debug.WriteLine($"ServiceDiagnostics: {file} already exited: {ex.Message}"); }
                    error = file + " timed out";
                    return "";
                }
                return output.Result;
            }
            catch (Exception ex) when (ex is System.ComponentModel.Win32Exception or InvalidOperationException or IOException)
            {
                Debug.WriteLine($"ServiceDiagnostics: {file} failed: {ex.Message}");
                error = ex.Message;
                return "";
            }
        }
    }
}
