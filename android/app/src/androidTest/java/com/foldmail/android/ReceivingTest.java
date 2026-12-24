package com.foldmail.android;

import android.Manifest;
import android.app.Instrumentation;
import android.app.Notification;
import android.app.job.JobInfo;
import android.app.job.JobScheduler;
import android.content.Context;
import android.content.pm.PackageManager;
import android.os.Build;

import androidx.lifecycle.Lifecycle;
import androidx.test.core.app.ActivityScenario;
import androidx.test.ext.junit.runners.AndroidJUnit4;
import androidx.test.platform.app.InstrumentationRegistry;

import com.chaquo.python.PyObject;
import com.chaquo.python.Python;

import org.json.JSONObject;
import org.junit.Test;
import org.junit.runner.RunWith;

import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;

import static com.foldmail.android.PhoneTest.await;
import static com.foldmail.android.PhoneTest.js;
import static org.junit.Assert.*;

@RunWith(AndroidJUnit4.class)
public class ReceivingTest {
    private final Instrumentation inst = InstrumentationRegistry.getInstrumentation();
    private final Context context = inst.getTargetContext();
    private final JobScheduler scheduler = context.getSystemService(JobScheduler.class);

    private void save(ActivityScenario<MainActivity> screen, boolean background, int minutes, boolean alerts)
            throws Exception {
        js(screen, "window.savedReceiving=null;window.denied=false;foldmailRequest('setReceiveSettings',{background:" + background
                + ",interval:" + minutes + ",notifications:" + alerts + "})"
                + ".catch(e=>window.denied=e.message.includes('通知权限')).then(()=>foldmailRequest('receiveSettings'))"
                + ".then(r=>window.savedReceiving=r)");
        if (alerts) TransferTest.denyPermission(inst.getUiAutomation());
        await(screen, "window.savedReceiving?.interval===" + minutes
                + "&&savedReceiving.background===" + background + "&&!savedReceiving.notifications&&window.denied===" + alerts);
    }

    private void assertScheduled(int minutes) {
        JobInfo job = scheduler.getPendingJob(MailJob.ID);
        assertNotNull(job);
        assertEquals(MailJob.class.getName(), job.getService().getClassName());
        assertTrue(job.isPeriodic());
        assertTrue(job.isPersisted());
        assertEquals(JobInfo.NETWORK_TYPE_ANY, job.getNetworkType());
        assertEquals(TimeUnit.MINUTES.toMillis(minutes), job.getIntervalMillis());
    }

    @Test public void disablingBeforeExitIsNotQueuedBehindInboxRequests() throws Exception {
        CountDownLatch busy = new CountDownLatch(6);
        CountDownLatch release = new CountDownLatch(1);
        CountDownLatch writesDone = new CountDownLatch(1);
        try {
            try (ActivityScenario<MainActivity> screen = ActivityScenario.launch(MainActivity.class)) {
                await(screen, "window.Foldmail?.snapshot().welcome");
                save(screen, true, 30, false);
                assertScheduled(30);
                screen.onActivity(activity -> {
                    for (int i = 0; i < 6; i++) {
                        MailSession.attach(activity).dispatch("inbox", () -> {
                            busy.countDown();
                            try {
                                release.await(30, TimeUnit.SECONDS);
                            } catch (InterruptedException ex) {
                                Thread.currentThread().interrupt();
                            }
                        });
                    }
                });
                assertTrue(busy.await(10, TimeUnit.SECONDS));
                js(screen, "foldmailRequest('setReceiveSettings',{background:false,interval:30,notifications:false});"
                        + "foldmailRequest('session').then(()=>window.requestQueued=true)");
                await(screen, "window.requestQueued");
                screen.onActivity(activity -> MailSession.attach(activity).finishAfterWrites(writesDone::countDown));
                assertTrue(writesDone.await(5, TimeUnit.SECONDS));
            }
            assertNull(scheduler.getPendingJob(MailJob.ID));
            assertFalse(new JSONObject(new Device(context).receiveSettings()).getBoolean("background"));
        } finally {
            release.countDown();
            scheduler.cancel(MailJob.ID);
            new Device(context).setReceiveSettings(null);
        }
    }

    @Test public void persistedJobFollowsSettingsEvenWhenNotificationPermissionIsDenied() throws Exception {
        try (ActivityScenario<MainActivity> screen = ActivityScenario.launch(MainActivity.class)) {
            await(screen, "window.Foldmail?.snapshot().welcome");
            assertNull(scheduler.getPendingJob(MailJob.ID));
            save(screen, true, 30, false);
            assertScheduled(30);
            save(screen, true, 60, false);
            assertScheduled(60);
            screen.recreate();
            await(screen, "window.Foldmail?.snapshot().welcome");
            if (Build.VERSION.SDK_INT >= 33) {
                PhoneTest.clearEmulatorDialog(inst.getUiAutomation());
                save(screen, true, 60, true);
                assertEquals(PackageManager.PERMISSION_DENIED,
                        context.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS));
            }
            assertScheduled(60);
            save(screen, false, 60, false);
            assertNull(scheduler.getPendingJob(MailJob.ID));
        } finally {
            scheduler.cancel(MailJob.ID);
            new Device(context).setReceiveSettings(null);
        }
    }

    @Test public void hiddenUpdatesWaitForResumeAndNotificationOnlyOpensInbox() throws Exception {
        try (ActivityScenario<MainActivity> screen = ActivityScenario.launch(MainActivity.class)) {
            await(screen, "window.Foldmail?.snapshot().welcome");
            AtomicReference<Device> device = new AtomicReference<>();
            screen.onActivity(activity -> {
                device.set(MailSession.attach(activity).device);
                assertFalse(MailSession.poll(context, () -> true, () -> fail("Ran while visible")));
            });
            js(screen, "window.changed=0;window.menu=[];window.foldmailMenu=action=>menu.push(action);"
                    + "addEventListener('foldmailInboxChanged',()=>window.changed++)");
            screen.moveToState(Lifecycle.State.CREATED);
            device.get().inboxChanged();
            device.get().inboxChanged();
            screen.moveToState(Lifecycle.State.RESUMED);
            await(screen, "window.changed===1");
            Notification alert = MailNotifications.build(context, 3);
            assertEquals("Foldmail", alert.extras.getString(Notification.EXTRA_TITLE));
            assertEquals("收到 3 封新邮件", alert.extras.getString(Notification.EXTRA_TEXT));
            assertNotNull(alert.contentIntent);
            alert.contentIntent.send();
            await(screen, "window.menu?.join(',')==='inbox'");
        }
    }

    @Test public void noActivityJobReadsAndUpdatesAnEncryptedMailbox() throws Exception {
        // Initialize Chaquopy once so only the provider can be replaced for the headless run.
        try (ActivityScenario<MainActivity> screen = ActivityScenario.launch(MainActivity.class)) {
            await(screen, "window.Foldmail?.snapshot().welcome");
        }
        Device storage = new Device(context);
        assertNull(storage.activity());
        assertFalse(storage.readerVisible());
        String key = "abcdefghijklmnopqrstuv";
        JSONObject account = new JSONObject().put("id", key).put("provider", "outlook")
                .put("email", "fixture@example.org").put("refresh_token", "fixture-refresh-secret");
        JSONObject record = new JSONObject().put("version", 1).put("profile", account).put("id", key)
                .put("remote", new JSONObject()).put("changes", new JSONObject())
                .put("sent", new org.json.JSONArray()).put("lastSync", "");
        PyObject providers = Python.getInstance().getModule("providers");
        PyObject original = providers.get("fetch_inbox");
        try {
            providers.put("fetch_inbox", Python.getInstance().getModule("device_fixture").get("inbox"));
            storage.saveRecord(key, record.toString());
            storage.setReceiveSettings("{\"background\":true,\"interval\":30,\"notifications\":false}");
            CountDownLatch done = new CountDownLatch(1);
            inst.runOnMainSync(() -> {
                assertTrue(MailSession.poll(context, () -> true, done::countDown));
                assertFalse(MailSession.poll(context, () -> true, () -> fail("Overlapping job")));
            });
            assertTrue(done.await(30, TimeUnit.SECONDS));
            JSONObject saved = new JSONObject(storage.readRecord(key));
            assertTrue(saved.getJSONObject("remote").has("recent"));
            assertFalse(saved.getString("lastSync").isEmpty());
            // A new screen gets a new Device after a purely headless session was released.
            assertTrue(Device.takeInboxChange());
            assertFalse(Device.takeInboxChange());
        } finally {
            providers.put("fetch_inbox", original);
            scheduler.cancel(MailJob.ID);
            storage.setReceiveSettings(null);
            storage.removeRecord(key);
        }
    }
}
