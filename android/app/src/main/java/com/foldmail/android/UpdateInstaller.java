package com.foldmail.android;

import android.annotation.TargetApi;
import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.content.pm.Signature;
import android.content.pm.SigningInfo;
import android.net.Uri;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;

import androidx.core.content.FileProvider;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.file.AtomicMoveNotSupportedException;
import java.nio.file.Files;
import java.nio.file.StandardCopyOption;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.Callable;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.atomic.AtomicReference;
import java.util.function.BooleanSupplier;
import java.util.function.Supplier;
import java.util.regex.Pattern;

/** Validates downloaded APKs and hands one scoped FileProvider URI to the system installer. */
final class UpdateInstaller {
    static final String OPENED = "opened";
    static final String READY = "ready";
    static final String INVALID = "invalid";
    static final String UNAVAILABLE = "unavailable";
    static final String INSTALL_DIRECTORY = "update-apk";
    private static final String AUTHORITY_SUFFIX = ".updates";
    private static final String APK_MIME = "application/vnd.android.package-archive";
    private static final Pattern NAME = Pattern.compile("[A-Za-z0-9][A-Za-z0-9._-]*\\.apk");
    private static final Pattern SHA256 = Pattern.compile("[0-9a-fA-F]{64}");
    private static final String KEY_PREFIX = "updateInstall.";
    private static final String KEY_NAME = KEY_PREFIX + "name";
    private static final String KEY_SHA256 = KEY_PREFIX + "sha256";
    private static final String KEY_SIZE = KEY_PREFIX + "size";
    private static final String KEY_VERSION = KEY_PREFIX + "versionCode";
    private static final String KEY_RUNNING = KEY_PREFIX + "runningVersionCode";
    private static final String KEY_PREVIEW = KEY_PREFIX + "preview";

    interface Inspector {
        ApkInfo inspect(File file);

        ApkInfo installed();
    }

    interface Launcher {
        void launch(Activity activity, Intent intent);
    }

    static final class ApkInfo {
        final String packageName;
        final long versionCode;
        final List<String> signerDigests;

        ApkInfo(String packageName, long versionCode, List<String> signerDigests) {
            this.packageName = packageName;
            this.versionCode = versionCode;
            this.signerDigests = signerDigests;
        }
    }

    private static final class Record {
        final String name;
        final String sha256;
        final long size;
        final long versionCode;
        final long runningVersionCode;
        final boolean preview;

        Record(String name, String sha256, long size, long versionCode, long runningVersionCode,
               boolean preview) {
            this.name = name;
            this.sha256 = sha256;
            this.size = size;
            this.versionCode = versionCode;
            this.runningVersionCode = runningVersionCode;
            this.preview = preview;
        }
    }

    private final Context context;
    private final File sourceDirectory;
    private final File installDirectory;
    private final SharedPreferences preferences;
    private final Handler mainHandler = new Handler(Looper.getMainLooper());
    // Package-private so instrumentation tests can simulate packages and the installer handoff.
    Inspector inspector;
    Launcher launcher;

    UpdateInstaller(Context context, File sourceDirectory, SharedPreferences preferences) {
        this.context = context.getApplicationContext();
        this.sourceDirectory = sourceDirectory;
        this.installDirectory = new File(this.context.getCacheDir(), INSTALL_DIRECTORY);
        this.preferences = preferences;
        inspector = new PackageInspector(this.context);
        launcher = (activity, intent) -> activity.startActivity(intent);
    }

    synchronized void stageUpdate(String path, String name, String sha256, long size, boolean preview)
            throws IOException {
        if (path == null || name == null || sha256 == null || size <= 0
                || name.length() > 128 || !NAME.matcher(name).matches()
                || !SHA256.matcher(sha256).matches()) throw new IOException();
        String expected = sha256.toLowerCase(Locale.ROOT);
        File source = new File(path);
        String sourceRoot = sourceDirectory.getCanonicalPath() + File.separator;
        if (!source.isFile() || !source.getCanonicalPath().startsWith(sourceRoot)
                || source.length() != size) throw new IOException();

        ApkInfo current = inspector.installed();
        if (current == null || !context.getPackageName().equals(current.packageName)) throw new IOException();
        if (!installDirectory.isDirectory() && !installDirectory.mkdirs()) throw new IOException();
        String installRoot = installDirectory.getCanonicalPath() + File.separator;

        File temp = File.createTempFile(".stage-", ".apk", installDirectory);
        try {
            copyAndHash(source, temp, expected, size);
            ApkInfo candidate = inspector.inspect(temp);
            if (candidate == null
                    || !current.packageName.equals(candidate.packageName)
                    || candidate.versionCode <= current.versionCode
                    || !sameSigners(current.signerDigests, candidate.signerDigests)) throw new IOException();
            File target = new File(installDirectory, name);
            if (!target.getCanonicalPath().equals(installRoot + name)) throw new IOException();
            try {
                Files.move(temp.toPath(), target.toPath(),
                        StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING);
            } catch (AtomicMoveNotSupportedException failure) {
                Files.move(temp.toPath(), target.toPath(), StandardCopyOption.REPLACE_EXISTING);
            }
            boolean saved = preferences.edit()
                    .putString(KEY_NAME, name)
                    .putString(KEY_SHA256, expected)
                    .putLong(KEY_SIZE, size)
                    .putLong(KEY_VERSION, candidate.versionCode)
                    .putLong(KEY_RUNNING, current.versionCode)
                    .putBoolean(KEY_PREVIEW, preview)
                    .commit();
            if (!saved) {
                target.delete();
                throw new IOException();
            }
            removeOtherFiles(target);
        } finally {
            if (temp.exists()) temp.delete();
        }
    }

    synchronized String pendingUpdate(boolean preview) {
        Record record = record();
        if (record == null || record.preview != preview) return "";
        ApkInfo current;
        try {
            current = inspector.installed();
        } catch (RuntimeException failure) {
            return "";
        }
        if (current == null || !context.getPackageName().equals(current.packageName)
                || current.versionCode != record.runningVersionCode
                || record.versionCode <= current.versionCode) return "";
        File file = new File(installDirectory, record.name);
        try {
            String root = installDirectory.getCanonicalPath() + File.separator;
            return file.isFile() && file.length() == record.size
                    && file.getCanonicalPath().equals(root + record.name) ? record.name : "";
        } catch (IOException failure) {
            return "";
        }
    }

    synchronized String installUpdate(boolean preview, Supplier<Activity> activity, BooleanSupplier visible) {
        Record record = record();
        if (record == null || record.preview != preview) return INVALID;
        String result = verifyAndOpen(record, activity, visible);
        // Don't offer a known bad file again after the settings page or the app is reopened.
        if (INVALID.equals(result)) preferences.edit().remove(KEY_NAME).apply();
        return result;
    }

    private String verifyAndOpen(Record record, Supplier<Activity> activity, BooleanSupplier visible) {
        ApkInfo current;
        try {
            current = inspector.installed();
        } catch (RuntimeException failure) {
            return INVALID;
        }
        if (current == null || !context.getPackageName().equals(current.packageName)
                || current.versionCode != record.runningVersionCode
                || record.versionCode <= current.versionCode) return INVALID;
        File file = new File(installDirectory, record.name);
        try {
            String root = installDirectory.getCanonicalPath() + File.separator;
            if (!file.isFile() || file.length() != record.size
                    || !file.getCanonicalPath().equals(root + record.name)
                    || !record.sha256.equals(hash(file))) return INVALID;
        } catch (IOException failure) {
            return INVALID;
        }
        ApkInfo candidate;
        try {
            candidate = inspector.inspect(file);
        } catch (RuntimeException failure) {
            return INVALID;
        }
        if (candidate == null
                || !current.packageName.equals(candidate.packageName)
                || candidate.versionCode != record.versionCode
                || candidate.versionCode <= current.versionCode
                || !sameSigners(current.signerDigests, candidate.signerDigests)) return INVALID;
        return onMain(() -> launch(file, activity, visible));
    }

    private Record record() {
        try {
            if (!preferences.contains(KEY_NAME) || !preferences.contains(KEY_SHA256)
                    || !preferences.contains(KEY_SIZE) || !preferences.contains(KEY_VERSION)
                    || !preferences.contains(KEY_RUNNING) || !preferences.contains(KEY_PREVIEW)) return null;
            String name = preferences.getString(KEY_NAME, null);
            String sha256 = preferences.getString(KEY_SHA256, null);
            long size = preferences.getLong(KEY_SIZE, -1);
            long version = preferences.getLong(KEY_VERSION, -1);
            long running = preferences.getLong(KEY_RUNNING, -1);
            if (name == null || name.length() > 128 || !NAME.matcher(name).matches()
                    || sha256 == null || !SHA256.matcher(sha256).matches()
                    || size <= 0 || version <= 0 || running <= 0) return null;
            return new Record(name, sha256, size, version, running, preferences.getBoolean(KEY_PREVIEW, false));
        } catch (RuntimeException failure) {
            return null;
        }
    }

    private String launch(File file, Supplier<Activity> activitySupplier, BooleanSupplier visible) {
        Activity activity = activitySupplier.get();
        if (activity == null || activity.isFinishing() || activity.isDestroyed() || !visible.getAsBoolean())
            return READY;
        Uri uri;
        try {
            uri = FileProvider.getUriForFile(context, context.getPackageName() + AUTHORITY_SUFFIX, file);
        } catch (RuntimeException failure) {
            return UNAVAILABLE;
        }
        Intent intent = new Intent(Intent.ACTION_VIEW)
                .setDataAndType(uri, APK_MIME)
                .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
        try {
            launcher.launch(activity, intent);
            return OPENED;
        } catch (RuntimeException failure) {
            return UNAVAILABLE;
        }
    }

    private String onMain(Callable<String> action) {
        if (Looper.myLooper() == Looper.getMainLooper()) {
            try {
                return action.call();
            } catch (Exception failure) {
                return UNAVAILABLE;
            }
        }
        CountDownLatch done = new CountDownLatch(1);
        AtomicReference<String> result = new AtomicReference<>(UNAVAILABLE);
        if (!mainHandler.post(() -> {
            try {
                result.set(action.call());
            } catch (Exception failure) {
                result.set(UNAVAILABLE);
            } finally {
                done.countDown();
            }
        })) return UNAVAILABLE;
        try {
            done.await();
        } catch (InterruptedException failure) {
            Thread.currentThread().interrupt();
            return READY;
        }
        return result.get();
    }

    private static void copyAndHash(File source, File target, String expected, long size) throws IOException {
        MessageDigest digest;
        try {
            digest = MessageDigest.getInstance("SHA-256");
        } catch (NoSuchAlgorithmException failure) {
            throw new IOException(failure);
        }
        long total = 0;
        try (InputStream input = new FileInputStream(source);
             FileOutputStream output = new FileOutputStream(target)) {
            byte[] buffer = new byte[64 * 1024];
            int read;
            while ((read = input.read(buffer)) != -1) {
                total += read;
                if (total > size) throw new IOException();
                digest.update(buffer, 0, read);
                output.write(buffer, 0, read);
            }
            output.getFD().sync();
        }
        if (total != size || !expected.equals(hex(digest.digest()))) throw new IOException();
    }

    private static String hash(File file) throws IOException {
        MessageDigest digest;
        try {
            digest = MessageDigest.getInstance("SHA-256");
        } catch (NoSuchAlgorithmException failure) {
            throw new IOException(failure);
        }
        try (InputStream input = new FileInputStream(file)) {
            byte[] buffer = new byte[64 * 1024];
            int read;
            while ((read = input.read(buffer)) != -1) digest.update(buffer, 0, read);
        }
        return hex(digest.digest());
    }

    private static boolean sameSigners(List<String> left, List<String> right) {
        if (left == null || right == null || left.isEmpty() || left.size() != right.size()) return false;
        List<String> a = new ArrayList<>(left);
        List<String> b = new ArrayList<>(right);
        Collections.sort(a);
        Collections.sort(b);
        return a.equals(b);
    }

    private void removeOtherFiles(File keep) {
        File[] files = installDirectory.listFiles();
        if (files == null) return;
        for (File file : files) {
            if (!file.getName().equals(keep.getName()) && file.isFile()) file.delete();
        }
    }

    private static String hex(byte[] bytes) {
        char[] digits = "0123456789abcdef".toCharArray();
        char[] out = new char[bytes.length * 2];
        for (int i = 0; i < bytes.length; i++) {
            int value = bytes[i] & 0xff;
            out[i * 2] = digits[value >>> 4];
            out[i * 2 + 1] = digits[value & 0x0f];
        }
        return new String(out);
    }

    static final class PackageInspector implements Inspector {
        private final Context context;

        PackageInspector(Context context) {
            this.context = context.getApplicationContext();
        }

        @Override public ApkInfo inspect(File file) {
            try {
                PackageInfo info = context.getPackageManager()
                        .getPackageArchiveInfo(file.getAbsolutePath(), signingFlags());
                return read(info);
            } catch (RuntimeException failure) {
                return null;
            }
        }

        @Override public ApkInfo installed() {
            try {
                PackageInfo info = context.getPackageManager()
                        .getPackageInfo(context.getPackageName(), signingFlags());
                return read(info);
            } catch (PackageManager.NameNotFoundException | RuntimeException failure) {
                return null;
            }
        }

        private static ApkInfo read(PackageInfo info) {
            if (info == null || info.packageName == null) return null;
            Signature[] signatures;
            long versionCode;
            if (Build.VERSION.SDK_INT >= 28) {
                signatures = signers28(info);
                versionCode = versionCode28(info);
            } else {
                signatures = legacySigners(info);
                versionCode = legacyVersionCode(info);
            }
            if (signatures == null || signatures.length == 0) return null;
            MessageDigest digest;
            try {
                digest = MessageDigest.getInstance("SHA-256");
            } catch (NoSuchAlgorithmException failure) {
                return null;
            }
            List<String> signers = new ArrayList<>(signatures.length);
            for (Signature signature : signatures) {
                if (signature == null) return null;
                signers.add(hex(digest.digest(signature.toByteArray())));
            }
            Collections.sort(signers);
            return new ApkInfo(info.packageName, versionCode, signers);
        }

        private static int signingFlags() {
            return Build.VERSION.SDK_INT >= 28 ? signingFlags28() : legacyFlags();
        }

        @TargetApi(28)
        private static int signingFlags28() {
            return PackageManager.GET_SIGNING_CERTIFICATES;
        }

        @SuppressWarnings("deprecation")
        private static int legacyFlags() {
            return PackageManager.GET_SIGNATURES;
        }

        @TargetApi(28)
        private static Signature[] signers28(PackageInfo info) {
            SigningInfo signing = info.signingInfo;
            return signing == null ? null : signing.getApkContentsSigners();
        }

        @TargetApi(28)
        private static long versionCode28(PackageInfo info) {
            return info.getLongVersionCode();
        }

        @SuppressWarnings("deprecation")
        private static Signature[] legacySigners(PackageInfo info) {
            return info.signatures;
        }

        @SuppressWarnings("deprecation")
        private static long legacyVersionCode(PackageInfo info) {
            return info.versionCode;
        }
    }
}
