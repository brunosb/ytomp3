package com.bruno.ytomp3.download

import android.content.Context
import android.content.SharedPreferences
import android.net.Uri
import android.provider.DocumentsContract
import java.io.File
import java.io.IOException
import java.nio.file.Files
import java.nio.file.LinkOption
import java.nio.file.Path
import java.nio.file.SimpleFileVisitor
import java.nio.file.FileVisitResult
import java.nio.file.attribute.BasicFileAttributes
import java.util.UUID
import java.util.concurrent.Executors

internal data class DownloadStatus(val state: String, val message: String, val progress: Double?)

/** Command I/O is serialized separately from the foreground service's engine worker. */
internal object CommandIo {
    val reads = Executors.newFixedThreadPool(2) { runnable -> Thread(runnable, "mobile-download-state") }
    val executor = Executors.newSingleThreadExecutor { runnable -> Thread(runnable, "mobile-download-commands") }
}

internal object JobStore {
    // Admission may wait for a provider; state reads never acquire this lock.
    val admissionLock = Any()
    private val processToken = UUID.randomUUID().toString()
    private var recovered = false
    @Volatile private var liveJob: String? = null
    private fun prefs(context: Context) = context.getSharedPreferences("mobile-download", Context.MODE_PRIVATE)
    private fun SharedPreferences.Editor.save() {
        if (!this.commit()) throw IOException("Could not persist download state.")
    }

    /** Called only on an I/O worker, including the first status query after process death. */
    @Synchronized fun recover(context: Context) {
        if (recovered) return
        val p = prefs(context)
        if (p.getString("owner", null) != processToken) {
            // Keep export_uri journaled for the next explicit retry. A status query must
            // never wait on an offline/cloud document provider after a process restart.
            val edit = p.edit().putString("owner", processToken)
            if (p.getString("state", "idle") == "downloading") {
                edit.putString("state", "error").putString("message", "Download interrupted by Android; start it again.")
                    .putString("reason", "interrupted").remove("progress")
            }
            edit.save()
        }
        recovered = true
    }

    @Synchronized fun status(context: Context): DownloadStatus {
        recover(context)
        val p = prefs(context)
        return DownloadStatus(p.getString("state", "idle") ?: "idle", p.getString("message", "") ?: "",
            if (p.contains("progress")) p.getFloat("progress", 0f).toDouble() else null)
    }

    @Synchronized fun folder(context: Context): String = prefs(context).getString("folder", "") ?: ""
    @Synchronized fun setFolder(context: Context, uri: String) { prefs(context).edit().putString("folder", uri).save() }
    fun isActive(): Boolean = liveJob != null
    fun owns(id: String): Boolean = liveJob == id

    fun reserve(context: Context): String = synchronized(admissionLock) {
        recover(context)
        check(liveJob == null) { "A download is already active." }
        // Do not discard a failed export's recovery pointer when its provider is unavailable.
        retryPartialCleanup(context)
        prefs(context).getString("job", null)?.let { previous ->
            check(cleanupDirectory(context, previous)) { "Could not clean the previous private download cache." }
        }
        val id = UUID.randomUUID().toString()
        prefs(context).edit().putString("job", id).putString("owner", processToken)
            .putString("state", "downloading").putString("message", "Starting download…")
            .remove("progress").remove("reason").save()
        synchronized(this) { liveJob = id }
        id
    }

    @Synchronized fun progress(context: Context, id: String, message: String, value: Double?) {
        if (liveJob != id || prefs(context).getString("state", "idle") != "downloading") return
        val edit = prefs(context).edit().putString("message", message)
        if (value == null || !value.isFinite()) edit.remove("progress")
        else edit.putFloat("progress", value.coerceIn(0.0, 100.0).toFloat())
        edit.save()
    }

    @Synchronized fun finish(context: Context, id: String, success: Boolean, message: String): Boolean {
        if (liveJob != id || prefs(context).getString("state", "idle") != "downloading") return false
        val edit = prefs(context).edit().putString("state", if (success) "done" else "error")
            .putString("message", message)
        if (success) edit.putFloat("progress", 100f).remove("export_uri") else edit.remove("progress")
        edit.save()
        return true
    }

    @Synchronized fun release(id: String) { if (liveJob == id) liveJob = null }
    @Synchronized fun recordExport(context: Context, id: String, uri: Uri) {
        check(liveJob == id) { "The download is no longer active." }
        prefs(context).edit().putString("export_uri", uri.toString()).save()
    }
    @Synchronized fun clearExport(context: Context) { prefs(context).edit().remove("export_uri").save() }
    fun discardExport(context: Context, id: String) {
        if (liveJob == id) retryPartialCleanup(context)
    }

    fun retryPartialCleanup(context: Context) {
        val uri = prefs(context).getString("export_uri", null) ?: return
        val deleted = try { DocumentsContract.deleteDocument(context.contentResolver, Uri.parse(uri)) }
        catch (_: java.io.FileNotFoundException) { true }
        check(deleted) { "Remove the incomplete MP3 or reconnect the selected folder before retrying." }
        clearExport(context)
    }

    fun directory(context: Context, id: String): File {
        require(UUID.fromString(id).toString() == id) { "Invalid job ID." }
        return File(File(context.cacheDir, "mobile-download-jobs"), id)
    }

    fun cleanupDirectory(context: Context, id: String): Boolean {
        // Default walkFileTree options DO NOT follow symbolic links, including a symlink root.
        // Only one validated UUID child is visited; never clear app/engine/shared caches.
        return try {
            val path = directory(context, id).toPath()
            if (!Files.exists(path, LinkOption.NOFOLLOW_LINKS)) return true
            Files.walkFileTree(path, object : SimpleFileVisitor<Path>() {
                override fun visitFile(file: Path, attrs: BasicFileAttributes): FileVisitResult {
                    Files.delete(file)
                    return FileVisitResult.CONTINUE
                }
                override fun postVisitDirectory(dir: Path, error: IOException?): FileVisitResult {
                    if (error != null) throw error
                    Files.delete(dir)
                    return FileVisitResult.CONTINUE
                }
            })
            true
        } catch (_: Exception) { false }
    }
}
