"""Exercise the Windows installer with an isolated user profile on a disposable CI runner."""
import hashlib
import ctypes
import desktop_letter
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import time

APP = "Foldmail.exe"


def check_architecture(binary):
    """The installer can use a 32-bit stub. Both installed processes must be x64."""
    with binary.open("rb") as stream:
        assert stream.read(2) == b"MZ"
        stream.seek(0x3C)
        stream.seek(struct.unpack("<I", stream.read(4))[0])
        assert stream.read(6) == b"PE\x00\x00\x64\x86", binary.name


# Added only to an isolated copy after checking that installation preserved the payload.
FAKE = '''
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit
import base64
import hashlib
import desktop_letter
import os
import threading
import providers
from desktop.service import DesktopService
marker = Path(os.environ["FOLDMAIL_TEST_MARKER"])
callback = "http://localhost:8765/oauth/callback"
def simulate_browser(url):
    # Exercise the installed listener, without contacting providers.
    target = urlsplit(url)
    assert target.scheme == "https"
    query = parse_qs(target.query, keep_blank_values=True)
    uri = urlsplit(query["redirect_uri"][0])
    if target.netloc == "accounts.google.com":
        assert target.path == "/o/oauth2/v2/auth"
        assert query["client_id"] == [providers.FOLDMAIL_GOOGLE_CLIENT_ID]
        assert uri.hostname == "127.0.0.1" and uri.port and uri.path in ("", "/")
    else:
        assert target.netloc == "login.microsoftonline.com" and target.path == "/common/oauth2/v2.0/authorize"
        assert query["client_id"] == [providers.FOLDMAIL_MICROSOFT_CLIENT_ID]
        assert query["redirect_uri"] == [callback]
    assert "client_secret" not in query
    assert query["code_challenge_method"] == ["S256"] and query["code_challenge"][0]
    def redirect():
        connection = HTTPConnection("127.0.0.1", uri.port, timeout=5)
        try:
            params = urlencode({"code": "test-" + query["code_challenge"][0], "state": query["state"][0]})
            connection.request("GET", (uri.path or "/") + "?" + params, headers={"Host": uri.netloc})
            connection.getresponse().read()
        finally:
            connection.close()
    threading.Thread(target=redirect, daemon=True).start()
def simulated_exchange(provider, redirect_uri, code, verifier, google_desktop=False):
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    assert code == "test-" + challenge
    if google_desktop:
        assert provider == "gmail" and urlsplit(redirect_uri).hostname == "127.0.0.1"
    else:
        assert provider == "outlook" and redirect_uri == callback
    return dict(provider=provider, email="test@example.org", access_token="test-token")
def simulated_inbox(*args, **kwargs):
    if os.environ["FOLDMAIL_TEST_PHASE"] == "offline":
        raise providers.ProviderError("模拟离线")
    desktop_letter.capture(args[0], "test-id")
    return [dict(id="test-id", fromName="模拟邮箱", fromEmail="sender@example.org",
                 to="test@qq.com", subject="收信测试", body="离线邮件正文", unread=True,
                 date="2026-12-17T12:00:00Z")]
def disabled(*args, **kwargs):
    raise AssertionError("external operation blocked")
providers.connect_password = lambda provider,email,password: dict(provider=provider,email=email,password=password)
providers.fetch_inbox = simulated_inbox
providers.send_mail = providers.urlopen = disabled
providers.exchange = simulated_exchange
os.startfile = simulate_browser
desktop_letter.install_transfer_receiver()
from desktop import update_service, updates
from unittest.mock import Mock
test_file = "Foldmail-10.0.0-Windows-x64-Setup.exe"
test_data = b"synthetic update"
fixture = os.environ.get("FOLDMAIL_TEST_PACKAGE")
if fixture:
    test_data = Path(fixture).read_bytes()
asset = updates.Asset(test_file, len(test_data),
    f"https://github.com/{updates.REPOSITORY}/releases/download/v10.0.0/{test_file}",
    hashlib.sha256(test_data).hexdigest())
updates.check = lambda *args: updates.Release("10.0.0", "v10.0.0", False, True, asset)
update_service._downloads = lambda: marker.parent / "downloads"
resume = threading.Event()
attempts = 0
def send(*args):
    global attempts
    attempts += 1
    def chunks():
        yield test_data[:8]
        if not resume.wait(10):
            raise TimeoutError()
        yield test_data[8:]
        yield b""
    if attempts > 1:
        resume.set()
    response = Mock(status=200)
    response.getheader.return_value = str(len(test_data))
    response.read1.side_effect = chunks()
    return Mock(), response
updates._send = send
request = DesktopService.request
def observe(self, method, data):
    if fixture and method in ("checkUpdates", "downloadUpdate", "revealUpdate", "installUpdate"):
        with marker.with_suffix(".actions").open("a", encoding="utf-8") as trace:
            print(method, file=trace)
    if method == "downloadUpdate" and fixture:
        # These are local fixtures, never executables fetched from the network.
        path = Path(fixture)
        self.updates.save = lambda *args: {"status": "saved", "filename": path.name, "location": str(path)}
    if method == "smokeBackground":
        import ctypes
        import time
        command = f"(Get-Process -Id {os.getppid()}).MainWindowHandle.ToInt64()"
        hwnd = ctypes.c_void_p(int(subprocess.check_output(
            ["powershell", "-NoProfile", "-Command", command], stdin=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW, timeout=10)))
        show = ctypes.windll.user32.ShowWindowAsync
        show(hwnd, 6)  # SW_MINIMIZE
        try:
            deadline = time.monotonic() + 5
            while self.reader.device.visible and time.monotonic() < deadline:
                time.sleep(0.05)
            assert not self.reader.device.visible
            self.receiving.poll(allowed=lambda: not self.reader.device.visible)
        finally:
            show(hwnd, 9)  # SW_RESTORE
        return {}
    if method == "smoke":
        marker.write_text(data["result"], encoding="utf-8")
        return {}
    return request(self, method, data)
DesktopService.request = observe
'''
WEB_TEST = r"""
(async () => {
  const F = window.Foldmail;
  const report = result => window.foldmailRequest("smoke", {result});
  const waitFor = async (check, name) => {
    for (let i = 0; i < 180; i++) {
      if (check()) return;
      await new Promise(resolve => setTimeout(resolve, 100));
    }
    throw Error(name);
  };
  try {
    await waitFor(() => !F.snapshot().starting && F.settings().available, 'bridge startup');
    if (window.foldmailPlatform !== 'windows') throw Error('wrong platform');
    if ('PHASE' === 'launch' || 'PHASE' === 'rejected') {
      await waitFor(() => F.snapshot().welcome, 'installer welcome');
      document.querySelector('#welcomeSettings').click();
      const settings = document.querySelector('#updateSettings');
      const button = label => [...settings.querySelectorAll('button')].find(b => b.textContent === label && !b.disabled);
      const click = async label => { await waitFor(() => button(label), label); button(label).click(); };
      await click('检查更新');
      await click('下载更新');
      await waitFor(() => button('立即安装'), 'verified package');
      if ('PHASE' === 'launch') await report('launching');
      await click('立即安装');
      if ('PHASE' === 'launch') return;
      await waitFor(() => button('重试') && button('定位安装包'), 'failed launch must keep the settings usable');
      if (!/Windows 错误码 [0-9]+/.test(settings.innerText)) throw Error('missing Windows error code');
      await click('重试');
      await waitFor(() => button('重试') && button('定位安装包'), 'second rejected launch');
      await click('定位安装包');
      await waitFor(() => settings.innerText.includes('已在资源管理器中选中安装包'), 'select package in Explorer');
      const draft = document.querySelector('#compose');
      const subject = draft.querySelector('#cSubject');
      const send = draft.querySelector('#cSend');
      subject.value = '保留草稿';
      draft.showModal();
      // The runner dismisses the sending warning, then declines to discard the draft.
      for (const sending of [true, false]) {
        send.disabled = sending;
        const response = await window.foldmailRequest('installUpdate', {});
        if (response.status !== 'cancelled' || !draft.open || subject.value !== '保留草稿')
          throw Error('installer interrupted composing');
      }
      // Even after consenting to exit, a failed launch must leave the editor intact.
      const failed = await window.foldmailRequest('installUpdate', {});
      if (failed.status !== 'unavailable' || !draft.open || subject.value !== '保留草稿')
        throw Error('failed launch discarded the draft');
      for (const control of [draft, send]) {
        const id = control.id;
        control.id = 'unavailable-' + id;
        const unknown = await window.foldmailRequest('installUpdate', {});
        control.id = id;
        if (unknown.status !== 'draftUnknown' || !draft.open || subject.value !== '保留草稿')
          throw Error('unknown draft state allowed installation without ' + id);
      }
      draft.close();
      await click('检查更新');
      await waitFor(() => settings.innerText.includes('发现新版本'), 'bridge after failed launch');
      await report('ok');
      return;
    }
    if ('PHASE' === 'welcome') {
      await window.foldmailRequest('setReceiveSettings', {background: true, interval: 30, notifications: false});
    }
    const receiving = await window.foldmailRequest('receiveSettings');
    if (!receiving.background || receiving.interval !== 30 || receiving.notifications)
      throw Error('receiving preferences across restarts');
    if ('PHASE' === 'welcome') {
      await waitFor(() => F.snapshot().welcome && document.querySelectorAll('#welcome [data-provider]').length === 5,
                    'five providers');
      document.querySelector('#welcomeSettings').click();
      const settings = () => document.querySelector('#updateSettings');
      const step = async label => {
        const action = () => [...settings().querySelectorAll('button')].find(b => b.textContent === label && !b.disabled);
        await waitFor(action, label);
        action().click();
      };
      await step('检查更新');
      await step('下载更新');
      await waitFor(() => settings().innerText.includes('50%'), 'Windows download progress');
      await step('取消下载');
      await step('重试');
      await waitFor(() => settings().innerText.includes('下载完成'), 'Windows download retry');
      if (!settings().innerText.includes('点击「立即安装」')) throw Error('Windows install hint');
      if (![...settings().querySelectorAll('button')].some(b => b.textContent === '立即安装' && !b.disabled))
        throw Error('Windows install button');
      settings().close();
      await waitFor(() => !settings(), 'close update settings');
      document.querySelector('#welcome [data-provider="gmail"]').click();
      const gmail = document.querySelector('.fm-dialog[open]');
      const google = [...gmail.querySelectorAll('button')].find(b => b.textContent === '使用 Google 继续');
      if (!F.settings().oauth.gmail || !google || /GOOGLE_CLIENT|打开配置文件|重新读取配置/.test(gmail.innerText))
        throw Error('Gmail setup without configuration');
      gmail.querySelector('#fm-remember').checked = false;
      google.click();
      await waitFor(() => !gmail.open && !F.snapshot().busy && F.snapshot().accounts[0]?.provider === 'gmail'
        && F.snapshot().messages[0]?.body === '离线邮件正文', 'Google callback and first sync');
      await F.disconnect(F.snapshot().accounts[0].id);
      await waitFor(() => F.snapshot().welcome, 'return after Gmail');
      document.querySelector('#welcome [data-provider="outlook"]').click();
      const dialog = document.querySelector('.fm-dialog[open]');
      const login = [...dialog.querySelectorAll('button')].find(b => b.textContent === '使用 Microsoft 继续');
      if (!F.settings().oauth.outlook || !login || /MICROSOFT_CLIENT|Entra|配置文件|重新读取配置/.test(dialog.textContent))
        throw Error('Outlook setup without configuration');
      dialog.querySelector('#fm-remember').checked = false;
      login.click();
      await waitFor(() => !dialog.open && !F.snapshot().busy && F.snapshot().accounts[0]?.provider === 'outlook'
        && F.snapshot().messages[0]?.body === '离线邮件正文', 'Microsoft callback and first sync');
      const account = F.snapshot().accounts[0];
      if (account.remembered) throw Error('temporary Outlook account');
      await F.disconnect(account.id);
      await waitFor(() => F.snapshot().welcome, 'return to welcome');
      document.querySelector('#tryDemo').click();
      await waitFor(() => F.snapshot().demo && document.querySelectorAll('#rows .row').length === 10, 'sample inbox');
      F.showDemo(false);
      await F.connect('qq', 'test@qq.com', 'fake-code-only', true);
      await waitFor(() => !F.snapshot().busy && F.snapshot().messages[0]?.body === '离线邮件正文', 'first sync');
      let changed = false;
      window.addEventListener('foldmailInboxChanged', () => { changed = true; }, {once: true});
      await window.foldmailRequest('smokeBackground');
      await waitFor(() => changed, 'inbox change after restoring the window');
      await window.foldmailRequest('patch', {accountId: F.snapshot().accounts[0].id,
        id: 'test-id', fields: {starred: true}});
    } else {
      await waitFor(() => !F.snapshot().busy && F.snapshot().messages[0]?.starred
        && Object.values(F.snapshot().errors).includes('模拟离线')
        && document.querySelector('#mail').textContent.includes('离线邮件正文'), 'offline restore');
    }
    await window.checkDesktopLetter('PHASE' === 'offline');
    await report('ok');
  } catch (error) { await report('failure at ' + error.message); }
})();
"""


def dismiss_draft_prompt(owner, buttons):
    # Only interact with a dialog owned by the isolated copy of Foldmail.
    user32 = ctypes.windll.user32
    find = user32.FindWindowW
    find.restype = ctypes.c_void_p
    dialog = ctypes.c_void_p(find('#32770', 'Foldmail'))
    pid = ctypes.c_ulong()
    if not dialog or not user32.GetWindowThreadProcessId(dialog, ctypes.byref(pid)) or pid.value != owner:
        return False
    user32.GetDlgItem.restype = ctypes.c_void_p
    for button in buttons:
        control = user32.GetDlgItem(dialog, button)
        if control and user32.PostMessageW(ctypes.c_void_p(control), 0x00F5, 0, 0):  # BM_CLICK
            print('Dismissed draft prompt with button:', button, flush=True)
            return True
    return False


def run_ui(folder, profile, phase, package=None):
    marker = profile / 'result'
    marker.unlink(missing_ok=True)
    actions = marker.with_suffix('.actions')
    actions.unlink(missing_ok=True)
    index = folder / 'public' / 'smoke.js'
    index.write_text(desktop_letter.script() + WEB_TEST.replace("PHASE", phase), encoding='utf-8')
    env = {**os.environ, 'LOCALAPPDATA': str(profile), 'FOLDMAIL_TEST_MARKER': str(marker),
           'FOLDMAIL_TEST_PHASE': phase}
    if package:
        env['FOLDMAIL_TEST_PACKAGE'] = str(package)
    env.pop('GOOGLE_CLIENT_ID', None)
    env.pop('GOOGLE_CLIENT_SECRET', None)
    env.pop('MICROSOFT_CLIENT_ID', None)
    env.pop('MICROSOFT_CLIENT_SECRET', None)
    window = subprocess.Popen([str(folder / APP)], env=env)
    try:
        # Single OK can be IDOK (1) or IDCANCEL (2). Decline discard (7), then consent (6) on retry.
        prompts = [(1, 2), (7,), (6,)] if phase == 'rejected' else []
        deadline = time.monotonic() + 60
        while not marker.is_file() and window.poll() is None and time.monotonic() < deadline:
            if prompts and dismiss_draft_prompt(window.pid, prompts[0]):
                prompts.pop(0)
            time.sleep(0.25)
        if not marker.is_file():
            if actions.is_file():
                print('Package requests:', actions.read_text(encoding='utf-8').splitlines(), flush=True)
            subprocess.run(['powershell', '-NoProfile', '-Command',
                            f'Get-Process -Id {window.pid} -ErrorAction SilentlyContinue | Select-Object MainWindowTitle,Responding'])
            raise RuntimeError(f"Window failed during {phase}, exit={window.poll()}, prompts={prompts}")
        result = marker.read_text(encoding='utf-8')
        if phase == 'launch':
            assert result == 'launching', result
            assert window.wait(timeout=20) == 0, 'Foldmail stayed open after successful installer launch'
            return
        assert result == 'ok', result
        assert not prompts, 'missing native draft protection prompt'
        subprocess.run(['powershell', '-NoProfile', '-Command',
                        f'if (!(Get-Process -Id {window.pid}).CloseMainWindow()) {{ exit 1 }}'], check=True)
        assert window.wait(timeout=15) == 0
        print("WebView2 passed:", phase, flush=True)
    finally:
        if window.poll() is None:
            subprocess.run(['taskkill', '/F', '/T', '/PID', str(window.pid)], check=False)
            window.wait(timeout=10)


def verify_install_button(folder, installer, profile):
    profile.mkdir()
    downloads = profile / '下载 目录'
    downloads.mkdir()
    package = downloads / 'Foldmail-10.0.0-Windows-x64-Setup (1).exe'
    package.write_bytes(b'not a Windows executable')
    run_ui(folder, profile, 'rejected', package)
    assert package.read_bytes() == b'not a Windows executable'
    shutil.copyfile(installer, package)
    user32 = ctypes.windll.user32
    find = user32.FindWindowW
    find.restype = ctypes.c_void_p
    assert not find('TWizardForm', None)
    run_ui(folder, profile, 'launch', package)
    deadline = time.monotonic() + 25
    while time.monotonic() < deadline:
        handle = find('TWizardForm', None)
        if handle and user32.IsWindowVisible(ctypes.c_void_p(handle)):
            pid = ctypes.c_ulong()
            user32.GetWindowThreadProcessId(ctypes.c_void_p(handle), ctypes.byref(pid))
            title = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(ctypes.c_void_p(handle), title, len(title))
            assert 'Foldmail' in title.value, title.value
            # Stop just this test wizard, before it can start a second installation.
            subprocess.run(['taskkill', '/F', '/PID', str(pid.value)], check=True)
            print('Install button started the local Inno Setup wizard and Foldmail exited.', flush=True)
            return
        time.sleep(0.2)
    raise AssertionError('The installation wizard did not appear')


def verify_installer_closes_running_app(installer, installed, profile):
    profile.mkdir()
    env = {**os.environ, 'LOCALAPPDATA': str(profile)}
    window = subprocess.Popen([str(installed / APP)], env=env)
    try:
        deadline = time.monotonic() + 30
        while window.poll() is None and time.monotonic() < deadline:
            check = subprocess.run(['powershell', '-NoProfile', '-Command',
                                    f'if ((Get-Process -Id {window.pid}).MainWindowHandle -ne 0) {{ exit 0 }}; exit 1'])
            if check.returncode == 0:
                break
            time.sleep(0.25)
        assert window.poll() is None, 'running app exited early'
        silent = ['/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/SP-']
        result = subprocess.run([str(installer), *silent, '/DIR=' + str(installed)], timeout=90)
        assert result.returncode == 0, 'silent upgrade failed while Foldmail was running'
        assert window.wait(timeout=15) == 0, 'installer did not close Foldmail'
        print("Silent upgrade closed the running Foldmail without force.", flush=True)
    finally:
        if window.poll() is None:
            subprocess.run(['taskkill', '/F', '/T', '/PID', str(window.pid)], check=False)
            window.wait(timeout=10)


def main():
    if os.environ.get('GITHUB_ACTIONS') != 'true' or os.name != 'nt':
        raise SystemExit("Use the isolated Windows CI job.")
    installer, = Path('dist').resolve().glob('Foldmail-*-Windows-x64-Setup.exe')
    silent = ['/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/SP-']
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
        base = Path(temp)
        installed = base / '安装 目录'
        profile = base / 'Profile'
        profile.mkdir()
        subprocess.run([str(installer), *silent, '/DIR=' + str(installed)], check=True, timeout=90)
        uninstaller, = installed.glob('unins*.exe')
        try:
            shortcut = Path(os.environ['APPDATA']) / 'Microsoft/Windows/Start Menu/Programs/Foldmail.lnk'
            assert shortcut.exists(), 'missing Start menu entry'
            check_architecture(installed / APP)
            check_architecture(installed / 'runtime/python.exe')
            print("Installed host and mail worker are x64.", flush=True)
            for path in Path('dist/Foldmail').rglob('*'):
                if path.is_file():
                    target = installed / path.relative_to('dist/Foldmail')
                    assert hashlib.sha256(path.read_bytes()).digest() == hashlib.sha256(target.read_bytes()).digest(), path
            folder = base / '应用 测试'
            shutil.copytree(installed, folder)
            shutil.copyfile(Path(__file__).with_name('desktop_letter.py'), folder / 'backend/desktop_letter.py')
            main_file = folder / 'backend/desktop/windows_main.py'
            content = main_file.read_text(encoding='utf-8')
            assert 'if __name__ == "__main__":' in content
            main_file.write_text(content.replace('if __name__ == "__main__":', FAKE + '\nif __name__ == "__main__":'), encoding='utf-8')
            page = folder / 'public/index.html'
            page.write_text(page.read_text(encoding='utf-8').replace('</body>', '<script src="smoke.js"></script></body>'), encoding='utf-8')
            run_ui(folder, profile, 'welcome')
            saved, = (profile / 'downloads').iterdir()
            assert saved.name == 'Foldmail-10.0.0-Windows-x64-Setup.exe' and saved.read_bytes() == b'synthetic update'
            assert 'ZoneId=3' in Path(str(saved) + ':Zone.Identifier').read_text()
            print("WebView2 download progress, cancellation, retry and security metadata passed.", flush=True)
            assert not (profile / 'Foldmail/settings.env').exists()
            print("Outlook sign-in and loopback callback passed without user configuration.", flush=True)
            run_ui(folder, profile, 'offline')
            record, = (profile / 'Foldmail/Mailboxes').glob('*.vault')
            assert all(value.encode() not in record.read_bytes() for value in ('fake-code-only', '离线邮件正文', 'test@qq.com'))
            verify_install_button(folder, installer, base / 'InstallProfile')
            verify_installer_closes_running_app(installer, installed, base / 'UpgradeProfile')
        finally:
            subprocess.run([str(uninstaller), *silent], check=True, timeout=90)
        assert not (installed / APP).exists() and not shortcut.exists()
        assert record.is_file()
        print("Installation, user data isolation and uninstall passed.")


if __name__ == '__main__':
    main()
