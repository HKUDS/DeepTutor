package com.deeptutormobile

import android.net.Uri
import android.util.AtomicFile
import java.security.MessageDigest
import com.facebook.react.ReactPackage
import com.facebook.react.bridge.*
import com.facebook.react.uimanager.ViewManager
import com.tom_roush.pdfbox.android.PDFBoxResourceLoader
import com.tom_roush.pdfbox.pdmodel.PDDocument
import com.tom_roush.pdfbox.text.PDFTextStripper
import java.io.File
import java.util.concurrent.Executors

class LocalPdfPackage : ReactPackage {
    override fun createNativeModules(context: ReactApplicationContext): List<NativeModule> =
        listOf(LocalPdf(context))

    override fun createViewManagers(context: ReactApplicationContext) = emptyList<ViewManager<*, *>>()
}

class LocalPdf(private val context: ReactApplicationContext) : ReactContextBaseJavaModule(context) {
    private val worker = Executors.newSingleThreadExecutor()
    override fun getName() = "LocalPdf"

    override fun invalidate() {
        worker.shutdownNow()
        super.invalidate()
    }

    private fun document(uri: String): File {
        val source = Uri.parse(uri)
        require(source.scheme == "file")
        val file = File(requireNotNull(source.path)).canonicalFile
        val root = File(context.filesDir, "study").canonicalFile
        require(file.path.startsWith(root.path + File.separator) && file.isFile)
        require(file.extension.equals("pdf", true))
        return file
    }

    private fun sha() = MessageDigest.getInstance("SHA-256")

    private fun hex(bytes: ByteArray) = bytes.joinToString("") { "%02x".format(it) }

    private fun fingerprint(file: File): String {
        require(file.length() <= 32L * 1024 * 1024)
        val digest = sha()
        file.inputStream().use { input ->
            val buffer = ByteArray(65536)
            while (true) {
                val n = input.read(buffer)
                if (n < 0) break
                digest.update(buffer, 0, n)
            }
        }
        return hex(digest.digest())
    }

    // One replaceable, non-backed-up index per document. No file names in cache paths.
    private fun index(uri: String): AtomicFile {
        val key = hex(sha().digest(uri.toByteArray()))
        return AtomicFile(File(context.noBackupFilesDir, "pdf-$key.idx"))
    }

    @ReactMethod
    fun readIndex(uri: String, promise: Promise) {
        worker.execute {
            try {
                val hash = fingerprint(document(uri))
                val cache = index(uri)
                val result = Arguments.createMap()
                result.putString("hash", hash)
                if (cache.baseFile.exists()) {
                    try {
                        require(cache.baseFile.length() <= 16777280)
                        val bytes = cache.readFully()
                        require(bytes.size > 64)
                        require(bytes.copyOfRange(0, 64).decodeToString() == hash)
                        val payload = bytes.copyOfRange(64, bytes.size - 32)
                        require(sha().digest(payload).contentEquals(bytes.takeLast(32).toByteArray()))
                        result.putString("data", payload.decodeToString())
                    } catch (_: Exception) {
                        cache.delete()
                    }
                }
                promise.resolve(result)
            } catch (_: Exception) {
                promise.reject("INDEX", "Cannot check document")
            }
        }
    }

    @ReactMethod
    fun writeIndex(uri: String, hash: String, data: String, promise: Promise) {
        worker.execute {
            try {
                val payload = data.toByteArray()
                require(payload.size <= 16777184 && fingerprint(document(uri)) == hash)
                val cache = index(uri)
                val out = cache.startWrite()
                try {
                    out.write(hash.toByteArray())
                    out.write(payload)
                    out.write(sha().digest(payload))
                    cache.finishWrite(out)
                } catch (error: Exception) {
                    cache.failWrite(out)
                    throw error
                }
                promise.resolve(null)
            } catch (_: Exception) {
                promise.reject("INDEX", "Cannot save index")
            }
        }
    }

    @ReactMethod
    fun removeIndex(uri: String) {
        worker.execute { index(uri).delete() }
    }

    @ReactMethod
    fun extract(uri: String, promise: Promise) {
        worker.execute {
            try {
                val file = document(uri)
                if (file.length() > 32L * 1024 * 1024) {
                    promise.reject("LIMIT", "File too large")
                    return@execute
                }
                PDFBoxResourceLoader.init(context)
                val pages = Arguments.createArray()
                PDDocument.load(file).use { pdf ->
                    require(!pdf.isEncrypted && pdf.currentAccessPermission.canExtractContent())
                    if (pdf.numberOfPages > 300) {
                        promise.reject("LIMIT", "Too many pages")
                        return@execute
                    }
                    val reader = PDFTextStripper().apply { sortByPosition = true }
                    var length = 0
                    for (page in 1..pdf.numberOfPages) {
                        if (Thread.currentThread().isInterrupted) return@execute
                        reader.startPage = page
                        reader.endPage = page
                        val text = reader.getText(pdf)
                        length += text.length
                        if (length > 500000) {
                            promise.reject("LIMIT", "Too much text")
                            return@execute
                        }
                        pages.pushString(text)
                    }
                }
                promise.resolve(pages)
            } catch (_: Exception) {
                promise.reject("PDF", "Cannot extract PDF")
            } catch (_: LinkageError) {
                promise.reject("PDF", "Unsupported PDF")
            }
        }
    }
}
