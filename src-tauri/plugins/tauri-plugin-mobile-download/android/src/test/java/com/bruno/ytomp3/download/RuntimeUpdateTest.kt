package com.bruno.ytomp3.download

import java.util.concurrent.atomic.AtomicBoolean
import org.junit.Assert.*
import org.junit.Test

class RuntimeUpdateTest {
    @Test fun stagedFailureAndCancelNeverCommitButSuccessDoes() {
        for (mode in listOf("success", "offline", "bad-probe", "canceled", "unsafe")) {
            val stopped = AtomicBoolean(false)
            val events = mutableListOf<String>()
            val transaction = object : RuntimeUpdateTransaction {
                override val safeToClean get() = mode != "unsafe"
                override fun prepare(): String {
                    events.add("prepare")
                    if (mode == "offline" || mode == "unsafe") throw IllegalStateException(mode)
                    if (mode == "canceled") stopped.set(true)
                    return "2026.12.12"
                }
                override fun verify(version: String) {
                    events.add("probe")
                    if (mode == "bad-probe") throw IllegalArgumentException("Python incompatible")
                }
                override fun commit() { events.add("commit") }
                override fun cleanup() { events.add("cleanup") }
            }
            try {
                TransactionalRuntimeUpdater(transaction, stopped).update()
                assertEquals("success", mode)
            } catch (_: UpdateUnavailableException) {
                assertTrue(mode in listOf("offline", "bad-probe"))
            } catch (_: InterruptedException) {
                assertEquals("canceled", mode)
            } catch (_: IllegalStateException) {
                assertEquals("unsafe", mode)
            }
            assertEquals(mode == "success", "commit" in events)
            assertEquals(mode != "unsafe", "cleanup" in events)
            if (mode == "success") assertEquals(listOf("prepare", "probe", "commit", "cleanup"), events)
            if (mode == "canceled") assertEquals(listOf("prepare", "cleanup"), events)
        }
    }

    @Test fun atomicInstallFailureUsesOldRuntimeAndSurfacesWarning() {
        val events = mutableListOf<String>()
        val transaction = object : RuntimeUpdateTransaction {
            override val safeToClean = true
            override fun prepare() = "2026.12.12"
            override fun verify(version: String) { events.add("probe-ok") }
            override fun commit() { throw java.io.IOException("Atomic rename unavailable; existing runtime retained") }
            override fun cleanup() { events.add("cleanup") }
        }
        val stopped = AtomicBoolean(false)
        RuntimeUpdateGate().run(stopped, TransactionalRuntimeUpdater(transaction, stopped), {}) { result ->
            assertNull(result.version)
            assertTrue(result.warning!!.contains("existing runtime"))
            events.add("old-runtime-download")
        }
        assertEquals(listOf("probe-ok", "cleanup", "old-runtime-download"), events)
    }

    @Test fun offlineFailureKeepsDownloadAndPersistentWarning() {
        var downloaded = false
        RuntimeUpdateGate().run(AtomicBoolean(false), RuntimeUpdater {
            throw UpdateUnavailableException("GitHub HTTP 403; retry later")
        }, {}) { result ->
            downloaded = true
            assertNull(result.version)
            assertTrue(result.warning!!.contains("latest not verified"))
            assertTrue(result.warning.contains("GitHub"))
            assertTrue(result.message("Saved test.mp3").contains(result.warning))
        }
        assertTrue(downloaded)
    }

    @Test fun canceledBeforeCheckNeverUpdatesOrDownloads() {
        var updated = false
        try {
            RuntimeUpdateGate().run(AtomicBoolean(true), RuntimeUpdater {
                updated = true; "2026.12.12"
            }, {}) { fail("Canceled job downloaded") }
            fail("Cancellation was swallowed")
        } catch (_: InterruptedException) { }
        assertFalse(updated)
    }

    @Test fun cancellationDuringUpdateDoesNotBecomeOfflineFallback() {
        val stopped = AtomicBoolean(false)
        try {
            RuntimeUpdateGate().run(stopped, RuntimeUpdater {
                stopped.set(true)
                throw UpdateUnavailableException("socket closed")
            }, {}) { fail("Canceled update proceeded to download") }
            fail("Cancellation was swallowed")
        } catch (_: InterruptedException) { }
    }

    @Test fun fatalUnsafeTerminationIsNeverFallback() {
        try {
            RuntimeUpdateGate().run(AtomicBoolean(false), RuntimeUpdater {
                throw IllegalStateException("Process termination unconfirmed")
            }, {}) { fail("Unsafe process was ignored") }
            fail("Fatal failure was swallowed")
        } catch (error: IllegalStateException) {
            assertTrue(error.message!!.contains("unconfirmed"))
        }
    }

    @Test fun updatesCannotReplaceRuntimeDuringActualDownload() {
        val gate = RuntimeUpdateGate()
        val inDownload = java.util.concurrent.CountDownLatch(1)
        val releaseDownload = java.util.concurrent.CountDownLatch(1)
        val secondChecked = AtomicBoolean(false)
        val failure = java.util.concurrent.atomic.AtomicReference<Throwable?>()
        val first = Thread {
            try {
                gate.run(AtomicBoolean(false), RuntimeUpdater { "first" }, {}) {
                    inDownload.countDown()
                    check(releaseDownload.await(2, java.util.concurrent.TimeUnit.SECONDS))
                }
            } catch (error: Throwable) { failure.set(error) }
        }
        val second = Thread {
            try {
                gate.run(AtomicBoolean(false), RuntimeUpdater {
                    secondChecked.set(true); "second"
                }, {}) { }
            } catch (error: Throwable) { failure.set(error) }
        }
        try {
            first.start()
            assertTrue(inDownload.await(2, java.util.concurrent.TimeUnit.SECONDS))
            second.start()
            Thread.sleep(80)
            assertFalse("Updater ran while another download was active", secondChecked.get())
        } finally {
            releaseDownload.countDown()
            first.join(2000)
            if (second.state != Thread.State.NEW) second.join(2000)
        }
        assertFalse(first.isAlive)
        assertFalse(second.isAlive)
        failure.get()?.let { throw AssertionError("Worker failed", it) }
        assertTrue(secondChecked.get())
    }

    @Test fun canceledWaiterNeverUpdatesAfterAnotherDownload() {
        val gate = RuntimeUpdateGate()
        val entered = java.util.concurrent.CountDownLatch(1)
        val release = java.util.concurrent.CountDownLatch(1)
        val updated = AtomicBoolean(false)
        val canceled = AtomicBoolean(false)
        val first = Thread {
            gate.run(AtomicBoolean(false), RuntimeUpdater { "first" }, {}) {
                entered.countDown()
                check(release.await(2, java.util.concurrent.TimeUnit.SECONDS))
            }
        }
        val waiter = Thread {
            try {
                gate.run(AtomicBoolean(false), RuntimeUpdater {
                    updated.set(true); "second"
                }, {}) { fail("Canceled waiter downloaded") }
            } catch (_: InterruptedException) { canceled.set(true) }
        }
        try {
            first.start()
            assertTrue(entered.await(2, java.util.concurrent.TimeUnit.SECONDS))
            waiter.start()
            waiter.interrupt()
            waiter.join(1000)
            assertFalse(waiter.isAlive)
            assertTrue(canceled.get())
            assertFalse(updated.get())
        } finally {
            release.countDown()
            first.join(2000)
        }
    }

    @Test fun successfulUpdatePrecedesEveryDownload() {
        val events = mutableListOf<String>()
        val gate = RuntimeUpdateGate()
        val updater = RuntimeUpdater {
            events.add("update")
            "2026.12.12"
        }
        repeat(2) {
            gate.run(AtomicBoolean(false), updater, {}) { result ->
                assertNull(result.warning)
                assertEquals("2026.12.12", result.version)
                events.add("download")
            }
        }
        assertEquals(listOf("update", "download", "update", "download"), events)
    }
}
