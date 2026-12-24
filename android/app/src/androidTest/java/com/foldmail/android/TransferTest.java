package com.foldmail.android;

import android.Manifest;
import android.app.Activity;
import android.app.Instrumentation;
import android.app.UiAutomation;
import android.content.ContentResolver;
import android.content.ContentValues;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.Bitmap;
import android.graphics.Color;
import android.net.Uri;
import android.os.ParcelFileDescriptor;
import android.os.SystemClock;
import android.provider.MediaStore;
import android.system.Os;
import android.system.OsConstants;
import android.view.accessibility.AccessibilityNodeInfo;

import androidx.lifecycle.Lifecycle;
import androidx.test.core.app.ActivityScenario;
import androidx.test.ext.junit.runners.AndroidJUnit4;
import androidx.test.platform.app.InstrumentationRegistry;

import com.chaquo.python.PyObject;
import com.chaquo.python.Python;
import com.google.zxing.BarcodeFormat;
import com.google.zxing.common.BitMatrix;
import com.google.zxing.qrcode.QRCodeWriter;

import org.json.JSONArray;
import org.junit.Test;
import org.junit.runner.RunWith;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.FileDescriptor;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetAddress;
import java.nio.ByteBuffer;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;

import static com.foldmail.android.PhoneTest.await;
import static com.foldmail.android.PhoneTest.clearEmulatorDialog;
import static com.foldmail.android.PhoneTest.js;
import static org.junit.Assert.*;

/** Synthetic QR, the system permission prompt and an unconnected socket. No remote endpoints. */
@RunWith(AndroidJUnit4.class)
public class TransferTest {
    private static final String INVITATION = "FOLDMAIL1:192.168.9.2:54321:send:"
            + "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa:"
            + "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb";
    private static final int SIZE = 512;

    private static byte[] png(String value) throws Exception {
        BitMatrix qr = new QRCodeWriter().encode(value, BarcodeFormat.QR_CODE, SIZE, SIZE);
        Bitmap image = Bitmap.createBitmap(SIZE, SIZE, Bitmap.Config.ARGB_8888);
        for (int y = 0; y < SIZE; ++y) {
            for (int x = 0; x < SIZE; ++x) {
                image.setPixel(x, y, qr.get(x, y) ? Color.BLACK : Color.WHITE);
            }
        }
        ByteArrayOutputStream bytes = new ByteArrayOutputStream();
        assertTrue(image.compress(Bitmap.CompressFormat.PNG, 100, bytes));
        image.recycle();
        return bytes.toByteArray();
    }

    @Test public void offlineDecoderReadsPaddedCameraLumaAndBoundedImage() throws Exception {
        BitMatrix qr = new QRCodeWriter().encode(INVITATION, BarcodeFormat.QR_CODE, SIZE, SIZE);
        int stride = SIZE + 16;
        ByteBuffer luma = ByteBuffer.allocateDirect(stride * SIZE - 16);
        for (int y = 0; y < SIZE; ++y) {
            for (int x = 0; x < SIZE; ++x) {
                luma.put(y * stride + x, (byte) (qr.get(x, y) ? 0 : 255));
            }
        }
        assertEquals(INVITATION, TransferQr.frame(luma, SIZE, SIZE, stride));
        assertEquals(INVITATION, TransferQr.image(new ByteArrayInputStream(png(INVITATION))));
        byte[] padded = java.util.Arrays.copyOf(png(INVITATION), 8 * 1024 * 1024 + 1);
        assertThrows(IOException.class, () -> TransferQr.image(new ByteArrayInputStream(padded)));
        assertThrows(IOException.class, () -> TransferQr.image(new ByteArrayInputStream(new byte[1])));
    }

    @Test public void readsDesktopWizardScreenshot() throws Exception {
        // Unmodified synthetic invitation from the Chromium desktop wizard in tests/transfer-browser.cjs.
        try (InputStream png = InstrumentationRegistry.getInstrumentation().getContext().getAssets()
                .open("desktop-invitation.png")) {
            assertEquals(INVITATION.replace("192.168.9.2:54321", "192.168.2.8:12345"), TransferQr.image(png));
        }
    }

    @Test public void onlyPrivateUnicastInterfacesAreCandidates() throws Exception {
        assertTrue(TransferNetwork.local(InetAddress.getByName("192.168.1.254"), 25));
        assertTrue(TransferNetwork.local(InetAddress.getByName("172.31.0.1"), 12));
        assertTrue(TransferNetwork.local(InetAddress.getByName("10.1.2.3"), 8));
        assertFalse(TransferNetwork.local(InetAddress.getByName("10.1.2.3"), 7));
        assertFalse(TransferNetwork.local(InetAddress.getByName("192.168.1.128"), 25));
        assertFalse(TransferNetwork.local(InetAddress.getByName("192.168.1.255"), 25));
        assertFalse(TransferNetwork.local(InetAddress.getByName("10.1.2.3"), 32));
        for (String value : new String[]{"127.0.0.1", "224.0.0.1", "169.254.1.5", "172.32.0.5",
                "8.8.8.8", "::1"}) {
            assertFalse(TransferNetwork.local(InetAddress.getByName(value), 24));
        }
    }

    @Test public void bindingLeavesThePythonDescriptorOpenAndPausingRevokesAccess() throws Exception {
        try (ActivityScenario<MainActivity> screen = ActivityScenario.launch(MainActivity.class)) {
            await(screen, "window.Foldmail?.snapshot().welcome");
            AtomicReference<Device> ref = new AtomicReference<>();
            screen.onActivity(activity -> ref.set(MailSession.attach(activity).device));
            Device device = ref.get();
            JSONArray addresses = new JSONArray(device.transferNetworks());
            FileDescriptor fd = Os.socket(OsConstants.AF_INET, OsConstants.SOCK_STREAM, 0);
            try (ParcelFileDescriptor tcp = ParcelFileDescriptor.dup(fd)) {
                assertFalse(device.bindTransferSocket(tcp.getFd(), "127.0.0.1"));
                for (int i = 0; i < addresses.length(); ++i) {
                    String local = addresses.getString(i).split("/")[0];
                    assertTrue(device.bindTransferSocket(tcp.getFd(), local));
                    assertNotNull(Os.getsockname(tcp.getFileDescriptor()));
                }
                screen.moveToState(Lifecycle.State.CREATED);
                assertEquals("[]", device.transferNetworks());
                if (addresses.length() > 0) {
                    assertFalse(device.bindTransferSocket(tcp.getFd(), addresses.getString(0).split("/")[0]));
                }
                screen.moveToState(Lifecycle.State.RESUMED);
                await(screen, "window.Foldmail?.snapshot().welcome");
                assertEquals(addresses.toString(), device.transferNetworks());
            } finally {
                Os.close(fd);
            }
        }
    }

    @Test public void denialKeepsImagePickerAvailableAndScanNeverNavigates() throws Exception {
        Instrumentation inst = InstrumentationRegistry.getInstrumentation();
        Context context = inst.getTargetContext();
        try (ActivityScenario<MainActivity> screen = ActivityScenario.launch(MainActivity.class)) {
            await(screen, "window.Foldmail?.snapshot().welcome");
            js(screen, "document.getElementById('welcomeSettings').click()");
            await(screen, "document.body.innerText.includes('迁移邮箱')");
            assertEquals(PackageManager.PERMISSION_DENIED, context.checkSelfPermission(Manifest.permission.CAMERA));
            js(screen, "document.getElementById('transferBtn').click()");
            await(screen, "document.getElementById('transferReceive')");
            js(screen, "document.getElementById('transferReceive').click()");
            await(screen, "document.getElementById('transferScan')");
            clearEmulatorDialog(inst.getUiAutomation());
            js(screen, "document.getElementById('transferScan').click()");
            denyPermission(inst.getUiAutomation());
            await(screen, "document.querySelector('#transferDialog [role=alert]')?.textContent.includes('图片')"
                    + "&&!document.getElementById('transferImage').disabled");
            assertEquals(PackageManager.PERMISSION_DENIED, context.checkSelfPermission(Manifest.permission.CAMERA));
            PyObject restore = Python.getInstance().getModule("device_fixture")
                    .callAttr("install_transfer", INVITATION);
            PyObject closed;
            try {
                scanImage(screen, inst, "https://example.invalid/secret", false);
                scanImage(screen, inst, INVITATION, true);
                screen.moveToState(Lifecycle.State.CREATED);
                screen.moveToState(Lifecycle.State.RESUMED);
                await(screen, "!document.getElementById('transferCode')");
            } finally {
                closed = restore.call();
            }
            assertTrue(closed.toBoolean());
            assertEquals(PackageManager.PERMISSION_DENIED, context.checkSelfPermission(Manifest.permission.CAMERA));
            screen.recreate();
            await(screen, "window.Foldmail?.snapshot().welcome");
            js(screen, "foldmailRequest('transferInfo').then(r=>window.noHost=!r.interfaces.length)");
            await(screen, "window.noHost");
        }
    }

    static void denyPermission(UiAutomation ui) {
        long deadline = SystemClock.elapsedRealtime() + 15000;
        String active = "";
        while (SystemClock.elapsedRealtime() < deadline) {
            clearEmulatorDialog(ui);
            AccessibilityNodeInfo root = ui.getRootInActiveWindow();
            active = root == null ? "" : String.valueOf(root.getPackageName());
            if (active.endsWith(".permissioncontroller")) {
                for (AccessibilityNodeInfo button : root.findAccessibilityNodeInfosByViewId(
                        root.getPackageName() + ":id/permission_deny_button")) {
                    if (button.performAction(AccessibilityNodeInfo.ACTION_CLICK)) return;
                }
                for (String label : new String[]{"Don't allow", "Don’t allow", "拒绝", "不允许"}) {
                    for (AccessibilityNodeInfo button : root.findAccessibilityNodeInfosByText(label)) {
                        if (label.equals(String.valueOf(button.getText()))
                                && button.performAction(AccessibilityNodeInfo.ACTION_CLICK)) return;
                    }
                }
            }
            SystemClock.sleep(100);
        }
        fail("Did not see the permission denial action, active package: " + active);
    }

    private void scanImage(ActivityScenario<MainActivity> screen, Instrumentation inst, String value,
                           boolean valid) throws Exception {
        ContentResolver resolver = inst.getTargetContext().getContentResolver();
        ContentValues meta = new ContentValues();
        meta.put(MediaStore.Images.Media.DISPLAY_NAME, "foldmail-synthetic.png");
        meta.put(MediaStore.Images.Media.MIME_TYPE, "image/png");
        Uri image = resolver.insert(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, meta);
        assertNotNull(image);
        AtomicReference<Intent> request = new AtomicReference<>();
        Instrumentation.ActivityMonitor picker = new Instrumentation.ActivityMonitor() {
            @Override public Instrumentation.ActivityResult onStartActivity(Intent intent) {
                if (!Intent.ACTION_OPEN_DOCUMENT.equals(intent.getAction())) return null;
                request.set(intent);
                return new Instrumentation.ActivityResult(Activity.RESULT_OK, new Intent().setData(image));
            }
        };
        inst.addMonitor(picker);
        try {
            try (OutputStream stream = resolver.openOutputStream(image)) {
                assertNotNull(stream);
                stream.write(png(value));
            }
            js(screen, "document.getElementById('transferImage').click()");
            if (valid) {
                await(screen, "document.getElementById('transferCode')?.textContent==='001234'");
            } else {
                await(screen, "document.querySelector('#transferDialog [role=alert]')?.textContent.includes('邀请')"
                        + "&&!document.getElementById('transferImage').disabled");
                assertEquals("false", js(screen, "document.body.innerText.includes('secret')"));
            }
            assertTrue(request.get().getBooleanExtra(Intent.EXTRA_LOCAL_ONLY, false));
            assertEquals("image/*", request.get().getType());
            assertTrue(request.get().hasCategory(Intent.CATEGORY_OPENABLE));
        } finally {
            inst.removeMonitor(picker);
            resolver.delete(image, null, null);
        }
    }

    @Test public void transferLoginCanBeCancelledWhileOtherRequestsContinue() throws Exception {
        CountDownLatch started = new CountDownLatch(1);
        CountDownLatch release = new CountDownLatch(1);
        AtomicReference<MailSession> ref = new AtomicReference<>();
        try (ActivityScenario<MainActivity> screen = ActivityScenario.launch(MainActivity.class)) {
            await(screen, "window.Foldmail?.snapshot().welcome");
            screen.onActivity(activity -> {
                MailSession session = MailSession.attach(activity);
                ref.set(session);
                session.dispatch("transferLogin", () -> {
                    started.countDown();
                    try {
                        release.await(30, TimeUnit.SECONDS);
                    } catch (InterruptedException failure) {
                        Thread.currentThread().interrupt();
                    }
                });
            });
            assertTrue(started.await(5, TimeUnit.SECONDS));
            assertTrue(ref.get().awaitingLogin());
            js(screen, "foldmailRequest('cancelLogin').then(()=>foldmailRequest('session'))"
                    + ".then(r=>window.stillReady=Array.isArray(r.accounts))");
            await(screen, "window.stillReady");
            assertTrue(ref.get().device.isLoginCancelled());
        } finally {
            release.countDown();
        }
    }
}
