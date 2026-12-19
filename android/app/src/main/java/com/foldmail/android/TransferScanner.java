package com.foldmail.android;

import android.Manifest;
import android.app.Activity;
import android.app.Dialog;
import android.content.ContentResolver;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.res.AssetFileDescriptor;
import android.graphics.Color;
import android.net.Uri;
import android.os.CancellationSignal;
import android.os.Handler;
import android.os.Looper;
import android.view.Gravity;
import android.view.Window;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;

import androidx.activity.result.ActivityResultLauncher;
import androidx.activity.result.contract.ActivityResultContracts;
import androidx.camera.core.CameraInfo;
import androidx.camera.core.CameraState;
import androidx.camera.core.ImageProxy;
import androidx.camera.view.CameraController;
import androidx.camera.view.LifecycleCameraController;
import androidx.camera.view.PreviewView;
import androidx.core.content.ContextCompat;
import androidx.lifecycle.Observer;

import java.io.IOException;
import java.io.InputStream;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.function.Consumer;

/** One in-app scan at a time. Only the permission prompt and picker may survive onPause. */
final class TransferScanner {
    private final MainActivity activity;
    private final ActivityResultLauncher<String> permission;
    private final ActivityResultLauncher<Intent> picker;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final ExecutorService decoder = Executors.newSingleThreadExecutor();
    private Consumer<String> pending;
    private Runnable afterResume;
    private boolean resumed;
    private boolean external;
    private Dialog dialog;
    private LifecycleCameraController camera;
    private CameraInfo cameraInfo;
    private CancellationSignal reading;
    private final Observer<CameraState> cameraState = state -> {
        if (state.getError() != null) finish("unavailable");
    };
    private final Runnable timeout = () -> finish("cancelled");

    TransferScanner(MainActivity activity) {
        this.activity = activity;
        permission = activity.registerForActivityResult(new ActivityResultContracts.RequestPermission(),
                granted -> returned(() -> {
                    if (granted) openCamera();
                    else finish("denied");
                }));
        picker = activity.registerForActivityResult(new ActivityResultContracts.StartActivityForResult(),
                result -> returned(() -> {
                    Intent data = result.getData();
                    if (result.getResultCode() != Activity.RESULT_OK || data == null) finish("cancelled");
                    else read(data.getData());
                }));
    }

    void start(String source, Consumer<String> reply) {
        if (!resumed || pending != null) {
            reply.accept("cancelled");
            return;
        }
        pending = reply;
        try {
            if ("image".equals(source)) {
                external = true;
                picker.launch(new Intent(Intent.ACTION_OPEN_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE)
                        .setType("image/*").putExtra(Intent.EXTRA_LOCAL_ONLY, true));
            } else if ("camera".equals(source)) {
                if (activity.checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) {
                    openCamera();
                } else {
                    external = true;
                    permission.launch(Manifest.permission.CAMERA);
                }
            } else {
                finish("invalid");
            }
        } catch (RuntimeException unavailable) {
            finish("image".equals(source) ? "invalid" : "unavailable");
        }
    }

    private void returned(Runnable action) {
        if (!external || pending == null) return;
        external = false;
        if (resumed) action.run();
        else afterResume = action;
    }

    void resume() {
        resumed = true;
        if (afterResume == null) return;
        Runnable action = afterResume;
        afterResume = null;
        action.run();
    }

    void pause() {
        resumed = false;
        if (!external) cancel();
    }

    void cancel() {
        finish("cancelled");
    }

    void close() {
        cancel();
        decoder.shutdownNow();
    }

    private void read(Uri uri) {
        if (uri == null || !ContentResolver.SCHEME_CONTENT.equals(uri.getScheme())
                || uri.getAuthority() == null || uri.getAuthority().equals(activity.getPackageName() + ".updates")) {
            finish("invalid");
            return;
        }
        Consumer<String> request = pending;
        CancellationSignal signal = new CancellationSignal();
        reading = signal;
        main.postDelayed(timeout, 15000);
        decoder.execute(() -> {
            String decoded;
            try (AssetFileDescriptor file = activity.getContentResolver().openAssetFileDescriptor(uri, "r", signal)) {
                if (file == null) throw new IOException();
                try (InputStream input = file.createInputStream()) {
                    signal.setOnCancelListener(() -> {
                        try {
                            input.close();
                        } catch (IOException ignored) { }
                    });
                    decoded = TransferQr.image(input);
                } finally {
                    signal.setOnCancelListener(null);
                }
            } catch (IOException | RuntimeException ignored) {
                decoded = null;
            }
            String result = decoded == null ? "invalid" : decoded;
            main.post(() -> {
                if (pending == request) finish(result);
            });
        });
    }

    private void openCamera() {
        try {
            dialog = new Dialog(activity, android.R.style.Theme_Material_Light_NoActionBar_Fullscreen);
            dialog.requestWindowFeature(Window.FEATURE_NO_TITLE);
            dialog.getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
            dialog.setOnCancelListener(ignored -> cancel());
            LinearLayout layout = new LinearLayout(activity);
            layout.setOrientation(LinearLayout.VERTICAL);
            layout.setBackgroundColor(Color.BLACK);
            int pad = (int) (24 * activity.getResources().getDisplayMetrics().density);
            layout.setPadding(0, pad * 2, 0, pad * 2);
            TextView prompt = new TextView(activity);
            prompt.setText("将电脑上的 Foldmail 二维码放入画面");
            prompt.setTextColor(Color.WHITE);
            prompt.setTextSize(17);
            prompt.setGravity(Gravity.CENTER);
            prompt.setPadding(pad, pad, pad, pad);
            layout.addView(prompt, -1, -2);
            PreviewView preview = new PreviewView(activity);
            layout.addView(preview, new LinearLayout.LayoutParams(-1, 0, 1));
            Button cancel = new Button(activity);
            cancel.setText("取消扫码");
            cancel.setOnClickListener(view -> cancel());
            layout.addView(cancel, -1, -2);
            dialog.setContentView(layout);
            dialog.show();
            main.postDelayed(timeout, 120000);

            LifecycleCameraController controller = new LifecycleCameraController(activity);
            camera = controller;
            controller.setEnabledUseCases(CameraController.IMAGE_ANALYSIS);
            controller.setImageAnalysisAnalyzer(decoder, image -> analyze(controller, image));
            // A warm CameraX provider can be ready before the dialog has a measured viewport.
            preview.post(() -> bind(preview, controller));
        } catch (RuntimeException unavailable) {
            finish("unavailable");
        }
    }

    private void bind(PreviewView preview, LifecycleCameraController controller) {
        if (camera != controller) return;
        var ready = controller.getInitializationFuture();
        ready.addListener(() -> {
            if (camera != controller) return;
            try {
                ready.get();
                preview.setController(controller);
                controller.bindToLifecycle(activity);
                cameraInfo = controller.getCameraInfo();
                if (cameraInfo == null) finish("unavailable");
                else cameraInfo.getCameraState().observe(activity, cameraState);
            } catch (Exception unavailable) {
                finish("unavailable");
            }
        }, ContextCompat.getMainExecutor(activity));
    }

    private void analyze(LifecycleCameraController owner, ImageProxy image) {
        try {
            ImageProxy.PlaneProxy y = image.getPlanes()[0];
            String value = TransferQr.frame(y.getBuffer(), image.getWidth(), image.getHeight(), y.getRowStride());
            if (value != null) main.post(() -> {
                if (camera == owner) finish(value);
            });
        } finally {
            image.close();
        }
    }

    private void finish(String result) {
        if (pending == null) return;
        Consumer<String> reply = pending;
        pending = null;
        external = false;
        afterResume = null;
        main.removeCallbacks(timeout);
        if (reading != null) {
            reading.cancel();
            reading = null;
        }
        if (cameraInfo != null) {
            cameraInfo.getCameraState().removeObserver(cameraState);
            cameraInfo = null;
        }
        if (camera != null) {
            LifecycleCameraController old = camera;
            camera = null;
            old.clearImageAnalysisAnalyzer();
            old.unbind();
        }
        if (dialog != null) {
            dialog.dismiss();
            dialog = null;
        }
        reply.accept(result);
    }
}
