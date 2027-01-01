package app.breadknife

import android.content.Context
import com.chaquo.python.PyObject
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import kotlinx.coroutines.asCoroutineDispatcher
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.Executors

/**
 * The shared Python engine (docknife.api, through docknife_bridge.py).
 *
 * Every call runs on one background thread: the engine is not thread-safe,
 * and long calls must never block the screen.
 */
class Engine(private val context: Context) {
    private val thread = Executors.newSingleThreadExecutor { r -> Thread(r, "docknife-engine") }
    private val dispatcher = thread.asCoroutineDispatcher()
    private var bridgeObject: PyObject? = null

    private val bridge: PyObject
        get() = bridgeObject ?: run {
            if (!Python.isStarted()) Python.start(AndroidPlatform(context))
            Python.getInstance().getModule("docknife_bridge")
                .callAttr("Bridge", context.filesDir.absolutePath)
                .also { bridgeObject = it }
        }

    private suspend fun <T> call(block: (PyObject) -> T): T = withContext(dispatcher) { block(bridge) }

    private suspend fun json(name: String, vararg args: Any?): JSONObject =
        call { JSONObject(it.callAttr(name, *args).toString()) }

    private suspend fun run(name: String, vararg args: Any?) {
        call { it.callAttr(name, *args) }
    }

    private fun uids(list: Collection<Int>) = JSONArray(list.toList()).toString()

    suspend fun state(): EngineState = EngineState.from(json("state"))
    suspend fun info(): EngineInfo = EngineInfo.from(json("static_info"))
    suspend fun problemSeen() = run("problem_seen")
    suspend fun scanNext(): Boolean = call { it.callAttr("scan_next").toBoolean() }
    suspend fun render(uid: Int, scale: Float): ByteArray =
        call { it.callAttr("render", uid, scale.toDouble()).toJava(ByteArray::class.java) }

    suspend fun open(path: String, password: String?, at: Int): JSONObject = json("open", path, password, at)
    suspend fun clear() = run("clear")

    suspend fun move(uids: Collection<Int>, at: Int) = run("move", uids(uids), at)
    suspend fun delete(uids: Collection<Int>) = run("delete", uids(uids))
    suspend fun rotate(uids: Collection<Int>, degrees: Int) = run("rotate", uids(uids), degrees)
    suspend fun reverse(uids: Collection<Int>) = run("reverse", uids(uids))
    suspend fun duplicate(uids: Collection<Int>): List<Int> = intList(call { it.callAttr("duplicate", uids(uids)).toString() })
    suspend fun insertBlank(at: Int): List<Int> = intList(call { it.callAttr("insert_blank", at).toString() })
    suspend fun copy(uids: Collection<Int>) = run("copy", uids(uids))
    suspend fun cut(uids: Collection<Int>) = run("cut", uids(uids))
    suspend fun paste(at: Int): List<Int> = intList(call { it.callAttr("paste", at).toString() })
    suspend fun undo() = run("undo")
    suspend fun redo() = run("redo")

    suspend fun pageBoxes(uid: Int): PageBoxes {
        val o = json("page_boxes", uid)
        return PageBoxes(boxes(o.getJSONArray("hits")), boxes(o.getJSONArray("boxes")))
    }

    suspend fun setBoxes(uid: Int, boxes: List<PageBox>, label: String) {
        val array = JSONArray(boxes.map { JSONArray(listOf(it.x0, it.y0, it.x1, it.y1)) })
        run("set_boxes", uid, array.toString(), label)
    }

    suspend fun cropMargins(uid: Int): List<Float> {
        val array = JSONArray(call { it.callAttr("crop_margins", uid).toString() })
        return List(array.length()) { array.getDouble(it).toFloat() }
    }

    suspend fun setCrop(uids: Collection<Int>, margins: List<Float>) =
        run("set_crop", uids(uids), JSONArray(margins.map { it.toDouble() }).toString())

    suspend fun addRule(text: String, group: String): String = call { it.callAttr("add_rule", text, group).toString() }
    suspend fun addPreset(name: String, group: String): String = call { it.callAttr("add_preset", name, group).toString() }
    suspend fun removeRule(id: String) = run("remove_rule", id)
    suspend fun setRule(id: String, option: String, on: Boolean) = run("set_rule", id, option, on)
    suspend fun setRuleText(id: String, text: String) = run("set_rule_text", id, text)

    /** Makes a group (id "") or changes one. Returns its id, or "" when the name is empty or taken. */
    suspend fun saveGroup(id: String, name: String, rules: Collection<String>): String =
        call { it.callAttr("save_group", id, name, JSONArray(rules.toList()).toString()).toString() }
    suspend fun setGroup(id: String, option: String, on: Boolean) = run("set_group", id, option, on)
    suspend fun moveRule(id: String, group: String) = run("move_rule", id, group)
    suspend fun removeGroup(id: String) = run("remove_group", id)

    suspend fun setRedact(on: Boolean) = run("set_redact", on)
    suspend fun setFlatten(on: Boolean) = run("set_flatten", on)

    suspend fun runOcr(listener: ProgressListener): String = call { it.callAttr("run_ocr", listener).toString() }

    suspend fun prepareExport(uids: Collection<Int>): JSONObject = json("prepare_export", uids(uids))
    suspend fun nameGivesAway(name: String): Boolean = call { it.callAttr("name_gives_away", name).toBoolean() }
    suspend fun export(uids: Collection<Int>, path: String, listener: ProgressListener): JSONObject =
        json("export", uids(uids), path, listener)

    private fun intList(text: String): List<Int> {
        val array = JSONArray(text)
        return List(array.length()) { array.getInt(it) }
    }
}

/** Called by the engine during long work. Returns true to cancel. */
class ProgressListener(private val report: (done: Int, total: Int, what: String) -> Unit) {
    @Volatile
    var cancelled = false

    fun step(done: Int, total: Int, what: String): Boolean {
        report(done, total, what)
        return cancelled
    }
}
