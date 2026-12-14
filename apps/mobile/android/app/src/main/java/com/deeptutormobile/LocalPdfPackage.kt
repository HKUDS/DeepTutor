package com.deeptutormobile

import android.net.Uri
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

    @ReactMethod
    fun extract(uri: String, promise: Promise) {
        worker.execute {
            try {
                val source = Uri.parse(uri)
                require(source.scheme == "file")
                val file = File(requireNotNull(source.path)).canonicalFile
                val root = File(context.filesDir, "study").canonicalFile
                require(file.path.startsWith(root.path + File.separator) && file.isFile)
                require(file.extension.equals("pdf", true))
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
