package com.bruno.ytomp3.download

import android.content.Context
import android.system.ErrnoException
import android.system.Os
import android.system.OsConstants
import java.io.File

internal object AndroidEngine {
    fun runner() = ProcessGroupRunner(object : GroupSignals {
        override fun signal(pgid: Int, signal: Int) {
            require(pgid > 1)
            try { Os.kill(-pgid, signal) }
            catch (error: ErrnoException) { if (error.errno != OsConstants.ESRCH) throw error }
        }
        override fun exists(pgid: Int): Boolean {
            require(pgid > 1)
            return try { Os.kill(-pgid, 0); true }
            catch (error: ErrnoException) {
                if (error.errno == OsConstants.ESRCH) false else throw error
            }
        }
    }, listOf("/system/bin/toybox", "setsid"), "/system/bin/sh")

    fun runtimePath(context: Context) = File(context.noBackupFilesDir, "youtubedl-android/yt-dlp/yt-dlp")

    fun command(context: Context, directory: File, url: String): List<String> {
        val bin = File(context.applicationInfo.nativeLibraryDir)
        listOf("libpython.so", "libffmpeg.so", "libffprobe.so", "libqjs.so").forEach { name ->
            check(File(bin, name).canExecute()) {
                "Missing native runtime $name. Reinstall an APK built with extracted native libraries."
            }
        }
        val ytdlp = runtimePath(context)
        check(ytdlp.isFile) { "Bundled yt-dlp was not initialized." }
        val args = mutableListOf(File(bin, "libpython.so").absolutePath, ytdlp.absolutePath)
        DownloadPolicy.options(directory).forEach { (key, value) ->
            args.add(key)
            if (value != null) args.add(value)
        }
        args.addAll(listOf("--js-runtimes", "quickjs:${File(bin, "libqjs.so").absolutePath}",
            // New zipapps may reject the native bundle's old EJS Python package.
            // yt-dlp fetches its matching solver release and checks its pinned hashes.
            "--remote-components", "ejs:github",
            "--ffmpeg-location", File(bin, "libffmpeg.so").absolutePath, "--", url))
        return args
    }

    /** Matches the pinned wrapper's unpack layout, but temp files belong only to this UUID job. */
    fun environment(context: Context, directory: File): Map<String, String> {
        val packages = File(context.noBackupFilesDir, "youtubedl-android/packages")
        val python = File(packages, "python/usr")
        return mapOf(
            "LD_LIBRARY_PATH" to listOf(File(python, "lib"), File(packages, "ffmpeg/usr/lib"),
                File(packages, "aria2c/usr/lib")).joinToString(":") { it.absolutePath },
            "SSL_CERT_FILE" to File(python, "etc/tls/cert.pem").absolutePath,
            "PYTHONHOME" to python.absolutePath,
            "HOME" to python.absolutePath,
            "TMPDIR" to directory.absolutePath,
            "PYTHONUNBUFFERED" to "1",
            "PATH" to "${System.getenv("PATH") ?: "/system/bin"}:${context.applicationInfo.nativeLibraryDir}"
        )
    }
}
