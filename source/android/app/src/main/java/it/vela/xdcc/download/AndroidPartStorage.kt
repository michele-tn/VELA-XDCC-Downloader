package it.vela.xdcc.download

import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.net.Uri
import androidx.core.net.toUri
import android.os.Environment
import android.os.StatFs
import android.provider.DocumentsContract
import android.provider.MediaStore
import android.webkit.MimeTypeMap
import it.vela.xdcc.dcc.FileNames
import java.io.File
import java.io.FileOutputStream
import java.io.IOException
import java.io.OutputStream
import java.io.RandomAccessFile

/**
 * `.part` in the app's private area (app-specific files directory, never
 * visible to other apps) and publication only after the size has been
 * verified (CONTRACTS §15): copy to the folder chosen by the user via
 * SAF or, if none is chosen, to Download/VELA through MediaStore
 * (API 29+, no storage permission required). Never
 * MANAGE_EXTERNAL_STORAGE. See DECISIONS D-022.
 */
class AndroidPartStorage(
    private val context: Context,
    private val treeUri: () -> String,
) : PartStorage {
    private val dir: File by lazy {
        (context.getExternalFilesDir(PARTS_DIR) ?: File(context.filesDir, PARTS_DIR)).apply { mkdirs() }
    }

    private fun part(id: Long, name: String) = File(dir, "$id-${FileNames.partName(name)}")

    override fun freeBytes(): Long? = try {
        StatFs(dir.path).availableBytes
    } catch (e: IllegalArgumentException) {
        null // path cannot be queried: the space check happens at write time (FS-NOSPACE)
    }

    override fun partLength(downloadId: Long, fileName: String): Long = part(downloadId, fileName).length()

    override fun openPart(downloadId: Long, fileName: String, offset: Long): OutputStream {
        val f = part(downloadId, fileName)
        RandomAccessFile(f, "rw").use { it.setLength(offset) }
        return FileOutputStream(f, true)
    }

    override fun deletePart(downloadId: Long, fileName: String) {
        part(downloadId, fileName).delete()
    }

    override fun destinationReady(): Boolean {
        val tree = treeUri()
        if (tree.isEmpty()) return true
        val uri = tree.toUri()
        return context.contentResolver.persistedUriPermissions.any { it.uri == uri && it.isWritePermission }
    }

    override fun publish(downloadId: Long, fileName: String, expectedSize: Long?): PublishResult {
        val f = part(downloadId, fileName)
        if (!f.exists()) return PublishResult.Failed("FS-WRITE", "part")
        if (expectedSize != null && f.length() != expectedSize) return PublishResult.Failed("DCC-MISMATCH", "${f.length()}/$expectedSize")
        val mime = MimeTypeMap.getSingleton().getMimeTypeFromExtension(FileNames.extension(fileName)) ?: "application/octet-stream"
        return try {
            val tree = treeUri()
            val dest = if (tree.isEmpty()) publishToDownloads(f, fileName, mime) else publishToTree(tree.toUri(), f, fileName, mime)
            f.delete()
            PublishResult.Published(dest.toString())
        } catch (e: IOException) {
            PublishResult.Failed("FS-WRITE", e.message ?: e.javaClass.simpleName)
        } catch (e: SecurityException) {
            PublishResult.Failed("FS-NODEST", e.message ?: "permission")
        }
    }

    private fun copyVerified(src: File, out: OutputStream?) {
        if (out == null) throw IOException("output stream")
        val copied = out.use { o -> src.inputStream().use { it.copyTo(o, BUFFER) } }
        if (copied != src.length()) throw IOException("copied $copied of ${src.length()}")
    }

    private fun publishToDownloads(src: File, name: String, mime: String): Uri {
        val resolver = context.contentResolver
        val values = ContentValues().apply {
            put(MediaStore.MediaColumns.DISPLAY_NAME, name)
            put(MediaStore.MediaColumns.MIME_TYPE, mime)
            put(MediaStore.MediaColumns.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS + "/" + SUBDIR)
            put(MediaStore.MediaColumns.IS_PENDING, 1)
        }
        val uri = resolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values) ?: throw IOException("MediaStore insert")
        try {
            copyVerified(src, resolver.openOutputStream(uri, "w"))
        } catch (e: IOException) {
            resolver.delete(uri, null, null)
            throw e
        }
        resolver.update(uri, ContentValues().apply { put(MediaStore.MediaColumns.IS_PENDING, 0) }, null, null)
        return uri
    }

    private fun publishToTree(tree: Uri, src: File, name: String, mime: String): Uri {
        val resolver = context.contentResolver
        val parent = DocumentsContract.buildDocumentUriUsingTree(tree, DocumentsContract.getTreeDocumentId(tree))
        val doc = DocumentsContract.createDocument(resolver, parent, mime, name) ?: throw IOException("createDocument")
        try {
            copyVerified(src, resolver.openOutputStream(doc, "w"))
        } catch (e: IOException) {
            DocumentsContract.deleteDocument(resolver, doc)
            throw e
        }
        return doc
    }

    companion object {
        const val PARTS_DIR = "parts"
        const val SUBDIR = "VELA"
        private const val BUFFER = 64 * 1024
        const val TREE_FLAGS = Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_WRITE_URI_PERMISSION
    }
}
