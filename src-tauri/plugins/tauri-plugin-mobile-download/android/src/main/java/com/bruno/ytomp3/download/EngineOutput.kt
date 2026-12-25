package com.bruno.ytomp3.download

internal data class EngineProgress(val message: String, val progress: Double?)

/** Explicit yt-dlp stage events; reaching 100% download is not postprocessing. */
internal class EngineOutput {
    private var converting = false
    fun accept(line: String): EngineProgress? {
        if (line.trim() == "__MD_CONVERT__") {
            converting = true
            return EngineProgress("Converting audio to MP3…", null)
        }
        if (converting || !line.startsWith("__MD_DOWNLOAD__")) return null
        val value = line.removePrefix("__MD_DOWNLOAD__").trim().removeSuffix("%").toDoubleOrNull()
        return EngineProgress("Downloading audio…", value?.takeIf { it.isFinite() && it in 0.0..100.0 })
    }
}
