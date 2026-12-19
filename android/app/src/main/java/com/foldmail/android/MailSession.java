package com.foldmail.android;

import android.app.Activity;
import android.content.Context;

import com.chaquo.python.PyObject;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;

import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/** One service per running task. A browser handoff can outlive its Activity. */
final class MailSession {
    // All local mutations, teardown and the next service's startup share one queue.
    // No network call can delay it or write back after a new session has loaded.
    private static final ExecutorService LOCAL = Executors.newSingleThreadExecutor();
    private static final ExecutorService NETWORK = Executors.newFixedThreadPool(6);
    private static final ExecutorService IMAGES = Executors.newFixedThreadPool(3);
    private static final ExecutorService LOGIN = Executors.newSingleThreadExecutor();
    // The Python service owns transfer I/O. Serialize controls with hide, away from inbox and login work.
    private static final ExecutorService TRANSFER = Executors.newSingleThreadExecutor();
    private static MailSession current;

    final Device device;
    private volatile PyObject service;
    private CompletableFuture<Void> login;

    private MailSession(Activity activity) {
        device = new Device(activity);
    }

    // Called on the main thread. The session never holds a strong Activity reference.
    static MailSession attach(Activity activity) {
        if (current == null) current = new MailSession(activity);
        current.device.attach(activity);
        return current;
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
        current = null;
        device.cancelled = true;
        LOCAL.execute(() -> {
            device.retire();
            if (service != null) service.callAttr("close");
        });
    }
}
