package app.breadknife

import android.net.Uri
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.Redo
import androidx.compose.material.icons.automirrored.filled.Undo
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Description
import androidx.compose.material.icons.filled.MoreVert
import androidx.compose.material.icons.automirrored.filled.Rule
import androidx.compose.material.icons.filled.Save
import androidx.compose.material3.Badge
import androidx.compose.material3.BadgedBox
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.ExtendedFloatingActionButton
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp

private val OPEN_TYPES = arrayOf("application/pdf", "image/*")

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun App(model: MainViewModel, onLeave: () -> Unit) {
    var tab by rememberSaveable { mutableStateOf(0) }
    var viewing by rememberSaveable { mutableStateOf<Int?>(null) }
    val state = model.state

    val openFiles = rememberLauncherForActivityResult(ActivityResultContracts.OpenMultipleDocuments()) { uris: List<Uri> ->
        if (uris.isNotEmpty()) model.open(uris)
    }
    val saveFile = rememberLauncherForActivityResult(ActivityResultContracts.CreateDocument("application/pdf")) { uri ->
        if (uri != null) model.exportTo(uri) else model.cancelExport()
    }
    val pickFolder = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocumentTree()) { uri ->
        if (uri != null) model.exportTo(uri) else model.cancelExport()
    }
    // The engine has checked everything; now the user picks where the result goes.
    model.exportRequest?.let { request ->
        androidx.compose.runtime.LaunchedEffect(request) {
            if (request.singlePages) pickFolder.launch(null) else saveFile.launch("${request.name}.pdf")
        }
    }

    val current = viewing
    if (current != null && state.pages.any { it.uid == current }) {
        BackHandler { viewing = null }
        ViewerScreen(model, current, onClose = { viewing = null })
    } else {
        BackHandler(enabled = model.selection.isNotEmpty()) { model.selection = emptySet() }
        BackHandler(enabled = model.selection.isEmpty() && state.modified) { model.mayLeave(onLeave) }
        Scaffold(
            topBar = { TopBar(model, tab, onAdd = { openFiles.launch(OPEN_TYPES) }) },
            bottomBar = {
                Column {
                    if (tab == 0 && model.selection.isNotEmpty()) SelectionBar(model)
                    NavigationBar {
                        NavigationBarItem(
                            selected = tab == 0,
                            onClick = { tab = 0 },
                            icon = { Icon(Icons.Default.Description, null) },
                            label = { Text(if (state.pages.isEmpty()) "Pages" else countText(state.pages.size, "page")) },
                        )
                        NavigationBarItem(
                            selected = tab == 1,
                            onClick = { tab = 1 },
                            icon = {
                                BadgedBox(badge = {
                                    if (state.redact && state.places > 0) Badge { Text(state.places.toString()) }
                                    else if (state.ruleProblem.isNotEmpty() || state.warning.isNotEmpty()) Badge()
                                }) { Icon(Icons.AutoMirrored.Filled.Rule, null) }
                            },
                            label = { Text("Redact") },
                        )
                    }
                }
            },
            floatingActionButton = {
                // Exporting is what the app is for, so it gets the big button.
                if (model.selection.isEmpty() && state.pages.isNotEmpty()) {
                    ExtendedFloatingActionButton(
                        onClick = { model.startExport(selectedOnly = false) },
                        icon = { Icon(Icons.Default.Save, null) },
                        text = { Text(exportLabel(state)) },
                    )
                }
            },
        ) { padding ->
            Box(Modifier.padding(padding).fillMaxSize()) {
                when {
                    !model.ready -> Starting()
                    tab == 1 -> RulesScreen(model)
                    state.pages.isEmpty() -> Welcome { openFiles.launch(OPEN_TYPES) }
                    else -> PagesScreen(model, onOpen = { viewing = it })
                }
            }
        }
    }

    model.busy?.let { BusyDialog(it) }
    model.dialog?.let { Dialogs(model, it) }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun TopBar(model: MainViewModel, tab: Int, onAdd: () -> Unit) {
    val state = model.state
    val selecting = tab == 0 && model.selection.isNotEmpty()
    var menu by remember { mutableStateOf(false) }
    TopAppBar(
        colors = if (selecting) {
            TopAppBarDefaults.topAppBarColors(containerColor = MaterialTheme.colorScheme.primaryContainer)
        } else {
            TopAppBarDefaults.topAppBarColors()
        },
        navigationIcon = {
            if (selecting) {
                IconButton(onClick = { model.selection = emptySet() }) { Icon(Icons.Default.Close, "Clear selection") }
            }
        },
        title = { Text(if (selecting) "${model.selection.size} selected" else "DocKnife", maxLines = 1) },
        actions = {
            IconButton(onClick = model::undo, enabled = state.undo != null) {
                Icon(Icons.AutoMirrored.Filled.Undo, state.undo?.let { "Undo ${it.lowercase()}" } ?: "Undo")
            }
            IconButton(onClick = model::redo, enabled = state.redo != null) {
                Icon(Icons.AutoMirrored.Filled.Redo, state.redo?.let { "Redo ${it.lowercase()}" } ?: "Redo")
            }
            if (state.pages.isNotEmpty() && !selecting) {
                IconButton(onClick = onAdd) { Icon(Icons.Default.Add, "Add files") }
            }
            IconButton(onClick = { menu = true }) { Icon(Icons.Default.MoreVert, "More") }
            DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
                if (state.pages.isNotEmpty()) {
                    DropdownMenuItem(text = { Text("Export every page as its own file…") }, onClick = {
                        menu = false
                        model.startExport(selectedOnly = false, singlePages = true)
                    })
                    DropdownMenuItem(text = { Text("Select all") }, onClick = { menu = false; model.selectAll() })
                    DropdownMenuItem(text = { Text("Select odd pages") }, onClick = { menu = false; model.selectEvery(true) })
                    DropdownMenuItem(text = { Text("Select even pages") }, onClick = { menu = false; model.selectEvery(false) })
                    DropdownMenuItem(text = { Text("Insert blank page") }, onClick = { menu = false; model.insertBlank() })
                }
                if (state.clipboard > 0) {
                    DropdownMenuItem(text = { Text("Paste ${countText(state.clipboard, "page")}") }, onClick = {
                        menu = false
                        model.paste()
                    })
                }
                if (state.pages.isNotEmpty()) {
                    HorizontalDivider()
                    DropdownMenuItem(text = { Text("Close all files") }, onClick = { menu = false; model.closeAll() })
                }
                model.update?.let { release ->
                    DropdownMenuItem(text = { Text("Update to ${release.version}") }, onClick = {
                        menu = false
                        model.dialog = Dialog.Update(release)
                    })
                }
                DropdownMenuItem(text = { Text("About DocKnife") }, onClick = { menu = false; model.dialog = Dialog.About })
            }
        },
    )
}

/** Says whether the export will redact, like the desktop's export button. */
private fun exportLabel(state: EngineState): String = when {
    state.something && state.redact -> "Export redacted"
    state.something -> "Export without redacting"
    else -> "Export"
}

@Composable
private fun Starting() {
    Column(
        Modifier.fillMaxSize(),
        verticalArrangement = Arrangement.Center,
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        CircularProgressIndicator()
        Text("Starting the engine…", Modifier.padding(16.dp))
    }
}

@Composable
private fun Welcome(onOpen: () -> Unit) {
    Column(
        Modifier.fillMaxSize().padding(32.dp),
        verticalArrangement = Arrangement.Center,
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Text("Arrange PDF pages and remove text for real", style = MaterialTheme.typography.headlineSmall, textAlign = TextAlign.Center)
        Text(
            "Open PDFs or photos, set what to redact, and export. Redacted text is deleted from the file, not covered up. " +
                "Everything stays on this phone.",
            Modifier.padding(vertical = 16.dp),
            textAlign = TextAlign.Center,
            style = MaterialTheme.typography.bodyMedium,
        )
        Button(onClick = onOpen) {
            Icon(Icons.Default.Add, null)
            Text("Open files", Modifier.padding(start = 8.dp))
        }
        Text(
            "You can also share a PDF to DocKnife from another app.",
            Modifier.padding(top = 16.dp),
            style = MaterialTheme.typography.bodySmall,
            textAlign = TextAlign.Center,
        )
    }
}
