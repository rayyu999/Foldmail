package com.foldmail.android;

import android.annotation.TargetApi;
import android.app.Activity;
import android.app.KeyguardManager;
import android.content.ContentResolver;
import android.content.ContentValues;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.database.Cursor;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.net.Uri;
import android.os.Build;
import android.os.Environment;
import android.os.ParcelFileDescriptor;
import android.os.PowerManager;
import android.provider.MediaStore;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.AtomicFile;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.lang.ref.WeakReference;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.KeyStore;
import java.util.Arrays;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.function.BooleanSupplier;
import java.util.regex.Pattern;
import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;

/** Called by the bundled Python service only. Never exposed to JavaScript. */
public final class Device {
    private static final String ALIAS = "foldmail.vault.v1";
    private static final Pattern ID = Pattern.compile("[A-Za-z0-9_-]{22}");
    private static final Pattern UPDATE_NAME = Pattern.compile("[A-Za-z0-9][A-Za-z0-9._-]*\\.apk");
    private static final int IV_BYTES = 12;
    // A headless session may be released before the next Activity is created.
    private static final AtomicBoolean PENDING_INBOX = new AtomicBoolean();
    private final Context context;
    private final File directory;
    private final File cacheDirectory;
    private final SharedPreferences preferences;
    final GoogleAuth googleAuth;
    final TransferNetwork transferNetwork;
    private final UpdateInstaller installer;
    final MailNotifications notifications;
    final ThreadLocal<BooleanSupplier> job = new ThreadLocal<>();
    private volatile WeakReference<Activity> owner = new WeakReference<>(null);
    volatile boolean cancelled;
    volatile Thread loginThread;
    private volatile boolean visible;
    private boolean retired;

    Device(Context source) {
        context = source.getApplicationContext();
        directory = new File(context.getNoBackupFilesDir(), "mailboxes");
        cacheDirectory = new File(context.getCacheDir(), "updates");
        preferences = context.getSharedPreferences("foldmail", Context.MODE_PRIVATE);
        notifications = new MailNotifications(context, this);
        googleAuth = new GoogleAuth(this, context, new GoogleAuth.PlayGateway(this), GoogleAuth.TIMEOUT_MS);
        transferNetwork = new TransferNetwork(context.getSystemService(ConnectivityManager.class));
        installer = new UpdateInstaller(context, cacheDirectory, preferences);
    }

    void setVisible(Activity activity, boolean visible) {
        if (activity() == activity) this.visible = visible;
    }

    Activity activity() {
        return owner.get();
    }

    synchronized boolean stopped() {
        return retired;
    }

    public String googleToken(String email, String staleToken, boolean interactive) {
        return googleAuth.token(email, staleToken, interactive);
    }

    void attach(Activity activity) {
        owner = new WeakReference<>(activity);
    }

    boolean detach(Activity activity) {
        if (owner.get() != activity) return false;
        owner.clear();
        return true;
    }

    synchronized void retire() {
        retired = true;
    }

    public boolean isLoginCancelled() {
        return cancelled;
    }

    private void checkWritable() throws IOException {
        if (retired || (cancelled && Thread.currentThread() == loginThread)) throw new IOException();
    }

    public boolean readerVisible() {
        return visible;
    }

    public boolean transferVisible() {
        return visible && transferUnlocked();
    }

    public void cancelTransferLogin() {
        // The Python session checks the attempt before signalling this login worker.
        cancelled = true;
    }

    public boolean transferUnlocked() {
        return !stopped() && context.getSystemService(PowerManager.class).isInteractive()
                && !context.getSystemService(KeyguardManager.class).isKeyguardLocked();
    }

    public String transferNetworks() {
        return transferVisible() ? transferNetwork.addresses() : "[]";
    }

    public boolean bindTransferSocket(int fd, String localIp) {
        return transferVisible() && transferNetwork.bind(fd, localIp) && transferVisible();
    }

    public Network imageVpn() {
        ConnectivityManager manager = context.getSystemService(ConnectivityManager.class);
        Network network = manager.getActiveNetwork();
        if (network == null) return null;
        NetworkCapabilities caps = manager.getNetworkCapabilities(network);
        return caps != null && caps.hasTransport(NetworkCapabilities.TRANSPORT_VPN) ? network : null;
    }

    // Duplicate the Python socket's descriptor so closing our copy leaves its owner intact.
    static void bindSocket(Network network, int fd) throws IOException {
        try (ParcelFileDescriptor duplicate = ParcelFileDescriptor.fromFd(fd)) {
            network.bindSocket(duplicate.getFileDescriptor());
        }
    }

    public boolean bindImageVpn(Network network, int fd) throws IOException {
        if (network == null || !network.equals(imageVpn())) return false;
        bindSocket(network, fd);
        return network.equals(imageVpn());
    }

    public boolean autoImages() {
        return preferences.getBoolean("autoImages", true);
    }

    public void setAutoImages(boolean enabled) {
        preferences.edit().putBoolean("autoImages", enabled).apply();
    }

    public boolean autoReceive() {
        return preferences.getBoolean("autoReceive", true);
    }

    public void setAutoReceive(boolean enabled) {
        preferences.edit().putBoolean("autoReceive", enabled).apply();
    }

    public String receiveSettings() {
        return preferences.getString("Receiving", null);
    }

    public synchronized void setReceiveSettings(String value) throws IOException {
        checkWritable();
        if (!preferences.edit().putString("Receiving", value).commit()) throw new IOException();
    }

    public synchronized void scheduleReceiving(boolean enabled, int interval) throws IOException {
        checkWritable();
        MailJob.schedule(context, enabled, interval);
    }

    public boolean pollAllowed() {
        BooleanSupplier active = job.get();
        return active != null && active.getAsBoolean() && !visible && !stopped();
    }

    public boolean requestNotifications() {
        return notifications.request();
    }

    public void notifyMail(int count) {
        notifications.post(count);
    }

    boolean canNotify() {
        // A foreground sync on another worker is independent of a cancelled system job.
        return job.get() == null ? !stopped() : pollAllowed();
    }

    static boolean takeInboxChange() {
        return PENDING_INBOX.getAndSet(false);
    }

    public void inboxChanged() {
        PENDING_INBOX.set(true);
        if (activity() instanceof MainActivity screen) screen.runOnUiThread(screen::deliverInboxEvents);
    }

    public boolean previewUpdates() {
        return preferences.getBoolean("previewUpdates", false);
    }

    public void setPreviewUpdates(boolean enabled) {
        preferences.edit().putBoolean("previewUpdates", enabled).apply();
    }

    public boolean downloadsSupported() {
        return Build.VERSION.SDK_INT >= 29;
    }

    public String newUpdateFile() throws IOException {
        if (!cacheDirectory.isDirectory() && !cacheDirectory.mkdirs()) throw new IOException();
        return File.createTempFile("foldmail-update-", ".tmp", cacheDirectory).getAbsolutePath();
    }

    @TargetApi(29)
    private static boolean downloadExists(ContentResolver resolver, Uri collection, String relative, String name) {
        try (Cursor cursor = resolver.query(collection,
                new String[]{MediaStore.MediaColumns.DISPLAY_NAME},
                MediaStore.MediaColumns.DISPLAY_NAME + "=? AND " + MediaStore.MediaColumns.RELATIVE_PATH + "=?",
                new String[]{name, relative}, null)) {
            return cursor != null && cursor.moveToFirst();
        } catch (RuntimeException ignored) {
            return false;
        }
    }

    private static String displayName(ContentResolver resolver, Uri item, String fallback) {
        try (Cursor cursor = resolver.query(item, new String[]{MediaStore.MediaColumns.DISPLAY_NAME},
                null, null, null)) {
            if (cursor != null && cursor.moveToFirst()) {
                String value = cursor.getString(0);
                if (value != null && !value.isEmpty()) return value;
            }
        } catch (RuntimeException ignored) { /* The file is already published; keep the requested name. */ }
        return fallback;
    }

    @TargetApi(29)
    public String publishUpdate(String path, String name) throws IOException {
        if (Build.VERSION.SDK_INT < 29) throw new IOException();
        if (path == null || name == null || name.length() > 128 || !UPDATE_NAME.matcher(name).matches())
            throw new IllegalArgumentException();
        File source = new File(path);
        String root = cacheDirectory.getCanonicalPath() + File.separator;
        if (!source.isFile() || !source.getCanonicalPath().startsWith(root)) throw new IOException();
        ContentResolver resolver = context.getContentResolver();
        Uri collection = MediaStore.Downloads.getContentUri(MediaStore.VOLUME_EXTERNAL_PRIMARY);
        String relative = Environment.DIRECTORY_DOWNLOADS + "/";
        String base = name.substring(0, name.length() - 4);
        String chosen = name;
        int index = 0;
        while (downloadExists(resolver, collection, relative, chosen)) {
            index++;
            if (index > 999) throw new IOException();
            chosen = base + " (" + index + ").apk";
        }
        ContentValues values = new ContentValues();
        values.put(MediaStore.MediaColumns.DISPLAY_NAME, chosen);
        values.put(MediaStore.MediaColumns.MIME_TYPE, "application/vnd.android.package-archive");
        values.put(MediaStore.MediaColumns.RELATIVE_PATH, relative);
        values.put(MediaStore.MediaColumns.IS_PENDING, 1);
        Uri item = resolver.insert(collection, values);
        if (item == null) throw new IOException();
        boolean published = false;
        try {
            try (InputStream input = new FileInputStream(source);
                 OutputStream output = resolver.openOutputStream(item, "w")) {
                if (output == null) throw new IOException();
                byte[] buffer = new byte[64 * 1024];
                int read;
                while ((read = input.read(buffer)) != -1) output.write(buffer, 0, read);
            }
            ContentValues ready = new ContentValues();
            ready.put(MediaStore.MediaColumns.IS_PENDING, 0);
            if (resolver.update(item, ready, null, null) != 1) throw new IOException();
            published = true;
            return displayName(resolver, item, chosen);
        } finally {
            if (!published) {
                try {
                    resolver.delete(item, null, null);
                } catch (RuntimeException ignored) { /* The pending row may already be gone. */ }
            }
        }
    }

    public void stageUpdate(String path, String name, String sha256, long size) throws IOException {
        installer.stageUpdate(path, name, sha256, size, previewUpdates());
    }

    public String pendingUpdate() {
        return installer.pendingUpdate(previewUpdates());
    }

    public String installUpdate() {
        return installer.installUpdate(previewUpdates(), this::activity, () -> visible);
    }

    public void openUrl(String value) {
        Activity activity = owner.get();
        Uri uri = Uri.parse(value);
        if (activity == null || activity.isFinishing() || activity.isDestroyed() ||
                !("https".equalsIgnoreCase(uri.getScheme()) || "http".equalsIgnoreCase(uri.getScheme())) ||
                uri.getHost() == null || uri.getUserInfo() != null || value.contains("\\")) {
            throw new IllegalArgumentException();
        }
        activity.startActivity(new Intent(Intent.ACTION_VIEW, uri).addCategory(Intent.CATEGORY_BROWSABLE));
    }

    public String[] listRecords() throws IOException {
        if (!directory.exists()) return new String[0];
        String[] files = directory.list();
        if (files == null) throw new IOException();
        // AtomicFile may leave an older backup after a process termination.
        return Arrays.stream(files).map(name -> name.replaceFirst("\\.bak$", ""))
                .filter(name -> name.endsWith(".vault"))
                .map(name -> name.substring(0, name.length() - 6))
                .filter(id -> ID.matcher(id).matches()).distinct().toArray(String[]::new);
    }

    private AtomicFile file(String id) throws IOException {
        if (!ID.matcher(id).matches()) throw new IOException();
        return new AtomicFile(new File(directory, id + ".vault"));
    }

    private SecretKey masterKey(boolean create) throws GeneralSecurityException, IOException {
        KeyStore store = KeyStore.getInstance("AndroidKeyStore");
        store.load(null);
        if (store.containsAlias(ALIAS)) return (SecretKey) store.getKey(ALIAS, null);
        // Losing the key must never silently replace an existing mailbox.
        if (!create || listRecords().length != 0) throw new GeneralSecurityException();
        KeyGenerator generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore");
        generator.init(new KeyGenParameterSpec.Builder(ALIAS,
                KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
                .setKeySize(256).setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).build());
        return generator.generateKey();
    }

    private static byte[] aad(String id) {
        return (ALIAS + ":" + id).getBytes(StandardCharsets.US_ASCII);
    }

    public synchronized String readRecord(String id) throws GeneralSecurityException, IOException {
        byte[] data = file(id).readFully();
        if (data.length < IV_BYTES + 16) throw new IOException();
        Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(Cipher.DECRYPT_MODE, masterKey(false), new GCMParameterSpec(128, data, 0, IV_BYTES));
        cipher.updateAAD(aad(id));
        return new String(cipher.doFinal(data, IV_BYTES, data.length - IV_BYTES), StandardCharsets.UTF_8);
    }

    public synchronized void saveRecord(String id, String raw) throws GeneralSecurityException, IOException {
        checkWritable();
        AtomicFile destination = file(id);
        if (!directory.isDirectory() && !directory.mkdirs()) throw new IOException();
        Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(Cipher.ENCRYPT_MODE, masterKey(true));
        cipher.updateAAD(aad(id));
        byte[] ciphertext = cipher.doFinal(raw.getBytes(StandardCharsets.UTF_8));
        byte[] iv = cipher.getIV();
        if (iv.length != IV_BYTES) throw new GeneralSecurityException();
        FileOutputStream output = destination.startWrite();
        try {
            output.write(iv);
            output.write(ciphertext);
            output.getFD().sync();
            checkWritable();
            destination.finishWrite(output);
        } catch (IOException | RuntimeException failure) {
            destination.failWrite(output);
            throw failure;
        }
    }

    public synchronized void removeRecord(String id) throws IOException {
        checkWritable();
        file(id).delete();
        if (Arrays.asList(listRecords()).contains(id)) throw new IOException();
    }
}
