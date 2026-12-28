package com.bruno.ytomp3.download

import android.content.Context
import java.io.File
import java.io.FileOutputStream
import java.nio.file.Files
import java.nio.file.StandardCopyOption.ATOMIC_MOVE
import java.nio.file.StandardCopyOption.REPLACE_EXISTING
import java.util.concurrent.atomic.AtomicBoolean

/** Official portable Python zipapp, NOT a Windows/native executable. No upstream UUID runner. */
internal class AndroidRuntimeTransaction(
    private val context: Context,
    private val directory: File,
    private val engine: ProcessGroupRunner,
    private val stopped: AtomicBoolean
) : RuntimeUpdateTransaction {
    private val live = AndroidEngine.runtimePath(context)
    // Adjacent candidate guarantees the atomic rename is on the same filesystem.
    private val candidate = File(live.parentFile, ".yt-dlp.candidate")
    private val script = File(directory, "yt-dlp-update.py")
    private val python = File(context.applicationInfo.nativeLibraryDir, "libpython.so")
    private val environment = AndroidEngine.environment(context, directory)
    override val safeToClean get() = engine.safeToClean

    override fun prepare(): String {
        check(live.isFile && python.canExecute()) { "Packaged Python/yt-dlp runtime is missing; reinstall the APK." }
        // A force-stop/process death may leave an uncommitted candidate; never resume its bytes.
        check(!candidate.exists() || candidate.delete()) { "Could not discard interrupted yt-dlp update." }
        context.assets.open("yt-dlp-update.py").use { input ->
            script.outputStream().use { output -> input.copyTo(output) }
        }
        var latest: String? = null
        engine.execute(listOf(python.absolutePath, script.absolutePath, live.absolutePath, candidate.absolutePath),
            environment, directory, stopped, timeoutMs = 60_000) { line ->
            if (line.startsWith("__MD_LATEST__")) latest = line.removePrefix("__MD_LATEST__")
        }
        return latest?.takeIf { it.matches(Regex("[0-9]{4}\\.[0-9]{2}\\.[0-9]{2}(?:\\.[0-9]+)?")) }
            ?: error("Updater did not verify a latest stable version.")
    }

    override fun verify(version: String) {
        // Real CLI import/startup probe under the SAME packaged Python and environment.
        // Unsupported future Python requirements cannot replace the working runtime.
        val path = if (candidate.isFile) candidate else live
        var actual: String? = null
        engine.execute(listOf(python.absolutePath, path.absolutePath, "--ignore-config", "--version"),
            environment, directory, stopped, timeoutMs = 15_000) { line ->
            if (line.trim() == version) actual = version
        }
        check(actual == version) { "Latest yt-dlp is incompatible with packaged Python; install a newer APK." }
    }

    override fun commit() {
        if (!candidate.isFile) return // Already matches the independently verified official hash.
        FileOutputStream(candidate, true).use { it.fd.sync() }
        // No delete-first/copy fallback: failed atomic replacement leaves live untouched.
        Files.move(candidate.toPath(), live.toPath(), ATOMIC_MOVE, REPLACE_EXISTING)
    }

    override fun cleanup() {
        // Called only after process-group disappearance. Never remove the live engine.
        candidate.delete()
        script.delete()
    }
}
