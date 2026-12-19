package com.foldmail.android;

import android.annotation.TargetApi;
import android.accounts.Account;
import android.accounts.AccountManager;
import android.app.Activity;
import android.app.Instrumentation;
import android.app.PendingIntent;
import android.app.UiAutomation;
import android.accessibilityservice.AccessibilityService;
import android.view.accessibility.AccessibilityNodeInfo;
import android.content.ContentResolver;
import android.content.ContentUris;
import android.content.Context;
import android.content.Intent;
import android.database.Cursor;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.Uri;
import android.os.Build;
import android.os.SystemClock;
import android.provider.MediaStore;
import android.webkit.WebView;

import androidx.test.core.app.ActivityScenario;
import androidx.test.ext.junit.runners.AndroidJUnit4;
import androidx.test.platform.app.InstrumentationRegistry;
import com.chaquo.python.Python;
import com.google.android.gms.tasks.TaskCompletionSource;

import org.json.JSONObject;
import org.junit.Test;
import org.junit.runner.RunWith;
import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.List;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.CyclicBarrier;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;

import static org.junit.Assert.*;

@RunWith(AndroidJUnit4.class)
public class PhoneTest {
    static String js(ActivityScenario<MainActivity> screen, String expression) throws Exception {
        ArrayBlockingQueue<String> result = new ArrayBlockingQueue<>(1);
        screen.onActivity(activity -> {
            WebView web = activity.web;
            if (web == null) result.add("null");
            else web.evaluateJavascript(expression, value -> result.offer(value == null ? "null" : value));
        });
        return result.poll(5, TimeUnit.SECONDS);
    }

    static void await(ActivityScenario<MainActivity> screen, String check) throws Exception {
        long end = SystemClock.elapsedRealtime() + 30000;
        do {
            if ("true".equals(js(screen, "!!(" + check + ")"))) return;
            SystemClock.sleep(200);
        } while (SystemClock.elapsedRealtime() < end);
        if (Python.isStarted()) Python.getInstance().getModule("android_backend");
        String state = js(screen, "[document.readyState,window.foldmailPlatform,typeof window.foldmailAndroid,"
                + "window.Foldmail?.snapshot().starting,document.querySelectorAll('.row-main').length,"
                + "document.querySelector('#bannerText')?.textContent,document.querySelector('.fm-error')?.textContent,"
                + "document.querySelector('.mail-rich')?.shadowRoot?.querySelector('.fm-bar')?.textContent]");
        fail("Phone state not reached: " + check + ", debug fixture state: " + state);
    }

    @Test public void slowNetworkDoesNotBlockCancelOrReviveClosedStorage() throws Exception {
        CountDownLatch started = new CountDownLatch(6);
        CountDownLatch release = new CountDownLatch(1);
        AtomicReference<MailSession> old = new AtomicReference<>();
        AtomicReference<com.chaquo.python.PyObject> backend = new AtomicReference<>();
        try {
            try (ActivityScenario<MainActivity> screen = ActivityScenario.launch(MainActivity.class)) {
                await(screen, "window.Foldmail?.snapshot().welcome");
                screen.onActivity(activity -> {
                    backend.set(activity.bridge);
                    old.set(MailSession.attach(activity));
                    for (int i = 0; i < 6; ++i) {
                        old.get().dispatch("inbox", () -> {
                            started.countDown();
                            try {
                                release.await(90, TimeUnit.SECONDS);
                            } catch (InterruptedException ex) {
                                Thread.currentThread().interrupt();
                            }
                        });
                    }
                });
                assertTrue(started.await(10, TimeUnit.SECONDS));
                Python.getInstance().getModule("device_fixture").callAttr("install", backend.get());
                js(screen, "document.querySelector('#welcome [data-provider=outlook]').click()");
                js(screen, "document.querySelector('.fm-dialog .fm-primary').click()");
                Python.getInstance().getModule("device_fixture").callAttr("browser_opened");
                js(screen, "document.querySelector('.fm-dialog .fm-secondary:not([hidden])').click()");
                await(screen, "document.querySelector('.fm-error')?.textContent.includes('已取消')");
                assertTrue(old.get().device.isLoginCancelled());
            }
            try (ActivityScenario<MainActivity> screen = ActivityScenario.launch(MainActivity.class)) {
                await(screen, "window.Foldmail?.snapshot().welcome");
                try {
                    old.get().device.saveRecord("abcdefghijklmnopqrstuv", "{}");
                    fail("Old session was able to write after a new session started");
                } catch (java.io.IOException expected) { /* Retired device. */ }
            }
        } finally {
            release.countDown();
        }
    }

    @Test public void loginHistoryAndOfflineRelaunch() throws Exception {
        Instrumentation inst = InstrumentationRegistry.getInstrumentation();
        File directory = new File(inst.getTargetContext().getNoBackupFilesDir(), "mailboxes");
        try (ActivityScenario<MainActivity> screen = ActivityScenario.launch(MainActivity.class)) {
            await(screen, "window.Foldmail?.snapshot().welcome && window.foldmailPlatform === 'android'");
            AtomicReference<MainActivity> ref = new AtomicReference<>();
            screen.onActivity(ref::set);
            Python.getInstance().getModule("device_fixture").callAttr("install", ref.get().bridge);
            js(screen, "document.getElementById('tryDemo').click()");
            await(screen, "document.querySelectorAll('.row-main').length===10");
            js(screen, "document.querySelector('.row-main').click()");
            await(screen, "document.querySelector('#app').classList.contains('view-read')");
            screen.onActivity(MainActivity::goBack);
            await(screen, "!document.querySelector('#app').classList.contains('view-read')");
            screen.onActivity(MainActivity::goBack);
            await(screen, "Foldmail.snapshot().welcome");
            assertEquals("false", js(screen, "window.foldmailBack()"));
            js(screen, "document.querySelector('#welcome [data-provider=outlook]').click()");
            js(screen, "document.querySelector('.fm-dialog .fm-primary').click()");
            Python.getInstance().getModule("device_fixture").callAttr("browser_opened");
            // Android can destroy the screen while its browser is in front.
            screen.recreate();
            Python.getInstance().getModule("device_fixture").callAttr("approve");
            await(screen, "window.Foldmail && !Foldmail.snapshot().busy && Foldmail.snapshot().accounts[0]?.remembered && document.getElementById('loadMore')");
            js(screen, "document.getElementById('loadMore').click()");
            await(screen, "document.querySelectorAll('.row-main').length === 2 && !document.getElementById('loadMore')");
            js(screen, "document.querySelectorAll('.row-main')[1].click()");
            String rich = "document.querySelector('.mail-rich')?.shadowRoot";
            await(screen, rich + "?.querySelector('h1')?.textContent === '设备上的邮件'");
            await(screen, rich + "?.querySelector('img')?.naturalWidth === 24");
            assertEquals("true", js(screen, "getComputedStyle(" + rich
                    + ".querySelector('td')).backgroundColor === 'rgb(20, 83, 45)'"));
            js(screen, "foldmailRequest('setImageSettings',{autoImages:false}).then(r => window.savedImages = r.autoImages)");
            await(screen, "window.savedImages === false");
            assertEquals("true", js(screen, "document.getElementById('mode').hidden"));
            js(screen, "Foldmail.send({accountId:Foldmail.snapshot().accounts[0].id,to:'test@example.org',"
                    + "subject:'测试发送',body:'模拟正文'})");
            await(screen, "Foldmail.snapshot().messages.some(m => m.folder === 'sent' && m.subject === '测试发送')");
            Python.getInstance().getModule("device_fixture").callAttr("disconnect_network");
            js(screen, "Foldmail.patch(Foldmail.snapshot().accounts[0].id,'earlier',{starred:true})");
        }
        File[] files = directory.listFiles((dir, name) -> name.endsWith(".vault"));
        assertNotNull(files);
        assertEquals(1, files.length);
        String encrypted = new String(Files.readAllBytes(files[0].toPath()), StandardCharsets.UTF_8);
        assertFalse(encrypted.contains("fixture-refresh-secret"));
        assertFalse(encrypted.contains("fixture@example.org"));
        assertFalse(encrypted.contains("设备上的邮件"));
        try (ActivityScenario<MainActivity> screen = ActivityScenario.launch(MainActivity.class)) {
            await(screen, "window.Foldmail && !Foldmail.snapshot().busy && Foldmail.snapshot().messages.length===3 "
                    + "&& Foldmail.snapshot().messages.some(m => m.id === 'earlier' && m.starred) "
                    + "&& document.querySelector('#bannerText').textContent.includes('模拟离线')");
            Device device = deviceOf(screen);
            assertFalse(device.autoImages());
            device.setAutoImages(true);
            js(screen, "document.querySelectorAll('.row-main')[1].click()");
            await(screen, "document.querySelector('.mail-rich')?.shadowRoot?.querySelector('img')?.naturalWidth === 24");
            js(screen, "Foldmail.disconnect(Foldmail.snapshot().accounts[0].id)");
            await(screen, "Foldmail.snapshot().welcome");
            assertFalse(files[0].exists());
        }
    }

    @TargetApi(29)
    private void checkPublishedDownload(Device device) throws Exception {
        byte[] expected = "apk-bytes".getBytes(StandardCharsets.UTF_8);
        String temp = device.newUpdateFile();
        Uri item = null;
        try {
            try (FileOutputStream output = new FileOutputStream(temp)) {
                output.write(expected);
            }
            String name = device.publishUpdate(temp, "Foldmail-0.3.4-beta.2.apk");
            assertTrue(name.endsWith(".apk"));
            ContentResolver resolver = InstrumentationRegistry.getInstrumentation().getTargetContext()
                    .getContentResolver();
            Uri collection = MediaStore.Downloads.getContentUri(MediaStore.VOLUME_EXTERNAL_PRIMARY);
            try (Cursor cursor = resolver.query(collection, new String[]{
                    MediaStore.MediaColumns._ID, MediaStore.MediaColumns.IS_PENDING},
                    MediaStore.MediaColumns.DISPLAY_NAME + "=?", new String[]{name}, null)) {
                assertNotNull(cursor);
                assertTrue(cursor.moveToFirst());
                assertEquals(0, cursor.getInt(
                        cursor.getColumnIndexOrThrow(MediaStore.MediaColumns.IS_PENDING)));
                item = ContentUris.withAppendedId(collection, cursor.getLong(
                        cursor.getColumnIndexOrThrow(MediaStore.MediaColumns._ID)));
            }
            try (InputStream input = resolver.openInputStream(item)) {
                assertNotNull(input);
                byte[] actual = new byte[expected.length];
                int offset = 0;
                while (offset < actual.length) {
                    int read = input.read(actual, offset, actual.length - offset);
                    if (read < 0) break;
                    offset += read;
                }
                assertEquals(expected.length, offset);
                assertArrayEquals(expected, actual);
            }
        } finally {
            if (item != null) {
                InstrumentationRegistry.getInstrumentation().getTargetContext().getContentResolver()
                        .delete(item, null, null);
            }
            new File(temp).delete();
        }
    }

    private static final class FakeGoogleGateway implements GoogleAuth.Gateway {
        final ArrayBlockingQueue<Integer> chooserRequests = new ArrayBlockingQueue<>(8);
        final ArrayBlockingQueue<Integer> authRequests = new ArrayBlockingQueue<>(8);
        final List<String> cleared = Collections.synchronizedList(new ArrayList<>());
        final List<Account> accounts = Collections.synchronizedList(new ArrayList<>());
        final List<List<String>> scopesSeen = Collections.synchronizedList(new ArrayList<>());
        final List<String> log = Collections.synchronizedList(new ArrayList<>());
        final AtomicInteger intentCalls = new AtomicInteger();
        volatile boolean available = true;
        volatile boolean echoAccount;
        volatile String clearError;
        volatile String launchError;
        volatile GoogleAuth.Result authorizeResult = GoogleAuth.Result.error("failed");
        volatile GoogleAuth.Result intentResult = GoogleAuth.Result.error("failed");
        volatile CyclicBarrier authorizeBarrier;

        @Override public boolean available(Context context) {
            log.add("available");
            return available;
        }

        @Override public String clearToken(Context context, String token, long timeoutMs) {
            log.add("clear");
            cleared.add(token);
            return clearError;
        }

        @Override public GoogleAuth.Result authorize(Context context, Account account, List<String> scopes,
                                                    long timeoutMs) {
            log.add("authorize");
            accounts.add(account);
            scopesSeen.add(new ArrayList<>(scopes));
            CyclicBarrier barrier = authorizeBarrier;
            if (barrier != null) {
                try {
                    barrier.await(5, TimeUnit.SECONDS);
                } catch (InterruptedException failure) {
                    Thread.currentThread().interrupt();
                } catch (Exception failure) {
                    // Keep going so a concurrency regression still fails an assertion.
                }
            }
            if (echoAccount) {
                return GoogleAuth.Result.token("token-" + account.name,
                        Arrays.asList(GoogleAuth.SCOPE_READ, GoogleAuth.SCOPE_SEND), account.name);
            }
            return authorizeResult;
        }

        @Override public GoogleAuth.Result fromIntent(Context context, Intent data) {
            log.add("fromIntent");
            intentCalls.incrementAndGet();
            return intentResult;
        }

        @Override public Intent chooserIntent() {
            log.add("chooserIntent");
            return new Intent("com.foldmail.test.CHOOSER");
        }

        @Override public String startChooser(Activity activity, Intent intent, int requestCode) {
            log.add("startChooser");
            chooserRequests.offer(requestCode);
            return launchError;
        }

        @Override public String startAuthorization(Activity activity, PendingIntent pending, int requestCode) {
            log.add("startAuthorization");
            authRequests.offer(requestCode);
            return launchError;
        }
    }

    private static Device deviceOf(ActivityScenario<MainActivity> screen) {
        AtomicReference<Device> device = new AtomicReference<>();
        screen.onActivity(activity -> device.set(MailSession.attach(activity).device));
        return device.get();
    }

    private static Intent accountIntent(String email) {
        Intent data = new Intent();
        data.putExtra(AccountManager.KEY_ACCOUNT_NAME, email);
        data.putExtra(AccountManager.KEY_ACCOUNT_TYPE, "com.google");
        return data;
    }

    private static PendingIntent pendingIntent(Activity activity) {
        return PendingIntent.getActivity(activity, 0, new Intent(activity, MainActivity.class),
                PendingIntent.FLAG_IMMUTABLE);
    }

    private static void deliver(ActivityScenario<MainActivity> screen, int requestCode, int resultCode,
                                Intent data) {
        screen.onActivity(activity -> activity.onActivityResult(requestCode, resultCode, data));
    }

    // Exercise the actual Android resolver and socket descriptor handoff on the CI
    // network. Only the test adapter substitutes a regular Network for a VPN.
    public static final class BoundImageDevice {
        private final Network network;
        volatile boolean bound;

        BoundImageDevice(Network network) {
            this.network = network;
        }

        public Network imageVpn() {
            return network;
        }

        public boolean bindImageVpn(Network selected, int fd) throws Exception {
            if (!network.equals(selected)) return false;
            Device.bindSocket(selected, fd);
            bound = true;
            return true;
        }
    }

    @Test public void imageSocketCanBeBoundWithoutAllowingAnOrdinaryNetworkAsVpn() throws Exception {
        try (ActivityScenario<MainActivity> screen = ActivityScenario.launch(MainActivity.class)) {
            await(screen, "window.Foldmail?.snapshot().welcome");
            Device device = deviceOf(screen);
            Context context = InstrumentationRegistry.getInstrumentation().getTargetContext();
            Network active = context.getSystemService(ConnectivityManager.class).getActiveNetwork();
            assertNotNull(active);
            assertNull(device.imageVpn());
            assertFalse(device.bindImageVpn(active, -1));
            BoundImageDevice adapter = new BoundImageDevice(active);
            Python.getInstance().getModule("device_fixture").callAttr("check_bound_image", adapter);
            assertTrue(adapter.bound);
        }
    }

    @Test public void gmailFromWelcomeUsesNativeBridgeAndReceivesMail() throws Exception {
        try (ActivityScenario<MainActivity> screen = ActivityScenario.launch(MainActivity.class)) {
            await(screen, "window.Foldmail?.snapshot().welcome");
            Device device = deviceOf(screen);
            GoogleAuth.Gateway original = device.googleAuth.gateway;
            FakeGoogleGateway fake = new FakeGoogleGateway();
            fake.authorizeResult = GoogleAuth.Result.token("fixture-google-token",
                    GoogleAuth.SCOPES, "chosen@example.org");
            device.googleAuth.gateway = fake;
            com.chaquo.python.PyObject fixture = Python.getInstance().getModule("device_fixture");
            com.chaquo.python.PyObject restore = fixture.callAttr("install_google");
            try {
                js(screen, "document.querySelector('#welcome [data-provider=gmail]').click()");
                await(screen, "document.querySelector('.fm-dialog .fm-primary')?.textContent === '使用 Google 继续'");
                js(screen, "document.getElementById('fm-remember').checked = false;"
                        + "document.querySelector('.fm-dialog .fm-primary').click()");
                Integer code = fake.chooserRequests.poll(10, TimeUnit.SECONDS);
                assertNotNull(code);
                deliver(screen, code, Activity.RESULT_OK, accountIntent("chosen@example.org"));
                await(screen, "!Foldmail.snapshot().busy && Foldmail.snapshot().accounts[0]?.email === 'chosen@example.org'"
                        + " && Foldmail.snapshot().messages[0]?.subject === 'Gmail 模拟来信'");
                await(screen, "!document.getElementById('banner').hidden && Foldmail.snapshot().messages.length === 1"
                        + " && document.getElementById('bannerText').textContent.includes('重试')");
                assertEquals("false", js(screen, "JSON.stringify(Foldmail.snapshot()).includes('fixture-private')"));
                js(screen, "document.getElementById('bannerRetry').click()");
                await(screen, "!Foldmail.snapshot().busy && Foldmail.snapshot().messages.length === 2"
                        + " && document.getElementById('banner').hidden");
                assertEquals("false", js(screen, "JSON.stringify(Foldmail.snapshot()).includes('fixture-google-token')"));
                assertEquals("false", js(screen, "Foldmail.snapshot().accounts[0].remembered"));
                assertEquals(1, fake.accounts.size());
                js(screen, "document.querySelector('.row-main').click()");
                await(screen, "document.querySelector('.mail-rich')?.shadowRoot?.querySelector('img')?.naturalWidth === 24");
                assertTrue(device.readerVisible());
                assertTrue(device.autoImages());
                String remote = "document.querySelector('.mail-rich').shadowRoot.querySelector('img[alt=远程示例]')";
                js(screen, remote + ".scrollIntoView({block:'center'})");
                await(screen, remote + ".complete && " + remote + ".naturalWidth === 108 && "
                        + remote + ".naturalHeight === 108");
                assertEquals("true", js(screen, remote + ".src.startsWith('data:image/jpeg;base64,')"));
                assertEquals("true", js(screen, "Foldmail.snapshot().messages[0].body === 'Hello'"));
                UiAutomation ui = InstrumentationRegistry.getInstrumentation().getUiAutomation();
                clearEmulatorDialog(ui);
                try (InputStream capture = new android.os.ParcelFileDescriptor.AutoCloseInputStream(
                        ui.executeShellCommand("screencap -p /sdcard/foldmail-remote-image.png"))) {
                    assertEquals(-1, capture.read());
                }
                js(screen, "Foldmail.disconnect(Foldmail.snapshot().accounts[0].id)");
                await(screen, "Foldmail.snapshot().welcome");
            } finally {
                device.googleAuth.gateway = original;
                restore.call();
            }
        }
    }

    @Test public void cancellingGoogleLoginStopsWaitingForPlayServices() throws Exception {
        try (ActivityScenario<MainActivity> screen = ActivityScenario.launch(MainActivity.class)) {
            Device device = deviceOf(screen);
            GoogleAuth.PlayGateway play = new GoogleAuth.PlayGateway(device);
            TaskCompletionSource<String> late = new TaskCompletionSource<>();
            CountDownLatch started = new CountDownLatch(1);
            ExecutorService executor = Executors.newSingleThreadExecutor();
            try {
                Future<String> result = executor.submit(() -> {
                    device.loginThread = Thread.currentThread();
                    started.countDown();
                    try {
                        return play.await(late.getTask(), 30000);
                    } catch (java.util.concurrent.CancellationException cancelled) {
                        return "cancelled";
                    } finally {
                        device.loginThread = null;
                    }
                });
                assertTrue(started.await(5, TimeUnit.SECONDS));
                device.cancelled = true;
                assertEquals("cancelled", result.get(3, TimeUnit.SECONDS));
                late.setResult("ignored");
                // A different mailbox's silent renewal remains independent.
                assertEquals("ignored", play.await(late.getTask(), 1000));
            } finally {
                device.cancelled = false;
                executor.shutdownNow();
            }
        }
    }

    @Test public void googleTokenSilentRenewalPinsAccountAndNeverOpensUi() throws Exception {
        try (ActivityScenario<MainActivity> screen = ActivityScenario.launch(MainActivity.class)) {
            await(screen, "window.Foldmail?.snapshot().welcome");
            assertEquals("729164748811-388hvi18n77cfudhphnei7pol2u9ncd6.apps.googleusercontent.com",
                    InstrumentationRegistry.getInstrumentation().getTargetContext()
                            .getString(R.string.google_oauth_android_client_id));
            Device device = deviceOf(screen);
            AtomicReference<Activity> current = new AtomicReference<>();
            screen.onActivity(current::set);
            FakeGoogleGateway fake = new FakeGoogleGateway();
            GoogleAuth.Gateway previousGateway = device.googleAuth.gateway;
            long previousTimeout = device.googleAuth.timeoutMs;
            try {
                device.googleAuth.gateway = fake;
                device.googleAuth.timeoutMs = 5000;
                fake.authorizeResult = GoogleAuth.Result.token("fresh-token",
                        Arrays.asList(GoogleAuth.SCOPE_READ, GoogleAuth.SCOPE_SEND), "pinned@example.org");
                JSONObject ok = new JSONObject(device.googleToken("pinned@example.org", "stale-token", false));
                assertEquals("pinned@example.org", ok.getString("email"));
                assertEquals("fresh-token", ok.getString("token"));
                assertEquals(1, fake.cleared.size());
                assertEquals("stale-token", fake.cleared.get(0));
                assertEquals(1, fake.accounts.size());
                assertEquals("pinned@example.org", fake.accounts.get(0).name);
                assertEquals("com.google", fake.accounts.get(0).type);
                assertEquals(Arrays.asList(GoogleAuth.SCOPE_READ, GoogleAuth.SCOPE_SEND),
                        fake.scopesSeen.get(0));
                assertTrue(fake.log.indexOf("clear") < fake.log.indexOf("authorize"));
                assertTrue(fake.chooserRequests.isEmpty());
                assertTrue(fake.authRequests.isEmpty());
                assertFalse(fake.log.contains("chooserIntent"));
                assertFalse(fake.log.contains("startChooser"));
                assertFalse(fake.log.contains("startAuthorization"));

                fake.authorizeResult = GoogleAuth.Result.resolution(pendingIntent(current.get()));
                JSONObject resolution = new JSONObject(device.googleToken("pinned@example.org", "", false));
                assertEquals("reauthorize", resolution.getString("error"));
                assertFalse(resolution.has("token"));
                assertTrue(fake.authRequests.isEmpty());
                assertFalse(fake.log.contains("startAuthorization"));

                fake.authorizeResult = GoogleAuth.Result.token("incomplete-token",
                        Collections.singletonList(GoogleAuth.SCOPE_READ), "pinned@example.org");
                JSONObject incomplete = new JSONObject(device.googleToken("pinned@example.org", "", false));
                assertEquals("reauthorize", incomplete.getString("error"));
                assertFalse(incomplete.has("token"));

                fake.authorizeResult = GoogleAuth.Result.token("wrong-token",
                        Arrays.asList(GoogleAuth.SCOPE_READ, GoogleAuth.SCOPE_SEND), "other@example.org");
                JSONObject mismatch = new JSONObject(device.googleToken("pinned@example.org", "", false));
                assertEquals("failed", mismatch.getString("error"));
                assertFalse(mismatch.has("token"));

                fake.available = false;
                JSONObject unavailable = new JSONObject(device.googleToken("pinned@example.org", "", false));
                assertEquals("unavailable", unavailable.getString("error"));
                fake.available = true;

                fake.clearError = "private-sdk-detail";
                JSONObject sanitized = new JSONObject(device.googleToken("pinned@example.org", "stale", false));
                assertEquals("failed", sanitized.getString("error"));
                assertFalse(sanitized.toString().contains("private-sdk-detail"));
            } finally {
                device.googleAuth.gateway = previousGateway;
                device.googleAuth.timeoutMs = previousTimeout;
            }
        }
    }

    @Test public void googleTokenInteractiveHandlesCancelTimeoutAndRecreation() throws Exception {
        try (ActivityScenario<MainActivity> screen = ActivityScenario.launch(MainActivity.class)) {
            await(screen, "window.Foldmail?.snapshot().welcome");
            Device device = deviceOf(screen);
            AtomicReference<Activity> current = new AtomicReference<>();
            screen.onActivity(current::set);
            FakeGoogleGateway fake = new FakeGoogleGateway();
            GoogleAuth.Gateway previousGateway = device.googleAuth.gateway;
            long previousTimeout = device.googleAuth.timeoutMs;
            ExecutorService pool = Executors.newCachedThreadPool();
            try {
                device.googleAuth.gateway = fake;
                device.googleAuth.timeoutMs = 10000;

                Future<String> chooserCancel = pool.submit(() -> device.googleToken("", "", true));
                Integer cancelCode = fake.chooserRequests.poll(5, TimeUnit.SECONDS);
                assertNotNull(cancelCode);
                deliver(screen, cancelCode, Activity.RESULT_CANCELED, null);
                assertEquals("cancelled",
                        new JSONObject(chooserCancel.get(5, TimeUnit.SECONDS)).getString("error"));
                assertTrue(fake.accounts.isEmpty());
                assertFalse(fake.log.contains("authorize"));

                device.googleAuth.timeoutMs = 800;
                Future<String> chooserTimeout = pool.submit(() -> device.googleToken("", "", true));
                Integer timeoutCode = fake.chooserRequests.poll(5, TimeUnit.SECONDS);
                assertNotNull(timeoutCode);
                long started = SystemClock.elapsedRealtime();
                assertEquals("timeout",
                        new JSONObject(chooserTimeout.get(5, TimeUnit.SECONDS)).getString("error"));
                assertTrue(SystemClock.elapsedRealtime() - started < 4000);
                deliver(screen, timeoutCode, Activity.RESULT_OK, accountIntent("late@example.org"));
                assertTrue(fake.accounts.isEmpty());

                device.googleAuth.timeoutMs = 10000;
                fake.authorizeResult = GoogleAuth.Result.resolution(pendingIntent(current.get()));
                fake.intentResult = GoogleAuth.Result.token("interactive-token",
                        Arrays.asList(GoogleAuth.SCOPE_READ, GoogleAuth.SCOPE_SEND), "chosen@example.org");
                Future<String> interactive = pool.submit(() -> device.googleToken("", "", true));
                Integer pickCode = fake.chooserRequests.poll(5, TimeUnit.SECONDS);
                assertNotNull(pickCode);
                deliver(screen, pickCode, Activity.RESULT_OK, accountIntent("chosen@example.org"));
                Integer authCode = fake.authRequests.poll(5, TimeUnit.SECONDS);
                assertNotNull(authCode);
                assertEquals(1, fake.accounts.size());
                assertEquals("chosen@example.org", fake.accounts.get(0).name);
                assertEquals("com.google", fake.accounts.get(0).type);
                assertEquals(Arrays.asList(GoogleAuth.SCOPE_READ, GoogleAuth.SCOPE_SEND),
                        fake.scopesSeen.get(0));
                screen.recreate();
                deliver(screen, authCode, Activity.RESULT_OK, new Intent("com.foldmail.test.RESULT"));
                JSONObject success = new JSONObject(interactive.get(5, TimeUnit.SECONDS));
                assertEquals("chosen@example.org", success.getString("email"));
                assertEquals("interactive-token", success.getString("token"));
                assertEquals(1, fake.intentCalls.get());

                Future<String> cancelled = pool.submit(
                        () -> device.googleToken("pinned@example.org", "", true));
                Integer pinnedCode = fake.authRequests.poll(5, TimeUnit.SECONDS);
                assertNotNull(pinnedCode);
                assertEquals("pinned@example.org", fake.accounts.get(fake.accounts.size() - 1).name);
                device.cancelled = true;
                assertEquals("cancelled",
                        new JSONObject(cancelled.get(5, TimeUnit.SECONDS)).getString("error"));
                assertEquals(1, fake.intentCalls.get());
            } finally {
                device.cancelled = false;
                device.googleAuth.gateway = previousGateway;
                device.googleAuth.timeoutMs = previousTimeout;
                pool.shutdownNow();
            }
        }
    }

    @Test public void googleTokenConcurrentAccountsAndActivityExitStayIsolated() throws Exception {
        ActivityScenario<MainActivity> screen = ActivityScenario.launch(MainActivity.class);
        FakeGoogleGateway fake = new FakeGoogleGateway();
        ExecutorService pool = Executors.newCachedThreadPool();
        GoogleAuth.Gateway previousGateway = null;
        long previousTimeout = 0;
        AtomicReference<Device> deviceRef = new AtomicReference<>();
        boolean closed = false;
        try {
            await(screen, "window.Foldmail?.snapshot().welcome");
            Device device = deviceOf(screen);
            deviceRef.set(device);
            AtomicReference<Activity> current = new AtomicReference<>();
            screen.onActivity(current::set);
            previousGateway = device.googleAuth.gateway;
            previousTimeout = device.googleAuth.timeoutMs;
            device.googleAuth.gateway = fake;
            device.googleAuth.timeoutMs = 15000;

            fake.echoAccount = true;
            fake.authorizeBarrier = new CyclicBarrier(2);
            Future<String> first = pool.submit(
                    () -> device.googleToken("a@example.org", "stale-a", false));
            Future<String> second = pool.submit(
                    () -> device.googleToken("b@example.org", "stale-b", false));
            JSONObject one = new JSONObject(first.get(5, TimeUnit.SECONDS));
            JSONObject two = new JSONObject(second.get(5, TimeUnit.SECONDS));
            assertEquals("a@example.org", one.getString("email"));
            assertEquals("token-a@example.org", one.getString("token"));
            assertEquals("b@example.org", two.getString("email"));
            assertEquals("token-b@example.org", two.getString("token"));
            assertTrue(fake.cleared.contains("stale-a"));
            assertTrue(fake.cleared.contains("stale-b"));
            assertFalse(fake.log.contains("startChooser"));
            assertFalse(fake.log.contains("startAuthorization"));

            fake.echoAccount = false;
            fake.authorizeBarrier = null;
            fake.authorizeResult = GoogleAuth.Result.resolution(pendingIntent(current.get()));
            Future<String> exiting = pool.submit(
                    () -> device.googleToken("pinned@example.org", "", true));
            assertNotNull(fake.authRequests.poll(5, TimeUnit.SECONDS));
            screen.close();
            closed = true;
            assertEquals("cancelled",
                    new JSONObject(exiting.get(5, TimeUnit.SECONDS)).getString("error"));
        } finally {
            if (!closed) {
                try {
                    screen.close();
                } catch (RuntimeException ignored) { /* Scenario already finished. */ }
            }
            pool.shutdownNow();
            Device device = deviceRef.get();
            if (device != null) {
                device.cancelled = false;
                device.googleAuth.gateway = previousGateway;
                device.googleAuth.timeoutMs = previousTimeout;
            }
        }
    }

    // The cold API 35 emulator can place an unrelated system-app ANR above runtime permissions.
    // Match only the two observed titles. Never dismiss Foldmail, installer or other errors.
    static void clearEmulatorDialog(UiAutomation automation) {
        if (!"ranchu".equals(Build.HARDWARE) && !"goldfish".equals(Build.HARDWARE)) return;
        AccessibilityNodeInfo root = automation.getRootInActiveWindow();
        if (root == null || !"android".equals(String.valueOf(root.getPackageName()))) return;
        for (AccessibilityNodeInfo title : root.findAccessibilityNodeInfosByText("responding")) {
            String message = String.valueOf(title.getText()).replace('’', '\'');
            if (!"Pixel Launcher isn't responding".equals(message)
                    && !"Messages isn't responding".equals(message)) continue;
            for (AccessibilityNodeInfo button : root.findAccessibilityNodeInfosByText("Close app")) {
                if (!"Close app".equals(String.valueOf(button.getText()))) continue;
                while (button != null && !button.isClickable()) button = button.getParent();
                if (button != null && button.performAction(AccessibilityNodeInfo.ACTION_CLICK)) {
                    android.util.Log.i("FoldmailTest", "Dismissed known emulator dialog: " + message);
                    SystemClock.sleep(500);
                }
                return;
            }
        }
    }

    private boolean updateButton(AccessibilityNodeInfo node) {
        if (node == null) return false;
        String text = String.valueOf(node.getText());
        if (node.isClickable() && ("Update".equalsIgnoreCase(text) || "更新".equals(text))) return true;
        for (int i = 0; i < node.getChildCount(); i++) {
            if (updateButton(node.getChild(i))) return true;
        }
        return false;
    }

    @Test public void verifiedDownloadOpensSystemUpdateConfirmationAndCanBeCancelled() throws Exception {
        org.junit.Assume.assumeTrue("true".equals(InstrumentationRegistry.getArguments().getString("installFixture")));
        Instrumentation inst = InstrumentationRegistry.getInstrumentation();
        Context target = inst.getTargetContext();
        assertEquals("com.foldmail.android.debug", target.getPackageName());
        File fixture = File.createTempFile("future-", ".apk", target.getCacheDir());
        try (InputStream in = inst.getContext().getAssets().open("update-fixture.apk")) {
            Files.copy(in, fixture.toPath(), java.nio.file.StandardCopyOption.REPLACE_EXISTING);
        }
        UiAutomation automation = inst.getUiAutomation();
        try (ActivityScenario<MainActivity> screen = ActivityScenario.launch(MainActivity.class)) {
            await(screen, "window.Foldmail?.snapshot().welcome");
            assertTrue("Debug source is not authorized on the CI emulator",
                    target.getPackageManager().canRequestPackageInstalls());
            com.chaquo.python.PyObject restore = Python.getInstance().getModule("device_fixture")
                    .callAttr("install_update", fixture.getAbsolutePath());
            try {
                js(screen, "document.getElementById('welcomeSettings').click()");
                String button = "Array.from(document.querySelectorAll('#updateSettings button')).find(b=>!b.disabled && b.textContent===";
                String check = button + "'检查更新')";
                String download = button + "'下载并安装')";
                await(screen, check);
                String version = target.getPackageManager().getPackageInfo(target.getPackageName(), 0).versionName;
                assertTrue(js(screen, "document.getElementById('updateSettings').innerText").contains(version));
                js(screen, check + ".click()");
                await(screen, download);
                android.util.Log.i("FoldmailTest", "Starting the fixture download");
                js(screen, download + ".click()");
                long deadline = SystemClock.elapsedRealtime() + 20000;
                String active = "";
                boolean confirmed = false;
                while (SystemClock.elapsedRealtime() < deadline) {
                    clearEmulatorDialog(automation);
                    AccessibilityNodeInfo root = automation.getRootInActiveWindow();
                    if (root != null) {
                        active = String.valueOf(root.getPackageName());
                        if (active.endsWith(".packageinstaller") && updateButton(root)) {
                            confirmed = true;
                            break;
                        }
                    }
                    SystemClock.sleep(200);
                }
                try (InputStream output = new android.os.ParcelFileDescriptor.AutoCloseInputStream(
                        automation.executeShellCommand("screencap -p /sdcard/foldmail-confirmation.png"))) {
                    assertEquals(-1, output.read());
                }
                assertTrue("Expected the system Update button, active package: " + active, confirmed);
                android.util.Log.i("FoldmailTest", "Android displayed Update in " + active);
                // Back only. Never press the system's Update button.
                assertTrue(automation.performGlobalAction(AccessibilityService.GLOBAL_ACTION_BACK));
                await(screen, button + "'立即安装')");
                assertEquals("Foldmail-0.3.9-Android.apk", deviceOf(screen).pendingUpdate());
            } finally {
                restore.call();
            }
        } finally {
            fixture.delete();
        }
    }

    @Test public void updatePreferencesAndDownloadPublishingStayLocal() throws Exception {
        try (ActivityScenario<MainActivity> screen = ActivityScenario.launch(MainActivity.class)) {
            AtomicReference<Device> ref = new AtomicReference<>();
            screen.onActivity(activity -> ref.set(new Device(activity)));
            Device device = ref.get();
            boolean preview = device.previewUpdates();
            boolean receive = device.autoReceive();
            try {
                device.setPreviewUpdates(false);
                device.setAutoReceive(true);
                assertFalse(device.previewUpdates());
                device.setPreviewUpdates(true);
                assertTrue(device.previewUpdates());
                assertTrue(device.autoReceive());
                device.setAutoReceive(false);
                assertTrue(device.previewUpdates());
                assertFalse(device.autoReceive());
                if (Build.VERSION.SDK_INT >= 29) checkPublishedDownload(device);
            } finally {
                device.setPreviewUpdates(preview);
                device.setAutoReceive(receive);
            }
        }
    }
}
