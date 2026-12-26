// Native WinForms host. No HTTP service or shell is exposed to the web page.
using System;
using System.Diagnostics;
using System.Drawing;
using System.Globalization;
using System.IO;
using System.Net.NetworkInformation;
using System.Reflection;
using System.Text.RegularExpressions;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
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
    StreamWriter input;
    bool loaded, checking, closing, failed, mailStarted, webRetryPending;
    bool inboxChanged, inboxRequested;
    int webAttempts;

    [DllImport("user32.dll")] static extern bool SetForegroundWindow(IntPtr handle);
    [DllImport("user32.dll")] static extern bool ShowWindow(IntPtr handle, int command);
    [DllImport("user32.dll")] static extern bool IsIconic(IntPtr handle);
    [DllImport("user32.dll")] static extern bool SetProcessDpiAwarenessContext(IntPtr context);

    [STAThread]
    static void Main()
    {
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

    // ShellExecuteEx gives system prompts a live owner and returns a process handle for EXEs.
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    struct ShellExecuteInfo
    {
        public int size, mask;
        public IntPtr owner;
        public string verb, file, parameters, directory;
        public int show;
        public IntPtr instance, idList, className, classKey;
        public int hotKey;
        public IntPtr icon, process;
    }

    [DllImport("shell32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern bool ShellExecuteEx(ref ShellExecuteInfo info);
    [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr handle);
    [DllImport("shell32.dll", CharSet = CharSet.Unicode, ExactSpelling = true, PreserveSig = false)]
    static extern void SHParseDisplayName(string name, IntPtr context, out IntPtr item, uint attributes, IntPtr result);
    [DllImport("shell32.dll", PreserveSig = false)]
    static extern void SHOpenFolderAndSelectItems(IntPtr item, uint count, IntPtr children, uint flags);

    static void RevealPackage(string path)
    {
        IntPtr item;
        SHParseDisplayName(path, IntPtr.Zero, out item, 0, IntPtr.Zero);
        try { SHOpenFolderAndSelectItems(item, 0, IntPtr.Zero, 0); }
        finally { Marshal.FreeCoTaskMem(item); }
    }

    bool LaunchPackage(string path)
    {
        // Suppress duplicate error dialogs only. Windows still owns all security prompts.
        const int NoCloseProcess = 0x40, NoAsync = 0x100, NoErrorUI = 0x400;
        var info = new ShellExecuteInfo {
            size = Marshal.SizeOf(typeof(ShellExecuteInfo)), mask = NoCloseProcess | NoAsync | NoErrorUI,
            owner = Handle, verb = "open", file = path, parameters = "/FOLDMAILUPDATE=1",
            directory = Path.GetDirectoryName(path), show = 1
        };
        if (!ShellExecuteEx(ref info)) throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error());
        if (info.process == IntPtr.Zero) return false;
        CloseHandle(info.process);
        return true;
    }

    void PackageReply(long key, string status, int code = 0)
    {
        if (closing || IsDisposed || browser == null || browser.CoreWebView2 == null ||
            browser.CoreWebView2.Source != Home) return;
        // Only fixed statuses and numeric codes go to the page. Never expose OS exceptions.
        browser.CoreWebView2.PostWebMessageAsString("[" + key.ToString(CultureInfo.InvariantCulture)
            + ",{\"status\":\"" + status + "\",\"code\":" + code.ToString(CultureInfo.InvariantCulture) + "},null]");
    }

    async Task HandlePackage(string line)
    {
        string[] parts = line.Split(':');
        long key;
        if (parts.Length != 4 || !Int64.TryParse(parts[1], NumberStyles.None, CultureInfo.InvariantCulture, out key)) return;
        if (checking || !loaded) { PackageReply(key, "cancelled"); return; }
        checking = true;
        try
        {
            string path = Encoding.UTF8.GetString(Convert.FromBase64String(parts[3]));
            if (!Path.IsPathRooted(path) || !Regex.IsMatch(Path.GetFileName(path),
                @"^Foldmail-[A-Za-z0-9._-]+-Windows-x64-Setup( \([0-9]+\))?\.exe$", RegexOptions.IgnoreCase))
            {
                PackageReply(key, "invalid");
                return;
            }
            // Keep the verified file open without write/delete sharing through the shell call.
            using (var file = File.Open(path, FileMode.Open, FileAccess.Read, FileShare.Read))
            using (var hash = SHA256.Create())
            {
                byte[] digest = await Task.Run(() => hash.ComputeHash(file));
                if (closing || IsDisposed) return;
                if (!String.Equals(parts[2], BitConverter.ToString(digest).Replace("-", ""), StringComparison.OrdinalIgnoreCase))
                {
                    PackageReply(key, "invalid");
                    return;
                }
                if (parts[0] == "#reveal")
                {
                    RevealPackage(path);
                    PackageReply(key, "revealed");
                    return;
                }
                var draft = await ReadDraftState();
                if (closing || IsDisposed) return;
                if (draft == DraftState.Unknown) { PackageReply(key, "draftUnknown"); return; }
                if (!CanClose(draft)) { PackageReply(key, "cancelled"); return; }
                if (closing || IsDisposed) return;
                if (!LaunchPackage(path)) { PackageReply(key, "unavailable"); return; }
            }
            closing = true;
            BeginInvoke((Action)Close);
        }
        catch (System.ComponentModel.Win32Exception ex)
        {
            PackageReply(key, ex.NativeErrorCode == 1223 ? "cancelled" : "unavailable", ex.NativeErrorCode);
        }
        catch (FileNotFoundException) { PackageReply(key, "invalid"); }
        catch (DirectoryNotFoundException) { PackageReply(key, "invalid"); }
        catch (Exception ex)
        {
            int code = (ex.HResult >> 16 & 0xffff) == 0x8007 ? ex.HResult & 0xffff : 0;
            PackageReply(key, "unavailable", code);
        }
        finally { checking = false; }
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
                else if (line.StartsWith("#install:") || line.StartsWith("#reveal:"))
                    await HandlePackage(line);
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
            var draft = await ReadDraftState();
            if (closing || IsDisposed || !CanClose(draft)) return;
            closing = true;
            BeginInvoke((Action)Close);
        }
        finally { checking = false; }
    }

    enum DraftState { Unknown, Closed, Editing, Sending }

    async Task<DraftState> ReadDraftState()
    {
        try
        {
            string state = await browser.CoreWebView2.ExecuteScriptAsync(
                "(() => { const draft = document.querySelector('dialog#compose');" +
                " const send = draft?.querySelector('button#cSend');" +
                " return !send ? null : send.disabled ? 2 : draft.open ? 1 : 0; })()");
            if (state == "0") return DraftState.Closed;
            if (state == "1") return DraftState.Editing;
            if (state == "2") return DraftState.Sending;
        }
        catch (Exception) { /* The view may no longer be available. */ }
        return DraftState.Unknown;
    }

    bool CanClose(DraftState draft)
    {
        if (draft == DraftState.Closed) return true;
        if (draft == DraftState.Sending)
        {
            MessageBox.Show(this, "邮件正在发送。请等发送结束后再退出。", "Foldmail");
            return false;
        }
        // Only an ordinary close can reach this prompt with an unknown draft state.
        string question = draft == DraftState.Editing ? "退出会丢失尚未发送的邮件。确定退出吗？" : "无法确认编辑状态。确定退出吗？";
        return MessageBox.Show(this, question, "Foldmail",
            MessageBoxButtons.YesNo, MessageBoxIcon.Warning, MessageBoxDefaultButton.Button2) == DialogResult.Yes;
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
