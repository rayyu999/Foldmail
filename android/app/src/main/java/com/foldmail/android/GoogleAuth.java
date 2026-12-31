package com.foldmail.android;

import android.accounts.Account;
import android.accounts.AccountManager;
import android.app.Activity;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.os.Looper;
import android.os.SystemClock;

import com.google.android.gms.auth.api.identity.AuthorizationRequest;
import com.google.android.gms.auth.api.identity.AuthorizationResult;
import com.google.android.gms.auth.api.identity.ClearTokenRequest;
import com.google.android.gms.auth.api.identity.Identity;
import com.google.android.gms.auth.api.signin.GoogleSignInAccount;
import com.google.android.gms.common.ConnectionResult;
import com.google.android.gms.common.GoogleApiAvailability;
import com.google.android.gms.common.api.ApiException;
import com.google.android.gms.common.api.CommonStatusCodes;
import com.google.android.gms.common.api.Scope;
import com.google.android.gms.tasks.Task;
import com.google.android.gms.tasks.Tasks;

import org.json.JSONException;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.List;
import java.util.concurrent.CancellationException;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;
import java.util.function.Supplier;

/** Native Google authorization. Tokens stay in memory and are returned only to the Python bridge. */
final class GoogleAuth {
    // Requests gmail.modify so users can also move spam/inbox mail and move messages to Trash.
    static final String SCOPE_READ = "https://www.googleapis.com/auth/gmail.modify";
    static final String SCOPE_SEND = "https://www.googleapis.com/auth/gmail.send";
    static final List<String> SCOPES = Collections.unmodifiableList(Arrays.asList(SCOPE_READ, SCOPE_SEND));
    static final long TIMEOUT_MS = 180_000;
    static final String CANCELLED = "cancelled";
    static final String UNAVAILABLE = "unavailable";
    static final String REAUTHORIZE = "reauthorize";
    static final String TIMEOUT = "timeout";
    static final String FAILED = "failed";
    private static final String GOOGLE_TYPE = "com.google";

    // Package-private so instrumentation tests can substitute a simulated gateway.
    Gateway gateway;
    long timeoutMs;

    private final Device device;
    private final Context context;
    private static final AtomicInteger nextRequestCode = new AtomicInteger();
    private final ConcurrentHashMap<Integer, Interaction> waiting = new ConcurrentHashMap<>();

    GoogleAuth(Device device, Context context, Gateway gateway, long timeoutMs) {
        this.device = device;
        this.context = context;
        this.gateway = gateway;
        this.timeoutMs = timeoutMs;
    }

    interface Gateway {
        boolean available(Context context);

        String clearToken(Context context, String token, long timeoutMs);

        Result authorize(Context context, Account account, List<String> scopes, long timeoutMs);

        Result fromIntent(Context context, Intent data);

        Intent chooserIntent();

        String startChooser(Activity activity, Intent intent, int requestCode);

        String startAuthorization(Activity activity, PendingIntent pending, int requestCode);
    }

    static final class Result {
        final String token;
        final List<String> scopes;
        final PendingIntent pending;
        final String email;
        final String error;

        private Result(String token, List<String> scopes, PendingIntent pending, String email, String error) {
            this.token = token;
            this.scopes = scopes;
            this.pending = pending;
            this.email = email;
            this.error = error;
        }

        static Result token(String token, List<String> scopes, String email) {
            return new Result(token, scopes, null, email, null);
        }

        static Result resolution(PendingIntent pending) {
            return new Result(null, null, pending, null, null);
        }

        static Result error(String code) {
            return new Result(null, null, null, null, code);
        }
    }

    private static final class Interaction {
        boolean arrived;
        int resultCode;
        Intent data;
    }

    private static final class Event {
        final int resultCode;
        final Intent data;
        final String error;

        private Event(int resultCode, Intent data, String error) {
            this.resultCode = resultCode;
            this.data = data;
            this.error = error;
        }

        static Event error(String code) {
            return new Event(0, null, code);
        }
    }

    private static final class Stop extends Exception {
        final String code;

        Stop(String code) {
            this.code = code;
        }
    }

    String token(String email, String staleToken, boolean interactive) {
        long deadline = SystemClock.elapsedRealtime() + timeoutMs;
        String pinned = email == null ? "" : email.trim();
        String stale = staleToken == null ? "" : staleToken;
        Gateway backend = gateway;
        try {
            checkState(interactive);
            if (backend == null || !backend.available(context)) throw new Stop(UNAVAILABLE);
            if (pinned.isEmpty() && !interactive) throw new Stop(REAUTHORIZE);
            if (!stale.isEmpty()) {
                String error = backend.clearToken(context, stale, remaining(deadline));
                if (error != null) throw new Stop(sanitize(error));
                checkState(interactive);
            }
            String accountEmail = pinned.isEmpty() ? chooseAccount(backend, deadline) : pinned;
            checkState(interactive);
            Result result = backend.authorize(context, new Account(accountEmail, GOOGLE_TYPE), SCOPES,
                    remaining(deadline));
            if (result == null) throw new Stop(FAILED);
            if (result.error != null) throw new Stop(sanitize(result.error));
            if (result.pending != null) {
                if (!interactive) throw new Stop(REAUTHORIZE);
                result = resolve(backend, result.pending, deadline);
            }
            checkState(interactive);
            if (result == null) throw new Stop(FAILED);
            if (result.error != null) throw new Stop(sanitize(result.error));
            if (result.pending != null) throw new Stop(FAILED);
            if (result.email != null && !result.email.trim().isEmpty()
                    && !result.email.trim().equalsIgnoreCase(accountEmail)) throw new Stop(FAILED);
            List<String> scopes = result.scopes;
            if (scopes == null || !scopes.contains(SCOPE_READ) || !scopes.contains(SCOPE_SEND))
                throw new Stop(REAUTHORIZE);
            String accessToken = result.token;
            if (!validToken(accessToken)) throw new Stop(FAILED);
            return success(accountEmail, accessToken);
        } catch (Stop stop) {
            return error(stop.code);
        } catch (RuntimeException failure) {
            return error(FAILED);
        }
    }

    boolean onResult(int requestCode, int resultCode, Intent data) {
        Interaction interaction = waiting.remove(requestCode);
        if (interaction == null) return false;
        synchronized (interaction) {
            interaction.resultCode = resultCode;
            interaction.data = data;
            interaction.arrived = true;
            interaction.notifyAll();
        }
        return true;
    }

    private void checkState(boolean interactive) throws Stop {
        if (device.stopped() || (interactive && device.cancelled)) throw new Stop(CANCELLED);
    }

    private long remaining(long deadline) throws Stop {
        long left = deadline - SystemClock.elapsedRealtime();
        if (left <= 0) throw new Stop(TIMEOUT);
        return left;
    }

    private int register(Interaction interaction) {
        while (true) {
            int code = 0x4A00 + (nextRequestCode.getAndIncrement() & 0x3FFF);
            if (waiting.putIfAbsent(code, interaction) == null) return code;
        }
    }

    private String chooseAccount(Gateway backend, long deadline) throws Stop {
        checkState(true);
        Intent intent;
        try {
            intent = backend.chooserIntent();
        } catch (RuntimeException failure) {
            throw new Stop(FAILED);
        }
        if (intent == null) throw new Stop(FAILED);
        Activity activity = device.activity();
        if (activity == null || activity.isFinishing() || activity.isDestroyed()) throw new Stop(CANCELLED);
        Interaction interaction = new Interaction();
        int requestCode = register(interaction);
        try {
            String launchError = onMain(activity, deadline,
                    () -> backend.startChooser(activity, intent, requestCode));
            if (launchError != null) throw new Stop(sanitize(launchError));
            Event event = await(interaction, deadline);
            if (event.error != null) throw new Stop(event.error);
            if (event.resultCode != Activity.RESULT_OK) throw new Stop(CANCELLED);
            if (event.data == null) throw new Stop(FAILED);
            String type = event.data.getStringExtra(AccountManager.KEY_ACCOUNT_TYPE);
            String name = event.data.getStringExtra(AccountManager.KEY_ACCOUNT_NAME);
            if (!GOOGLE_TYPE.equals(type) || name == null) throw new Stop(FAILED);
            name = name.trim();
            if (name.isEmpty()) throw new Stop(FAILED);
            return name;
        } finally {
            waiting.remove(requestCode);
        }
    }

    private Result resolve(Gateway backend, PendingIntent pending, long deadline) throws Stop {
        Activity activity = device.activity();
        if (activity == null || activity.isFinishing() || activity.isDestroyed()) throw new Stop(CANCELLED);
        Interaction interaction = new Interaction();
        int requestCode = register(interaction);
        try {
            String launchError = onMain(activity, deadline,
                    () -> backend.startAuthorization(activity, pending, requestCode));
            if (launchError != null) throw new Stop(sanitize(launchError));
            Event event = await(interaction, deadline);
            if (event.error != null) throw new Stop(event.error);
            if (event.resultCode != Activity.RESULT_OK) throw new Stop(CANCELLED);
            if (event.data == null) throw new Stop(FAILED);
            Result result;
            try {
                result = backend.fromIntent(context, event.data);
            } catch (RuntimeException failure) {
                throw new Stop(FAILED);
            }
            if (result == null) throw new Stop(FAILED);
            if (result.error != null) throw new Stop(sanitize(result.error));
            return result;
        } finally {
            waiting.remove(requestCode);
        }
    }

    private Event await(Interaction interaction, long deadline) {
        while (true) {
            if (device.stopped() || device.cancelled) return Event.error(CANCELLED);
            long left = deadline - SystemClock.elapsedRealtime();
            if (left <= 0) return Event.error(TIMEOUT);
            synchronized (interaction) {
                if (interaction.arrived) {
                    if (device.stopped() || device.cancelled) return Event.error(CANCELLED);
                    return new Event(interaction.resultCode, interaction.data, null);
                }
                try {
                    interaction.wait(Math.min(left, 25));
                } catch (InterruptedException failure) {
                    Thread.currentThread().interrupt();
                    return Event.error(CANCELLED);
                }
            }
        }
    }

    private String onMain(Activity activity, long deadline, Supplier<String> launch) throws Stop {
        if (Looper.myLooper() == Looper.getMainLooper()) {
            if (deadline - SystemClock.elapsedRealtime() <= 0) return TIMEOUT;
            if (device.stopped() || device.cancelled || activity.isFinishing() || activity.isDestroyed())
                return CANCELLED;
            try {
                return launch.get();
            } catch (RuntimeException failure) {
                return FAILED;
            }
        }
        long left = remaining(deadline);
        CountDownLatch done = new CountDownLatch(1);
        AtomicReference<String> outcome = new AtomicReference<>();
        activity.runOnUiThread(() -> {
            try {
                if (SystemClock.elapsedRealtime() >= deadline) {
                    outcome.set(TIMEOUT);
                } else if (device.stopped() || device.cancelled || activity.isFinishing()
                        || activity.isDestroyed()) {
                    outcome.set(CANCELLED);
                } else {
                    outcome.set(launch.get());
                }
            } catch (RuntimeException failure) {
                outcome.set(FAILED);
            } finally {
                done.countDown();
            }
        });
        try {
            if (!done.await(left, TimeUnit.MILLISECONDS)) return TIMEOUT;
        } catch (InterruptedException failure) {
            Thread.currentThread().interrupt();
            return CANCELLED;
        }
        return outcome.get();
    }

    private static boolean validToken(String token) {
        if (token == null || token.isEmpty() || token.length() > 8192) return false;
        for (int i = 0; i < token.length(); i++) {
            char c = token.charAt(i);
            if (c < 33 || c > 126) return false;
        }
        return true;
    }

    private static String sanitize(String code) {
        if (CANCELLED.equals(code) || UNAVAILABLE.equals(code) || REAUTHORIZE.equals(code)
                || TIMEOUT.equals(code)) return code;
        return FAILED;
    }

    private static String error(String code) {
        return "{\"error\":\"" + sanitize(code) + "\"}";
    }

    private static String success(String email, String token) {
        try {
            return new JSONObject().put("email", email).put("token", token).toString();
        } catch (JSONException failure) {
            return error(FAILED);
        }
    }

    static final class PlayGateway implements Gateway {
        private final Device device;

        PlayGateway(Device device) {
            this.device = device;
        }

        // Play services may still finish after the user has cancelled. Stop waiting
        // on the login thread without interrupting another mailbox's silent renewal.
        <T> T await(Task<T> task, long timeoutMs)
                throws TimeoutException, InterruptedException, ExecutionException {
            long deadline = SystemClock.elapsedRealtime() + timeoutMs;
            CountDownLatch ready = new CountDownLatch(1);
            task.addOnCompleteListener(Runnable::run, ignored -> ready.countDown());
            while (true) {
                if (device.stopped() || (device.cancelled && Thread.currentThread() == device.loginThread))
                    throw new CancellationException();
                long left = deadline - SystemClock.elapsedRealtime();
                if (left <= 0) throw new TimeoutException();
                if (ready.await(Math.min(left, 100), TimeUnit.MILLISECONDS)) return Tasks.await(task);
            }
        }

        @Override public boolean available(Context context) {
            try {
                return GoogleApiAvailability.getInstance().isGooglePlayServicesAvailable(context)
                        == ConnectionResult.SUCCESS;
            } catch (RuntimeException failure) {
                return false;
            }
        }

        @Override public String clearToken(Context context, String token, long timeoutMs) {
            if (timeoutMs <= 0) return TIMEOUT;
            try {
                Task<Void> task = Identity.getAuthorizationClient(context)
                        .clearToken(ClearTokenRequest.builder().setToken(token).build());
                await(task, timeoutMs);
                return null;
            } catch (CancellationException failure) {
                return CANCELLED;
            } catch (TimeoutException failure) {
                return TIMEOUT;
            } catch (InterruptedException failure) {
                Thread.currentThread().interrupt();
                return CANCELLED;
            } catch (ExecutionException failure) {
                return status(failure.getCause());
            } catch (RuntimeException failure) {
                return FAILED;
            }
        }

        @Override public Result authorize(Context context, Account account, List<String> scopes, long timeoutMs) {
            if (timeoutMs <= 0) return Result.error(TIMEOUT);
            List<Scope> requested = new ArrayList<>(scopes.size());
            for (String scope : scopes) requested.add(new Scope(scope));
            try {
                AuthorizationRequest request = AuthorizationRequest.builder()
                        .setAccount(account)
                        .setRequestedScopes(requested)
                        .build();
                AuthorizationResult result = await(
                        Identity.getAuthorizationClient(context).authorize(request), timeoutMs);
                return convert(result);
            } catch (CancellationException failure) {
                return Result.error(CANCELLED);
            } catch (TimeoutException failure) {
                return Result.error(TIMEOUT);
            } catch (InterruptedException failure) {
                Thread.currentThread().interrupt();
                return Result.error(CANCELLED);
            } catch (ExecutionException failure) {
                return Result.error(status(failure.getCause()));
            } catch (RuntimeException failure) {
                return Result.error(FAILED);
            }
        }

        @Override public Result fromIntent(Context context, Intent data) {
            if (data == null) return Result.error(FAILED);
            try {
                return convert(Identity.getAuthorizationClient(context).getAuthorizationResultFromIntent(data));
            } catch (ApiException failure) {
                return Result.error(status(failure));
            } catch (RuntimeException failure) {
                return Result.error(FAILED);
            }
        }

        @Override public Intent chooserIntent() {
            return AccountManager.newChooseAccountIntent(null, null, new String[]{GOOGLE_TYPE},
                    false, null, null, null, null);
        }

        @Override public String startChooser(Activity activity, Intent intent, int requestCode) {
            try {
                activity.startActivityForResult(intent, requestCode);
                return null;
            } catch (RuntimeException failure) {
                return FAILED;
            }
        }

        @Override public String startAuthorization(Activity activity, PendingIntent pending, int requestCode) {
            try {
                activity.startIntentSenderForResult(pending.getIntentSender(), requestCode, null, 0, 0, 0);
                return null;
            } catch (android.content.IntentSender.SendIntentException | RuntimeException failure) {
                return FAILED;
            }
        }

        private static Result convert(AuthorizationResult result) {
            if (result == null) return Result.error(FAILED);
            if (result.hasResolution()) {
                PendingIntent pending = result.getPendingIntent();
                return pending == null ? Result.error(FAILED) : Result.resolution(pending);
            }
            String email = null;
            try {
                GoogleSignInAccount account = result.toGoogleSignInAccount();
                if (account != null) email = account.getEmail();
            } catch (RuntimeException ignored) { /* The account is returned from the pinned request. */ }
            return Result.token(result.getAccessToken(), result.getGrantedScopes(), email);
        }

        private static String status(Throwable cause) {
            if (cause instanceof ApiException) {
                int code = ((ApiException) cause).getStatusCode();
                if (code == CommonStatusCodes.SERVICE_VERSION_UPDATE_REQUIRED
                        || code == CommonStatusCodes.SERVICE_DISABLED) return UNAVAILABLE;
                if (code == CommonStatusCodes.CANCELED) return CANCELLED;
                if (code == CommonStatusCodes.SIGN_IN_REQUIRED
                        || code == CommonStatusCodes.RESOLUTION_REQUIRED) return REAUTHORIZE;
                if (code == CommonStatusCodes.TIMEOUT) return TIMEOUT;
                return FAILED;
            }
            if (cause instanceof InterruptedException) {
                Thread.currentThread().interrupt();
                return CANCELLED;
            }
            return FAILED;
        }
    }
}
