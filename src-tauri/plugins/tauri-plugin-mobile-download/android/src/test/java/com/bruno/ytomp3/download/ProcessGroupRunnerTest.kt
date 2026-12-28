package com.bruno.ytomp3.download

import org.junit.Assert.*
import org.junit.Assume.assumeTrue
import org.junit.Test
import java.io.File
import java.nio.file.Files
import java.util.concurrent.atomic.AtomicBoolean

/** Actual Kotlin runner with Linux-only harmless commands; no Android APIs or media. */
class ProcessGroupRunnerTest {
    private val signals = object : GroupSignals {
        override fun signal(pgid: Int, signal: Int) {
            ProcessBuilder("/bin/kill", "-$signal", "--", "-$pgid").start().waitFor()
        }
        override fun exists(pgid: Int): Boolean =
            ProcessBuilder("/bin/kill", "-0", "--", "-$pgid").start().waitFor() == 0
    }
    private fun directory(): File {
        assumeTrue(File("/usr/bin/setsid").canExecute() && File("/bin/sh").canExecute())
        return Files.createTempDirectory("process-group-test").toFile()
    }
    private fun runner(signals: GroupSignals = this.signals) =
        ProcessGroupRunner(signals, listOf("/usr/bin/setsid"), "/bin/sh")

    @Test fun literalArgumentsAndBoundedOutputAreDrained() {
        val dir = directory()
        val engine = runner()
        val lines = mutableListOf<String>()
        try {
            engine.execute(listOf("/bin/sh", "-c", "printf '%s\\n' \"\$1\"; head -c 100000 /dev/zero | tr '\\000' x", "test", "literal; \$(noexec)"),
                emptyMap(), dir, AtomicBoolean(false)) { lines.add(it) }
            assertEquals("literal; \$(noexec)", lines.first())
            assertTrue(lines.all { it.length <= 4096 })
            assertTrue(engine.safeToClean)
        } finally { if (engine.safeToClean) dir.deleteRecursively() }
    }

    @Test fun updaterDeadlineReapsBeforeFallbackAndRetry() {
        val dir = directory()
        val engine = runner()
        val start = System.nanoTime()
        try {
            try {
                engine.execute(listOf("/bin/sleep", "60"), emptyMap(), dir,
                    AtomicBoolean(false), timeoutMs = 200) { }
                fail("Unbounded updater accepted")
            } catch (error: java.io.IOException) {
                assertTrue(error.message!!.contains("timed out"))
            }
            assertTrue("Deadline must include bounded cleanup", System.nanoTime() - start < 12_000_000_000L)
            assertTrue("Cannot fall back before update process is gone", engine.safeToClean)
            engine.execute(listOf("/bin/true"), emptyMap(), dir, AtomicBoolean(false)) { }
        } finally { if (engine.safeToClean) dir.deleteRecursively() }
    }

    @Test fun earlyCancellationNeverStartsPayload() {
        val dir = directory()
        val engine = runner()
        try {
            try {
                engine.execute(listOf("/bin/sh", "-c", "touch executed"), emptyMap(), dir, AtomicBoolean(true)) {}
                fail("Stopped job executed")
            } catch (_: InterruptedException) { }
            assertFalse(File(dir, "executed").exists())
            assertTrue(engine.safeToClean)
        } finally { dir.deleteRecursively() }
    }

    @Test fun stopDuringHandshakeCannotExecutePayload() {
        val dir = directory()
        val stopped = AtomicBoolean(false)
        val seam = object : GroupSignals by signals {
            override fun exists(pgid: Int): Boolean {
                stopped.set(true)
                return signals.exists(pgid)
            }
        }
        val engine = runner(seam)
        try {
            try {
                engine.execute(listOf("/bin/sh", "-c", "touch executed"), emptyMap(), dir, stopped) {}
                fail("Stopped handshake executed")
            } catch (_: InterruptedException) { }
            assertFalse(File(dir, "executed").exists())
            assertTrue(engine.safeToClean)
        } finally { if (engine.safeToClean) dir.deleteRecursively() }
    }

    @Test fun launcherWithoutSetsidCannotPassGate() {
        val dir = directory()
        val engine = ProcessGroupRunner(signals, emptyList(), "/bin/sh")
        try {
            try {
                engine.execute(listOf("/bin/sh", "-c", "touch executed"), emptyMap(), dir, AtomicBoolean(false)) {}
                fail("Unowned group accepted")
            } catch (_: IllegalStateException) { }
            assertFalse(File(dir, "executed").exists())
            assertTrue(engine.safeToClean)
        } finally { if (engine.safeToClean) dir.deleteRecursively() }
    }

    @Test fun unconfirmedGroupNeverBecomesSafeToClean() {
        val dir = directory()
        val seam = object : GroupSignals by signals {
            override fun exists(pgid: Int): Boolean = true // Inject failure to confirm ESRCH.
        }
        val engine = runner(seam)
        try {
            try {
                engine.execute(listOf("/bin/true"), emptyMap(), dir, AtomicBoolean(false)) {}
                fail("Unconfirmed group accepted")
            } catch (_: IllegalStateException) { }
            assertFalse(engine.safeToClean)
        } finally {
            // The real /bin/true root has been reaped; only the injected observation was false.
            dir.deleteRecursively()
        }
    }

    @Test fun outputCallbackFailurePropagatesAfterTermination() {
        val dir = directory()
        val engine = runner()
        try {
            try {
                engine.execute(listOf("/bin/sh", "-c", "echo event; sleep 60"), emptyMap(), dir,
                    AtomicBoolean(false)) { error("injected reader failure") }
                fail("Reader failure ignored")
            } catch (_: java.io.IOException) { }
            assertTrue(engine.safeToClean)
        } finally { if (engine.safeToClean) dir.deleteRecursively() }
    }

    @Test fun interruptionKillsGroupBeforeReturnAndAllowsNextRun() {
        val dir = directory()
        val engine = runner()
        val stopped = AtomicBoolean(false)
        val ready = File(dir, "ready")
        var failure: Throwable? = null
        val worker = Thread {
            try {
                engine.execute(listOf("/bin/sh", "-c",
                    "trap '' TERM; sleep 60 & echo ready > ready; wait"), emptyMap(), dir, stopped) {}
            } catch (error: Throwable) { failure = error }
        }
        try {
            worker.start()
            val deadline = System.nanoTime() + 5_000_000_000L
            while (!ready.exists() && worker.isAlive && System.nanoTime() < deadline) Thread.sleep(10)
            assertTrue("Payload did not start", ready.exists())
            stopped.set(true)
            worker.interrupt()
            worker.join(12_000)
            assertFalse("Cancellation hung", worker.isAlive)
            assertTrue(failure is InterruptedException)
            assertTrue("Group termination was not confirmed", engine.safeToClean)
            runner().execute(listOf("/bin/true"), emptyMap(), dir, AtomicBoolean(false)) {}
        } finally {
            stopped.set(true)
            worker.interrupt()
            worker.join(12_000)
            if (engine.safeToClean) dir.deleteRecursively()
        }
    }
}
