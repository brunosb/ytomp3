package com.bruno.ytomp3.download

/** Type-only bootstrap diagnostics: no exception text, paths, URLs or runtime values. */
internal object BootstrapFailure {
    private const val MAX_CAUSES = 4
    private const val MAX_TYPE_LENGTH = 64

    fun describe(error: Throwable): String {
        val types = mutableListOf<String>()
        val seen = mutableListOf<Throwable>()
        var current: Throwable? = error
        while (types.size < MAX_CAUSES) {
            val failure = current ?: break
            if (seen.any { it === failure }) break
            seen += failure
            val type = failure.javaClass.simpleName.ifBlank {
                failure.javaClass.name.substringAfterLast('.')
            }.filter { it.isLetterOrDigit() || it == '_' || it == '$' }
                .take(MAX_TYPE_LENGTH).ifBlank { "Throwable" }
            types += type
            current = failure.cause
        }
        return types.joinToString(" -> ") + if (current != null) " -> ..." else ""
    }
}
