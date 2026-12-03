package pl.almara.inwentaryzacja

import android.content.Context
import android.util.Log
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.OneTimeWorkRequest
import androidx.work.PeriodicWorkRequest
import androidx.work.WorkManager
import androidx.work.Worker
import androidx.work.WorkerParameters
import java.io.IOException
import java.time.Duration
import java.time.Instant
import java.util.concurrent.TimeUnit

class RwAutoApprovalWorker(context: Context, params: WorkerParameters) : Worker(context, params) {
    override fun doWork(): Result {
        val context = applicationContext
        try {
            RwStore.finalizeOverdue(context)
        } catch (error: IOException) {
            Log.e("RW", "Could not automatically approve overdue RWs", error)
            return Result.retry()
        }
        if (Settings.serverUrls(context).isNotEmpty() && RwStore.list(context).any {
                it.autoApproved && !DocumentBackups.isBackedUp(context, "RW", it.id)
            }) {
            SyncScheduler.request(context, automaticRwOnly = true)
        }
        return Result.success()
    }

    companion object {
        fun schedule(context: Context) {
            val workManager = WorkManager.getInstance(context)
            val now = Instant.now()
            val delay = Duration.between(now, RwShiftPolicy.nextCheck(now)).toMillis()
            val periodic = PeriodicWorkRequest.Builder(RwAutoApprovalWorker::class.java, 15, TimeUnit.MINUTES)
                .setInitialDelay(delay, TimeUnit.MILLISECONDS)
                .build()
            workManager.enqueueUniquePeriodicWork("rw-auto-approval-periodic", ExistingPeriodicWorkPolicy.KEEP, periodic)
            workManager.enqueueUniqueWork("rw-auto-approval-now", ExistingWorkPolicy.KEEP,
                OneTimeWorkRequest.Builder(RwAutoApprovalWorker::class.java).build())
        }
    }
}
