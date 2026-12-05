using System.Net;
using System.Net.Http;
using System.Net.Sockets;
using System.Threading;
using System.Threading.Tasks;

namespace TwitchDropsSentinel
{
    /// <summary>
    /// Liveness probe of the local service: the light /api/ping, and /api/state only when an older service answers 404
    /// (host and service can be updated apart). Every await is ConfigureAwait(false): the startup check blocks the
    /// UI thread on this task, and a continuation posted back to that thread would never run (v4.4.0 froze there).
    /// </summary>
    public static class ServiceProbe
    {
        public static async Task<HttpResponseMessage> ProbeAsync(HttpClient http, string baseUrl, CancellationToken ct)
        {
            var res = await http.GetAsync(baseUrl + "/api/ping", ct).ConfigureAwait(false);
            if (res.StatusCode != HttpStatusCode.NotFound) return res;
            res.Dispose();
            return await http.GetAsync(baseUrl + "/api/state", ct).ConfigureAwait(false);
        }

        /// <summary>Why a probe counts as failed, for desktop_errors.log and the diagnostics rows.</summary>
        public static string DescribeStatus(HttpStatusCode status) => $"HTTP {(int)status} {status}";

        public static string Describe(Exception ex) => ex switch
        {
            OperationCanceledException => "timeout: no answer within the probe limit",
            HttpRequestException { InnerException: SocketException se } => $"connection failed ({se.SocketErrorCode}): {se.Message}",
            _ => $"{ex.GetType().Name}: {ex.Message}",
        };
    }

    /// <summary>
    /// Decides what the watchdog writes to the log: one line at the first failed probe of a streak, one when the streak ends (with its length).
    /// The last failure reason is kept for the diagnostics rows even after the service answers again.
    /// </summary>
    public sealed class ProbeFailureStreak
    {
        private readonly object _gate = new();
        private int _count;
        private string? _lastReason;
        private DateTime _lastAt;

        /// <summary>The line to log for this probe, or null when nothing is to be logged.</summary>
        public string? Record(bool ok, string? reason, DateTime? at = null)
        {
            lock (_gate)
            {
                if (!ok)
                {
                    _count++;
                    _lastReason = string.IsNullOrWhiteSpace(reason) ? "unknown reason" : reason;
                    _lastAt = at ?? DateTime.Now;
                    return _count == 1 ? "service probe failed: " + _lastReason : null;
                }
                if (_count == 0) return null;
                int n = _count;
                _count = 0;
                return $"service probe recovered after {n} failed check{(n == 1 ? "" : "s")} (last reason: {_lastReason})";
            }
        }

        /// <summary>"HH:mm:ss reason" of the latest failure, or null when there was none in this run.</summary>
        public string? LastFailure
        {
            get { lock (_gate) return _lastReason == null ? null : $"{_lastAt:HH:mm:ss} {_lastReason}"; }
        }
    }
}
