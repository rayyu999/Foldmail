package com.foldmail.android;

import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.net.Uri;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.AtomicFile;

import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.lang.ref.WeakReference;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.KeyStore;
import java.util.Arrays;
import java.util.regex.Pattern;
import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;

/** Called by the bundled Python service only. Never exposed to JavaScript. */
public final class Device {
    private static final String ALIAS = "foldmail.vault.v1";
    private static final Pattern ID = Pattern.compile("[A-Za-z0-9_-]{22}");
    private static final int IV_BYTES = 12;
    private final File directory;
    private final SharedPreferences preferences;
    private volatile WeakReference<Activity> owner;
    volatile boolean cancelled;
    volatile Thread loginThread;
    private boolean retired;

    Device(Activity activity) {
        attach(activity);
        directory = new File(activity.getNoBackupFilesDir(), "mailboxes");
        preferences = activity.getSharedPreferences("foldmail", Context.MODE_PRIVATE);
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

    public boolean autoReceive() {
        return preferences.getBoolean("autoReceive", true);
    }

    public void setAutoReceive(boolean enabled) {
        preferences.edit().putBoolean("autoReceive", enabled).apply();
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
