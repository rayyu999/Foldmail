package com.foldmail.android;

import android.Manifest;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.os.Build;

import org.json.JSONException;
import org.json.JSONObject;

import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.concurrent.atomic.AtomicReference;

/** Requests come from the settings worker. A job can only post an already-authorized count. */
final class MailNotifications {
    static final String OPEN_INBOX = "com.foldmail.android.OPEN_INBOX";
    private static final String CHANNEL = "incoming";
    private static final int ID = 1;
    private final Context context;
    private final Device device;
    private final NotificationManager manager;
    private final AtomicReference<CompletableFuture<Boolean>> pending = new AtomicReference<>();

    MailNotifications(Context context, Device device) {
        this.context = context;
        this.device = device;
        manager = context.getSystemService(NotificationManager.class);
    }

    private boolean authorized() {
        if (Build.VERSION.SDK_INT >= 33 && context.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)
                != PackageManager.PERMISSION_GRANTED) return false;
        if (!manager.areNotificationsEnabled()) return false;
        NotificationChannel channel = manager.getNotificationChannel(CHANNEL);
        return channel == null || channel.getImportance() != NotificationManager.IMPORTANCE_NONE;
    }

    boolean mayPrompt() {
        if (Build.VERSION.SDK_INT < 33 || context.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)
                == PackageManager.PERMISSION_GRANTED) return false;
        // If permission was revoked externally an existing enabled preference
        // still must not send a change of polling frequency to a login worker.
        try {
            String current = device.receiveSettings();
            return current == null || !new JSONObject(current).optBoolean("notifications");
        } catch (JSONException | ClassCastException invalid) {
            return true;
        }
    }

    boolean request() {
        if (Build.VERSION.SDK_INT < 33 || context.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)
                == PackageManager.PERMISSION_GRANTED) return authorized();
        if (!(device.activity() instanceof MainActivity screen) || !device.readerVisible()) return false;
        CompletableFuture<Boolean> reply = new CompletableFuture<>();
        if (!pending.compareAndSet(null, reply)) return false;
        try {
            screen.runOnUiThread(() -> {
                if (pending.get() != reply) return;
                if (device.activity() != screen || !device.readerVisible() || screen.isFinishing()) {
                    reply.complete(false);
                    return;
                }
                try {
                    screen.notificationPermission.launch(Manifest.permission.POST_NOTIFICATIONS);
                } catch (RuntimeException unavailable) {
                    reply.complete(false);
                }
            });
            return reply.get(120, TimeUnit.SECONDS) && authorized();
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
            return false;
        } catch (ExecutionException | TimeoutException unavailable) {
            return false;
        } finally {
            pending.compareAndSet(reply, null);
        }
    }

    void complete(boolean granted) {
        CompletableFuture<Boolean> reply = pending.get();
        if (reply != null) reply.complete(granted);
    }

    static Notification build(Context context, int count) {
        Intent inbox = new Intent(context, MainActivity.class).setAction(OPEN_INBOX);
        PendingIntent open = PendingIntent.getActivity(context, 0, inbox,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        return new Notification.Builder(context, CHANNEL)
                .setSmallIcon(android.R.drawable.ic_dialog_email)
                .setContentTitle("Foldmail")
                .setContentText("收到 " + count + " 封新邮件")
                .setContentIntent(open)
                .setAutoCancel(true)
                .setCategory(Notification.CATEGORY_EMAIL)
                .build();
    }

    void post(int count) {
        if (count <= 0 || !authorized()) return;
        manager.createNotificationChannel(new NotificationChannel(CHANNEL, "新邮件", NotificationManager.IMPORTANCE_DEFAULT));
        Notification notification = build(context, count);
        if (device.canNotify()) manager.notify(ID, notification);
    }
}
