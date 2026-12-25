package com.bruno.ytomp3.download

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.provider.DocumentsContract
import java.io.File
import java.io.FilterInputStream
import java.io.IOException
import java.util.concurrent.atomic.AtomicBoolean

/** SAF operations run off the activity/main thread. No filesystem paths are inferred from URIs. */
internal object SafStorage {
    private val grantFlags = Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_WRITE_URI_PERMISSION

    fun persistSelection(context: Context, uri: Uri, resultFlags: Int): String = synchronized(JobStore.admissionLock) {
        check(!JobStore.isActive()) { "Wait for the active download before changing folders." }
        require(resultFlags and grantFlags == grantFlags &&
            resultFlags and Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION != 0) {
            "The selected provider did not grant persistent read/write access."
        }
        require(uri.scheme == "content" && DocumentsContract.isTreeUri(uri)) { "Select a document folder." }
        val old = JobStore.folder(context)
        FolderTransition.replace(old, uri.toString(),
            cleanup = { JobStore.retryPartialCleanup(context) },
            acquire = { context.contentResolver.takePersistableUriPermission(uri, resultFlags and grantFlags) },
            validate = { validateTree(context, uri) },
            persist = { JobStore.setFolder(context, uri.toString()) },
            release = { value ->
                try { context.contentResolver.releasePersistableUriPermission(Uri.parse(value), grantFlags) }
                catch (_: Exception) { /* Already revoked, or retain a redundant grant on provider failure. */ }
            })
        uri.toString()
    }

    fun selectedTree(context: Context, requested: String): Uri {
        require(requested.isNotBlank() && requested == JobStore.folder(context)) {
            "Choose an output folder in the Android picker first."
        }
        return Uri.parse(requested).also { validateTree(context, it) }
    }

    private fun validateTree(context: Context, tree: Uri) {
        require(tree.scheme == "content" && DocumentsContract.isTreeUri(tree)) { "Invalid document tree." }
        check(context.contentResolver.persistedUriPermissions.any {
            it.uri == tree && it.isReadPermission && it.isWritePermission
        }) { "Folder permission was revoked. Choose the folder again." }
        val document = DocumentsContract.buildDocumentUriUsingTree(tree, DocumentsContract.getTreeDocumentId(tree))
        val columns = arrayOf(DocumentsContract.Document.COLUMN_MIME_TYPE, DocumentsContract.Document.COLUMN_FLAGS)
        context.contentResolver.query(document, columns, null, null, null)?.use { cursor ->
            check(cursor.moveToFirst() && cursor.getString(0) == DocumentsContract.Document.MIME_TYPE_DIR &&
                cursor.getInt(1) and DocumentsContract.Document.FLAG_DIR_SUPPORTS_CREATE != 0) {
                "The selected folder is unavailable or read-only. Choose another folder."
            }
        } ?: throw IOException("The selected folder is unavailable.")
    }

    fun export(context: Context, id: String, tree: Uri, file: File, stopped: AtomicBoolean): String {
        checkRunning(stopped)
        validateTree(context, tree)
        val name = DownloadPolicy.safeMp3Name(file.name)
        val parent = DocumentsContract.buildDocumentUriUsingTree(tree, DocumentsContract.getTreeDocumentId(tree))
        val document = DocumentsContract.createDocument(context.contentResolver, parent, "audio/mpeg", name)
            ?: throw IOException("The storage provider could not create the MP3.")
        try {
            // Journal before copying, so a killed process can remove a partial provider document.
            JobStore.recordExport(context, id, document)
            object : FilterInputStream(file.inputStream()) {
                override fun read(buffer: ByteArray, offset: Int, length: Int): Int {
                    checkRunning(stopped)
                    return super.read(buffer, offset, length)
                }
            }.use { input ->
                (context.contentResolver.openOutputStream(document, "w")
                    ?: throw IOException("The storage provider did not open an output stream.")).use { output ->
                    input.copyTo(output)
                    output.flush()
                }
            }
            checkRunning(stopped)
            return name
        } catch (error: Exception) {
            // Never remove pre-existing documents: this URI was created exclusively for this job.
            try {
                if (DocumentsContract.deleteDocument(context.contentResolver, document)) JobStore.clearExport(context)
            } catch (_: Exception) { /* Keep the journal for retry/recovery. */ }
            throw error
        }
    }

    fun checkRunning(stopped: AtomicBoolean) {
        if (stopped.get() || Thread.currentThread().isInterrupted) throw InterruptedException("Download stopped.")
    }
}
