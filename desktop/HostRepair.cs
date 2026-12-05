using System.Diagnostics;
using System.IO.Compression;
using System.Net;
using System.Runtime.InteropServices;
using System.Text.RegularExpressions;

namespace TwitchDropsSentinel
{
    /// <summary>HttpClient for the local service: never through the system proxy (a VPN in "system proxy" mode swallows 127.0.0.1 requests).</summary>
    public static class LoopbackHttp
    {
        public static HttpClient Create(TimeSpan timeout, long maxResponseBytes = 0)
        {
            var client = new HttpClient(new SocketsHttpHandler { UseProxy = false }, disposeHandler: true) { Timeout = timeout };
            if (maxResponseBytes > 0) client.MaxResponseContentBufferSize = maxResponseBytes;
            return client;
        }
    }

    /// <summary>The fixed list of buttons a row's steps may show. The page sends only the type; the host maps it to a command here.</summary>
    public static class StepActionTypes
    {
        public const string OpenProxySettings = "open_proxy_settings";
        public const string OpenLogsFolder = "open_logs_folder";
        public const string OpenDiskCleanup = "open_disk_cleanup";
        public const string OpenAppFolder = "open_app_folder";
        public const string OpenWindowsSecurity = "open_windows_security";

        public static readonly string[] Allowed = { OpenProxySettings, OpenLogsFolder, OpenDiskCleanup, OpenAppFolder, OpenWindowsSecurity };

        public static bool IsAllowed(string? type) => type != null && Array.IndexOf(Allowed, type) >= 0;

        /// <summary>The program and argument to start (ShellExecute), or null for a type that is not on the list.</summary>
        public static (string File, string Args)? Resolve(string? type, string logsDir, string appDir) => type switch
        {
            OpenProxySettings => ("ms-settings:network-proxy", ""),
            OpenLogsFolder => ("explorer.exe", "\"" + logsDir.TrimEnd('\\', '/') + "\""),
            OpenDiskCleanup => ("cleanmgr.exe", ""),
            OpenAppFolder => ("explorer.exe", "\"" + appDir.TrimEnd('\\', '/') + "\""),
            OpenWindowsSecurity => ("windowsdefender:", ""),
            _ => null,
        };
    }

    /// <summary>The two host rows that are not about the service itself.</summary>
    public static class HostRows
    {
        public const string BypassEntries = "127.0.0.1;localhost";

        private static string L(bool ru, string r, string e) => ru ? r : e;

        /// <summary>Whether the system proxy lets a request to the local service go direct.</summary>
        public static bool IsLoopbackBypassed(int port)
        {
            try
            {
                using (var key = Microsoft.Win32.Registry.CurrentUser.OpenSubKey(@"Software\Microsoft\Windows\CurrentVersion\Internet Settings"))
                {
                    bool? fromRegistry = ProxyOverride.LoopbackBypassed(key?.GetValue("ProxyEnable") is int on ? on : 0,
                        key?.GetValue("ProxyOverride") as string, key?.GetValue("AutoConfigURL") as string);
                    if (fromRegistry is bool known) return known;
                }
                return WebRequest.GetSystemWebProxy().IsBypassed(new Uri($"http://127.0.0.1:{port}"));
            }
            catch (Exception ex) when (ex is UriFormatException or InvalidOperationException or System.ComponentModel.Win32Exception or System.Security.SecurityException or IOException)
            {
                Debug.WriteLine("HostRows: system proxy unreadable: " + ex.Message);
                return true;
            }
        }

        public static DiagnosticCheck ProxyRow(int port, bool ru) => ProxyRow(IsLoopbackBypassed(port), ru);

        public static DiagnosticCheck ProxyRow(bool bypassed, bool ru)
        {
            string title = L(ru, "Системный прокси и локальные запросы", "System proxy and local requests");
            if (bypassed)
                return new("proxy_loopback", "ok", title, L(ru, "Локальные адреса (127.0.0.1) идут мимо системного прокси.", "Local addresses (127.0.0.1) go around the system proxy."), "", Area: "network");
            return new("proxy_loopback", "warn", title,
                L(ru, "Системный прокси (обычно VPN) перехватывает локальные запросы. Hell Harvest обходит его сам, но другие программы могут ломаться.", "The system proxy (usually a VPN) intercepts local requests. Hell Harvest bypasses it, but other apps may break."),
                L(ru, "Добавьте 127.0.0.1 и localhost в исключения прокси.", "Add 127.0.0.1 and localhost to the proxy exceptions."), Area: "network",
                Fix: new DiagnosticFix("proxy_loopback_bypass", L(ru, "Исключить локальные адреса из прокси", "Exclude local addresses from the proxy"),
                    L(ru, "В настройках прокси Windows текущего пользователя (ProxyOverride) будут добавлены 127.0.0.1;localhost, остальные исключения сохранятся. Запись <-loopback>, если она есть, будет убрана. Windows получит уведомление об изменении.",
                          "127.0.0.1;localhost are added to the current user's Windows proxy exceptions (ProxyOverride); the existing exceptions are kept. A <-loopback> entry, if present, is removed. Windows is notified of the change.")),
                Steps: new[]
                {
                    L(ru, "Если прокси включает VPN, откройте его настройки и выключите режим «системный прокси» или включите режим TUN.", "If a VPN sets the proxy, open its settings and turn off the \"system proxy\" mode or use TUN mode."),
                    L(ru, "Либо откройте настройки прокси Windows и добавьте 127.0.0.1;localhost в список исключений.", "Or open the Windows proxy settings and add 127.0.0.1;localhost to the exceptions list."),
                    L(ru, "Нажмите «Проверить снова».", "Press Check again."),
                },
                StepActions: new[] { new StepAction(L(ru, "Открыть настройки прокси", "Open proxy settings"), StepActionTypes.OpenProxySettings) });
        }

        public static DiagnosticCheck MaintenanceRow(bool installed, bool ru) =>
            new("maintenance_helper", "ok", L(ru, "Помощник для системных исправлений", "System repair helper"),
                installed ? L(ru, "Установлен: исправления, требующие прав администратора, выполняются без запроса.", "Installed: fixes that need administrator rights run without a prompt.")
                          : L(ru, "Не установлен: такие исправления попросят разрешение Windows (UAC) каждый раз.", "Not installed: such fixes ask for Windows permission (UAC) each time."),
                "", Area: "system");
    }

    /// <summary>ProxyOverride (the WinINet exceptions list) merging.</summary>
    public static class ProxyOverride
    {
        /// <summary>Existing entries kept in order, "&lt;-loopback&gt;" dropped (it forces local traffic through the proxy), 127.0.0.1 and localhost appended when missing.</summary>
        public static string Merge(string? existing)
        {
            var entries = (existing ?? "").Split(';', StringSplitOptions.RemoveEmptyEntries).Select(e => e.Trim()).Where(e => e.Length > 0)
                .Where(e => !e.Equals("<-loopback>", StringComparison.OrdinalIgnoreCase)).ToList();
            foreach (string needed in HostRows.BypassEntries.Split(';'))
            {
                if (!entries.Contains(needed, StringComparer.OrdinalIgnoreCase)) entries.Add(needed);
            }
            return string.Join(";", entries);
        }

        /// <summary>Whether 127.0.0.1 goes direct, judged from the WinINet values (.NET IsBypassed ignores ProxyOverride).
        /// Null when only a PAC script decides, which the registry cannot answer.</summary>
        public static bool? LoopbackBypassed(int proxyEnable, string? proxyOverride, string? autoConfigUrl)
        {
            var entries = (proxyOverride ?? "").Split(';', StringSplitOptions.RemoveEmptyEntries).Select(e => e.Trim()).ToList();
            if (entries.Contains("<-loopback>", StringComparer.OrdinalIgnoreCase)) return false;
            if (entries.Any(e => e is "*" or "127.*" or "127.0.*" or "127.0.0.*" or "127.0.0.1")) return true;
            if (proxyEnable == 1) return false;
            return string.IsNullOrWhiteSpace(autoConfigUrl) ? true : null;
        }
    }

    /// <summary>Locked: files that could not be replaced (in use). ServiceReplaced: the service files (core/) are in place.</summary>
    public sealed record PatchResult(int Written, int Skipped, IReadOnlyList<string> Errors, IReadOnlyList<string>? Locked = null, bool ServiceReplaced = false);

    /// <summary>Extracting the patch archive over the app folder: protected paths are skipped, every entry must land inside the folder.</summary>
    public static class PatchZip
    {
        private static readonly Regex VersionPattern = new(@"\A\d{1,3}\.\d{1,3}\.\d{1,3}\z", RegexOptions.Compiled);

        /// <summary>The GitHub release asset of exactly this version, or null when the version is not plain x.y.z.</summary>
        public static string? UrlFor(string? version) =>
            version != null && VersionPattern.IsMatch(version)
                ? $"https://github.com/MortuisVMain/Hell-Harvest/releases/download/v{version}/Hell_Harvest_Patch_v{version}.zip" : null;

        /// <summary>User data and logs the repair never overwrites: data/, giveaways_engine/data/, *.log, *.jar, config.json.</summary>
        public static bool IsProtected(string entryName)
        {
            string n = entryName.Replace('\\', '/').TrimStart('/').ToLowerInvariant();
            if (n.StartsWith("data/") || n.StartsWith("giveaways_engine/data/")) return true;
            string file = n[(n.LastIndexOf('/') + 1)..];
            return file.EndsWith(".log") || file.EndsWith(".jar") || file == "config.json";
        }

        /// <summary>The full target path of an entry inside appDir, or null for a rooted path, a ".." part, or anything that resolves outside the folder.</summary>
        public static string? ResolveTarget(string appDir, string entryName)
        {
            if (string.IsNullOrWhiteSpace(entryName) || entryName.Any(char.IsControl)) return null;
            string rel = entryName.Replace('\\', '/');
            if (rel.StartsWith("/") || Path.IsPathRooted(rel) || rel.Contains(':') || rel.Split('/').Any(part => part == "..")) return null;
            string root = Path.GetFullPath(appDir).TrimEnd('\\', '/') + Path.DirectorySeparatorChar;
            string full = Path.GetFullPath(Path.Combine(root, rel));
            return full.StartsWith(root, StringComparison.OrdinalIgnoreCase) ? full : null;
        }

        /// <summary>Extracts into a temp folder first, then copies over appDir: a full disk or a bad entry stops before the app folder is touched,
        /// and a file that is locked is collected in Locked instead of failing midway.</summary>
        public static PatchResult Extract(string zipPath, string appDir)
        {
            int skipped = 0;
            var errors = new List<string>();
            var staged = new List<(string Rel, string Staged, string Target)>();
            string stage = Path.Combine(Path.GetTempPath(), "hh_stage_" + Guid.NewGuid().ToString("N"));
            try
            {
                using (var zip = ZipFile.OpenRead(zipPath))
                {
                    foreach (var entry in zip.Entries)
                    {
                        if (entry.FullName.EndsWith("/") || entry.FullName.EndsWith("\\")) continue;
                        string? target = ResolveTarget(appDir, entry.FullName);
                        string? stagedPath = ResolveTarget(stage, entry.FullName);
                        if (target == null || stagedPath == null) { errors.Add("refused unsafe path: " + entry.FullName); continue; }
                        if (IsProtected(entry.FullName)) { skipped++; continue; }
                        try
                        {
                            Directory.CreateDirectory(Path.GetDirectoryName(stagedPath)!);
                            entry.ExtractToFile(stagedPath, overwrite: true);
                            staged.Add((entry.FullName.Replace('\\', '/').TrimStart('/'), stagedPath, target));
                        }
                        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
                        {
                            errors.Add(entry.FullName + ": " + ex.Message);
                            return new PatchResult(0, skipped, errors, Array.Empty<string>()); // nothing is copied from a broken stage
                        }
                    }
                }
                int written = 0;
                bool serviceFiles = false, serviceLocked = false;
                var locked = new List<string>();
                foreach (var f in staged)
                {
                    bool isService = f.Rel.StartsWith("core/", StringComparison.OrdinalIgnoreCase);
                    serviceFiles |= isService;
                    try
                    {
                        Directory.CreateDirectory(Path.GetDirectoryName(f.Target)!);
                        File.Copy(f.Staged, f.Target, overwrite: true);
                        written++;
                    }
                    catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
                    {
                        locked.Add(f.Rel);
                        serviceLocked |= isService;
                        Debug.WriteLine("PatchZip: not replaced " + f.Rel + ": " + ex.Message);
                    }
                }
                return new PatchResult(written, skipped, errors, locked, written > 0 && !serviceLocked && (serviceFiles || locked.Count == 0));
            }
            finally
            {
                try { if (Directory.Exists(stage)) Directory.Delete(stage, true); }
                catch (Exception ex) when (ex is IOException or UnauthorizedAccessException) { Debug.WriteLine("PatchZip: stage folder not deleted: " + ex.Message); }
            }
        }
    }

    /// <summary>Host fixes that need no WinForms: the proxy bypass and the repair of the app files.</summary>
    public static class HostFixes
    {
        private const string InternetKey = @"Software\Microsoft\Windows\CurrentVersion\Internet Settings";

        [DllImport("wininet.dll", SetLastError = true)]
        private static extern bool InternetSetOption(IntPtr hInternet, int option, IntPtr buffer, int length);

        private const long MaxDownloadBytes = 300L * 1024 * 1024;

        private static string L(bool ru, string r, string e) => ru ? r : e;

        public static FixResult ApplyProxyBypass(bool ru)
        {
            const string id = "proxy_loopback_bypass";
            try
            {
                using var key = Microsoft.Win32.Registry.CurrentUser.CreateSubKey(InternetKey, writable: true);
                string merged = ProxyOverride.Merge(key.GetValue("ProxyOverride") as string);
                key.SetValue("ProxyOverride", merged, Microsoft.Win32.RegistryValueKind.String);
                bool notified = InternetSetOption(IntPtr.Zero, 39, IntPtr.Zero, 0) & InternetSetOption(IntPtr.Zero, 37, IntPtr.Zero, 0);
                return new FixResult(id, true, L(ru, "Локальные адреса исключены из системного прокси.", "Local addresses are excluded from the system proxy."),
                    Done: new[] { L(ru, "В ProxyOverride добавлены 127.0.0.1 и localhost.", "127.0.0.1 and localhost were added to ProxyOverride.") + (notified ? "" : L(ru, " Windows не удалось уведомить: изменение подхватят новые программы.", " Windows could not be notified: new programs pick it up.")) });
            }
            catch (Exception ex) when (ex is UnauthorizedAccessException or System.Security.SecurityException or IOException)
            {
                Debug.WriteLine("HostFixes: proxy bypass failed: " + ex);
                return new FixResult(id, false, L(ru, "Не удалось изменить настройки прокси: ", "Could not change the proxy settings: ") + ex.Message,
                    Steps: new[] { L(ru, "Откройте настройки прокси Windows и добавьте 127.0.0.1;localhost в исключения.", "Open the Windows proxy settings and add 127.0.0.1;localhost to the exceptions.") });
            }
        }

        /// <summary>Downloads the patch archive of the running version and extracts it over appDir (protected paths skipped). restart=true on success.</summary>
        public static FixResult RepairInstall(string appDir, string? version, bool ru)
        {
            const string id = "repair_install";
            string? url = PatchZip.UrlFor(version);
            var manual = new[]
            {
                L(ru, "Скачайте Hell Harvest со страницы релизов на GitHub и распакуйте поверх папки приложения.", "Download Hell Harvest from the GitHub releases page and unpack it over the app folder."),
                L(ru, "Добавьте папку приложения в исключения антивируса.", "Add the app folder to the antivirus exclusions."),
            };
            if (url == null) return new FixResult(id, false, L(ru, "Не удалось определить версию приложения.", "The app version could not be determined."), Steps: manual);
            string temp = Path.Combine(Path.GetTempPath(), "hh_repair_" + Guid.NewGuid().ToString("N") + ".zip");
            try
            {
                using (var http = new HttpClient { Timeout = TimeSpan.FromMinutes(10) })
                {
                    http.DefaultRequestHeaders.UserAgent.ParseAdd("HellHarvest-repair");
                    using var res = http.GetAsync(url, HttpCompletionOption.ResponseHeadersRead).GetAwaiter().GetResult();
                    if (!res.IsSuccessStatusCode)
                        return new FixResult(id, false, L(ru, $"Архив обновления не скачан: HTTP {(int)res.StatusCode}.", $"The update archive was not downloaded: HTTP {(int)res.StatusCode}."), Steps: manual);
                    if (res.Content.Headers.ContentLength > MaxDownloadBytes)
                        return new FixResult(id, false, L(ru, "Архив обновления слишком большой.", "The update archive is too large."), Steps: manual);
                    using var src = res.Content.ReadAsStreamAsync().GetAwaiter().GetResult();
                    using var dst = File.Create(temp);
                    var buf = new byte[81920];
                    long total = 0;
                    int n;
                    while ((n = src.Read(buf, 0, buf.Length)) > 0)
                    {
                        total += n;
                        if (total > MaxDownloadBytes) throw new InvalidDataException("the archive is larger than " + MaxDownloadBytes / (1024 * 1024) + " MB");
                        dst.Write(buf, 0, n);
                    }
                }
                PatchResult result = PatchZip.Extract(temp, appDir);
                var done = new List<string> { L(ru, $"Восстановлено файлов: {result.Written}.", $"Files restored: {result.Written}.") };
                var locked = result.Locked ?? Array.Empty<string>();
                if (result.Errors.Count > 0)
                    return new FixResult(id, false, L(ru, $"Часть файлов не удалось записать ({result.Errors.Count}): ", $"Some files could not be written ({result.Errors.Count}): ") + result.Errors[0], Done: done, Steps: manual);
                if (locked.Count > 0)
                {
                    string list = string.Join(", ", locked.Take(5)) + (locked.Count > 5 ? ", ..." : "");
                    var steps = new List<string> { L(ru, $"Не заменены (заняты): {list}. Закройте приложение полностью и запустите восстановление снова.", $"Not replaced (in use): {list}. Close the app completely and run the repair again.") };
                    if (!result.ServiceReplaced)
                        return new FixResult(id, false, L(ru, $"Файлы службы не заменены: заняты {locked.Count} файл(ов).", $"The service files were not replaced: {locked.Count} file(s) in use."), Done: done, Steps: steps);
                    return new FixResult(id, true, L(ru, $"Файлы службы восстановлены, но {locked.Count} файл(ов) заняты. Приложение перезапустится.", $"The service files were repaired, but {locked.Count} file(s) are in use. The app restarts."), Restart: true, Done: done, Steps: steps);
                }
                return new FixResult(id, true, L(ru, "Файлы приложения восстановлены. Приложение перезапустится.", "The app files were repaired. The app restarts."), Restart: true, Done: done);
            }
            catch (Exception ex) when (ex is HttpRequestException or TaskCanceledException or IOException or UnauthorizedAccessException or InvalidDataException)
            {
                Debug.WriteLine("HostFixes: repair failed: " + ex);
                return new FixResult(id, false, L(ru, "Восстановление не удалось: ", "The repair failed: ") + ex.Message, Steps: manual);
            }
            finally
            {
                try { File.Delete(temp); }
                catch (Exception ex) when (ex is IOException or UnauthorizedAccessException) { Debug.WriteLine("HostFixes: temp archive not deleted: " + ex.Message); }
            }
        }
    }
}
