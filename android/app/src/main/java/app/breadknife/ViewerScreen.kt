package app.breadknife

import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.gestures.calculateCentroid
import androidx.compose.foundation.gestures.calculatePan
import androidx.compose.foundation.gestures.calculateZoom
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.pager.HorizontalPager
import androidx.compose.foundation.pager.rememberPagerState
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.automirrored.filled.Redo
import androidx.compose.material.icons.automirrored.filled.RotateLeft
import androidx.compose.material.icons.automirrored.filled.RotateRight
import androidx.compose.material.icons.automirrored.filled.Undo
import androidx.compose.material.icons.filled.Delete
import androidx.compose.material.icons.filled.Draw
import androidx.compose.material3.BottomAppBar
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.draw.drawWithContent
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.TransformOrigin
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.pointer.PointerType
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.input.pointer.positionChanged
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.unit.dp
import kotlin.math.abs
import kotlin.math.max
import kotlin.math.min

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ViewerScreen(model: MainViewModel, firstUid: Int, onClose: () -> Unit) {
    val pages = model.state.pages
    val pager = rememberPagerState(initialPage = pages.indexOfFirst { it.uid == firstUid }.coerceAtLeast(0)) { pages.size }
    var drawMode by rememberSaveable { mutableStateOf(false) }
    var chosenBox by remember { mutableStateOf<Int?>(null) }
    val page = pages.getOrNull(pager.currentPage)

    LaunchedEffect(pager) { snapshotFlow { pager.currentPage }.collect { chosenBox = null } }

    Scaffold(
        topBar = {
            TopAppBar(
                navigationIcon = { IconButton(onClick = onClose) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "Back to pages") } },
                title = {
                    Column {
                        Text("Page ${pager.currentPage + 1} of ${pages.size}", maxLines = 1)
                        page?.origin?.takeIf { it.isNotEmpty() }?.let {
                            Text(
                                "Page ${it.replace("/", " of ")} of ${page.file.ifEmpty { "the file" }}",
                                style = MaterialTheme.typography.labelSmall,
                                maxLines = 1,
                                overflow = androidx.compose.ui.text.style.TextOverflow.Ellipsis,
                            )
                        }
                    }
                },
                actions = {
                    IconButton(onClick = model::undo, enabled = model.state.undo != null) { Icon(Icons.AutoMirrored.Filled.Undo, "Undo") }
                    IconButton(onClick = model::redo, enabled = model.state.redo != null) { Icon(Icons.AutoMirrored.Filled.Redo, "Redo") }
                    page?.let {
                        IconButton(onClick = { model.rotatePage(it.uid, -90) }) { Icon(Icons.AutoMirrored.Filled.RotateLeft, "Rotate left") }
                        IconButton(onClick = { model.rotatePage(it.uid, 90) }) { Icon(Icons.AutoMirrored.Filled.RotateRight, "Rotate right") }
                    }
                },
            )
        },
        bottomBar = {
            BottomAppBar {
                Row(Modifier.fillMaxWidth().padding(horizontal = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                    FilterChip(
                        selected = drawMode,
                        onClick = { drawMode = !drawMode },
                        label = { Text("Draw boxes") },
                        leadingIcon = { Icon(Icons.Default.Draw, null) },
                    )
                    Text(
                        if (drawMode) "Drag over what to remove." else "A stylus always draws.",
                        Modifier.weight(1f).padding(horizontal = 12.dp),
                        style = MaterialTheme.typography.bodySmall,
                    )
                    if (chosenBox != null && page != null) {
                        TextButton(onClick = {
                            model.removeBox(page.uid, chosenBox!!)
                            chosenBox = null
                        }) {
                            Icon(Icons.Default.Delete, null)
                            Text("Remove box", Modifier.padding(start = 4.dp))
                        }
                    }
                }
            }
        },
    ) { padding ->
        HorizontalPager(
            state = pager,
            userScrollEnabled = !drawMode,
            beyondViewportPageCount = 1,
            key = { pages[it].uid },
            modifier = Modifier.padding(padding).fillMaxSize().background(MaterialTheme.colorScheme.surfaceVariant),
        ) { index ->
            pages.getOrNull(index)?.let {
                PageCanvas(
                    model,
                    it,
                    drawMode,
                    chosen = if (index == pager.currentPage) chosenBox else null,
                    onChoose = { box -> chosenBox = box },
                )
            }
        }
    }
}

@Composable
private fun PageCanvas(model: MainViewModel, page: Page, drawMode: Boolean, chosen: Int?, onChoose: (Int?) -> Unit) {
    val boxes by produceState(PageBoxes(emptyList(), emptyList()), page) { value = model.pageBoxes(page.uid) }
    val minBox = with(LocalDensity.current) { 6.dp.toPx() }
    var scale by remember(page.uid) { mutableStateOf(1f) }
    var offset by remember(page.uid) { mutableStateOf(Offset.Zero) }
    var sketch by remember { mutableStateOf<PageBox?>(null) }

    BoxWithConstraints(Modifier.fillMaxSize().padding(12.dp), contentAlignment = Alignment.Center) {
        // The largest size with the page's proportions.
        val fit = min(constraints.maxWidth / page.width, constraints.maxHeight / page.height)
        val w = page.width * fit
        val h = page.height * fit
        val density = LocalDensity.current
        val picture by produceState<ImageBitmap?>(null, page.key, model.revision) {
            value = model.picture(page, (w * 2).toInt().coerceAtMost(4096)) // sharp when zoomed in
        }
        val handBoxes = boxes.boxes

        fun toPage(p: Offset) = Offset((p.x - offset.x) / scale / fit, (p.y - offset.y) / scale / fit)

        Box(
            Modifier
                .size(with(density) { w.toDp() }, with(density) { h.toDp() })
                .clipToBounds()
                .pointerInput(page.uid, drawMode, handBoxes) {
                    awaitEachGesture {
                        val down = awaitFirstDown(requireUnconsumed = false)
                        val drawing = drawMode || down.type == PointerType.Stylus
                        val from = toPage(down.position)
                        var moved = 0f
                        if (drawing) {
                            down.consume()
                            while (true) {
                                val event = awaitPointerEvent()
                                val change = event.changes.firstOrNull { it.id == down.id } ?: break
                                val to = toPage(change.position)
                                moved = max(moved, (change.position - down.position).getDistance())
                                sketch = PageBox(min(from.x, to.x), min(from.y, to.y), max(from.x, to.x), max(from.y, to.y))
                                change.consume()
                                if (!change.pressed) break
                            }
                            val drawn = sketch
                            sketch = null
                            if (drawn != null && moved > minBox) {
                                val clipped = PageBox(
                                    drawn.x0.coerceIn(0f, page.width), drawn.y0.coerceIn(0f, page.height),
                                    drawn.x1.coerceIn(0f, page.width), drawn.y1.coerceIn(0f, page.height),
                                )
                                if (clipped.width > 1 && clipped.height > 1) {
                                    model.setBoxes(page.uid, handBoxes + clipped, "Draw box")
                                    onChoose(null)
                                }
                                return@awaitEachGesture
                            }
                        } else {
                            // Pinch to zoom, drag to pan when zoomed. At normal size a swipe turns the page.
                            while (true) {
                                val event = awaitPointerEvent()
                                if (event.changes.none { it.pressed }) break
                                val zoom = event.calculateZoom()
                                val pan = event.calculatePan()
                                val centroid = event.calculateCentroid()
                                moved += pan.getDistance()
                                if (zoom != 1f || scale > 1f) {
                                    val newScale = (scale * zoom).coerceIn(1f, 6f)
                                    val shifted = (offset - centroid) * (newScale / scale) + centroid + pan
                                    scale = newScale
                                    offset = Offset(
                                        shifted.x.coerceIn(w - w * scale, 0f),
                                        shifted.y.coerceIn(h - h * scale, 0f),
                                    )
                                    event.changes.forEach { if (it.positionChanged()) it.consume() }
                                }
                            }
                        }
                        // A tap: choose the hand-drawn box under the finger, or none.
                        if (moved < minBox) {
                            val hit = handBoxes.indexOfLast { it.contains(from.x, from.y) }
                            onChoose(if (hit >= 0) hit else null)
                        }
                    }
                },
        ) {
            Box(
                Modifier
                    .fillMaxSize()
                    .graphicsLayer(
                        scaleX = scale,
                        scaleY = scale,
                        translationX = offset.x,
                        translationY = offset.y,
                        transformOrigin = TransformOrigin(0f, 0f),
                    )
                    .background(Color.White),
            ) {
                picture?.let { Image(it, "Page", Modifier.fillMaxSize()) }
                Box(
                    Modifier.fillMaxSize().drawWithContent {
                        val k = size.width / page.width
                        fun rect(b: PageBox) = Offset(b.x0 * k, b.y0 * k) to Size(b.width * k, b.height * k)
                        // Matches: see-through, so you can check what was found.
                        for (b in boxes.hits) {
                            val (at, size) = rect(b)
                            drawRect(Lacquer.copy(alpha = 0.55f), at, size)
                            drawRect(Lacquer, at, size, style = Stroke(1.dp.toPx() / scale))
                        }
                        for ((i, b) in handBoxes.withIndex()) {
                            val (at, size) = rect(b)
                            drawRect(Lacquer, at, size)
                            if (i == chosen) drawRect(Color(0xFF2FD0BE), at, size, style = Stroke(3.dp.toPx() / scale))
                        }
                        sketch?.let {
                            val (at, size) = rect(it)
                            drawRect(Lacquer.copy(alpha = 0.35f), at, size)
                            drawRect(Lacquer, at, size, style = Stroke(1.5.dp.toPx() / scale))
                        }
                    },
                )
            }
        }
        if (abs(scale - 1f) > 0.01f) {
            TextButton(
                onClick = { scale = 1f; offset = Offset.Zero },
                modifier = Modifier.align(Alignment.TopEnd),
            ) { Text("Fit page") }
        }
        if (page.badge.isNotEmpty() && model.state.redact) {
            Column(Modifier.align(Alignment.BottomCenter).padding(8.dp)) {
                Text(
                    "Rules can't read this page. Draw boxes over anything private.",
                    Modifier.background(MaterialTheme.colorScheme.tertiaryContainer).padding(8.dp),
                    style = MaterialTheme.typography.bodySmall,
                )
            }
        }
    }
}
