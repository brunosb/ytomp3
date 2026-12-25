package com.bruno.ytomp3.download

import android.Manifest
import android.app.Activity
import android.app.NotificationManager
import android.content.Intent
import android.os.Build
import android.os.Handler
import android.os.Looper
import androidx.activity.result.ActivityResult
import app.tauri.PermissionState
import app.tauri.annotation.ActivityCallback
import app.tauri.annotation.Command
import app.tauri.annotation.InvokeArg
import app.tauri.annotation.Permission
import app.tauri.annotation.PermissionCallback
import app.tauri.annotation.TauriPlugin
import app.tauri.plugin.Invoke
import app.tauri.plugin.JSObject
import app.tauri.plugin.Plugin
import org.json.JSONObject
import java.util.concurrent.atomic.AtomicBoolean

@InvokeArg
class DownloadArgs {
    lateinit var url: String
    lateinit var outputDir: String
}

@TauriPlugin(permissions = [Permission(strings = [Manifest.permission.POST_NOTIFICATIONS], alias = "notifications")])
class MobileDownloadPlugin(private val activity: Activity) : Plugin(activity) {
    private val context = activity.applicationContext
    private val main = Handler(Looper.getMainLooper())
    private val picking = AtomicBoolean(false)
    private val pendingStart = AtomicBoolean(false)

    private fun io(invoke: Invoke, readOnly: Boolean = false, action: () -> Unit) {
        val work = Runnable {
            try { action() }
            catch (error: Exception) { invoke.reject(error.message ?: "Android download operation failed.") }
        }
        if (readOnly) CommandIo.reads.execute(work) else CommandIo.executor.execute(work)
    }

    @Command fun getDownloadFolder(invoke: Invoke) = io(invoke, readOnly = true) {
        JobStore.recover(context)
        invoke.resolve(JSObject().put("value", JobStore.folder(context)))
    }

    @Command fun getDownloadStatus(invoke: Invoke) = io(invoke, readOnly = true) {
        val status = JobStore.status(context)
        val result = JSObject()
        result.put("state", status.state)
        result.put("message", status.message)
        result.put("progress", status.progress ?: JSONObject.NULL)
        invoke.resolve(result)
    }

    @Command fun chooseDownloadFolder(invoke: Invoke) {
        if (!picking.compareAndSet(false, true)) {
            invoke.reject("The folder picker is already open.")
            return
        }
        io(invoke) {
            try {
                JobStore.recover(context)
                check(!JobStore.isActive()) { "Wait for the current download before changing folders." }
                main.post {
                    try {
                        val intent = Intent(Intent.ACTION_OPEN_DOCUMENT_TREE).apply {
                            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_WRITE_URI_PERMISSION or
                                Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION or Intent.FLAG_GRANT_PREFIX_URI_PERMISSION)
                        }
                        startActivityForResult(invoke, intent, "folderResult")
                    } catch (error: Exception) {
                        picking.set(false)
                        invoke.reject(error.message ?: "Could not open Android's folder picker.")
                    }
                }
            } catch (error: Exception) {
                picking.set(false)
                throw error
            }
        }
    }

    @ActivityCallback fun folderResult(invoke: Invoke, result: ActivityResult) {
        io(invoke) {
            try {
                if (result.resultCode == Activity.RESULT_CANCELED) {
                    val response = JSObject()
                    response.put("value", JSONObject.NULL)
                    invoke.resolve(response)
                } else {
                    check(result.resultCode == Activity.RESULT_OK) { "Folder selection failed." }
                    val data = result.data ?: throw IllegalArgumentException("No folder was returned.")
                    val uri = data.data ?: throw IllegalArgumentException("No folder was returned.")
                    val folder = SafStorage.persistSelection(context, uri, data.flags)
                    invoke.resolve(JSObject().put("value", folder))
                }
            } finally { picking.set(false) }
        }
    }

    @Command fun downloadMp3(invoke: Invoke) {
        // Acquire BEFORE requesting permission: Tauri stores one callback per permission alias.
        if (!pendingStart.compareAndSet(false, true)) {
            invoke.reject("A download start is already pending.")
            return
        }
        try {
            // Validate before opening any Android permission prompt; validate again on the worker.
            val args = invoke.parseArgs(DownloadArgs::class.java)
            DownloadPolicy.videoUrl(args.url)
            check(!JobStore.isActive()) { "A download is already active." }
            check(!picking.get()) { "Finish selecting the output folder first." }
            if (Build.VERSION.SDK_INT >= 33 && getPermissionState("notifications") != PermissionState.GRANTED) {
                requestPermissionForAlias("notifications", invoke, "notificationsResult")
            } else {
                startDownload(invoke)
            }
        } catch (error: Exception) {
            pendingStart.set(false)
            invoke.reject(error.message ?: "Invalid download request.")
        }
    }

    @PermissionCallback fun notificationsResult(invoke: Invoke) {
        try {
            check(pendingStart.get()) { "No download start is pending." }
            if (getPermissionState("notifications") != PermissionState.GRANTED) {
                pendingStart.set(false)
                invoke.reject("Allow notifications to run a visible background download. You can enable them in Android settings.")
            } else {
                startDownload(invoke)
            }
        } catch (error: Exception) {
            pendingStart.set(false)
            invoke.reject(error.message ?: "Could not request notification permission.")
        }
    }

    private fun startDownload(invoke: Invoke) = io(invoke) {
        try {
            JobStore.recover(context)
            check(!picking.get()) { "Finish selecting the output folder first." }
            val args = invoke.parseArgs(DownloadArgs::class.java)
            val url = DownloadPolicy.videoUrl(args.url)
            val folder = SafStorage.selectedTree(context, args.outputDir).toString()
            val manager = DownloadService.ensureChannel(context)
            check(manager.areNotificationsEnabled() &&
                manager.getNotificationChannel(DownloadService.CHANNEL)?.importance != NotificationManager.IMPORTANCE_NONE) {
                "Enable MP3 download notifications in Android settings before downloading."
            }
            // Persist downloading before acknowledging the job; immediate UI polling cannot see idle.
            val id = JobStore.reserve(context)
            try {
                val intent = Intent(context, DownloadService::class.java).setAction(DownloadService.ACTION_START)
                    .putExtra("job", id).putExtra("url", url).putExtra("folder", folder)
                check(context.startForegroundService(intent) != null) { "Android did not start the download service." }
            } catch (error: Exception) {
                try { JobStore.finish(context, id, false, "Could not start download: ${error.message}") }
                finally { JobStore.release(id) }
                throw error
            }
            invoke.resolve(JSObject().put("value", id))
        } finally { pendingStart.set(false) }
    }
}
