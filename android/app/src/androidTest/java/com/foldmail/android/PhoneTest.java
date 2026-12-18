package com.foldmail.android;

import android.annotation.TargetApi;
import android.app.Instrumentation;
import android.content.ContentResolver;
import android.content.ContentUris;
import android.database.Cursor;
import android.net.Uri;
import android.os.Build;
import android.os.SystemClock;
import android.provider.MediaStore;
import android.webkit.WebView;

import androidx.test.core.app.ActivityScenario;
import androidx.test.ext.junit.runners.AndroidJUnit4;
import androidx.test.platform.app.InstrumentationRegistry;
import com.chaquo.python.Python;

import org.junit.Test;
import org.junit.runner.RunWith;
import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;

import static org.junit.Assert.*;

@RunWith(AndroidJUnit4.class)
public class PhoneTest {
    private String js(ActivityScenario<MainActivity> screen, String expression) throws Exception {
        ArrayBlockingQueue<String> result = new ArrayBlockingQueue<>(1);
        screen.onActivity(activity -> {
            WebView web = activity.web;
            if (web == null) result.add("null");
            else web.evaluateJavascript(expression, value -> result.offer(value == null ? "null" : value));
        });
        return result.poll(5, TimeUnit.SECONDS);
    }

    private void await(ActivityScenario<MainActivity> screen, String check) throws Exception {
        long end = SystemClock.elapsedRealtime() + 30000;
        do {
            if ("true".equals(js(screen, "!!(" + check + ")"))) return;
            SystemClock.sleep(200);
        } while (SystemClock.elapsedRealtime() < end);
        if (Python.isStarted()) Python.getInstance().getModule("android_backend");
        String state = js(screen, "[document.readyState,window.foldmailPlatform,typeof window.foldmailAndroid,"
                + "window.Foldmail?.snapshot().starting,document.querySelectorAll('.row-main').length,"
                + "document.querySelector('#bannerText')?.textContent,document.querySelector('.fm-error')?.textContent]");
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
            await(screen, "document.querySelector('.mail-body h3')?.textContent === '设备上的邮件'");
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
