package com.foldmail.android;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.graphics.Color;
import android.graphics.Insets;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.view.Gravity;
import android.view.View;
import android.view.WindowInsets;
import android.webkit.CookieManager;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.ProgressBar;
import android.widget.TextView;

import androidx.activity.ComponentActivity;
import androidx.activity.result.ActivityResultLauncher;
import androidx.activity.result.contract.ActivityResultContracts;
import androidx.core.content.ContextCompat;
import androidx.webkit.JavaScriptReplyProxy;
import androidx.webkit.WebViewCompat;
import androidx.webkit.WebViewFeature;

import com.chaquo.python.PyObject;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.util.Collections;
import java.util.HashMap;
import java.util.Map;

public final class MainActivity extends ComponentActivity {
    private static final String ORIGIN = "https://appassets.androidplatform.net";
    private static final String HOME = ORIGIN + "/index.html";
    private static final String POLICY = "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            + "img-src 'self' data:; base-uri 'none'; frame-src 'none'; form-action 'none'; frame-ancestors 'none'";
    private MailSession session;
    final ActivityResultLauncher<String> notificationPermission = registerForActivityResult(
            new ActivityResultContracts.RequestPermission(), granted -> session.device.notifications.complete(granted));
    private boolean pageReady;
    private boolean openInbox;
    private TransferScanner scanner;
    private final BroadcastReceiver screenOff = new BroadcastReceiver() {
        @Override public void onReceive(Context context, Intent intent) {
            if (Intent.ACTION_SCREEN_OFF.equals(intent.getAction())) {
                scanner.cancel();
                session.screenOff();
            }
        }
    };
    private FrameLayout root;
    private volatile boolean closed;
    private boolean backing;
    WebView web;
    PyObject bridge;

    @Override protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        openInbox = saved == null ? MailNotifications.OPEN_INBOX.equals(getIntent().getAction())
                : saved.getBoolean("openInbox");
        root = new FrameLayout(this);
        root.setBackgroundColor(Color.WHITE);
        if (Build.VERSION.SDK_INT >= 30) {
            getWindow().setDecorFitsSystemWindows(false);
            root.setOnApplyWindowInsetsListener((v, insets) -> {
                Insets safe = insets.getInsets(WindowInsets.Type.systemBars()
                        | WindowInsets.Type.displayCutout() | WindowInsets.Type.ime());
                v.setPadding(safe.left, safe.top, safe.right, safe.bottom);
                return WindowInsets.CONSUMED;
            });
        }
        setContentView(root);
        root.addView(new ProgressBar(this), new FrameLayout.LayoutParams(-2, -2, Gravity.CENTER));
        if (Build.VERSION.SDK_INT >= 33) {
            getOnBackInvokedDispatcher().registerOnBackInvokedCallback(
                    android.window.OnBackInvokedDispatcher.PRIORITY_DEFAULT, this::goBack);
        }
        session = MailSession.attach(this);
        scanner = new TransferScanner(this);
        ContextCompat.registerReceiver(this, screenOff, new IntentFilter(Intent.ACTION_SCREEN_OFF),
                ContextCompat.RECEIVER_NOT_EXPORTED);
        session.start(getApplicationContext(), backend -> runOnUiThread(() -> {
            if (closed) return;
            if (backend == null) {
                showFailure("邮件服务无法启动。请检查可用存储空间并重新打开 Foldmail。");
                return;
            }
            bridge = backend;
            if (!session.awaitingLogin()) {
                showMailbox();
                return;
            }
            // The original page was destroyed while the user was in the browser.
            Button cancel = new Button(this);
            cancel.setText("等待授权… 取消登录");
            cancel.setOnClickListener(v -> {
                session.device.cancelled = true;
                cancel.setEnabled(false);
            });
            root.removeAllViews();
            root.addView(cancel, new FrameLayout.LayoutParams(-2, -2, Gravity.CENTER));
            session.afterLogin(() -> runOnUiThread(() -> {
                if (!closed) showMailbox();
            }));
        }));
    }

    private void showFailure(String message) {
        if (closed) return;
        TextView notice = new TextView(this);
        notice.setGravity(Gravity.CENTER);
        notice.setPadding(48, 48, 48, 48);
        notice.setText(message);
        root.removeAllViews();
        root.addView(notice);
    }

    private void showMailbox() {
        if (!WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_LISTENER)) {
            showFailure("请更新 Android System WebView 或 Chrome 后重新打开 Foldmail。");
            return;
        }
        web = new WebView(this);
        web.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS);
        web.setSaveEnabled(false);
        WebSettings settings = web.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        settings.setBlockNetworkLoads(true);
        settings.setSupportMultipleWindows(false);
        settings.setJavaScriptCanOpenWindowsAutomatically(false);
        settings.setGeolocationEnabled(false);
        settings.setCacheMode(WebSettings.LOAD_NO_CACHE);
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        CookieManager.getInstance().setAcceptCookie(false);
        web.setDownloadListener((url, agent, disposition, mime, length) -> {});
        web.setWebViewClient(new WebViewClient() {
            @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                return true;
            }

            @Override public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
                return asset(request);
            }

            @Override public void onPageFinished(WebView view, String url) {
                if (HOME.equals(url) && !closed) {
                    view.setVisibility(View.VISIBLE);
                    pageReady = true;
                    deliverInboxEvents();
                }
            }
        });
        WebViewCompat.addWebMessageListener(web, "foldmailAndroid", Collections.singleton(ORIGIN),
                (view, message, origin, mainFrame, reply) -> {
                    if (closed || !mainFrame || !ORIGIN.equals(origin.toString()) || !HOME.equals(view.getUrl())) return;
                    String packet = message.getData();
                    if (packet == null || packet.length() > 512 * 1024) return;
                    try {
                        JSONObject request = new JSONObject(packet);
                        String method = request.getString("method");
                        if ("cancelLogin".equals(method)) {
                            // Signal the active login now. A queued cancellation could hit a later attempt.
                            session.device.cancelled = true;
                            reply.postMessage("[" + request.getLong("id") + ",{},null]");
                            return;
                        }
                        if ("setReceiveSettings".equals(method)) {
                            JSONObject data = request.optJSONObject("data");
                            session.saveReceiving(data != null && data.optBoolean("notifications"),
                                    () -> respond(method, packet, reply, null));
                            return;
                        }
                        if ("transferScan".equals(method)) {
                            JSONObject data = request.optJSONObject("data");
                            String source = data != null && data.length() == 1 ? data.optString("source") : "";
                            if (session.device.transferVisible() && ("camera".equals(source) || "image".equals(source))) {
                                scanner.start(source, scanned -> {
                                    if (!closed) session.dispatch(method, () -> respond(method, packet, reply, scanned));
                                });
                                return;
                            }
                        }
                        if (!session.dispatch(method, () -> respond(method, packet, reply, null))) {
                            reply.postMessage("[" + request.getLong("id") + ",null,\"请先完成或取消当前登录。\"]");
                        }
                    } catch (JSONException ignored) { /* Invalid requests have no reply channel. */ }
                });
        root.removeAllViews();
        root.addView(web);
        web.loadUrl(HOME);
    }

    @Override protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        if (MailNotifications.OPEN_INBOX.equals(intent.getAction())) {
            openInbox = true;
            deliverInboxEvents();
        }
    }

    @Override protected void onSaveInstanceState(Bundle out) {
        out.putBoolean("openInbox", openInbox);
        super.onSaveInstanceState(out);
    }

    void deliverInboxEvents() {
        if (closed || !pageReady || session.device.activity() != this
                || !session.device.readerVisible() || !HOME.equals(web.getUrl())) return;
        boolean changed = Device.takeInboxChange();
        if (!changed && !openInbox) return;
        String events = (changed ? "window.dispatchEvent(new Event('foldmailInboxChanged'));" : "")
                + (openInbox ? "window.foldmailMenu('inbox');" : "");
        openInbox = false;
        // The WebView can finish loading before the encrypted account list has been restored.
        web.evaluateJavascript("(()=>{const deliver=()=>{" + events + "};"
                + "if(!Foldmail.snapshot().starting)return deliver();"
                + "const off=Foldmail.subscribe(()=>{if(!Foldmail.snapshot().starting){off();deliver()}})})()", null);
    }

    private WebResourceResponse asset(WebResourceRequest request) {
        Uri uri = request.getUrl();
        String path = uri.getPath();
        if ("GET".equals(request.getMethod()) && path != null
                && uri.toString().equals(ORIGIN + path)
                && (!request.isForMainFrame() || "/index.html".equals(path))
                && path.matches("/(index\\.html|logo\\.svg|[a-z-]+(?:\\.min)?\\.(?:js|css)|assets/[a-zA-Z0-9_-]+\\.(?:svg|jpg))")) {
            String type = path.endsWith(".js") ? "application/javascript" : path.endsWith(".css") ? "text/css"
                    : path.endsWith(".html") ? "text/html" : path.endsWith(".svg") ? "image/svg+xml" : "image/jpeg";
            Map<String, String> headers = new HashMap<>();
            headers.put("Content-Security-Policy", POLICY);
            headers.put("Cache-Control", "no-store");
            headers.put("X-Content-Type-Options", "nosniff");
            try {
                return new WebResourceResponse(type, path.endsWith(".jpg") ? null : "UTF-8", 200, "OK", headers,
                        getAssets().open(path.substring(1)));
            } catch (IOException ignored) { /* Missing assets must not fall through to the network. */ }
        }
        return new WebResourceResponse("text/plain", "UTF-8", 403, "Forbidden",
                Collections.emptyMap(), new ByteArrayInputStream(new byte[0]));
    }

    private void respond(String method, String packet, JavaScriptReplyProxy reply, String scanned) {
        // A submitted edit belongs to the service even if its page has gone away.
        try {
            PyObject result = bridge.callAttr("reply", packet, scanned);
            if (result == null) return;
            String json = result.toJava(String.class);
            runOnUiThread(() -> {
                if (!closed && HOME.equals(web.getUrl())) {
                    reply.postMessage(json);
                } else if ("downloadUpdate".equals(method)
                        && session.device.activity() instanceof MainActivity current
                        && current != this && !current.closed && current.web != null
                        && HOME.equals(current.web.getUrl())) {
                    // The new page owns a different request sequence. Only tell it to refresh.
                    current.web.evaluateJavascript("window.dispatchEvent(new Event('foldmailUpdateReady'))", null);
                }
            });
        } catch (RuntimeException failure) {
            runOnUiThread(() -> showFailure("邮件服务中断，请重新打开 Foldmail。"));
        }
    }

    void goBack() {
        if (closed || backing) return;
        if (web == null) { finish(); return; }
        backing = true;
        web.evaluateJavascript("typeof window.foldmailBack === 'function' && window.foldmailBack()", result -> {
            if ("false".equals(result) && !closed) {
                session.finishAfterWrites(() -> runOnUiThread(() -> {
                    if (!closed) finish();
                }));
            } else {
                backing = false;
            }
        });
    }

    @Override public void onBackPressed() { goBack(); }

    @Override protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (session != null) session.device.googleAuth.onResult(requestCode, resultCode, data);
    }

    @Override protected void onPause() {
        session.device.setVisible(this, false);
        scanner.pause();
        session.hide();
        if (web != null) web.onPause();
        super.onPause();
    }

    @Override protected void onResume() {
        super.onResume();
        if (session != null) session.device.setVisible(this, true);
        if (web != null) web.onResume();
        scanner.resume();
        deliverInboxEvents();
    }

    @Override protected void onDestroy() {
        closed = true;
        unregisterReceiver(screenOff);
        scanner.close();
        if (session != null) session.device.setVisible(this, false);
        root.removeAllViews();
        if (web != null) web.destroy();
        session.detach(this);
        super.onDestroy();
    }
}
