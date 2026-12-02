# 090 — WebView2 in the tray never suspended: the controller stayed visible

**Symptom.** Hidden in the tray, the WebView2 renderer kept using CPU (measured 16–38 % of a core in some hide cycles) and ~370–520 MB. A `--minimized` autostart also loaded the whole UI that nobody looked at.

**Cause.** `HideToTray` called `Form.Hide()` and then `CoreWebView2.TrySuspendAsync()`. The WinForms `WebView2` control did not pass the hidden form on to its controller: `CoreWebView2Controller.IsVisible` stayed `true` (logged: `isVisible=True formVisible=False`). `TrySuspendAsync` refuses a visible WebView with COM `0x8007139F` (ERROR_INVALID_STATE). The .NET wrapper turns that into the misleading `InvalidOperationException: CoreWebView2 members cannot be accessed after the WebView2 control is disposed.` The call was `_ = ...TrySuspendAsync()` inside `catch { }`, so the failure was invisible from v3.x to v4.4.7. Setting `_webView.Visible = false` after the form is hidden does not help either: the control's effective visibility does not change, so the controller is not told.

**Fix.**
- Before suspending, set the controller invisible directly (`SetControllerVisible(false)`, controller read from the control's private `_coreWebView2Controller` field, which `NotifyWebViewPositionChanged` already uses). `RestoreFromTray` sets it back to `true`.
- Await `TrySuspendAsync` and log `false` or exceptions to `desktop_errors.log`.
- A `--minimized` start no longer creates WebView2 at all: `SetVisibleCore` swallows the first show, and `EnsureWebViewAsync()` runs on the first restore.
- While `document.hidden`, the page keeps only the newest WebSocket push and does not poll or tick.

**Measured (test build, 2026-12-02).**
- `--minimized` start: 0 WebView2 processes; host plus service ~136 MB.
- After 3 hide/restore cycles: 0 errors; hidden 0–0.5 % CPU; after a minute in the tray WebView2 trims to ~29 MB.
- After a restore the page reconnects to the service.

**Lesson.** Never discard a `TrySuspendAsync` task. And read `0x8007139F` behind a "disposed" message as "still visible".
