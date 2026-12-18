package com.foldmail.android;

import android.Manifest;
import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.provider.Settings;

import androidx.core.content.FileProvider;
import androidx.test.ext.junit.runners.AndroidJUnit4;
import androidx.test.platform.app.InstrumentationRegistry;

import org.junit.After;
import org.junit.Before;
import org.junit.Test;
import org.junit.runner.RunWith;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.RandomAccessFile;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.List;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicReference;

import static org.junit.Assert.*;

@RunWith(AndroidJUnit4.class)
public class UpdateInstallerTest {
    private static final String NAME = "Foldmail-0.3.4-beta.4.apk";
    private static final String AUTHORITY = ".updates";

    private Context context;
    private File sourceDirectory;
    private File installDirectory;
    private SharedPreferences preferences;
    private UpdateInstaller installer;
    private FakeInspector inspector;
    private final List<Intent> launched = Collections.synchronizedList(new ArrayList<>());
    private final AtomicReference<Activity> activity = new AtomicReference<>();
    private final AtomicBoolean visible = new AtomicBoolean(true);

    @Before public void setUp() {
        context = InstrumentationRegistry.getInstrumentation().getTargetContext();
        sourceDirectory = new File(context.getCacheDir(), "update-installer-test-src");
        installDirectory = new File(context.getCacheDir(), "update-apk");
        clean(sourceDirectory);
        clean(installDirectory);
        assertTrue(sourceDirectory.mkdirs());
        assertTrue(installDirectory.mkdirs());
        preferences = context.getSharedPreferences("update-installer-test", Context.MODE_PRIVATE);
        preferences.edit().clear().commit();
        installer = new UpdateInstaller(context, sourceDirectory, preferences);
        inspector = new FakeInspector(context.getPackageName());
        installer.inspector = inspector;
        installer.launcher = (screen, intent) -> launched.add(intent);
        InstrumentationRegistry.getInstrumentation().runOnMainSync(() -> activity.set(new Activity()));
        visible.set(true);
        launched.clear();
    }

    @After public void tearDown() {
        clean(sourceDirectory);
        clean(installDirectory);
        preferences.edit().clear().commit();
    }

    @Test public void ownApkSignatureMatchesInstalledAndManifestAllowsInstaller() throws Exception {
        UpdateInstaller.PackageInspector real = new UpdateInstaller.PackageInspector(context);
        UpdateInstaller.ApkInfo installed = real.installed();
        UpdateInstaller.ApkInfo archive = real.inspect(new File(context.getApplicationInfo().sourceDir));
        assertNotNull(installed);
        assertNotNull(archive);
        assertEquals(context.getPackageName(), archive.packageName);
        assertEquals(installed.versionCode, archive.versionCode);
        assertFalse(archive.signerDigests.isEmpty());
        assertEquals(installed.signerDigests, archive.signerDigests);

        PackageInfo manifest = context.getPackageManager().getPackageInfo(context.getPackageName(),
                PackageManager.GET_PERMISSIONS);
        assertNotNull(manifest.requestedPermissions);
        assertTrue(Arrays.asList(manifest.requestedPermissions)
                .contains(Manifest.permission.REQUEST_INSTALL_PACKAGES));

        File invalid = write(new File(sourceDirectory, "not-an-apk.apk"), new byte[]{1, 2, 3});
        assertNull(real.inspect(invalid));
    }

    @Test public void stagedUpdateSurvivesRestartAndLaunchesWithReadOnlyGrant() throws Exception {
        byte[] bytes = "apk-content".getBytes(StandardCharsets.UTF_8);
        File source = write(new File(sourceDirectory, "source.tmp"), bytes);
        installer.stageUpdate(source.getAbsolutePath(), NAME, sha256(bytes), bytes.length, false);
        assertTrue(source.exists());
        assertEquals(NAME, installer.pendingUpdate(false));
        assertEquals("", installer.pendingUpdate(true));

        UpdateInstaller restarted = new UpdateInstaller(context, sourceDirectory, preferences);
        restarted.inspector = inspector;
        List<Intent> intents = Collections.synchronizedList(new ArrayList<>());
        restarted.launcher = (screen, intent) -> intents.add(intent);
        assertEquals(NAME, restarted.pendingUpdate(false));

        visible.set(false);
        assertEquals("ready", restarted.installUpdate(false, activity::get, visible::get));
        assertTrue(intents.isEmpty());
        assertEquals("ready", restarted.installUpdate(false, () -> null, () -> true));

        visible.set(true);
        assertEquals("opened", restarted.installUpdate(false, activity::get, visible::get));
        Intent intent = intents.get(0);
        assertEquals(Intent.ACTION_VIEW, intent.getAction());
        assertNotEquals(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, intent.getAction());
        assertNull(intent.getComponent());
        assertEquals("application/vnd.android.package-archive", intent.getType());
        assertTrue((intent.getFlags() & Intent.FLAG_GRANT_READ_URI_PERMISSION) != 0);
        assertEquals(0, intent.getFlags() & Intent.FLAG_GRANT_WRITE_URI_PERMISSION);
        Uri uri = intent.getData();
        assertNotNull(uri);
        assertEquals("content", uri.getScheme());
        assertEquals(context.getPackageName() + AUTHORITY, uri.getAuthority());
        try (InputStream input = context.getContentResolver().openInputStream(uri)) {
            assertNotNull(input);
            assertArrayEquals(bytes, readAll(input));
        }
        File staged = new File(installDirectory, NAME);
        assertTrue(staged.isFile());

        File outside = write(new File(context.getCacheDir(), "outside.apk"), bytes);
        try {
            try {
                FileProvider.getUriForFile(context, context.getPackageName() + AUTHORITY, outside);
                fail("FileProvider exposed a file outside the install directory");
            } catch (IllegalArgumentException expected) { }
        } finally {
            outside.delete();
        }

        restarted.launcher = (screen, launch) -> {
            throw new ActivityNotFoundException();
        };
        assertEquals("unavailable", restarted.installUpdate(false, activity::get, visible::get));
        assertTrue(staged.isFile());
        restarted.launcher = (screen, launch) -> intents.add(launch);
        assertEquals("opened", restarted.installUpdate(false, activity::get, visible::get));
        assertEquals(2, intents.size());
    }

    @Test public void rejectsInvalidStagesAndTamperedOrStalePendingUpdates() throws Exception {
        byte[] bytes = "apk-content".getBytes(StandardCharsets.UTF_8);
        File source = write(new File(sourceDirectory, "source.tmp"), bytes);
        String hash = sha256(bytes);
        String path = source.getAbsolutePath();

        assertRejected(() -> installer.stageUpdate(path, "../evil.apk", hash, bytes.length, false));
        assertRejected(() -> installer.stageUpdate(path, NAME, "bad-digest", bytes.length, false));
        assertRejected(() -> installer.stageUpdate(path, NAME, hash, bytes.length + 1, false));
        File outside = write(new File(context.getCacheDir(), "outside-source.tmp"), bytes);
        try {
            assertRejected(() -> installer.stageUpdate(outside.getAbsolutePath(), NAME, hash, bytes.length, false));
        } finally {
            outside.delete();
        }

        inspector.archivePackage = "com.example.other";
        assertRejected(() -> installer.stageUpdate(path, NAME, hash, bytes.length, false));
        inspector.archivePackage = inspector.packageName;
        inspector.archiveSigners = Collections.singletonList("cert-b");
        assertRejected(() -> installer.stageUpdate(path, NAME, hash, bytes.length, false));
        inspector.archiveSigners = inspector.installedSigners;
        inspector.archiveVersion = inspector.installedVersion;
        assertRejected(() -> installer.stageUpdate(path, NAME, hash, bytes.length, false));
        inspector.archiveVersion = inspector.installedVersion - 1;
        assertRejected(() -> installer.stageUpdate(path, NAME, hash, bytes.length, false));
        inspector.archiveVersion = 200;
        inspector.unreadable = true;
        assertRejected(() -> installer.stageUpdate(path, NAME, hash, bytes.length, false));
        inspector.unreadable = false;
        assertEquals("", installer.pendingUpdate(false));
        assertFalse(new File(installDirectory, NAME).exists());

        installer.stageUpdate(path, NAME, hash, bytes.length, false);
        assertEquals(NAME, installer.pendingUpdate(false));
        assertEquals("invalid", installer.installUpdate(true, activity::get, visible::get));
        assertTrue(launched.isEmpty());

        File staged = new File(installDirectory, NAME);
        try (RandomAccessFile file = new RandomAccessFile(staged, "rw")) {
            file.seek(0);
            file.write(bytes[0] ^ 1);
        }
        assertEquals("invalid", installer.installUpdate(false, activity::get, visible::get));
        assertTrue(launched.isEmpty());
        assertEquals("", installer.pendingUpdate(false));

        staged.delete();
        assertEquals("", installer.pendingUpdate(false));
        assertEquals("invalid", installer.installUpdate(false, activity::get, visible::get));

        installer.stageUpdate(path, NAME, hash, bytes.length, false);
        assertEquals(NAME, installer.pendingUpdate(false));
        inspector.installedVersion = 150;
        assertEquals("", installer.pendingUpdate(false));
        assertEquals("invalid", installer.installUpdate(false, activity::get, visible::get));
        inspector.installedVersion = 200;
        assertEquals("", installer.pendingUpdate(false));
        assertEquals("invalid", installer.installUpdate(false, activity::get, visible::get));
        assertTrue(launched.isEmpty());
    }

    private interface Action {
        void run() throws Exception;
    }

    private static void assertRejected(Action action) throws Exception {
        try {
            action.run();
            fail("Expected staging to be rejected");
        } catch (IOException expected) { /* Rejected before publishing. */ }
    }

    private static final class FakeInspector implements UpdateInstaller.Inspector {
        final String packageName;
        String archivePackage;
        long installedVersion = 100;
        long archiveVersion = 200;
        List<String> installedSigners = Collections.singletonList("cert-a");
        List<String> archiveSigners = Collections.singletonList("cert-a");
        boolean unreadable;

        FakeInspector(String packageName) {
            this.packageName = packageName;
            archivePackage = packageName;
        }

        @Override public UpdateInstaller.ApkInfo inspect(File file) {
            if (unreadable) return null;
            return new UpdateInstaller.ApkInfo(archivePackage, archiveVersion, archiveSigners);
        }

        @Override public UpdateInstaller.ApkInfo installed() {
            return new UpdateInstaller.ApkInfo(packageName, installedVersion, installedSigners);
        }
    }

    private static File write(File file, byte[] bytes) throws IOException {
        try (FileOutputStream output = new FileOutputStream(file)) {
            output.write(bytes);
        }
        return file;
    }

    private static byte[] readAll(InputStream input) throws IOException {
        ByteArrayOutputStream output = new ByteArrayOutputStream();
        byte[] buffer = new byte[4096];
        int read;
        while ((read = input.read(buffer)) != -1) output.write(buffer, 0, read);
        return output.toByteArray();
    }

    private static String sha256(byte[] data) throws Exception {
        byte[] digest = MessageDigest.getInstance("SHA-256").digest(data);
        StringBuilder text = new StringBuilder(digest.length * 2);
        for (byte value : digest) text.append(String.format("%02x", value & 0xff));
        return text.toString();
    }

    private static void clean(File directory) {
        File[] files = directory.listFiles();
        if (files != null) {
            for (File file : files) {
                if (file.isDirectory()) clean(file);
                file.delete();
            }
        }
        if (directory.exists()) directory.delete();
    }
}
