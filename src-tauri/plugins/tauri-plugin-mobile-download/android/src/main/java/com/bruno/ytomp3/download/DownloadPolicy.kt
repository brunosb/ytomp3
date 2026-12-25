package com.bruno.ytomp3.download

import java.io.File
import java.net.URI
import java.net.URLDecoder
import java.util.Locale

/** Pure policy: no Android dependency, no shell, no caller-supplied engine options. */
internal object DownloadPolicy {
    private val videoId = Regex("[A-Za-z0-9_-]{11}")
    private val hosts = setOf("youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be")

    fun videoUrl(input: String): String {
        require(input.length in 1..8192 && input.none { it.isWhitespace() || it.isISOControl() }) {
            "Provide a single YouTube video URL."
        }
        val uri = try { URI(input) } catch (_: Exception) {
            throw IllegalArgumentException("Invalid YouTube URL.")
        }
        val scheme = uri.scheme?.lowercase(Locale.ROOT)
        require(scheme in setOf("http", "https") &&
            uri.rawUserInfo == null && (uri.port == -1 ||
                (scheme == "http" && uri.port == 80) || (scheme == "https" && uri.port == 443)) &&
            uri.host?.lowercase(Locale.ROOT) in hosts) { "Only HTTP(S) YouTube video URLs are allowed." }
        val path = uri.path ?: ""
        val id = if (uri.host.equals("youtu.be", ignoreCase = true)) {
            path.removePrefix("/")
        } else if (path == "/watch") {
            val values = (uri.rawQuery ?: "").split('&').map {
                it.split('=', limit = 2).map { part -> URLDecoder.decode(part, "UTF-8") }
            }.filter { it[0] == "v" }
            require(values.size == 1 && values.single().size == 2) { "A single video ID is required." }
            values.single()[1]
        } else {
            val parts = path.split('/')
            require(parts.size == 3 && parts[1] in setOf("shorts", "live", "embed")) {
                "Provide a video, not a playlist, channel or redirect URL."
            }
            parts[2]
        }
        require(videoId.matches(id)) { "Invalid YouTube video ID." }
        // Drop playlist/redirect/tracking parameters before the extractor sees them.
        return "https://www.youtube.com/watch?v=$id"
    }

    fun options(jobDirectory: File): List<Pair<String, String?>> = listOf(
        "--ignore-config" to null,
        "--no-playlist" to null,
        "--no-cache-dir" to null,
        "--extract-audio" to null,
        "--audio-format" to "mp3",
        "--audio-quality" to "0",
        "--format" to "bestaudio/best",
        "--restrict-filenames" to null,
        "--no-overwrites" to null,
        "--newline" to null,
        "--no-simulate" to null,
        "--progress" to null,
        "--progress-template" to "download:__MD_DOWNLOAD__%(progress._percent_str)s",
        "--print" to "post_process:__MD_CONVERT__",
        "--socket-timeout" to "30",
        "--retries" to "3",
        "--fragment-retries" to "3",
        "--paths" to jobDirectory.absolutePath,
        "--output" to "%(title).100B [%(id)s].%(ext)s"
    )

    fun safeMp3Name(name: String): String {
        require(name.endsWith(".mp3", ignoreCase = true)) { "The engine did not produce an MP3." }
        val stem = name.dropLast(4).substringAfterLast('/').substringAfterLast('\\')
            .map { if (it.isISOControl() || it in ":*?\"<>|") '_' else it }
            .joinToString("").trim(' ', '.').take(120).ifBlank { "audio" }
        return "$stem.mp3"
    }

    fun onlyMp3(directory: File): File {
        val matches = directory.listFiles()?.filter { it.extension.equals("mp3", ignoreCase = true) }
            ?: emptyList()
        require(matches.size == 1) { "Expected exactly one completed MP3." }
        val output = matches.single().canonicalFile
        require(output.canonicalFile.parentFile == directory.canonicalFile && output.isFile && output.length() > 0) {
            "Invalid or empty MP3 output."
        }
        return output
    }
}
