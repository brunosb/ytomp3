package com.bruno.ytomp3.download

import org.junit.Assert.*
import org.junit.Test

class EngineOutputTest {
    @Test fun fullDownloadIsNotConversionAndConversionNeverHasPercent() {
        val output = EngineOutput()
        assertEquals("Downloading audio…", output.accept("__MD_DOWNLOAD__100.0%")!!.message)
        val conversion = output.accept("__MD_CONVERT__")!!
        assertEquals("Converting audio to MP3…", conversion.message)
        assertNull(conversion.progress)
        assertNull(output.accept("__MD_DOWNLOAD__42.0%"))
        assertNull(output.accept("an unrelated log line"))
    }

    @Test fun unknownDownloadProgressIsIndeterminate() {
        assertNull(EngineOutput().accept("__MD_DOWNLOAD__NA")!!.progress)
        assertNull(EngineOutput().accept("__MD_DOWNLOAD__101%")!!.progress)
    }
}
