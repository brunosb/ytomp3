package com.bruno.ytomp3.download

import org.junit.Assert.*
import org.junit.Test

class FolderTransitionTest {
    @Test fun failedExportThenFolderChangeThenRetryKeepsDeletionGrant() {
        val grants = mutableSetOf("old")
        var selected = "old"
        var journal: String? = "partial"
        var providerOnline = false
        fun change() = FolderTransition.replace(selected, "new",
            cleanup = {
                check("old" in grants) { "deletion grant revoked" }
                check(providerOnline) { "provider offline" }
                journal = null
            }, acquire = { grants.add("new") }, validate = {},
            persist = { selected = "new" }, release = { grants.remove(it) })
        try { change(); fail("Offline cleanup must reject the transition") }
        catch (_: IllegalStateException) { }
        assertEquals("old", selected)
        assertEquals(setOf("old"), grants)
        assertNotNull(journal)
        providerOnline = true
        change()
        assertNull(journal)
        assertEquals("new", selected)
        assertEquals(setOf("new"), grants)
        // The next reserve can now proceed without a stale export pointer.
    }

    @Test fun reselectingOldFolderRestoresRevokedGrantBeforeJournalCleanup() {
        val grants = mutableSetOf<String>()
        var journal = true
        FolderTransition.replace("old", "old",
            cleanup = { check("old" in grants); journal = false },
            acquire = { grants.add("old") }, validate = {}, persist = {},
            release = { grants.remove(it) })
        assertFalse(journal)
        assertEquals(setOf("old"), grants)
    }

    @Test fun invalidNewFolderRollsBackOnlyNewGrant() {
        val grants = mutableSetOf("old")
        try {
            FolderTransition.replace("old", "new", {}, { grants.add("new") },
                { error("read only") }, { fail("must not persist") }, { grants.remove(it) })
            fail("Invalid folder accepted")
        } catch (_: IllegalStateException) { }
        assertEquals(setOf("old"), grants)
    }
}
