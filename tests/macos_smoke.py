"""Exercise a temporary desktop copy with simulated mail and an isolated data directory."""
import os
import plistlib
from pathlib import Path
import shutil
import subprocess
import tempfile


def schedule():
    from AppKit import NSApplication
    from PyObjCTools import AppHelper
    from desktop import main
    import providers

    application = NSApplication.sharedApplication()
    marker = Path(os.environ["FOLDMAIL_SMOKE_RESULT"])
    main.SUPPORT = marker.parent / "TestSupport"
    main.CONFIG = main.SUPPORT / "settings.env"
    vault = main.Vault
    main.Vault = lambda directory: vault(directory, key_source=lambda create: b"T" * 32)
    phase = os.environ["FOLDMAIL_SMOKE_PHASE"]
    for provider in ("MICROSOFT", "GOOGLE"):
        for field in ("CLIENT_ID", "CLIENT_SECRET"):
            os.environ.pop(f"{provider}_{field}", None)

    def offline(*args, **kwargs):
        raise providers.ProviderError("模拟离线")

    providers.connect_password = lambda provider, email, password: dict(provider=provider, email=email, password=password)
    providers.fetch_inbox = offline if phase == "offline" else lambda *args, **kwargs: [{
        "id": "example", "fromName": "缓存测试", "fromEmail": "sender@example.org",
        "to": "test@qq.com", "subject": "恢复测试", "body": "离线缓存正文",
        "date": "2026-12-17T12:00:00Z", "unread": True,
    }]
    providers.send_mail = offline
    ready = """
        (() => {
          if (window.Foldmail?.settings().desktop && window.Foldmail.settings().available
              && window.Foldmail.snapshot().welcome && document.querySelector('#welcome')?.clientWidth
              && document.querySelectorAll('#welcome [data-provider]').length === 5) {
            if (!window.openedSettings) {
              window.openedSettings = true;
              window.foldmailMenu('settings');
              return false;
            }
            if (!window.checkedSettings) {
              const settings = document.querySelector('#updateSettings[open]');
              if (!settings?.querySelector('[data-channel="stable"][aria-pressed="true"]') ||
                  !settings.textContent.includes('检查更新')) return false;
              window.checkedSettings = true;
              settings.close();
              return false;
            }
            if (!window.checkedOutlook) {
              const oauth = window.Foldmail.settings().oauth;
              if (!oauth.outlook || oauth.gmail) return false;
              document.querySelector('#welcome [data-provider="outlook"]').click();
              const dialog = document.querySelector('.fm-dialog');
              if (!dialog.textContent.includes('使用 Microsoft 继续') ||
                  /MICROSOFT_CLIENT|Entra|配置文件|重新读取配置/.test(dialog.textContent)) return false;
              window.checkedOutlook = true;
              dialog.close();
              return false;
            }
            if (!window.requestedReload) {
              document.querySelector('#welcome [data-provider="gmail"]').click();
              const reload = [...document.querySelectorAll('.fm-dialog button')]
                .find(el => el.textContent === '重新读取配置');
              if (!reload) return false;
              window.requestedReload = true;
              reload.click();
              return false;
            }
            if (!window.Foldmail.settings().oauth.outlook ||
                !document.querySelector('.fm-dialog')?.textContent.includes('使用 Google 继续')) return false;
            document.querySelector('.fm-dialog').close();
            window.sawWelcome = true;
            document.querySelector('#tryDemo').click();
          }
          return !!(window.sawWelcome && window.Foldmail?.settings().desktop && window.Foldmail.settings().available
          && window.Foldmail.snapshot().demo && !window.Foldmail.snapshot().busy
          && document.querySelectorAll('#accounts li').length === 3
          && document.querySelectorAll('#rows .row').length === 10
          && document.querySelectorAll('#rows .is-unread').length === 5
          && document.querySelector('#mail .mail-body')?.textContent.includes('东山岛')
          && document.querySelector('.mail-art img')?.naturalWidth > 0);
        })()
    """
    if phase == "offline":
        ready = """
            !!(window.Foldmail?.settings().desktop && !window.Foldmail.snapshot().demo
               && !window.Foldmail.snapshot().busy && window.Foldmail.snapshot().accounts[0]?.remembered
               && document.querySelectorAll('#rows .row').length === 1
               && document.querySelector('#mail .mail-body')?.textContent.includes('离线缓存正文')
               && document.querySelector('#bannerText')?.textContent.includes('模拟离线')
               && document.querySelector('#tStar')?.getAttribute('aria-pressed') === 'true')
        """

    def check():
        delegate = application.delegate()
        if not getattr(delegate, "window", None) or not delegate.window.isVisible():
            AppHelper.callLater(0.25, check)
            return
        # Start without a settings file. Only the subsequent Gmail reload sees these values.
        if phase == "welcome" and not main.CONFIG.exists():
            main.SUPPORT.mkdir(parents=True, exist_ok=True)
            main.CONFIG.write_text("GOOGLE_CLIENT_ID=simulated-id\nGOOGLE_CLIENT_SECRET=simulated-secret\n")
        delegate.web.evaluateJavaScript_completionHandler_(ready, checked)

    def checked(ok, error):
        if error or not ok:
            AppHelper.callLater(0.25, check)
            return
        service = application.delegate().service
        if phase == "welcome":
            key = service.request("connect", {"provider": "qq", "email": "test@qq.com",
                                              "password": "fake-code", "remember": True})["account"]["id"]
            service.request("inbox", {"accountId": key})
            service.request("patch", {"accountId": key, "id": "example", "fields": {"starred": True}})
        close = service.close

        def verify_shutdown():
            close()
            if service.closed.is_set() and service.cancel_login.is_set() and not service.session.accounts:
                marker.write_text("ok")

        service.close = verify_shutdown
        application.terminate_(None)

    AppHelper.callLater(0.25, check)


def smoke():
    with tempfile.TemporaryDirectory() as folder:
        bundle = Path(folder) / "Foldmail.app"
        marker = Path(folder) / "result"
        shutil.copytree("dist/Foldmail.app", bundle, symlinks=True)
        info = bundle / "Contents/Info.plist"
        metadata = plistlib.loads(info.read_bytes())
        metadata["CFBundleIdentifier"] = "com.foldmail.desktop.smoketest"
        info.write_bytes(plistlib.dumps(metadata))
        resources = bundle / "Contents/Resources"
        shutil.copyfile(__file__, resources / "macos_smoke.py")
        boot = resources / "__boot__.py"
        source = boot.read_text()
        assert source.endswith("\nrun()\n"), "Unexpected application entry point"
        boot.write_text(source.removesuffix("run()\n") + "import macos_smoke\nmacos_smoke.schedule()\nrun()\n")
        subprocess.run(["codesign", "--force", "--sign", "-", str(bundle)], check=True)
        for phase in ("welcome", "offline"):
            subprocess.run([str(bundle / "Contents/MacOS/Foldmail")], timeout=45, check=True,
                           env={**os.environ, "FOLDMAIL_SMOKE_PHASE": phase, "FOLDMAIL_SMOKE_RESULT": str(marker)})
            if not marker.exists() or marker.read_text() != "ok":
                raise SystemExit(f"Foldmail desktop check failed during {phase}")
            marker.unlink()
            print(f"Foldmail desktop check passed: {phase}")


if __name__ == "__main__":
    smoke()
