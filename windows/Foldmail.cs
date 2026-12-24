// Native WinForms host. No HTTP service or shell is exposed to the web page.
using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Net.NetworkInformation;
using System.Reflection;
using System.Text.RegularExpressions;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Win32;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

[assembly: AssemblyTitle("Foldmail")]
[assembly: AssemblyProduct("Foldmail")]
[assembly: AssemblyVersion("0.3.6.0")]

internal sealed class Foldmail : Form
{
    const string Home = "https://foldmail.invalid/index.html";
    const string Download = "https://developer.microsoft.com/microsoft-edge/webview2/#download";
    readonly string root = AppDomain.CurrentDomain.BaseDirectory;
    WebView2 browser;
    NotifyIcon mailIcon;
    readonly SemaphoreSlim writes = new SemaphoreSlim(1);
    Process mail;
    Process installerHelper;
    StreamWriter input;
    bool loaded, checking, closing, failed, mailStarted, webRetryPending;
    bool inboxChanged, inboxRequested;
    int webAttempts;

    [DllImport("user32.dll")] static extern bool SetForegroundWindow(IntPtr handle);
    [DllImport("user32.dll")] static extern bool ShowWindow(IntPtr handle, int command);
    [DllImport("user32.dll")] static extern bool IsIconic(IntPtr handle);
    [DllImport("user32.dll")] static extern bool SetProcessDpiAwarenessContext(IntPtr context);

    [STAThread]
    static void Main(string[] args)
    {
        int ownerPid;
        if (args.Length == 3 && args[0] == "--install" && Int32.TryParse(args[1], out ownerPid))
        {
            RunInstaller(ownerPid, args[2]);
            return;
        }
        bool owner;
        using (var instance = new Mutex(true, @"Local\Foldmail.Desktop", out owner))
        {
            if (!owner)
            {
                foreach (var other in Process.GetProcessesByName("Foldmail"))
                {
                    if (other.Id == Process.GetCurrentProcess().Id || other.MainWindowHandle == IntPtr.Zero) continue;
                    if (IsIconic(other.MainWindowHandle)) ShowWindow(other.MainWindowHandle, 9);
                    SetForegroundWindow(other.MainWindowHandle);
                    break;
                }
                return;
            }
            SetProcessDpiAwarenessContext(new IntPtr(-4));
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            using (var window = new Foldmail()) Application.Run(window);
        }
    }

    // Wait for the old Foldmail process to release its files and mutex, then start the verified installer.
    static void RunInstaller(int ownerPid, string encoded)
    {
        string path;
        try { path = Encoding.UTF8.GetString(Convert.FromBase64String(encoded)); }
        catch { return; }
        if (!Path.IsPathRooted(path) || !File.Exists(path)) return;
        // The parent kills this helper if the user cancels closing, so wait until it exits.
        while (true)
        {
            try
            {
                using (var process = Process.GetProcessById(ownerPid))
                {
                    if (process.HasExited) break;
                }
            }
            catch (ArgumentException) { break; }
            catch (InvalidOperationException) { break; }
            Thread.Sleep(100);
        }
        Thread.Sleep(150);
        try { Process.Start(new ProcessStartInfo(path) { UseShellExecute = true }); }
        catch (Exception)
        {
            MessageBox.Show("无法打开系统安装器。请前往下载目录手动运行安装包。", "Foldmail",
                MessageBoxButtons.OK, MessageBoxIcon.Error);
        }
    }

    Foldmail()
    {
        Text = "Foldmail";
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        StartPosition = FormStartPosition.CenterScreen;
        var available = Screen.PrimaryScreen.WorkingArea;
        Size = new Size(Math.Min(1360, available.Width - 32), Math.Min(860, available.Height - 40));
        MinimumSize = new Size(640, 480);
        BackColor = Color.FromArgb(247, 249, 252);
        Shown += Start;
        FormClosing += CheckDraft;
        FormClosed += Stop;
    }

    async void Start(object sender, EventArgs args)
    {
        webAttempts = 1;
        try { await OpenWebView(); }
        catch (WebView2RuntimeNotFoundException) { AskInstallRuntime(); }
    }

    static string FailureText(Exception ex)
    {
        return "启动失败。请检查 WebView2 运行时和安装目录。\n" + ex.GetType().Name + " (" + ex.HResult.ToString("X8") + ")";
    }

    void AskInstallRuntime()
    {
        if (MessageBox.Show("Foldmail 需要 Microsoft Edge WebView2 运行时。打开 Microsoft 官方下载页面吗？安装后请重新打开 Foldmail。",
            "Foldmail", MessageBoxButtons.YesNo, MessageBoxIcon.Information) == DialogResult.Yes)
        {
            try { Process.Start(new ProcessStartInfo(Download) { UseShellExecute = true }); }
            catch { MessageBox.Show(Download, "Microsoft WebView2"); }
        }
        closing = true;
        Close();
    }

    // A WebView2 process can exit once right after an upgrade. Recreate the view before reporting a failure.
    void RetryWebView(string message)
    {
        if (closing || IsDisposed || webRetryPending) return;
        if (webAttempts >= 4) { Fatal(message); return; }
        int delay = 400 * (1 << (webAttempts - 1));
        webRetryPending = true;
        webAttempts++;
        try
        {
            BeginInvoke(new Action(async () =>
            {
                await Task.Delay(delay);
                if (closing || IsDisposed) return;
                webRetryPending = false;
                try { await OpenWebView(); }
                catch (WebView2RuntimeNotFoundException) { AskInstallRuntime(); }
            }));
        }
        catch (InvalidOperationException) { webRetryPending = false; }
    }

    async Task OpenWebView()
    {
        if (closing) return;
        WebView2 previous = browser;
        browser = null;
        if (previous != null)
        {
            Controls.Remove(previous);
            previous.Dispose();
        }
        WebView2 view = null;
        try
        {
            string data = Path.Combine(Environment.GetEnvironmentVariable("LOCALAPPDATA"), "Foldmail", "WebView");
            var env = await CoreWebView2Environment.CreateAsync(null, data, null);
            if (closing) return;
            var options = env.CreateCoreWebView2ControllerOptions();
            options.ProfileName = "Foldmail";
            options.IsInPrivateModeEnabled = true;
            view = new WebView2 { Dock = DockStyle.Fill };
            browser = view;
            Controls.Add(view);
            await view.EnsureCoreWebView2Async(env, options);
            if (closing || view != browser) return;
            var core = view.CoreWebView2;
            view.AllowExternalDrop = false;
            core.Settings.AreHostObjectsAllowed = false;
            core.Settings.AreDefaultContextMenusEnabled = false;
            core.Settings.AreDevToolsEnabled = false;
            core.Settings.AreBrowserAcceleratorKeysEnabled = false;
            core.Settings.IsGeneralAutofillEnabled = false;
            core.Settings.IsPasswordAutosaveEnabled = false;
            core.Settings.IsStatusBarEnabled = false;
            core.Settings.IsBuiltInErrorPageEnabled = false;
            core.SetVirtualHostNameToFolderMapping("foldmail.invalid", Path.Combine(root, "public"),
                CoreWebView2HostResourceAccessKind.Deny);
            core.NewWindowRequested += (s, e) => e.Handled = true;
            core.NavigationStarting += (s, e) => e.Cancel = view != browser || loaded || e.Uri != Home;
            core.FrameNavigationStarting += (s, e) => e.Cancel = true;
            core.DownloadStarting += (s, e) => e.Cancel = true;
            core.PermissionRequested += (s, e) => e.State = CoreWebView2PermissionState.Deny;
            core.WebMessageReceived += Request;
            core.NavigationCompleted += (s, e) =>
            {
                if (view != browser || closing) return;
                if (e.IsSuccess && core.Source == Home)
                {
                    loaded = true;
                    FlushInbox();
                }
                else if (!loaded) RetryWebView("无法打开本地收件箱，请重新安装 Foldmail。");
            };
            core.ProcessFailed += (s, e) =>
            {
                if (view != browser || closing) return;
                if (e.ProcessFailedKind == CoreWebView2ProcessFailedKind.BrowserProcessExited ||
                    e.ProcessFailedKind == CoreWebView2ProcessFailedKind.RenderProcessExited)
                {
                    if (loaded) Fatal("窗口进程已停止。请重新打开 Foldmail。");
                    else RetryWebView("窗口进程已停止。请重新打开 Foldmail。");
                }
            };
            if (!mailStarted)
            {
                StartMail();
                mailStarted = true;
            }
            core.Navigate(Home);
        }
        catch (WebView2RuntimeNotFoundException) { throw; }
        catch (Exception ex)
        {
            if (!closing && view == browser) RetryWebView(FailureText(ex));
        }
    }

    void StartInstaller(string encoded)
    {
        if (closing || IsDisposed) return;
        try { if (installerHelper != null && !installerHelper.HasExited) return; }
        catch (InvalidOperationException) { }
        catch (System.ComponentModel.Win32Exception) { }
        string path;
        try { path = Encoding.UTF8.GetString(Convert.FromBase64String(encoded)); }
        catch { Fatal("无法打开系统安装器，请手动运行下载的安装包。"); return; }
        string name = Path.GetFileName(path);
        if (!Path.IsPathRooted(path) || !File.Exists(path) ||
            !Regex.IsMatch(name, @"^Foldmail-[A-Za-z0-9._-]+-Windows-x64-Setup( \([0-9]+\))?\.exe$", RegexOptions.IgnoreCase))
        {
            Fatal("无法打开系统安装器，请手动运行下载的安装包。");
            return;
        }
        try
        {
            var start = new ProcessStartInfo(Application.ExecutablePath,
                "--install " + Process.GetCurrentProcess().Id + " " + encoded)
            {
                UseShellExecute = false, CreateNoWindow = true, WorkingDirectory = root
            };
            installerHelper = Process.Start(start);
        }
        catch (Exception)
        {
            Fatal("无法打开系统安装器，请手动运行下载的安装包。");
            return;
        }
        // FormClosing still checks for an unsaved draft. Cancelling the close stops the helper.
        Close();
    }

    void CancelInstaller()
    {
        if (installerHelper == null) return;
        try { if (!installerHelper.HasExited) installerHelper.Kill(); }
        catch (InvalidOperationException) { }
        catch (System.ComponentModel.Win32Exception) { }
        installerHelper = null;
    }

    void StartMail()
    {
        var start = new ProcessStartInfo(Path.Combine(root, "runtime", "python.exe"),
            "-I -B -u -m desktop.windows_main") {
            WorkingDirectory = root, UseShellExecute = false, CreateNoWindow = true,
            RedirectStandardInput = true, RedirectStandardOutput = true,
            RedirectStandardError = true, StandardOutputEncoding = new UTF8Encoding(false)
        };
        mail = Process.Start(start);
        mail.BeginErrorReadLine(); // Drain without writing credentials or exceptions to disk.
        input = new StreamWriter(mail.StandardInput.BaseStream, new UTF8Encoding(false)) { AutoFlush = true };
        ReadMail();
        SystemEvents.SessionSwitch += SessionChanged;
        NetworkChange.NetworkAddressChanged += NetworkChanged;
        NetworkChange.NetworkAvailabilityChanged += NetworkChanged;
        Resize += WindowVisibility;
        VisibleChanged += WindowVisibility;
        WindowVisibility(this, EventArgs.Empty);
    }

    void NetworkChanged(object sender, EventArgs args)
    {
        if (closing || IsDisposed || !IsHandleCreated) return;
        try { BeginInvoke(new Action(() => SendPacket("#network:changed"))); }
        catch (InvalidOperationException) { /* The window closed before dispatch. */ }
    }

    void SessionChanged(object sender, SessionSwitchEventArgs args)
    {
        if (closing || IsDisposed) return;
        if (args.Reason == SessionSwitchReason.SessionLock || args.Reason == SessionSwitchReason.RemoteDisconnect)
            SendPacket("#screen:locked");
        else if (args.Reason == SessionSwitchReason.SessionUnlock || args.Reason == SessionSwitchReason.RemoteConnect)
        {
            WindowVisibility(this, EventArgs.Empty);
            SendPacket("#screen:unlocked");
        }
    }

    void WindowVisibility(object sender, EventArgs args)
    {
        if (closing) return;
        bool visible = Visible && WindowState != FormWindowState.Minimized;
        SendPacket(visible ? "#window:visible" : "#window:hidden");
        if (visible) FlushInbox();
    }

    // WebView2 can suspend a minimized page. One event reloads the latest cache on return.
    async void FlushInbox()
    {
        if ((!inboxChanged && !inboxRequested) || !loaded || closing || IsDisposed
            || !Visible || WindowState == FormWindowState.Minimized) return;
        bool changed = inboxChanged, open = inboxRequested;
        try
        {
            if (browser == null || browser.CoreWebView2 == null || browser.CoreWebView2.Source != Home) return;
            inboxChanged = inboxRequested = false;
            string script = changed ? "window.dispatchEvent(new Event('foldmailInboxChanged'));" : "";
            if (open) script += "window.foldmailMenu('inbox');";
            await browser.CoreWebView2.ExecuteScriptAsync(script);
        }
        catch (Exception)
        {
            inboxChanged |= changed;
            inboxRequested |= open;
        }
    }

    void OpenInbox(object sender, EventArgs args)
    {
        if (closing || IsDisposed) return;
        inboxRequested = true;
        if (!Visible) Show();
        if (WindowState == FormWindowState.Minimized) ShowWindow(Handle, 9);
        Activate();
        SetForegroundWindow(Handle);
        FlushInbox();
    }

    void NotifyMail(int count)
    {
        if (count <= 0 || closing || IsDisposed) return;
        try
        {
            if (mailIcon == null)
            {
                mailIcon = new NotifyIcon { Icon = Icon, Text = "Foldmail" };
                mailIcon.BalloonTipClicked += OpenInbox;
                mailIcon.Click += OpenInbox;
            }
            mailIcon.Visible = true;
            mailIcon.ShowBalloonTip(5000, "Foldmail", "收到 " + count + " 封新邮件", ToolTipIcon.None);
        }
        catch (Exception)
        {
            // A missing shell must not break the worker pipe or interrupt mail delivery.
            ReleaseMailIcon();
        }
    }

    void ReleaseMailIcon()
    {
        if (mailIcon == null) return;
        mailIcon.Visible = false;
        mailIcon.Dispose();
        mailIcon = null;
    }

    void Request(object sender, CoreWebView2WebMessageReceivedEventArgs e)
    {
        if (closing || e.Source != Home || browser == null || browser.CoreWebView2 == null
            || browser.CoreWebView2.Source != Home) return;
        string packet;
        try { packet = e.TryGetWebMessageAsString(); }
        catch { return; }
        if (String.IsNullOrEmpty(packet) || packet.Length > 524288 || packet.Contains("\n") || packet.Contains("\r")) return;
        if (!packet.StartsWith("{")) return;
        SendPacket(packet);
    }

    async void SendPacket(string packet)
    {
        await writes.WaitAsync();
        try { if (!closing) await input.WriteLineAsync(packet); }
        catch { Fatal("邮件服务连接已关闭，请重新打开 Foldmail。"); }
        finally { writes.Release(); }
    }

    async void ReadMail()
    {
        try
        {
            string line;
            while (!closing && (line = await mail.StandardOutput.ReadLineAsync()) != null)
            {
                if (closing) return;
                int count;
                if (line.StartsWith("#badge:") && Int32.TryParse(line.Substring(7), out count))
                    Text = count > 0 ? "Foldmail (" + count + ")" : "Foldmail";
                else if (line.StartsWith("#notify:") && Int32.TryParse(line.Substring(8),
                         System.Globalization.NumberStyles.None, System.Globalization.CultureInfo.InvariantCulture, out count))
                    NotifyMail(count);
                else if (line == "#notifications:off")
                    ReleaseMailIcon();
                else if (line == "#inbox:changed")
                {
                    inboxChanged = true;
                    FlushInbox();
                }
                else if (line == "#activate")
                {
                    if (WindowState == FormWindowState.Minimized) WindowState = FormWindowState.Normal;
                    Activate();
                }
                else if (line.StartsWith("#install:"))
                {
                    string encoded = line.Substring(9);
                    BeginInvoke(new Action(() => StartInstaller(encoded)));
                }
                else if (line.StartsWith("[") && browser != null && browser.CoreWebView2 != null
                         && browser.CoreWebView2.Source == Home)
                {
                    try { browser.CoreWebView2.PostWebMessageAsString(line); }
                    catch { /* A crashed view is recreated by ProcessFailed. */ }
                }
            }
        }
        catch { /* Fail closed if the pipe or renderer is gone. */ }
        Fatal("邮件服务已停止，请重新打开 Foldmail。");
    }

    void Fatal(string message)
    {
        if (failed || closing || IsDisposed) return;
        failed = true;
        BeginInvoke((Action)(() => {
            if (closing) return;
            MessageBox.Show(this, message, "Foldmail", MessageBoxButtons.OK, MessageBoxIcon.Error);
            closing = true;
            Close();
        }));
    }

    async void CheckDraft(object sender, FormClosingEventArgs args)
    {
        if (closing) return;
        if (!loaded || args.CloseReason == CloseReason.WindowsShutDown) { closing = true; return; }
        args.Cancel = true;
        if (checking) return;
        checking = true;
        try
        {
            string state = await browser.CoreWebView2.ExecuteScriptAsync(
                "document.querySelector('#compose[open]') ? (document.querySelector('#cSend').disabled ? 2 : 1) : 0");
            if (state == "2") { CancelInstaller(); MessageBox.Show(this, "邮件正在发送。请等发送结束后再退出。", "Foldmail"); return; }
            if (state != "0" && MessageBox.Show(this, "退出会丢失尚未发送的邮件。确定退出吗？", "Foldmail",
                MessageBoxButtons.YesNo, MessageBoxIcon.Warning, MessageBoxDefaultButton.Button2) != DialogResult.Yes) { CancelInstaller(); return; }
        }
        catch
        {
            if (MessageBox.Show(this, "无法确认编辑状态。确定退出吗？", "Foldmail", MessageBoxButtons.YesNo)
                != DialogResult.Yes) { CancelInstaller(); return; }
        }
        finally { checking = false; }
        closing = true;
        BeginInvoke((Action)Close);
    }

    void Stop(object sender, FormClosedEventArgs args)
    {
        SystemEvents.SessionSwitch -= SessionChanged;
        NetworkChange.NetworkAddressChanged -= NetworkChanged;
        NetworkChange.NetworkAvailabilityChanged -= NetworkChanged;
        closing = true;
        ReleaseMailIcon();
        if (mail == null) return;
        try
        {
            if (input != null) input.Close();
            if (!mail.WaitForExit(2500)) mail.Kill();
        }
        catch (InvalidOperationException) { }
        catch (IOException) { }
        finally { mail.Dispose(); }
    }
}
