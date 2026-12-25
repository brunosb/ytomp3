package com.bruno.ytomp3.download

/** Never revoke the grant needed by a failed export's journal. */
internal object FolderTransition {
    fun replace(current: String, next: String, cleanup: () -> Unit, acquire: () -> Unit,
                validate: () -> Unit, persist: () -> Unit, release: (String) -> Unit) {
        acquire()
        try {
            validate()
            // Reselecting the old tree can restore a revoked grant before deleting its partial.
            // An offline cleanup rejects the change without switching/revoking the old selection.
            cleanup()
            persist()
        } catch (error: Exception) {
            if (current != next) release(next)
            throw error
        }
        if (current.isNotEmpty() && current != next) release(current)
    }
}
