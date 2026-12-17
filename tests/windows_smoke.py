"""Exercise the Windows installer with an isolated user profile on a disposable CI runner."""
import hashlib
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
from pathlib import Path
import os
import providers
from desktop.service import DesktopService
marker = Path(os.environ["FOLDMAIL_TEST_MARKER"])
def simulated_inbox(*args, **kwargs):
    if os.environ["FOLDMAIL_TEST_PHASE"] == "offline":
        raise providers.ProviderError("模拟离线")
    return [dict(id="test-id", fromName="模拟邮箱", fromEmail="sender@example.org",
                 to="test@qq.com", subject="收信测试", body="离线邮件正文", unread=True,
                 date="2026-12-17T12:00:00Z")]
def disabled(*args, **kwargs):
    raise AssertionError("external operation blocked")
providers.connect_password = lambda provider,email,password: dict(provider=provider,email=email,password=password)
providers.fetch_inbox = simulated_inbox
providers.send_mail = providers.exchange = disabled
os.startfile = disabled
request = DesktopService.request
def observe(self, method, data):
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
    if ('PHASE' === 'welcome') {
      await waitFor(() => F.snapshot().welcome && document.querySelectorAll('#welcome [data-provider]').length === 5,
                    'five providers');
      document.querySelector('#tryDemo').click();
      await waitFor(() => F.snapshot().demo && document.querySelectorAll('#rows .row').length === 10, 'sample inbox');
      F.showDemo(false);
      await F.connect('qq', 'test@qq.com', 'fake-code-only', true);
      await waitFor(() => !F.snapshot().busy && F.snapshot().messages[0]?.body === '离线邮件正文', 'first sync');
      await window.foldmailRequest('patch', {accountId: F.snapshot().accounts[0].id,
        id: 'test-id', fields: {starred: true}});
    } else {
      await waitFor(() => !F.snapshot().busy && F.snapshot().messages[0]?.starred
        && Object.values(F.snapshot().errors).includes('模拟离线')
        && document.querySelector('#mail').textContent.includes('离线邮件正文'), 'offline restore');
    }
    await report('ok');
  } catch (error) { await report('failure at ' + error.message); }
})();
"""


def run_ui(folder, profile, phase):
    marker = profile / 'result'
    marker.unlink(missing_ok=True)
    index = folder / 'public' / 'smoke.js'
    index.write_text(WEB_TEST.replace("PHASE", phase), encoding='utf-8')
    env = {**os.environ, 'LOCALAPPDATA': str(profile), 'FOLDMAIL_TEST_MARKER': str(marker),
           'FOLDMAIL_TEST_PHASE': phase}
    window = subprocess.Popen([str(folder / APP)], env=env)
    try:
        deadline = time.monotonic() + 60
        while not marker.is_file() and window.poll() is None and time.monotonic() < deadline:
            time.sleep(0.25)
        if not marker.is_file():
            subprocess.run(['powershell', '-NoProfile', '-Command',
                            f'Get-Process -Id {window.pid} -ErrorAction SilentlyContinue | Select-Object MainWindowTitle,Responding'])
            raise RuntimeError(f"Window failed during {phase}, exit={window.poll()}")
        result = marker.read_text(encoding='utf-8')
        assert result == 'ok', result
        subprocess.run(['powershell', '-NoProfile', '-Command',
                        f'if (!(Get-Process -Id {window.pid}).CloseMainWindow()) {{ exit 1 }}'], check=True)
        assert window.wait(timeout=15) == 0
        print("WebView2 passed:", phase, flush=True)
    finally:
        if window.poll() is None:
            subprocess.run(['taskkill', '/F', '/T', '/PID', str(window.pid)], check=False)
            window.wait(timeout=10)


def main():
    if os.environ.get('GITHUB_ACTIONS') != 'true' or os.name != 'nt':
        raise SystemExit("Use the isolated Windows CI job.")
    installer, = Path('dist').resolve().glob('Foldmail-*-Windows-x64-Setup.exe')
    silent = ['/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/SP-']
    with tempfile.TemporaryDirectory() as temp:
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
            main_file = folder / 'backend/desktop/windows_main.py'
            content = main_file.read_text(encoding='utf-8')
            assert 'if __name__ == "__main__":' in content
            main_file.write_text(content.replace('if __name__ == "__main__":', FAKE + '\nif __name__ == "__main__":'), encoding='utf-8')
            page = folder / 'public/index.html'
            page.write_text(page.read_text(encoding='utf-8').replace('</body>', '<script src="smoke.js"></script></body>'), encoding='utf-8')
            run_ui(folder, profile, 'welcome')
            run_ui(folder, profile, 'offline')
            record, = (profile / 'Foldmail/Mailboxes').glob('*.vault')
            assert all(value.encode() not in record.read_bytes() for value in ('fake-code-only', '离线邮件正文', 'test@qq.com'))
        finally:
            subprocess.run([str(uninstaller), *silent], check=True, timeout=90)
        assert not (installed / APP).exists() and not shortcut.exists()
        assert record.is_file()
        print("Installation, user data isolation and uninstall passed.")


if __name__ == '__main__':
    main()
