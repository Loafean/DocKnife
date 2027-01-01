package app.breadknife

import android.app.Application
import android.content.ContentResolver
import android.graphics.BitmapFactory
import android.net.Uri
import android.provider.DocumentsContract
import android.provider.OpenableColumns
import android.util.LruCache
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.File

/** A question or message on screen. Questions are answered through [answer]. */
sealed interface Dialog {
    data class Message(val title: String, val text: String) : Dialog
    data class Password(val file: String, val wrong: Boolean, val answer: CompletableDeferred<String?>) : Dialog
    data class Confirm(
        val title: String,
        val text: String,
        val yes: String,
        val answer: CompletableDeferred<Boolean>,
        val other: String? = null,
        val otherAnswer: CompletableDeferred<Boolean>? = null,
    ) : Dialog
    data class Crop(val uids: Set<Int>, val margins: List<Float>) : Dialog
    data class RuleText(val rule: RuleRow) : Dialog
    /** Make a group (null) or change one. */
    data class Group(val group: GroupRow?) : Dialog
    data class Exported(val name: String, val title: String, val summary: String, val uri: Uri?) : Dialog
    data object About : Dialog
    data class Update(val release: Updater.Release) : Dialog
    data object InstallPermission : Dialog
}

data class Busy(val title: String, val done: Int = 0, val total: Int = 0, val what: String = "", val listener: ProgressListener? = null)

/** What to export, once the user has picked where. */
data class ExportRequest(val uids: Set<Int>, val name: String, val singlePages: Boolean)

class MainViewModel(app: Application) : AndroidViewModel(app) {
    private val engine = Engine(app)
    private val resolver: ContentResolver = app.contentResolver
    private val incoming = File(app.cacheDir, "in")
    private val outgoing = File(app.cacheDir, "out")

    var state by mutableStateOf(EngineState())
        private set
    var info by mutableStateOf(EngineInfo("", emptyList(), emptyList(), false))
        private set
    var selection by mutableStateOf(emptySet<Int>())
    var dialog by mutableStateOf<Dialog?>(null)
    var busy by mutableStateOf<Busy?>(null)
        private set
    var exportRequest by mutableStateOf<ExportRequest?>(null)
        private set
    var ready by mutableStateOf(false)
        private set
    /** Bumped whenever page pictures may have changed, so screens reload them. */
    var revision by mutableStateOf(0)
        private set

    private val pictures = object : LruCache<String, ImageBitmap>((Runtime.getRuntime().maxMemory() / 8).toInt()) {
        override fun sizeOf(key: String, value: ImageBitmap) = value.width * value.height * 4
    }
    private var scanning: Job? = null
    private var fileNumber = 0

    /** The installed version, from the APK (it matches the engine's version). */
    val appVersion: String = runCatching { app.packageManager.getPackageInfo(app.packageName, 0).versionName }.getOrNull() ?: ""
    /** A newer release on GitHub, once a check has found one. */
    var update by mutableStateOf<Updater.Release?>(null)
        private set
    var autoUpdate by mutableStateOf(Updater.autoCheck(app))
        private set

    init {
        viewModelScope.launch {
            info = engine.info()
            refresh()
            ready = true
            if (state.problem.isNotEmpty()) {
                dialog = Dialog.Message("DocKnife", state.problem)
                engine.problemSeen()
            }
            if (Updater.checkDue(app)) checkForUpdate(quiet = true)
        }
        InstallProblems.listener = { message -> viewModelScope.launch { dialog = Dialog.Message("Update", message) } }
    }

    override fun onCleared() {
        InstallProblems.listener = null
    }

    // --- state ---

    private suspend fun refresh() {
        state = engine.state()
        val known = state.pages.map { it.uid }.toSet()
        if (!known.containsAll(selection)) selection = selection intersect known
        if (!state.complete && scanning?.isActive != true) scan()
    }

    /** Searches pages in the background, a page at a time, so the screen stays responsive. */
    private fun scan() {
        scanning = viewModelScope.launch {
            var since = 0
            while (engine.scanNext()) {
                if (++since >= 6) {
                    since = 0
                    state = engine.state()
                }
            }
            state = engine.state()
        }
    }

    private fun act(block: suspend () -> Unit) {
        viewModelScope.launch {
            try {
                block()
            } catch (e: Exception) {
                dialog = Dialog.Message("Something went wrong", e.message ?: e.toString())
            }
            refresh()
        }
    }

    suspend fun picture(page: Page, widthPx: Int): ImageBitmap? {
        val scale = (widthPx / page.width).coerceIn(0.05f, 6f)
        val key = "${page.key}@${"%.3f".format(scale)}"
        pictures.get(key)?.let { return it }
        val bytes = try {
            engine.render(page.uid, scale)
        } catch (e: Exception) {
            return null
        }
        val bitmap = withContext(Dispatchers.Default) { BitmapFactory.decodeByteArray(bytes, 0, bytes.size)?.asImageBitmap() }
        bitmap?.let { pictures.put(key, it) }
        return bitmap
    }

    // --- files in ---

    fun open(uris: List<Uri>, at: Int = -1) = act {
        var position = at
        val problems = mutableListOf<String>()
        val notes = mutableListOf<String>()
        busy = Busy("Opening")
        try {
            for (uri in uris) {
                val name = displayName(uri) ?: "file.pdf"
                val file = try {
                    copyIn(uri, name)
                } catch (e: Exception) {
                    problems += "$name: can't be read (${e.message})."
                    continue
                }
                var password: String? = null
                while (true) {
                    val result = engine.open(file.path, password, position)
                    when (result.getString("status")) {
                        "ok" -> {
                            val added = result.getJSONArray("added")
                            if (position >= 0) position += added.length()
                            val hidden = result.getInt("hiddenLayers")
                            if (hidden > 0) notes += "$name: $hidden hidden layer(s) were left out."
                        }
                        "password" -> {
                            val answer = CompletableDeferred<String?>()
                            busy = null
                            dialog = Dialog.Password(name, result.getBoolean("wrong"), answer)
                            password = answer.await()
                            dialog = null
                            busy = Busy("Opening")
                            if (password != null) continue
                        }
                        else -> problems += "$name: ${result.getString("message")}"
                    }
                    break
                }
            }
        } finally {
            busy = null
        }
        val text = (problems + notes).joinToString("\n\n")
        if (text.isNotEmpty()) dialog = Dialog.Message(if (problems.isEmpty()) "Opened" else "Not added", text)
    }

    private suspend fun copyIn(uri: Uri, name: String): File = withContext(Dispatchers.IO) {
        // A folder per file keeps the original name, which the export suggests.
        val folder = File(incoming, (++fileNumber).toString()).apply { mkdirs() }
        val file = File(folder, name.replace('/', '_'))
        resolver.openInputStream(uri)!!.use { input -> file.outputStream().use { input.copyTo(it) } }
        file
    }

    private fun displayName(uri: Uri): String? = try {
        resolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use {
            if (it.moveToFirst()) it.getString(0) else null
        }
    } catch (e: Exception) {
        null
    } ?: uri.lastPathSegment

    fun closeAll() = act {
        if (state.modified && !confirm("Not exported yet", "This arrangement hasn't been exported. Discard it?", "Discard")) {
            return@act
        }
        engine.clear()
        selection = emptySet()
        withContext(Dispatchers.IO) { incoming.deleteRecursively() }
    }

    // --- arranging ---

    private fun chosen() = selection.ifEmpty { state.pages.map { it.uid }.toSet() }

    /** Position just after the last selected page, or -1 for the end. */
    private fun afterSelection(): Int {
        val last = state.pages.indexOfLast { it.uid in selection }
        return if (last < 0) -1 else last + 1
    }

    fun toggle(uid: Int) {
        selection = if (uid in selection) selection - uid else selection + uid
    }

    fun selectAll() {
        selection = state.pages.map { it.uid }.toSet()
    }

    fun selectEvery(odd: Boolean) {
        selection = state.pages.filterIndexed { i, _ -> (i % 2 == 0) == odd }.map { it.uid }.toSet()
    }

    fun move(uids: Set<Int>, at: Int) = act { engine.move(uids, at) }
    fun rotate(degrees: Int) = act { engine.rotate(selection, degrees) }
    fun delete() = act { engine.delete(selection); selection = emptySet() }
    fun reverse() = act { engine.reverse(selection) }
    fun duplicate() = act { selection = engine.duplicate(selection).toSet() }
    fun copy() = act { engine.copy(selection) }
    fun cut() = act { engine.cut(selection); selection = emptySet() }
    fun paste() = act { selection = engine.paste(afterSelection()).toSet() }
    fun insertBlank() = act { selection = engine.insertBlank(afterSelection()).toSet() }
    fun undo() = act { engine.undo() }
    fun redo() = act { engine.redo() }

    fun askCrop() = act {
        val first = state.pages.first { it.uid in selection }
        dialog = Dialog.Crop(selection, engine.cropMargins(first.uid))
    }

    fun crop(uids: Set<Int>, margins: List<Float>) = act {
        dialog = null
        engine.setCrop(uids, margins)
    }

    // --- one page ---

    suspend fun pageBoxes(uid: Int): PageBoxes = engine.pageBoxes(uid)

    fun setBoxes(uid: Int, boxes: List<PageBox>, label: String) = act { engine.setBoxes(uid, boxes, label) }

    fun removeBox(uid: Int, index: Int) = act {
        val boxes = engine.pageBoxes(uid).boxes
        if (index in boxes.indices) engine.setBoxes(uid, boxes.filterIndexed { i, _ -> i != index }, "Remove box")
    }

    fun rotatePage(uid: Int, degrees: Int) = act { engine.rotate(setOf(uid), degrees) }

    // --- rules ---

    /** Id of the group new texts go in, or "". The engine ignores a group that is gone. */
    var addTo by mutableStateOf("")

    fun addRule(text: String) = act { engine.addRule(text, addTo) }
    fun addPreset(name: String) = act { engine.addPreset(name, addTo) }
    fun removeRule(id: String) = act { engine.removeRule(id) }
    fun setRule(id: String, option: String, on: Boolean) = act { engine.setRule(id, option, on) }
    fun setRuleText(id: String, text: String) = act { dialog = null; engine.setRuleText(id, text) }
    fun moveRule(id: String, group: String) = act { engine.moveRule(id, group) }
    fun setGroup(id: String, option: String, on: Boolean) = act { engine.setGroup(id, option, on) }
    fun removeGroup(id: String) = act { dialog = null; engine.removeGroup(id) }
    fun saveGroup(id: String, name: String, rules: Collection<String>) = act {
        dialog = null
        val saved = engine.saveGroup(id, name, rules)
        if (id.isEmpty() && saved.isNotEmpty()) addTo = saved // a new group is usually filled next
    }
    fun setRedact(on: Boolean) = act { engine.setRedact(on) }
    fun setFlatten(on: Boolean) = act { engine.setFlatten(on) }

    // --- OCR ---

    fun runOcr() = act { ocr() }

    private suspend fun ocr() {
        val listener = progress("Reading scanned pages")
        val problem = try {
            engine.runOcr(listener)
        } finally {
            busy = null
        }
        revision++
        dialog = if (problem.isNotEmpty()) {
            Dialog.Message("OCR", problem)
        } else {
            Dialog.Message("OCR", "OCR misreads things. Check scanned pages by eye before sharing them.")
        }
    }

    private fun progress(title: String): ProgressListener {
        lateinit var listener: ProgressListener
        listener = ProgressListener { done, total, what ->
            viewModelScope.launch { busy = Busy(title, done, total, what, listener) }
        }
        busy = Busy(title, listener = listener)
        return listener
    }

    // --- export ---

    /** First step: check rules and pages, then ask where to save. */
    fun startExport(selectedOnly: Boolean, singlePages: Boolean = false) = act {
        val uids = if (selectedOnly) selection else emptySet()
        val ready = engine.prepareExport(uids)
        if (ready.getString("status") == "rule") {
            dialog = Dialog.Message("Fix this rule first", ready.getString("message"))
            return@act
        }
        val blind = ready.getString("blind")
        if (blind.isNotEmpty()) {
            val go = CompletableDeferred<Boolean>()
            val read = CompletableDeferred<Boolean>()
            dialog = Dialog.Confirm(
                title = "Some pages can't be searched",
                text = "$blind can't be searched, so your rules have no effect there. They are scans, or their text " +
                    "can't be decoded. If they hold something private, it will still be visible in the export.",
                yes = "Export anyway",
                answer = go,
                other = if (info.ocr) "Read with OCR" else null,
                otherAnswer = if (info.ocr) read else null,
            )
            val chosen = kotlinx.coroutines.selects.select<String> {
                go.onAwait { if (it) "go" else "cancel" }
                read.onAwait { "ocr" }
            }
            dialog = null
            when (chosen) {
                "ocr" -> return@act ocr()
                "cancel" -> return@act
            }
        }
        exportRequest = ExportRequest(uids, ready.getString("name"), singlePages)
    }

    fun cancelExport() {
        exportRequest = null
    }

    /** Second step: the user picked a file (or, for single pages, a folder). */
    fun exportTo(uri: Uri) {
        val request = exportRequest ?: return
        exportRequest = null
        act {
            if (request.singlePages) exportPages(request, uri) else exportFile(request, uri)
        }
    }

    private suspend fun exportFile(request: ExportRequest, uri: Uri) {
        val name = displayName(uri) ?: request.name
        if (engine.nameGivesAway(name) &&
            !confirm("The file name gives it away", "“$name” contains text you are redacting. Use it anyway?", "Use it")
        ) {
            // The picker already made an empty file; don't leave it behind.
            runCatching { DocumentsContract.deleteDocument(resolver, uri) }
            return
        }
        val result = write(request.uids, uri, progress("Exporting"))
        busy = null
        when (result.getString("status")) {
            "ok" -> dialog = Dialog.Exported(name, "$name has ${result.getString("title")}.", result.getString("summary"), uri)
            "cancelled" -> {
                runCatching { DocumentsContract.deleteDocument(resolver, uri) }
                dialog = Dialog.Message("Export cancelled", "Nothing was written.")
            }
            else -> {
                runCatching { DocumentsContract.deleteDocument(resolver, uri) }
                dialog = Dialog.Message("Not exported", result.getString("message"))
            }
        }
    }

    private suspend fun exportPages(request: ExportRequest, tree: Uri) {
        val pages = state.pages.filter { request.uids.isEmpty() || it.uid in request.uids }
        val digits = pages.size.toString().length
        val first = "${request.name}_${"1".padStart(digits, '0')}.pdf"
        if (engine.nameGivesAway(first) &&
            !confirm("The file name gives it away", "“$first” contains text you are redacting. Use it anyway?", "Use it")
        ) return
        val folder = DocumentsContract.buildDocumentUriUsingTree(tree, DocumentsContract.getTreeDocumentId(tree))
        // One listener for the whole run, so Cancel stops it between and inside pages.
        val listener = ProgressListener { _, _, _ -> }
        var done = 0
        var problem = ""
        try {
            for ((i, page) in pages.withIndex()) {
                if (listener.cancelled) break
                busy = Busy("Exporting pages", i, pages.size, "Page ${i + 1}", listener)
                val name = "${request.name}_${(i + 1).toString().padStart(digits, '0')}.pdf"
                val target = withContext(Dispatchers.IO) {
                    runCatching { DocumentsContract.createDocument(resolver, folder, "application/pdf", name) }.getOrNull()
                }
                if (target == null) {
                    problem = "The file $name can't be made in that folder."
                    break
                }
                val result = write(setOf(page.uid), target, listener)
                if (result.getString("status") != "ok") {
                    runCatching { DocumentsContract.deleteDocument(resolver, target) }
                    if (result.getString("status") == "error") problem = result.getString("message")
                    break
                }
                done++
            }
        } finally {
            busy = null
        }
        val text = "$done of ${countText(pages.size, "page")} written." + if (problem.isNotEmpty()) "\n\n$problem" else ""
        dialog = Dialog.Message("Exported", text)
    }

    /** Export to a private file first, then copy: a half-written export never reaches the user's folder. */
    private suspend fun write(uids: Set<Int>, uri: Uri, listener: ProgressListener): JSONObject {
        outgoing.mkdirs()
        val file = File(outgoing, "export.pdf")
        try {
            val result = engine.export(uids, file.path, listener)
            if (result.getString("status") == "ok") {
                withContext(Dispatchers.IO) {
                    resolver.openOutputStream(uri, "wt")!!.use { out -> file.inputStream().use { it.copyTo(out) } }
                }
            }
            return result
        } catch (e: Exception) {
            return JSONObject().put("status", "error").put("message", "The file can't be written: ${e.message}")
        } finally {
            file.delete()
        }
    }

    // --- updates ---

    /** Asks GitHub for a newer version. A quiet check only speaks up when it finds one. */
    fun checkForUpdate(quiet: Boolean = false) {
        viewModelScope.launch {
            val app = getApplication<Application>()
            try {
                update = Updater.latest(app)?.takeIf { Updater.isNewer(it.version, appVersion) }
                val found = update
                if (found != null && (dialog == null || !quiet)) {
                    dialog = Dialog.Update(found)
                } else if (!quiet) {
                    dialog = Dialog.Message("No update", "DocKnife $appVersion is the latest version.")
                }
            } catch (e: Exception) {
                if (!quiet) dialog = Dialog.Message("Couldn't check for updates", "Is the phone online? (${e.message ?: e})")
            }
        }
    }

    fun changeAutoUpdate(on: Boolean) {
        Updater.setAutoCheck(getApplication(), on)
        autoUpdate = on
    }

    /** Downloads the release and hands it to Android, which asks the user to confirm. */
    fun installUpdate(release: Updater.Release) {
        viewModelScope.launch {
            val app = getApplication<Application>()
            if (!Updater.mayInstall(app)) {
                dialog = Dialog.InstallPermission
                return@launch
            }
            val title = "Downloading DocKnife ${release.version}"
            lateinit var listener: ProgressListener
            listener = ProgressListener { done, total, what ->
                viewModelScope.launch { if (busy?.listener === listener) busy = Busy(title, done, total, what, listener) }
            }
            busy = Busy(title, listener = listener)
            try {
                val apk = Updater.download(app, release, listener)
                busy = null
                Updater.install(app, apk)
            } catch (e: UpdateCancelled) {
                // The user stopped it.
            } catch (e: Exception) {
                dialog = Dialog.Message("The update failed", e.message ?: e.toString())
            } finally {
                busy = null
            }
        }
    }

    // --- questions ---

    private suspend fun confirm(title: String, text: String, yes: String): Boolean {
        val answer = CompletableDeferred<Boolean>()
        val before = busy
        busy = null
        dialog = Dialog.Confirm(title, text, yes, answer)
        val result = answer.await()
        dialog = null
        busy = before
        return result
    }

    /** Leaving with an arrangement that was never exported. */
    fun mayLeave(leave: () -> Unit) = act {
        if (!state.modified || confirm("Not exported yet", "This arrangement hasn't been exported. Discard it?", "Discard")) {
            leave()
        }
    }
}
