package app.breadknife

import org.json.JSONArray
import org.json.JSONObject

/** A rectangle in points on the page as it is shown (rotated and cropped). */
data class PageBox(val x0: Float, val y0: Float, val x1: Float, val y1: Float) {
    val width get() = x1 - x0
    val height get() = y1 - y0
    fun contains(x: Float, y: Float) = x in x0..x1 && y in y0..y1
}

fun boxes(array: JSONArray): List<PageBox> = List(array.length()) {
    val b = array.getJSONArray(it)
    PageBox(b.getDouble(0).toFloat(), b.getDouble(1).toFloat(), b.getDouble(2).toFloat(), b.getDouble(3).toFloat())
}

data class Page(
    val uid: Int,
    val key: String,
    val width: Float,
    val height: Float,
    val black: List<PageBox>,
    val count: Int,
    val badge: String,
    val boxes: Int,
    /** Page number in its own file, e.g. "4/15"; empty for a blank page. */
    val origin: String,
    /** The file's name when pages of several files are open. */
    val file: String,
)

data class RuleRow(
    val id: String,
    val title: String,
    val text: String,
    val preset: Boolean,
    /** Id of the group it is in, or "". */
    val group: String,
    val enabled: Boolean,
    val found: Int,
    val options: Map<String, Boolean>,
)

data class GroupRow(val id: String, val name: String, val enabled: Boolean, val collapsed: Boolean)

data class EngineState(
    val pages: List<Page> = emptyList(),
    val undo: String? = null,
    val redo: String? = null,
    val modified: Boolean = false,
    val clipboard: Int = 0,
    /** Without a group first, then group by group. */
    val rules: List<RuleRow> = emptyList(),
    val groups: List<GroupRow> = emptyList(),
    val complete: Boolean = true,
    val places: Int = 0,
    val placesPages: Int = 0,
    val warning: String = "",
    val offerOcr: Boolean = false,
    val ruleProblem: String = "",
    val redact: Boolean = true,
    val flatten: Boolean = false,
    val something: Boolean = false,
    val problem: String = "",
) {
    companion object {
        fun from(o: JSONObject): EngineState {
            val pages = o.getJSONArray("pages")
            val rules = o.getJSONArray("rules")
            val groups = o.getJSONArray("groups")
            return EngineState(
                pages = List(pages.length()) {
                    val p = pages.getJSONObject(it)
                    Page(
                        uid = p.getInt("uid"),
                        key = p.getString("key"),
                        width = p.getDouble("w").toFloat(),
                        height = p.getDouble("h").toFloat(),
                        black = boxes(p.getJSONArray("black")),
                        count = p.getInt("count"),
                        badge = p.getString("badge"),
                        boxes = p.getInt("boxes"),
                        origin = p.getString("origin"),
                        file = p.getString("file"),
                    )
                },
                undo = o.optStringOrNull("undo"),
                redo = o.optStringOrNull("redo"),
                modified = o.getBoolean("modified"),
                clipboard = o.getInt("clipboard"),
                rules = List(rules.length()) {
                    val r = rules.getJSONObject(it)
                    RuleRow(
                        id = r.getString("id"),
                        title = r.getString("title"),
                        text = r.getString("text"),
                        preset = r.getBoolean("preset"),
                        group = r.getString("group"),
                        enabled = r.getBoolean("enabled"),
                        found = r.getInt("found"),
                        options = RULE_OPTION_NAMES.associateWith { name -> r.getBoolean(name) },
                    )
                },
                groups = List(groups.length()) {
                    val g = groups.getJSONObject(it)
                    GroupRow(g.getString("id"), g.getString("name"), g.getBoolean("enabled"), g.getBoolean("collapsed"))
                },
                complete = o.getBoolean("complete"),
                places = o.getInt("places"),
                placesPages = o.getInt("placesPages"),
                warning = o.getString("warning"),
                offerOcr = o.getBoolean("offerOcr"),
                ruleProblem = o.getString("ruleProblem"),
                redact = o.getBoolean("redact"),
                flatten = o.getBoolean("flatten"),
                something = o.getBoolean("something"),
                problem = o.getString("problem"),
            )
        }
    }
}

/** The same option names as docknife.api.RULE_OPTIONS; their labels come from the engine. */
val RULE_OPTION_NAMES = listOf("match_case", "whole_word", "ignore_spacing", "regex", "remember")

data class EngineInfo(
    val version: String,
    /** Ready-made patterns by where they apply: ("Any country", [...]), ("Netherlands", [...]). */
    val presets: List<Pair<String, List<String>>>,
    val options: List<Pair<String, String>>,
    val ocr: Boolean,
) {
    companion object {
        fun from(o: JSONObject): EngineInfo {
            val presets = o.getJSONArray("presets")
            val options = o.getJSONArray("options")
            return EngineInfo(
                version = o.getString("version"),
                presets = List(presets.length()) {
                    val group = presets.getJSONArray(it)
                    val names = group.getJSONArray(1)
                    group.getString(0) to List(names.length()) { i -> names.getString(i) }
                },
                options = List(options.length()) {
                    val pair = options.getJSONArray(it)
                    pair.getString(0) to pair.getString(1)
                },
                ocr = o.getBoolean("ocr"),
            )
        }
    }
}

data class PageBoxes(val hits: List<PageBox>, val boxes: List<PageBox>)

private fun JSONObject.optStringOrNull(name: String): String? = if (isNull(name)) null else getString(name)

/** "1 page", "3 pages": for numbers the app counts itself. Texts about the document come from the engine. */
fun countText(n: Int, one: String, many: String = one + "s") = "$n ${if (n == 1) one else many}"
