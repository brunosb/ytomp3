package com.bruno.ytomp3.download

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.SystemClock
import com.yausername.ffmpeg.FFmpeg
import com.yausername.youtubedl_android.YoutubeDL
import java.util.concurrent.atomic.AtomicBoolean

/** One user-initiated job; no boot receiver, scheduler, automatic restart or remote conversion. */
class DownloadService : Service() {
    companion object {
        const val ACTION_START = "com.bruno.ytomp3.download.START"
        const val ACTION_STOP = "com.bruno.ytomp3.download.STOP"
        const val CHANNEL = "mobile-download"
        private const val NOTIFICATION_ID = 4817
        private const val MAX_JOB_MS = 30L * 60L * 1000L
        private val runtimeGate = RuntimeUpdateGate()

        fun ensureChannel(context: Context): NotificationManager {
            val manager = context.getSystemService(NotificationManager::class.java)
            manager.createNotificationChannel(NotificationChannel(CHANNEL, "MP3 downloads", NotificationManager.IMPORTANCE_LOW))
            return manager
        }
    }

    private val main = Handler(Looper.getMainLooper())
    private val stopped = AtomicBoolean(false)
    @Volatile private var stopReason = "Download stopped."
    private var worker: Thread? = null
    private var jobId: String? = null
    private val timeout = Runnable { requestStop("Download exceeded the 30 minute limit.") }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            if (intent.getStringExtra("job") == jobId) requestStop("Download stopped by user.")
            if (worker == null) stopSelf(startId)
            return START_NOT_STICKY
        }
        val id = intent?.getStringExtra("job")
        if (intent?.action != ACTION_START || id == null || !JobStore.owns(id)) {
            if (worker == null) stopSelf(startId)
            return START_NOT_STICKY
        }
        if (worker != null) return START_NOT_STICKY
        jobId = id
        val url = intent.getStringExtra("url") ?: ""
        val folder = intent.getStringExtra("folder") ?: ""
        try {
            ensureChannel(this)
            val notification = notification(id, "Preparing download…", null)
            if (Build.VERSION.SDK_INT >= 35) {
                startForeground(NOTIFICATION_ID, notification,
                    ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC or ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROCESSING)
            } else if (Build.VERSION.SDK_INT >= 29) {
                startForeground(NOTIFICATION_ID, notification, ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC)
            } else {
                startForeground(NOTIFICATION_ID, notification)
            }
            worker = Thread({ runJob(id, url, folder, startId) }, "mobile-download-engine").apply { start() }
            main.postDelayed(timeout, MAX_JOB_MS)
        } catch (error: Exception) {
            CommandIo.executor.execute {
                try { JobStore.finish(this, id, false, "Could not start foreground service: ${error.message}") }
                finally { JobStore.release(id); main.post { stopSelf(startId) } }
            }
        }
        return START_NOT_STICKY
    }

    private fun runJob(id: String, rawUrl: String, folder: String, startId: Int) {
        var stage = "URL validation"
        var initializing = true
        var success = false
        var updateResult = RuntimeUpdateResult(null)
        val engine = AndroidEngine.runner()
        try {
            val url = DownloadPolicy.videoUrl(rawUrl)
            stage = "Folder access"
            val tree = SafStorage.selectedTree(this, folder)
            stage = "Private cache"
            val directory = JobStore.directory(this, id)
            check(directory.mkdirs()) { "Could not create private download cache." }
            SafStorage.checkRunning(stopped)
            stage = "Python/yt-dlp initialization"
            YoutubeDL.init(applicationContext)
            stage = "FFmpeg initialization"
            FFmpeg.init(applicationContext)
            initializing = false
            stage = "yt-dlp update"
            val updater = TransactionalRuntimeUpdater(
                AndroidRuntimeTransaction(applicationContext, directory, engine, stopped), stopped)
            runtimeGate.run(stopped, updater, { report(id, it, null) }) { result ->
                updateResult = result
                stage = "Download/conversion"
                report(id, updateResult.message("Downloading audio…"), null)
                val command = AndroidEngine.command(this, directory, url)
                val outputEvents = EngineOutput()
                var lastReport = 0L
                var lastPhase = ""
                engine.execute(command, AndroidEngine.environment(this, directory), directory, stopped) { line ->
                    if (!stopped.get()) outputEvents.accept(line)?.let { event ->
                        val now = SystemClock.elapsedRealtime()
                        // Stage changes bypass throttling, so conversion immediately clears progress.
                        if (event.message != lastPhase || now - lastReport >= 1000L) {
                            lastReport = now
                            lastPhase = event.message
                            report(id, updateResult.message(event.message), event.progress)
                        }
                    }
                }
                SafStorage.checkRunning(stopped)
                stage = "Folder export"
                report(id, updateResult.message("Saving MP3 to selected folder…"), null)
                val output = DownloadPolicy.onlyMp3(directory)
                val name = SafStorage.export(this, id, tree, output, stopped)
                SafStorage.checkRunning(stopped)
                success = JobStore.finish(this, id, true, updateResult.message("Saved $name"))
            }
        } catch (error: Throwable) {
            val message = if (!engine.safeToClean)
                "Engine termination could not be confirmed. Cache retained; new downloads blocked. Force-stop the app in Android settings before restarting."
                else if (stopped.get() || error is InterruptedException) stopReason
                else if (initializing) "$stage failed: ${BootstrapFailure.describe(error)}"
                else "$stage failed: ${(error.message ?: error.javaClass.simpleName).filter { !it.isISOControl() }.take(1000)}"
            // Catch linkage/initialization failures as well as extractor, network and provider errors.
            try { JobStore.finish(this, id, false, updateResult.message(message)) } catch (_: Exception) { }
        } finally {
            // Clear interruption only after the engine has unwound, so cleanup can close/delete files.
            Thread.interrupted()
            val canRelease = engine.safeToClean
            if (canRelease) {
                if (!success) {
                    try { JobStore.discardExport(this, id) } catch (_: Exception) { /* Keep journal for next retry. */ }
                }
                JobStore.cleanupDirectory(this, id)
            }
            // A failed termination deliberately quarantines the cache AND active slot.
            main.post {
                main.removeCallbacks(timeout)
                worker = null
                jobId = null
                if (canRelease) JobStore.release(id)
                stopForeground(STOP_FOREGROUND_REMOVE)
                stopSelf(startId)
            }
        }
    }

    private fun report(id: String, message: String, value: Double?) {
        JobStore.progress(this, id, message, value)
        main.post {
            if (!stopped.get() && jobId == id && worker != null) {
                getSystemService(NotificationManager::class.java).notify(NOTIFICATION_ID, notification(id, message, value))
            }
        }
    }

    private fun notification(id: String, message: String, progress: Double?): Notification {
        val stop = PendingIntent.getService(this, 4818,
            Intent(this, DownloadService::class.java).setAction(ACTION_STOP).putExtra("job", id),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        val builder = Notification.Builder(this, CHANNEL)
            .setSmallIcon(android.R.drawable.stat_sys_download)
            .setContentTitle("YTOMP3 — MP3 download")
            .setContentText(message).setOngoing(true).setOnlyAlertOnce(true)
            .setCategory(Notification.CATEGORY_PROGRESS)
            .setProgress(100, progress?.toInt() ?: 0, progress == null)
            .addAction(Notification.Action.Builder(null, "Stop", stop).build())
        packageManager.getLaunchIntentForPackage(packageName)?.let { launch ->
            builder.setContentIntent(PendingIntent.getActivity(this, 4819, launch,
                PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE))
        }
        return builder.build()
    }

    private fun requestStop(reason: String) {
        if (!stopped.compareAndSet(false, true)) return
        stopReason = reason
        main.removeCallbacks(timeout)
        worker?.interrupt()
        // The worker owns group termination and reaping before it can clean/release anything.
        stopForeground(STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    override fun onTimeout(startId: Int, fgsType: Int) {
        requestStop("Android stopped the download because its foreground-service time limit was reached.")
    }

    override fun onDestroy() {
        if (worker != null) requestStop("Android stopped the download service.")
        main.removeCallbacks(timeout)
        super.onDestroy()
    }
}
