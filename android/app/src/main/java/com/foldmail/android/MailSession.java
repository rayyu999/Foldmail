package com.foldmail.android;

import android.app.Activity;
import android.content.Context;
import android.os.Handler;
import android.os.Looper;

import com.chaquo.python.PyObject;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;

import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.function.BooleanSupplier;

/** The Activity and the system job share one Python service and its per-mailbox locks. */
final class MailSession {
    // All local mutations, teardown and the next service's startup share one queue.
    // No network call can delay it or write back after a new session has loaded.
    private static final ExecutorService LOCAL = Executors.newSingleThreadExecutor();
    private static final ExecutorService NETWORK = Executors.newFixedThreadPool(6);
    private static final ExecutorService IMAGES = Executors.newFixedThreadPool(3);
    private static final ExecutorService LOGIN = Executors.newSingleThreadExecutor();
    // The Python service owns transfer I/O. Serialize controls with hide, away from inbox and login work.
    private static final ExecutorService TRANSFER = Executors.newSingleThreadExecutor();
    private static final Handler MAIN = new Handler(Looper.getMainLooper());
    private static MailSession current;

    final Device device;
    private volatile PyObject service;
    private CompletableFuture<Void> login;

    private boolean headless = true;
    private boolean polling;

    private MailSession(Context context) {
        device = new Device(context);
    }

    // Called on the main thread. The session never holds a strong Activity reference.
    static MailSession attach(Activity activity) {
        if (current == null) current = new MailSession(activity);
        current.headless = false;
        current.device.attach(activity);
        return current;
    }

    // JobService callbacks and Activity lifecycle changes run on the main thread.
    static boolean poll(Context context, BooleanSupplier allowed, Runnable done) {
        if (current == null) current = new MailSession(context);
        MailSession session = current;
        if (session.polling || session.device.readerVisible()) return false;
        session.polling = true;
        session.start(context, backend -> NETWORK.execute(() -> {
            Device device = session.device;
            device.job.set(allowed);
            try {
                if (backend != null && device.pollAllowed()) backend.callAttr("poll");
            } catch (RuntimeException ignored) {
                // Leave the next attempt to the periodic job. Never launch UI for a failed sync.
            } finally {
                device.job.remove();
                MAIN.post(() -> {
                    session.polling = false;
                    if (session.headless && current == session) session.retire();
                    done.run();
                });
            }
        }));
        return true;
    }

    void start(Context context, java.util.function.Consumer<PyObject> ready) {
        LOCAL.execute(() -> {
            try {
                if (!Python.isStarted()) Python.start(new AndroidPlatform(context));
                if (service == null) {
                    service = Python.getInstance().getModule("android_backend").callAttr("AndroidBridge", device);
                }
            } catch (RuntimeException failure) {
                ready.accept(null);
                return;
            }
            ready.accept(service);
        });
    }

    boolean awaitingLogin() {
        return login != null && !login.isDone();
    }

    void afterLogin(Runnable resume) {
        login.thenRun(resume);
    }

    boolean dispatch(String method, Runnable request) {
        switch (method) {
            case "oauth":
            case "transferLogin":
                if (awaitingLogin()) return false;
                device.cancelled = false;
                login = CompletableFuture.runAsync(() -> {
                    device.loginThread = Thread.currentThread();
                    try {
                        request.run();
                    } finally {
                        device.loginThread = null;
                    }
                }, LOGIN);
                break;
            case "transferInfo":
            case "transferScan":
            case "transferStart":
            case "transferStatus":
            case "transferConfirm":
            case "transferOffer":
            case "transferAccept":
            case "transferCancelLogin":
            case "transferCancel":
                TRANSFER.execute(request);
                break;
            case "mailImage":
                IMAGES.execute(request);
                break;
            case "mailContent":
            case "inbox":
            case "connect":
            case "send":
            case "checkUpdates":
            case "downloadUpdate":
            case "installUpdate":
                NETWORK.execute(request);
                break;
            default:
                LOCAL.execute(request);
        }
        return true;
    }

    void saveReceiving(boolean notifications, Runnable request) {
        // A normal settings write must finish before exit, even if every
        // network worker is busy. Only a new permission prompt can wait for UI.
        LOCAL.execute(() -> {
            if (notifications && device.notifications.mayPrompt()) LOGIN.execute(request);
            else request.run();
        });
    }

    void screenOff() {
        TRANSFER.execute(() -> {
            if (service != null) service.callAttr("screen_off");
            device.transferNetwork.reset();
        });
    }

    void hide() {
        TRANSFER.execute(() -> {
            if (service != null) service.callAttr("hide");
            device.transferNetwork.reset();
        });
    }

    void finishAfterWrites(Runnable finish) {
        LOCAL.execute(finish);
    }

    void detach(Activity activity) {
        if (!device.detach(activity) || !activity.isFinishing()) return;
        retire();
    }

    private void retire() {
        current = null;
        device.cancelled = true;
        device.notifications.complete(false);
        LOCAL.execute(() -> {
            device.retire();
            if (service != null) service.callAttr("close");
        });
    }
}
