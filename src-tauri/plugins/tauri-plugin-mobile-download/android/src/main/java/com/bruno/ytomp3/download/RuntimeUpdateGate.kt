package com.bruno.ytomp3.download

/** Adapter owns a bounded update transaction; only a verified/usable version may be returned. */
internal fun interface RuntimeUpdater {
    fun update(): String
}

internal interface RuntimeUpdateTransaction {
    val safeToClean: Boolean
    fun prepare(): String
    fun verify(version: String)
    fun commit()
    fun cleanup()
}

/** No asynchronous updater can outlive this transaction and later install behind a download. */
internal class TransactionalRuntimeUpdater(
    private val transaction: RuntimeUpdateTransaction,
    private val stopped: java.util.concurrent.atomic.AtomicBoolean
) : RuntimeUpdater {
    override fun update(): String {
        try {
            checkRunning()
            val version = transaction.prepare()
            checkRunning()
            transaction.verify(version)
            checkRunning()
            transaction.commit()
            return version
        } catch (error: InterruptedException) {
            throw error
        } catch (error: Exception) {
            // A process with unconfirmed termination is fatal, NEVER an offline fallback.
            if (!transaction.safeToClean) throw error
            checkRunning()
            throw UpdateUnavailableException(error.message ?: error.javaClass.simpleName, error)
        } finally {
            if (transaction.safeToClean) transaction.cleanup()
        }
    }

    private fun checkRunning() {
        if (stopped.get() || Thread.currentThread().isInterrupted) throw InterruptedException("Download stopped.")
    }
}

internal class UpdateUnavailableException(message: String, cause: Throwable? = null) : Exception(message, cause)

internal data class RuntimeUpdateResult(val version: String?, val warning: String? = null) {
    fun message(status: String): String = if (warning == null) status else "$status — $warning"
}

/** The process-wide instance is held across BOTH update and the entire actual download/export. */
internal class RuntimeUpdateGate {
    private val lock = java.util.concurrent.locks.ReentrantLock()

    fun <T> run(stopped: java.util.concurrent.atomic.AtomicBoolean, updater: RuntimeUpdater,
                report: (String) -> Unit, download: (RuntimeUpdateResult) -> T): T {
        lock.lockInterruptibly()
        try {
            checkRunning(stopped)
            report("Checking latest stable yt-dlp…")
            val result = try {
                RuntimeUpdateResult(updater.update())
            } catch (error: UpdateUnavailableException) {
                checkRunning(stopped)
                val reason = (error.message ?: "unknown failure").filter { !it.isISOControl() }.take(240)
                RuntimeUpdateResult(null, "Warning: yt-dlp latest not verified; using existing runtime. " +
                    "Check internet/GitHub access and retry; if incompatible, install a newer APK. $reason")
            }
            checkRunning(stopped)
            report(result.warning ?: "Latest stable yt-dlp ${result.version} verified.")
            return download(result)
        } finally {
            lock.unlock()
        }
    }

    private fun checkRunning(stopped: java.util.concurrent.atomic.AtomicBoolean) {
        if (stopped.get() || Thread.currentThread().isInterrupted) throw InterruptedException("Download stopped.")
    }
}
