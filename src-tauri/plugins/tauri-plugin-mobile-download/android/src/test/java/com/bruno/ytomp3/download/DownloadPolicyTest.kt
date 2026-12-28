package com.bruno.ytomp3.download

import java.io.File
import java.nio.file.Files
import org.junit.Assert.*
import org.junit.Test

class DownloadPolicyTest {
    private val id = "abcdefghijk"

    @Test fun acceptsOnlyCanonicalSingleVideoUrls() {
        listOf(
            "https://www.youtube.com/watch?v=$id&list=playlist",
            "http://youtube.com/watch?v=$id",
            "http://youtube.com:80/watch?v=$id",
            "https://youtube.com:443/watch?v=$id",
            "https://m.youtube.com/shorts/$id",
            "https://music.youtube.com/watch?v=$id",
            "https://www.youtube.com/live/$id",
            "https://youtu.be/$id?t=10"
        ).forEach { assertEquals("https://www.youtube.com/watch?v=$id", DownloadPolicy.videoUrl(it)) }
    }

    @Test fun reportedShortUrlDropsShareTrackingWithoutNetworkAccess() {
        assertEquals(
            "https://www.youtube.com/watch?v=VZrrnveqnXM",
            DownloadPolicy.videoUrl("https://youtu.be/VZrrnveqnXM?is=KlTEJOAbX2XgC8ss")
        )
    }

    @Test fun rejectsSpoofingAndNonVideoUrls() {
        listOf(
            "file:///etc/passwd", "ftp://youtube.com/watch?v=$id",
            "https://youtube.com.evil.test/watch?v=$id", "https://evil.test/?v=$id",
            "https://youtube.com@evil.test/watch?v=$id", "https://user@youtube.com/watch?v=$id",
            "https://youtube.com:444/watch?v=$id", "https://youtube.com/playlist?list=x",
            "https://youtube.com/redirect?q=https://evil.test", "https://youtu.be/$id/extra",
            "https://youtu.be/short", "https://youtube.com/watch?v=$id&v=lmnopqrstuv",
            "https://youtu.be/$id\n", "--exec rm -rf /", "https://youtu.be/$id%2F.."
        ).forEach { value ->
            try { DownloadPolicy.videoUrl(value); fail("Accepted: $value") }
            catch (_: IllegalArgumentException) { }
        }
    }

    @Test fun optionsAreMp3OnlyNoPlaylistAndPrivateOutput() {
        val dir = File("/private/job")
        val options = DownloadPolicy.options(dir).toMap()
        assertEquals("mp3", options["--audio-format"])
        assertEquals("0", options["--audio-quality"])
        assertTrue(options.containsKey("--no-playlist"))
        assertTrue(options.containsKey("--progress"))
        assertTrue(options.containsKey("--no-simulate"))
        assertEquals("post_process:__MD_CONVERT__", options["--print"])
        assertTrue(options.containsKey("--ignore-config"))
        assertEquals(dir.absolutePath, options["--paths"])
        assertEquals("%(title).100B [%(id)s].%(ext)s", options["--output"])
        assertFalse(options.containsKey("--exec"))
        assertFalse(options.containsKey("--remote-components"))
    }

    @Test fun namesCannotEscapeTheSafTree() {
        assertEquals("track.mp3", DownloadPolicy.safeMp3Name("../track.mp3"))
        assertEquals("bad_name.mp3", DownloadPolicy.safeMp3Name("bad\u0000name.MP3"))
        assertEquals("audio.mp3", DownloadPolicy.safeMp3Name("...mp3"))
        assertTrue(DownloadPolicy.safeMp3Name("x".repeat(300) + ".mp3").length <= 124)
        try { DownloadPolicy.safeMp3Name("track.mp4"); fail("Non-MP3 accepted") }
        catch (_: IllegalArgumentException) { }
    }

    @Test fun completedOutputMustBeOneNonemptyMp3InsideTheJob() {
        val dir = Files.createTempDirectory("job-policy").toFile()
        try {
            try { DownloadPolicy.onlyMp3(dir); fail("Empty output accepted") }
            catch (_: IllegalArgumentException) { }
            val output = File(dir, "track.mp3").apply { writeBytes(byteArrayOf(1)) }
            assertEquals(output.canonicalFile, DownloadPolicy.onlyMp3(dir))
            File(dir, "second.mp3").writeBytes(byteArrayOf(2))
            try { DownloadPolicy.onlyMp3(dir); fail("Multiple output accepted") }
            catch (_: IllegalArgumentException) { }
        } finally { dir.deleteRecursively() }
    }

    @Test fun symlinksOutsideTheJobCannotBeExported() {
        val dir = Files.createTempDirectory("job-policy").toFile()
        val outside = Files.createTempFile("outside", ".mp3").toFile().apply { writeText("x") }
        try {
            Files.createSymbolicLink(File(dir, "track.mp3").toPath(), outside.toPath())
            try { DownloadPolicy.onlyMp3(dir); fail("Escaping output accepted") }
            catch (_: IllegalArgumentException) { }
        } finally { dir.deleteRecursively(); outside.delete() }
    }
}
