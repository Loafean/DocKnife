package app.breadknife

import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.gestures.detectDragGesturesAfterLongPress
import androidx.compose.foundation.gestures.scrollBy
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.LazyGridState
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.itemsIndexed
import androidx.compose.foundation.lazy.grid.rememberLazyGridState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.RotateLeft
import androidx.compose.material.icons.automirrored.filled.RotateRight
import androidx.compose.material.icons.filled.CheckCircle
import androidx.compose.material.icons.filled.ContentCopy
import androidx.compose.material.icons.filled.Crop
import androidx.compose.material.icons.filled.Delete
import androidx.compose.material.icons.filled.MoreVert
import androidx.compose.material3.BottomAppBar
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawWithContent
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.delay
import kotlin.math.roundToInt

@OptIn(ExperimentalFoundationApi::class)
@Composable
fun PagesScreen(model: MainViewModel, onOpen: (Int) -> Unit) {
    val pages = model.state.pages
    val grid = rememberLazyGridState()
    val haptics = LocalHapticFeedback.current
    val edge = with(LocalDensity.current) { 72.dp.toPx() }

    // Dragging: which pages, where the finger is, and where they would land.
    var dragging by remember { mutableStateOf(false) }
    var start by remember { mutableStateOf(Offset.Zero) }
    var finger by remember { mutableStateOf(Offset.Zero) }
    var target by remember { mutableStateOf<Int?>(null) }

    LaunchedEffect(dragging) {
        while (dragging) {
            val height = grid.layoutInfo.viewportSize.height
            when {
                finger.y < edge -> grid.scrollBy(-(edge - finger.y) / 4)
                finger.y > height - edge -> grid.scrollBy((finger.y - height + edge) / 4)
            }
            target = insertionPoint(grid, finger, pages.size)
            delay(16)
        }
    }

    Box(Modifier.fillMaxSize()) {
        LazyVerticalGrid(
            columns = GridCells.Adaptive(120.dp),
            state = grid,
            contentPadding = PaddingValues(12.dp, 12.dp, 12.dp, 96.dp),
            modifier = Modifier.fillMaxSize().pointerInput(pages) {
                detectDragGesturesAfterLongPress(
                    onDragStart = { pointer ->
                        val at = itemSpace(grid, pointer)
                        val hit = grid.layoutInfo.visibleItemsInfo.firstOrNull {
                            at.x >= it.offset.x && at.x < it.offset.x + it.size.width &&
                                at.y >= it.offset.y && at.y < it.offset.y + it.size.height
                        } ?: return@detectDragGesturesAfterLongPress
                        haptics.performHapticFeedback(HapticFeedbackType.LongPress)
                        val uid = pages[hit.index].uid
                        if (uid !in model.selection) model.selection = model.selection + uid
                        start = pointer
                        finger = pointer
                        dragging = true
                    },
                    onDrag = { change, amount ->
                        change.consume()
                        finger += amount
                    },
                    onDragEnd = {
                        val moved = (finger - start).getDistance() > edge / 3
                        val at = target
                        dragging = false
                        target = null
                        if (moved && at != null) model.move(model.selection, at)
                    },
                    onDragCancel = {
                        dragging = false
                        target = null
                    },
                )
            },
        ) {
            itemsIndexed(pages, key = { _, page -> page.uid }) { index, page ->
                PageCell(
                    model = model,
                    page = page,
                    number = index + 1,
                    selected = page.uid in model.selection,
                    faded = dragging && page.uid in model.selection,
                    insertBefore = dragging && target == index,
                    insertAfter = dragging && target == pages.size && index == pages.size - 1,
                    modifier = Modifier.animateItem().combinedClickable(
                        onClick = {
                            if (model.selection.isEmpty()) onOpen(page.uid) else model.toggle(page.uid)
                        },
                    ),
                )
            }
        }
        if (dragging) {
            Surface(
                shape = RoundedCornerShape(12.dp),
                color = MaterialTheme.colorScheme.primary,
                shadowElevation = 6.dp,
                modifier = Modifier.offset { IntOffset(finger.x.roundToInt() + 24, finger.y.roundToInt() - 72) },
            ) {
                Text(
                    "Move ${countText(model.selection.size, "page")}",
                    Modifier.padding(horizontal = 12.dp, vertical = 8.dp),
                    color = MaterialTheme.colorScheme.onPrimary,
                )
            }
        }
    }
}

/** Item offsets start after the top content padding; pointer positions start at the top of the grid. */
private fun itemSpace(grid: LazyGridState, pointer: Offset) = Offset(pointer.x, pointer.y + grid.layoutInfo.viewportStartOffset)

/** Index the dragged pages would be inserted at, for a finger at this point of the grid. */
private fun insertionPoint(grid: LazyGridState, pointer: Offset, count: Int): Int? {
    val at = itemSpace(grid, pointer)
    val items = grid.layoutInfo.visibleItemsInfo
    if (items.isEmpty()) return null
    val hit = items.firstOrNull {
        at.y >= it.offset.y && at.y < it.offset.y + it.size.height &&
            at.x >= it.offset.x && at.x < it.offset.x + it.size.width
    }
    if (hit != null) return if (at.x > hit.offset.x + hit.size.width / 2) hit.index + 1 else hit.index
    // In a gap or past the last page: nearest row, then side.
    val row = items.filter { at.y >= it.offset.y && at.y < it.offset.y + it.size.height }
    if (row.isNotEmpty()) {
        val last = row.maxBy { it.offset.x }
        return if (at.x > last.offset.x) last.index + 1 else row.minBy { it.offset.x }.index
    }
    return if (at.y > items.maxOf { it.offset.y + it.size.height }) count else null
}

@Composable
private fun PageCell(
    model: MainViewModel,
    page: Page,
    number: Int,
    selected: Boolean,
    faded: Boolean,
    insertBefore: Boolean,
    insertAfter: Boolean,
    modifier: Modifier,
) {
    val primary = MaterialTheme.colorScheme.primary
    Column(
        modifier
            .padding(6.dp)
            .alpha(if (faded) 0.45f else 1f)
            .semantics {
                this.selected = selected
                contentDescription = "Page $number" +
                    (if (page.origin.isNotEmpty()) ", page ${page.origin.replace("/", " of ")} of the file" else ", blank") +
                    if (page.count > 0) ", ${page.count} to redact" else ""
            }
            .drawWithContent {
                drawContent()
                val x = if (insertBefore) -5.dp.toPx() else if (insertAfter) size.width + 3.dp.toPx() else null
                if (x != null) drawRect(primary, Offset(x, 0f), Size(3.dp.toPx(), size.height))
            },
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Box(
            Modifier
                .fillMaxWidth()
                .aspectRatio((page.width / page.height).coerceIn(0.2f, 5f))
                .clip(RoundedCornerShape(4.dp))
                .border(if (selected) 3.dp else 1.dp, if (selected) primary else Color.LightGray, RoundedCornerShape(4.dp))
                .background(Color.White),
        ) {
            PagePicture(model, page)
            if (page.count > 0) {
                Surface(
                    shape = CircleShape,
                    color = Lacquer,
                    modifier = Modifier.align(Alignment.TopEnd).padding(4.dp),
                ) {
                    Text(page.count.toString(), Modifier.padding(horizontal = 7.dp, vertical = 2.dp), color = Color.White)
                }
            }
            if (page.badge.isNotEmpty()) {
                Surface(
                    shape = RoundedCornerShape(4.dp),
                    color = MaterialTheme.colorScheme.tertiaryContainer,
                    modifier = Modifier.align(Alignment.BottomStart).padding(4.dp),
                ) {
                    Text(
                        if (page.badge == "scan") "Scan" else "Unreadable",
                        Modifier.padding(horizontal = 6.dp, vertical = 2.dp),
                        style = MaterialTheme.typography.labelSmall,
                    )
                }
            }
            if (selected) {
                Icon(
                    Icons.Default.CheckCircle,
                    null,
                    tint = primary,
                    modifier = Modifier.align(Alignment.TopStart).padding(4.dp).size(24.dp).background(Color.White, CircleShape),
                )
            }
        }
        Text(number.toString(), Modifier.padding(top = 4.dp), style = MaterialTheme.typography.labelMedium)
        // Where the page came from, quieter than its new number.
        val style = MaterialTheme.typography.labelSmall
        val color = MaterialTheme.colorScheme.onSurfaceVariant.copy(alpha = 0.7f)
        Row {
            if (page.file.isNotEmpty() && page.origin.isNotEmpty()) {
                // A long name gives way, so the page number always stays readable.
                Text(
                    page.file.substringBeforeLast('.'),
                    Modifier.weight(1f, fill = false),
                    style = style,
                    color = color,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
                Text(" · ", style = style, color = color, maxLines = 1)
            }
            Text(page.origin.ifEmpty { "blank" }, style = style, color = color, maxLines = 1)
        }
    }
}

/** The page with what will be removed painted over it. */
@Composable
fun PagePicture(model: MainViewModel, page: Page) {
    BoxWithConstraints(Modifier.fillMaxSize()) {
        val width = constraints.maxWidth
        val picture by produceState<ImageBitmap?>(null, page.key, width, model.revision) {
            value = model.picture(page, width)
        }
        picture?.let { Image(it, null, Modifier.fillMaxSize()) }
        Box(
            Modifier.fillMaxSize().drawWithContent {
                val scale = size.width / page.width
                for (b in page.black) {
                    drawRect(Lacquer.copy(alpha = 0.85f), Offset(b.x0 * scale, b.y0 * scale), Size(b.width * scale, b.height * scale))
                }
            },
        )
    }
}

@Composable
fun SelectionBar(model: MainViewModel) {
    var more by remember { mutableStateOf(false) }
    BottomAppBar(
        actions = {
            Row(Modifier.fillMaxHeight(), verticalAlignment = Alignment.CenterVertically) {
                IconButton(onClick = { model.rotate(-90) }) { Icon(Icons.AutoMirrored.Filled.RotateLeft, "Rotate left") }
                IconButton(onClick = { model.rotate(90) }) { Icon(Icons.AutoMirrored.Filled.RotateRight, "Rotate right") }
                IconButton(onClick = model::askCrop) { Icon(Icons.Default.Crop, "Crop") }
                IconButton(onClick = model::duplicate) { Icon(Icons.Default.ContentCopy, "Duplicate") }
                IconButton(onClick = model::delete) { Icon(Icons.Default.Delete, "Delete") }
                Box(Modifier.width(48.dp)) {
                    IconButton(onClick = { more = true }) { Icon(Icons.Default.MoreVert, "More") }
                    DropdownMenu(expanded = more, onDismissRequest = { more = false }) {
                        DropdownMenuItem(text = { Text("Cut") }, onClick = { more = false; model.cut() })
                        DropdownMenuItem(text = { Text("Copy") }, onClick = { more = false; model.copy() })
                        if (model.state.clipboard > 0) {
                            DropdownMenuItem(text = { Text("Paste after selection") }, onClick = { more = false; model.paste() })
                        }
                        if (model.selection.size > 1) {
                            DropdownMenuItem(text = { Text("Reverse order") }, onClick = { more = false; model.reverse() })
                        }
                        DropdownMenuItem(text = { Text("Insert blank page after") }, onClick = { more = false; model.insertBlank() })
                        DropdownMenuItem(text = { Text("Export selected pages…") }, onClick = {
                            more = false
                            model.startExport(selectedOnly = true)
                        })
                    }
                }
            }
        },
    )
}
