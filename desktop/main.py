"""AppKit host for the packaged Foldmail client."""
import json
import os
import threading
from pathlib import Path

import AppKit as Mac
import objc
from Foundation import NSDistributedNotificationCenter, NSMakeRect, NSMakeSize, NSObject, NSURL, NSUserDefaults
from PyObjCTools import AppHelper
from WebKit import WKWebView, WKWebViewConfiguration, WKWebsiteDataStore

import app
import providers
from desktop.service import CONFIG, SUPPORT, DesktopService, trusted_page
from desktop.vault import Vault


def menu_item(menu, title, selector, key="", target=None):
    item = Mac.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, selector, key)
    if target is not None:
        item.setTarget_(target)
    menu.addItem_(item)
    return item


def menu_bar(delegate):
    bar = Mac.NSMenu.alloc().initWithTitle_("Foldmail")

    def submenu(title):
        parent = Mac.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, None, "")
        bar.addItem_(parent)
        menu = Mac.NSMenu.alloc().initWithTitle_(title)
        parent.setSubmenu_(menu)
        return menu

    product = submenu("Foldmail")
    menu_item(product, "关于 Foldmail", "orderFrontStandardAboutPanel:")
    product.addItem_(Mac.NSMenuItem.separatorItem())
    menu_item(product, "设置…", "showSettings:", ",", delegate)
    menu_item(product, "管理邮箱…", "manageAccounts:", "", delegate)
    menu_item(product, "打开官方登录配置…", "editConfiguration:", "", delegate)
    product.addItem_(Mac.NSMenuItem.separatorItem())
    menu_item(product, "隐藏 Foldmail", "hide:", "h")
    menu_item(product, "退出 Foldmail", "terminate:", "q")
    mail = submenu("邮件")
    menu_item(mail, "写信", "newMessage:", "n", delegate)
    menu_item(mail, "收取邮件", "receiveMail:", "r", delegate)
    menu_item(mail, "添加邮箱…", "addAccount:", "", delegate)
    edit = submenu("编辑")
    for title, action, key in [
        ("撤销", "undo:", "z"), ("重做", "redo:", "Z"), ("剪切", "cut:", "x"),
        ("复制", "copy:", "c"), ("粘贴", "paste:", "v"), ("全选", "selectAll:", "a"),
    ]:
        menu_item(edit, title, action, key)
    menu_item(edit, "搜索邮件", "findMessage:", "f", delegate)
    window = submenu("窗口")
    menu_item(window, "最小化", "performMiniaturize:", "m")
    menu_item(window, "缩放", "performZoom:")
    menu_item(window, "关闭窗口", "performClose:", "w")
    menu_item(window, "显示收件箱", "showInbox:", "1", delegate)
    Mac.NSApplication.sharedApplication().setWindowsMenu_(window)
    return bar


class FoldmailDelegate(NSObject, protocols=[objc.protocolNamed("WKUIDelegate")]):
    def applicationDidFinishLaunching_(self, notification):
        self.service = DesktopService(lambda url: AppHelper.callAfter(self.openURL, url),
                                      vault=Vault(SUPPORT / "Mailboxes"),
                                      preferences=NSUserDefaults.standardUserDefaults(), config=CONFIG)
        try:
            if CONFIG.is_file():
                self.service.reload_configuration()
        except (OSError, app.RequestError):
            self.alert("无法读取官方登录配置。请确认配置文件是 UTF-8 纯文本。其他登录方式仍可使用。")
        screen = Mac.NSScreen.mainScreen().visibleFrame()
        frame = NSMakeRect(0, 0, min(1360, screen.size.width - 48), min(860, screen.size.height - 72))
        style = (Mac.NSWindowStyleMaskTitled | Mac.NSWindowStyleMaskClosable
                 | Mac.NSWindowStyleMaskMiniaturizable | Mac.NSWindowStyleMaskResizable)
        self.window = Mac.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            frame, style, Mac.NSBackingStoreBuffered, False)
        self.window.setDelegate_(self)
        self.window.setTitle_("Foldmail")
        self.window.setReleasedWhenClosed_(False)
        self.window.setContentMinSize_(NSMakeSize(780, 540))
        self.window.center()
        self.window.setFrameAutosaveName_("FoldmailInbox")
        config = WKWebViewConfiguration.alloc().init()
        config.setWebsiteDataStore_(WKWebsiteDataStore.nonPersistentDataStore())
        config.userContentController().addScriptMessageHandler_name_(self, "foldmail")
        self.web = WKWebView.alloc().initWithFrame_configuration_(self.window.contentView().bounds(), config)
        self.web.setUIDelegate_(self)
        NSDistributedNotificationCenter.defaultCenter().addObserver_selector_name_object_(
            self, "screenLocked:", "com.apple.screenIsLocked", None)
        NSDistributedNotificationCenter.defaultCenter().addObserver_selector_name_object_(
            self, "screenUnlocked:", "com.apple.screenIsUnlocked", None)
        self.web.setAutoresizingMask_(Mac.NSViewWidthSizable | Mac.NSViewHeightSizable)
        self.window.setContentView_(self.web)
        self.window.makeFirstResponder_(self.web)
        self.web.loadFileURL_allowingReadAccessToURL_(
            NSURL.fileURLWithPath_(str(app.PUBLIC / "index.html")), NSURL.fileURLWithPath_(str(app.PUBLIC)))
        self.showInbox_(None)

    def windowWillClose_(self, notification):
        self.service.reader.device.visible = False
        self.service.transfer.hide()

    def windowDidMiniaturize_(self, notification):
        self.service.reader.device.visible = False
        self.service.transfer.hide()

    def windowDidDeminiaturize_(self, notification):
        self.service.reader.device.visible = True

    def applicationDidHide_(self, notification):
        self.service.reader.device.visible = False
        self.service.transfer.hide()

    def applicationDidUnhide_(self, notification):
        self.service.reader.device.visible = self.window.isVisible() and not self.window.isMiniaturized()

    @objc.typedSelector(b"v@:@")
    def screenLocked_(self, notification):
        self.service.transfer.screen_locked(True)

    @objc.typedSelector(b"v@:@")
    def screenUnlocked_(self, notification):
        self.service.transfer.screen_locked(False)

    def applicationWillTerminate_(self, notification):
        NSDistributedNotificationCenter.defaultCenter().removeObserver_(self)
        self.service.close()
        self.web.configuration().userContentController().removeScriptMessageHandlerForName_("foldmail")

    @objc.typedSelector(objc._C_NSBOOL + b"@:@" + objc._C_NSBOOL)
    def applicationShouldHandleReopen_hasVisibleWindows_(self, application, visible):
        self.showInbox_(None)
        return True

    @objc.IBAction
    def showInbox_(self, sender):
        if self.window.isMiniaturized():
            self.window.deminiaturize_(None)
        self.service.reader.device.visible = True
        self.window.makeKeyAndOrderFront_(None)
        Mac.NSApplication.sharedApplication().activateIgnoringOtherApps_(True)

    @objc.python_method
    def command(self, name):
        self.showInbox_(None)
        self.web.evaluateJavaScript_completionHandler_(
            "window.foldmailMenu?.(" + json.dumps(name) + ")", None)

    @objc.IBAction
    def newMessage_(self, sender):
        self.command("compose")

    @objc.IBAction
    def receiveMail_(self, sender):
        self.command("refresh")

    @objc.IBAction
    def findMessage_(self, sender):
        self.command("search")

    @objc.IBAction
    def showSettings_(self, sender):
        self.command("settings")

    @objc.IBAction
    def manageAccounts_(self, sender):
        self.command("manage")

    @objc.IBAction
    def addAccount_(self, sender):
        self.command("add")

    @objc.IBAction
    def editConfiguration_(self, sender):
        try:
            SUPPORT.mkdir(parents=True, exist_ok=True, mode=0o700)
            if not CONFIG.exists():
                with CONFIG.open("x", encoding="utf-8") as output:
                    os.fchmod(output.fileno(), 0o600)
                    output.write((app.ROOT / "settings.example").read_text(encoding="utf-8"))
            if not Mac.NSWorkspace.sharedWorkspace().openFile_withApplication_(str(CONFIG), "TextEdit"):
                Mac.NSWorkspace.sharedWorkspace().activateFileViewerSelectingURLs_(
                    [NSURL.fileURLWithPath_(str(CONFIG))])
        except OSError:
            self.alert("无法打开配置文件，请确认当前用户可以写入应用支持目录。")

    @objc.python_method
    def alert(self, text):
        alert = Mac.NSAlert.alloc().init()
        alert.setMessageText_("Foldmail")
        alert.setInformativeText_(text)
        alert.runModal()

    @objc.python_method
    def openURL(self, url):
        if not Mac.NSWorkspace.sharedWorkspace().openURL_(NSURL.URLWithString_(url)):
            self.service.cancel_login.set()
            self.alert("无法打开系统浏览器，请检查默认浏览器设置。")

    def webView_runOpenPanelWithParameters_initiatedByFrame_completionHandler_(self, web, params, frame, done):
        url = frame.request().URL()
        if not url or not trusted_page(frame.isMainFrame(), str(url.absoluteString())):
            done(None)
            return
        panel = Mac.NSOpenPanel.openPanel()
        panel.setCanChooseDirectories_(False)
        panel.setAllowsMultipleSelection_(False)
        panel.setAllowedFileTypes_(["png", "jpg", "jpeg"])
        panel.beginSheetModalForWindow_completionHandler_(
            self.window, lambda result: done(panel.URLs() if result == Mac.NSModalResponseOK else None))

    @objc.typedSelector(b"v@:@@")
    def userContentController_didReceiveScriptMessage_(self, controller, message):
        frame = message.frameInfo()
        url = frame.request().URL()
        if not url or not trusted_page(frame.isMainFrame(), str(url.absoluteString())):
            return
        raw = message.body()
        if not isinstance(raw, str) or len(raw) > 512 * 1024:
            return
        try:
            packet = json.loads(raw)
            key, method, data = packet["id"], packet["method"], packet["data"]
            if type(key) is not int or not isinstance(method, str) or not isinstance(data, dict):
                return
        except (ValueError, TypeError, KeyError):
            return
        if method == "editConfiguration":
            self.editConfiguration_(None)
            self.respond(key, {}, None, False)
            return
        if method == "badge":
            count = data.get("count")
            if type(count) is int and 0 <= count <= 10000:
                Mac.NSApplication.sharedApplication().dockTile().setBadgeLabel_(str(count) if count else None)
            self.respond(key, {}, None, False)
            return
        threading.Thread(target=self.processRequest, args=(key, method, data), daemon=True).start()

    @objc.python_method
    def processRequest(self, key, method, data):
        result, error = None, None
        try:
            result = self.service.request(method, data)
        except (providers.ProviderError, app.RequestError) as exc:
            error = str(exc)
        except Exception:
            error = "操作未完成，请检查邮箱设置和网络连接。"
        AppHelper.callAfter(self.respond, key, result, error, method in ("oauth", "transferLogin"))

    @objc.python_method
    def respond(self, key, result, error, activate):
        if self.service.closed.is_set():
            return
        current = self.web.URL()
        if not current or not trusted_page(True, str(current.absoluteString())):
            return
        if activate:
            self.showInbox_(None)
        packet = json.dumps([key, result, error], ensure_ascii=False, separators=(",", ":"))
        self.web.evaluateJavaScript_completionHandler_("window.foldmailReceive(..." + packet + ")", None)


def run():
    application = Mac.NSApplication.sharedApplication()
    application.setActivationPolicy_(Mac.NSApplicationActivationPolicyRegular)
    delegate = FoldmailDelegate.alloc().init()
    application.setDelegate_(delegate)
    application.setMainMenu_(menu_bar(delegate))
    application.run()
