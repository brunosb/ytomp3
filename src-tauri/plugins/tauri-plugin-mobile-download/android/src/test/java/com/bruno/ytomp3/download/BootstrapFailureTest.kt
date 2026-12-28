package com.bruno.ytomp3.download

import org.junit.Assert.*
import org.junit.Test

class BootstrapFailureTest {
    @Test fun reflectiveInitializationFailureShowsWrapperAndCauseTypes() {
        val error = ExceptionInInitializerError(InstantiationException("dh"))
        assertEquals("ExceptionInInitializerError -> InstantiationException", BootstrapFailure.describe(error))
    }

    @Test fun exceptionMessagesAndPrivateValuesAreNeverIncluded() {
        val error = IllegalStateException(
            "TOKEN=private-example https://youtu.be/private-id?secret=example\n/private/cache",
            IllegalArgumentException("environment and signing details must not appear"))
        assertEquals("IllegalStateException -> IllegalArgumentException", BootstrapFailure.describe(error))
    }

    @Test fun longCauseChainsAreBoundedToFourTypes() {
        var error: Throwable = IllegalStateException("last")
        repeat(20) { error = IllegalStateException("ignored", error) }
        assertEquals(List(4) { "IllegalStateException" }.joinToString(" -> ") + " -> ...",
            BootstrapFailure.describe(error))
    }

    @Test fun cyclicCauseChainsStopAtTheFirstRepeatedObject() {
        val first = IllegalStateException("first")
        val second = IllegalArgumentException("second", first)
        first.initCause(second)
        assertEquals("IllegalStateException -> IllegalArgumentException -> ...", BootstrapFailure.describe(first))
    }

    @Test fun anonymousThrowableStillHasATypeLabel() {
        val error = object : Throwable("not a safe diagnostic") {}
        val summary = BootstrapFailure.describe(error)
        assertTrue(summary.isNotBlank())
        assertTrue(summary.length <= 64)
        assertFalse(summary.contains("not a safe diagnostic"))
    }
}
