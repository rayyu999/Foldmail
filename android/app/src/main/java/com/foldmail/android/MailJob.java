package com.foldmail.android;

import android.app.job.JobInfo;
import android.app.job.JobParameters;
import android.app.job.JobScheduler;
import android.app.job.JobService;
import android.content.ComponentName;
import android.content.Context;

import java.util.concurrent.TimeUnit;

/** The system owns the periodic timer, network constraint and reboot recovery. */
public final class MailJob extends JobService {
    static final int ID = 1;
    private volatile JobParameters running;

    static void schedule(Context context, boolean enabled, int minutes) {
        JobScheduler scheduler = context.getSystemService(JobScheduler.class);
        JobInfo current = scheduler.getPendingJob(ID);
        if (!enabled) {
            if (current != null) scheduler.cancel(ID);
            return;
        }
        if (minutes != 15 && minutes != 30 && minutes != 60) throw new IllegalArgumentException();
        long interval = TimeUnit.MINUTES.toMillis(minutes);
        if (current != null && current.getIntervalMillis() == interval && current.isPersisted()
                && current.getNetworkType() == JobInfo.NETWORK_TYPE_ANY) return;
        JobInfo job = new JobInfo.Builder(ID, new ComponentName(context, MailJob.class))
                .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)
                .setPeriodic(interval)
                .setPersisted(true)
                .build();
        if (scheduler.schedule(job) != JobScheduler.RESULT_SUCCESS) throw new IllegalStateException();
    }

    @Override public boolean onStartJob(JobParameters params) {
        running = params;
        boolean started = MailSession.poll(getApplicationContext(), () -> running == params, () -> {
            if (running == params) {
                running = null;
                jobFinished(params, false);
            }
        });
        if (!started) running = null;
        return started;
    }

    @Override public boolean onStopJob(JobParameters params) {
        // The provider may still be returning. Invalidate this run before any further account or alert.
        running = null;
        return false;
    }
}
