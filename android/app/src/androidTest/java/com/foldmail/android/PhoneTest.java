package com.foldmail.android;

import android.app.Instrumentation;
import android.os.SystemClock;
import android.webkit.WebView;

import androidx.test.core.app.ActivityScenario;
import androidx.test.ext.junit.runners.AndroidJUnit4;
import androidx.test.platform.app.InstrumentationRegistry;
import com.chaquo.python.Python;

import org.junit.Test;
import org.junit.runner.RunWith;
import java.io.File;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.concurrent.ArrayBlockingQueue;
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
            await(screen, "window.Foldmail && !Foldmail.snapshot().busy && Foldmail.snapshot().messages.length===2 && Foldmail.snapshot().messages[1].starred && document.querySelector('#bannerText').textContent.includes('模拟离线')");
            js(screen, "Foldmail.disconnect(Foldmail.snapshot().accounts[0].id)");
            await(screen, "Foldmail.snapshot().welcome");
            assertFalse(files[0].exists());
        }
    }
}
