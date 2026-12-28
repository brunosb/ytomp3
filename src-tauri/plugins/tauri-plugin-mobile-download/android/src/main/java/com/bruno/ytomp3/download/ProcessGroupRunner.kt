package com.bruno.ytomp3.download

import java.io.File
import java.io.IOException
import java.io.InputStream
import java.io.InputStreamReader
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicReference

internal interface GroupSignals {
    fun signal(pgid: Int, signal: Int)
    /** false ONLY for ESRCH; permission/other errors must fail closed. */
    fun exists(pgid: Int): Boolean
}

/** Own one OS session, not an upstream UUID-to-parent map. No Android/hidden APIs here. */
internal class ProcessGroupRunner(
    private val signals: GroupSignals,
    private val launcher: List<String>,
    private val shell: String
) {
    companion object {
        // Static script. All paths, engine options and URLs are separate positional arguments.
        // read is a shell builtin: until GO, this shell cannot spawn ANY payload descendants.
        const val LAUNCH_SCRIPT = """printf '%s\n' ${'$'}${'$'} > "${'$'}1" || exit 125; shift; IFS= read -r token || exit 125; [ "${'$'}token" = GO ] || exit 125; exec "${'$'}@";"""
    }

    @Volatile var safeToClean = true
        private set

    fun execute(command: List<String>, environment: Map<String, String>, directory: File,
                stopped: AtomicBoolean, timeoutMs: Long = 30L * 60L * 1000L, onLine: (String) -> Unit) {
        require(timeoutMs in 1..(30L * 60L * 1000L))
        val executionDeadline = System.nanoTime() + TimeUnit.MILLISECONDS.toNanos(timeoutMs)
        check(safeToClean) { "Previous engine termination is unconfirmed." }
        checkRunning(stopped)
        val pidFile = File(directory, ".engine-session")
        check(!pidFile.exists() || pidFile.delete()) { "Could not reset private engine handshake." }
        var process: Process? = null
        var drain: OutputDrain? = null
        var group = 0
        var exit = -1
        safeToClean = false
        try {
            val builder = ProcessBuilder(launcher + listOf(shell, "-c", LAUNCH_SCRIPT,
                "mobile-download", pidFile.absolutePath) + command)
                .directory(directory).redirectErrorStream(true)
            builder.environment().putAll(environment)
            val root = builder.start()
            process = root
            drain = OutputDrain(root.inputStream, onLine).also { it.start() }
            val deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(5)
            var pid: Int? = null
            while (System.nanoTime() < deadline) {
                checkRunning(stopped)
                checkDeadline(executionDeadline, timeoutMs)
                pid = if (pidFile.isFile) pidFile.readText().trim().toIntOrNull() else null
                if (pid != null) break
                if (!root.isAlive) throw IOException("Session launcher exited before handshake: ${drain.tail()}")
                Thread.sleep(10)
            }
            val sessionPid = pid ?: throw IOException("Session launcher handshake timed out; setsid is required.")
            require(sessionPid > 1) { "Invalid engine process group." }
            verifyGroup(sessionPid)
            group = sessionPid
            checkRunning(stopped)
            checkDeadline(executionDeadline, timeoutMs)
            root.outputStream.write("GO\n".toByteArray(Charsets.US_ASCII))
            root.outputStream.flush()
            root.outputStream.close()
            while (!root.waitFor(100, TimeUnit.MILLISECONDS)) {
                checkRunning(stopped)
                checkDeadline(executionDeadline, timeoutMs)
                drain.failure.get()?.let { throw IOException("Engine output reader failed.", it) }
            }
            checkRunning(stopped)
            checkDeadline(executionDeadline, timeoutMs)
            exit = root.exitValue()
        } finally {
            // Interrupts request cancellation, NEVER short-circuit termination/reaping.
            val interrupted = Thread.interrupted()
            try {
                try { process?.outputStream?.close() } catch (_: IOException) { }
                if (process == null) {
                    safeToClean = true // start() failed; no process was created.
                } else {
                    terminate(process, group)
                    safeToClean = true // root reaped AND group confirmed absent, or never passed GO.
                }
            } finally {
                drain?.closeAndJoin()
                if (interrupted) Thread.currentThread().interrupt()
            }
        }
        drain?.failure?.get()?.let { throw IOException("Engine output reader failed.", it) }
        check(exit == 0) { "Local engine exited with code $exit: ${drain?.tail().orEmpty()}" }
    }

    private fun verifyGroup(pid: Int) {
        // kill(-pid, 0) can succeed only if a group named by this live shell PID exists.
        // PID/PGID IDs share the kernel namespace: this cannot identify an unrelated group.
        // Unlike Os.getpgid (hidden on Android), kill is a public API on all supported devices.
        check(signals.exists(pid)) { "setsid did not establish an owned process group; refusing execution." }
    }

    private fun checkDeadline(deadline: Long, timeoutMs: Long) {
        if (System.nanoTime() >= deadline) throw IOException("Engine operation timed out after ${timeoutMs}ms.")
    }

    private fun checkRunning(stopped: AtomicBoolean) {
        if (stopped.get() || Thread.currentThread().isInterrupted) throw InterruptedException("Download stopped.")
    }

    private fun terminate(root: Process, group: Int) {
        if (group == 0) {
            // GO was never sent. The static shell has no child-spawning instructions before read.
            root.destroyForcibly()
            check(root.waitFor(2, TimeUnit.SECONDS)) { "Could not reap gated launcher; cache retained." }
            return
        }
        if (signals.exists(group)) signals.signal(group, 15)
        if (awaitGone(root, group, 1000)) return
        if (signals.exists(group)) signals.signal(group, 9)
        check(awaitGone(root, group, 5000)) {
            "Engine group termination unconfirmed; cache retained and new downloads blocked until Android force-stop."
        }
    }

    private fun awaitGone(root: Process, group: Int, timeoutMs: Long): Boolean {
        val deadline = System.nanoTime() + TimeUnit.MILLISECONDS.toNanos(timeoutMs)
        do {
            // waitFor reaps the root before asking whether any descendants still own the group.
            val reaped = root.waitFor(20, TimeUnit.MILLISECONDS)
            if (reaped && !signals.exists(group)) return true
            Thread.sleep(20)
        } while (System.nanoTime() < deadline)
        return false
    }

    /** One merged stdout/stderr drainer, bounded line/tail storage, errors propagated to worker. */
    private class OutputDrain(private val input: InputStream, private val onLine: (String) -> Unit) {
        val failure = AtomicReference<Throwable?>(null)
        private val recent = StringBuffer()
        private val reader = Thread({
            try {
                InputStreamReader(input, Charsets.UTF_8).use { stream ->
                    val buffer = CharArray(2048)
                    val line = StringBuilder()
                    while (true) {
                        val count = stream.read(buffer)
                        if (count < 0) break
                        synchronized(recent) {
                            recent.append(buffer, 0, count)
                            if (recent.length > 8192) recent.delete(0, recent.length - 8192)
                        }
                        for (i in 0 until count) {
                            val char = buffer[i]
                            if (char == '\n' || char == '\r') {
                                if (line.isNotEmpty()) onLine(line.toString())
                                line.setLength(0)
                            } else if (line.length < 4096) line.append(char)
                        }
                    }
                    if (line.isNotEmpty()) onLine(line.toString())
                }
            } catch (error: Throwable) { failure.set(error) }
        }, "mobile-download-output").apply { isDaemon = true }
        fun start() = reader.start()
        fun tail(): String = recent.toString().filter { !it.isISOControl() }.takeLast(2000)
        fun closeAndJoin() {
            reader.join(2000)
            if (reader.isAlive) {
                failure.compareAndSet(null, IOException("Engine output did not close promptly."))
                // Some Process pipe implementations serialize close with a blocked read.
                // Do not let that turn a bounded join into an unbounded worker wait.
                Thread({
                    try { input.close() } catch (_: IOException) { }
                }, "mobile-download-output-close").apply { isDaemon = true; start() }
                reader.join(1000)
            }
        }
    }
}
